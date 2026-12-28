"""Collection receipts and source ages; never changes measurement timestamps."""

import json
import math
import os
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

from app.time_utils import utc_datetime


def read_report(backend):
    try:
        value = json.loads((Path(backend) / 'reports/source_sync.json').read_text(encoding='utf-8'))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def write_report(path, value):
    """Readers see the old complete receipt or the new complete receipt."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent,
                                         prefix=path.stem+'-', suffix='.tmp', delete=False) as handle:
            temporary = Path(handle.name)
            json.dump(value, handle, indent=2, allow_nan=False)
            handle.write('\n')
        for attempt in range(3):
            try:
                os.replace(temporary, path)
                break
            except PermissionError:
                if attempt == 2:
                    raise
                time.sleep(.02 * (attempt + 1))
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def collection_result(native, quarters):
    requested = native.get('requested_feeds', 0)
    succeeded = native.get('successful_feeds', 0)
    failed = native.get('failed_feeds', 0)
    status = ('failed' if not requested or not succeeded else
              'partial' if failed or succeeded < requested or quarters.get('failed_feeds', 0) else 'ok')
    return {'status': status, 'requested_feeds': requested, 'successful_feeds': succeeded,
            'failed_feeds': failed, 'unattempted_feeds': max(0, requested-succeeded-failed)}


def retry_seconds(report, failures=1):
    delay = min(1800, 300 * 2 ** min(max(failures-1, 0), 3))
    for failure in (report.get('native_hourly_collection') or {}).get('failures', []):
        error = failure.get('error', '')
        if error.startswith(('http_401', 'http_403')):
            delay = max(delay, 1800)
        if error.startswith('rate_limited_retry_after_'):
            try:
                value = error.removeprefix('rate_limited_retry_after_')
                try:
                    wait = float(value)
                except ValueError:
                    from email.utils import parsedate_to_datetime
                    wait = (parsedate_to_datetime(value)-datetime.now(timezone.utc)).total_seconds()
                if math.isfinite(wait) and wait > 0:
                    delay = max(delay, wait)
            except (ValueError, TypeError, OverflowError):
                pass
    return delay


def summarize_feeds(rows, now=None):
    now = utc_datetime(now or datetime.now(timezone.utc))
    feeds = []
    totals = {'fresh': 0, 'stale': 0, 'missing': 0, 'future': 0, 'failed_polls': 0}
    for row in rows:
        observed = row.get('latest_observed_at_utc')
        age = (now-utc_datetime(observed)).total_seconds()/3600 if observed else None
        freshness = 'missing' if age is None else 'future' if age < -5/60 else 'fresh' if age <= 3 else 'stale'
        totals[freshness] += 1
        totals['failed_polls'] += int(row.get('poll_status') == 'failed')
        feeds.append({**row, 'age_hours': age, 'freshness': freshness})
    return {'checked_at_utc': now, 'summary': totals, 'feeds': feeds,
            'basis': 'Latest completed native source hour per station and pollutant; not a forecast or AQI-quality guarantee.'}


def feed_health(cursor, now=None):
    # Rank before joining so a failed latest attempt does not erase the last
    # successful observation. No raw values, credentials or payloads are returned.
    cursor.execute(
        "SELECT m.station_id,m.name station,wanted.parameter_name,"
        "CASE WHEN se.id IS NULL THEN 0 ELSE 1 END feed_mapped,"
        "p.status poll_status,p.completed_at_utc last_attempt_at_utc,p.latest latest_observed_at_utc "
        "FROM mumbai_station_catalog m CROSS JOIN "
        "(SELECT 'pm25' parameter_name UNION ALL SELECT 'pm10' UNION ALL SELECT 'no2' "
        "UNION ALL SELECT 'so2' UNION ALL SELECT 'co' UNION ALL SELECT 'o3' UNION ALL SELECT 'nh3') wanted "
        "LEFT JOIN sensors se ON se.station_id=m.station_id AND se.parameter_name=wanted.parameter_name "
        "AND se.source_id IN (SELECT id FROM sources WHERE code='openaq') "
        "LEFT JOIN (SELECT upstream_sensor_id,status,completed_at_utc,"
        "MAX(CASE WHEN status='stored' THEN latest_observed_at_utc END) OVER(PARTITION BY upstream_sensor_id) latest,"
        "ROW_NUMBER() OVER(PARTITION BY upstream_sensor_id ORDER BY id DESC) rn "
        "FROM source_poll_attempts WHERE source_code IN ('openaq_hours','openaq_hours_recent')) p "
        "ON p.upstream_sensor_id=se.upstream_sensor_id AND p.rn=1 "
        "ORDER BY m.station_id,wanted.parameter_name"
    )
    return summarize_feeds(cursor.fetchall(), now)
