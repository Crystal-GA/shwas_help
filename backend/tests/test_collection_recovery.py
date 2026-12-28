"""Backend collection recovery; source timestamps and the frontend are untouched."""

import json
import os
import subprocess
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.services.collection import LiveCollector
from app.services.collection_health import (
    collection_result, feed_health, read_report, retry_seconds, summarize_feeds, write_report,
)
from app.stream import _version, build_router
from app.live_health import _last_sync


def test_supervisor_restarts_a_crashed_worker_without_an_http_request(tmp_path):
    worker = LiveCollector(tmp_path)
    calls = []

    def run():
        calls.append(True)
        if len(calls) == 1:
            raise OSError('Isolated unavailable filesystem')
        worker.stop_event.set()

    with patch.object(worker, '_run', side_effect=run), patch.object(worker, '_sleep', return_value=False) as sleep:
        worker._supervise()
    assert len(calls) == 2
    assert worker.restart_count == 1
    assert sleep.call_args.args[0] == 300


@pytest.mark.parametrize('value', ['nan', 'inf', '0', '-1', 'invalid'])
def test_invalid_timeout_never_leaves_a_collection_subprocess_running(tmp_path, monkeypatch, value):
    monkeypatch.setenv('SHWAS_SYNC_TIMEOUT_MINUTES', value)
    with patch('app.services.collection.subprocess.Popen') as launch, pytest.raises(ValueError):
        LiveCollector(tmp_path)._run()
    launch.assert_not_called()


@pytest.mark.parametrize('status', ['failed', 'partial'])
def test_recent_failed_attempt_never_delays_startup_recovery(tmp_path, status):
    worker = LiveCollector(tmp_path)
    report = {'phase':'completed', 'completed_at_utc':datetime.now(timezone.utc).isoformat(),
              'collection_result':{'status':status}}
    assert worker._startup_delay(report) == 0


def test_source_age_not_attempt_completion_controls_startup_recovery(tmp_path):
    worker = LiveCollector(tmp_path)
    report = {'phase':'completed', 'completed_at_utc':datetime.now(timezone.utc).isoformat(),
              'native_hourly_collection':{'requested_feeds':7, 'fresh_feeds':0}}
    assert worker._startup_delay(report) == 0
    report['native_hourly_collection']['fresh_feeds'] = 7
    assert 0 < worker._startup_delay(report) <= worker.interval_seconds
    report['completed_at_utc'] = (datetime.now(timezone.utc)+timedelta(days=1)).isoformat()
    assert worker._startup_delay(report) == 0


def test_partial_commits_refresh_caches_then_retry_recent_hours(tmp_path, monkeypatch):
    monkeypatch.delenv('SHWAS_INITIAL_RECENT_HOURS', raising=False)
    monkeypatch.delenv('SHWAS_SYNC_TIMEOUT_MINUTES', raising=False)
    worker = LiveCollector(tmp_path)
    worker.on_success = Mock()
    waits = []

    def sleep(seconds):
        waits.append(seconds)
        return len(waits) > 1

    class Process:
        def __init__(self, *args, **kwargs):
            write_report(tmp_path/'reports/source_sync.json', {'collection_result':{'status':'partial'}})
        def poll(self): return 0
        def wait(self, timeout=None): return 0

    with patch.object(worker, '_sleep', side_effect=sleep), patch('app.services.collection.subprocess.Popen', side_effect=Process) as launch:
        worker._run()
    worker.on_success.assert_called_once()
    assert worker.last_exit_code == 1
    assert worker.consecutive_failures == 1
    assert waits[-1] == 300
    assert launch.call_args.args[0][-2:] == ['--recent-hours', '72']


def test_hung_process_is_killed_and_reaped_before_restarting(tmp_path):
    worker = LiveCollector(tmp_path)
    process = Mock()
    process.poll.return_value = None
    process.wait.side_effect = [subprocess.TimeoutExpired('isolated', 5), -9]
    worker.process = process
    worker._finish_process()
    process.terminate.assert_called_once()
    process.kill.assert_called_once()
    assert process.wait.call_args.kwargs['timeout'] == 5
    assert worker.process is None


def test_source_rate_limits_auth_and_repeated_failures_have_bounded_backoff():
    report = {'native_hourly_collection':{'failures':[{'error':'rate_limited_retry_after_2400'}]}}
    assert retry_seconds(report) == 2400
    report['native_hourly_collection']['failures'][0]['error'] = 'http_401'
    assert retry_seconds(report) == 1800
    assert [retry_seconds({}, i) for i in (1,2,3,4,100)] == [300,600,1200,1800,1800]


def test_a_completed_process_cannot_mask_failed_or_unattempted_feeds():
    assert collection_result({'requested_feeds':7, 'successful_feeds':0, 'failed_feeds':1}, {})['status'] == 'failed'
    partial = collection_result({'requested_feeds':7, 'successful_feeds':4, 'failed_feeds':1}, {})
    assert partial['status'] == 'partial'
    assert partial['unattempted_feeds'] == 2
    assert collection_result({'requested_feeds':7, 'successful_feeds':7}, {})['status'] == 'ok'
    assert collection_result({'requested_feeds':7, 'successful_feeds':7}, {'failed_feeds':1})['status'] == 'partial'


def test_station_pollutant_health_preserves_real_times_across_poll_failures():
    now = datetime(2026,12,25,0,tzinfo=timezone.utc)
    fresh = now-timedelta(hours=1)
    old = now-timedelta(hours=20)
    rows = [
        {'station_id':1,'parameter_name':'pm25','poll_status':'failed','latest_observed_at_utc':fresh},
        {'station_id':1,'parameter_name':'pm10','poll_status':'stored','latest_observed_at_utc':old},
        {'station_id':2,'parameter_name':'pm25','poll_status':None,'latest_observed_at_utc':None},
    ]
    result = summarize_feeds(rows, now)
    assert result['summary'] == {'fresh':1,'stale':1,'missing':1,'future':0,'failed_polls':1}
    assert [r['latest_observed_at_utc'] for r in result['feeds']] == [fresh,old,None]
    assert result['feeds'][1]['age_hours'] == 20


def test_feed_monitoring_is_read_only_and_includes_unmapped_pollutants():
    cursor = Mock()
    cursor.fetchall.return_value = [{'station_id':2,'parameter_name':'nh3','feed_mapped':0,
                                     'poll_status':None,'latest_observed_at_utc':None}]
    result = feed_health(cursor)
    assert cursor.execute.call_args.args[0].startswith('SELECT ')
    assert 'CROSS JOIN' in cursor.execute.call_args.args[0]
    assert result['summary']['missing'] == 1


def test_corrupt_and_concurrent_receipts_do_not_break_recovery(tmp_path):
    path = tmp_path/'reports/source_sync.json'
    path.parent.mkdir()
    path.write_text('{broken', encoding='utf-8')
    assert read_report(tmp_path) == {}
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(lambda i: write_report(path, {'cycle':i,'rows':list(range(50))}), range(12)))
    assert read_report(tmp_path)['rows'] == list(range(50))
    assert list(path.parent.glob('*.tmp')) == []


def test_freshness_uses_a_real_completion_receipt_not_a_touched_file(tmp_path):
    completed = '2026-12-20T17:30:00Z'
    write_report(tmp_path/'reports/source_sync.json', {'phase':'collecting','last_completed_at_utc':completed})
    app = FastAPI()
    app.include_router(build_router(tmp_path, None))
    assert TestClient(app).get('/api/v2/freshness').json()['last_sync_utc'] == completed


def test_failed_sync_does_not_become_a_successful_health_check(tmp_path):
    report = {'completed_at_utc':'2026-12-25T00:00:00Z',
              'last_successful_at_utc':'2026-12-20T17:30:00Z'}
    write_report(tmp_path/'reports/source_sync.json', report)
    assert _last_sync(tmp_path) == '2026-12-20T17:30:00Z'
    report['last_successful_at_utc'] = None
    write_report(tmp_path/'reports/source_sync.json', report)
    assert _last_sync(tmp_path) is None


def test_stream_detects_changes_to_both_receipts_below_one_second(tmp_path):
    folder = tmp_path/'reports';folder.mkdir()
    a,b = folder/'source_sync.json',folder/'live_history.json'
    a.write_text('{}');b.write_text('{}')
    os.utime(a, ns=(2_000_000_000,2_000_000_000))
    os.utime(b, ns=(3_000_000_000,3_000_000_000))
    previous = _version(tmp_path)
    os.utime(a, ns=(2_100_000_000,2_100_000_000))
    assert _version(tmp_path) != previous
