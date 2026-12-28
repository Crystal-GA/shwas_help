"""Data-boundary regressions without touching source observations or models."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest
from fastapi.testclient import TestClient

from app import best_time, trends
from app.services.bulletin import date, display_record
from app.services.context import context
from app.services.forward_validation import as_datetime
from app.services.provider_latest import validate_reading
from app.data_catalog import csv_text


@pytest.mark.parametrize('parser', [date, as_datetime])
def test_mysql_timestamp_helpers_preserve_offsets_and_normalize_aware_objects(parser):
    expected = datetime(2026, 12, 22, 6, 30)
    assert parser('2026-12-22T12:00:00+05:30') == expected
    assert parser(datetime(2026, 12, 22, 12, tzinfo=timezone(timedelta(hours=5, minutes=30)))) == expected
    assert parser('2026-12-22T06:30:00Z') == expected


def test_provider_offset_does_not_change_observation_age_or_native_unit():
    raw = {'sensorsId': 1, 'locationsId': 2, 'value': 0, 'datetime': {'utc': '2026-12-22T12:00:00+05:30'}}
    sensors = {1: {'parameter': {'name': 'co', 'units': 'ppb'}}}
    assert validate_reading(raw, sensors, 2, datetime(2026, 12, 22, 7)) == ('co', 0.0, 'ppb', datetime(2026, 12, 22, 6, 30))


def test_best_time_rejects_bad_timestamps_and_conflicts_and_deduplicates_hours():
    row = {'target_time_utc': '2026-12-22T12:00:00+05:30', 'aqi': {'aqi': 0}}
    rows = best_time.normalise([None, {}, row, row, {**row, 'target_time_utc': 'invalid'}])
    assert len(rows) == 1
    assert rows[0]['time'] == datetime(2026, 12, 22, 6, 30, tzinfo=timezone.utc)
    assert rows[0]['aqi'] == 0
    assert best_time.normalise([row, {**row, 'aqi': {'aqi': 100}}]) == []
    assert best_time._utc('2026-12-22T06:30:00') == rows[0]['time']


def test_nonfinite_history_cannot_qualify_a_day_or_crash_ward_summary():
    day = datetime(2026, 12, 21).date()
    rows = {datetime(2026, 12, 21, h): 0 for h in range(11)}
    rows[datetime(2026, 12, 21, 11)] = float('inf')
    assert trends.station_daily(rows, [day]) == {}
    rows[datetime(2026, 12, 21, 11)] = 0
    assert trends.station_daily(rows, [day])[day] == {'aqi': 0, 'hours': 12}


def test_unknown_context_station_never_falls_back_to_another_monitor():
    service = Mock()
    service.refresh.return_value = SimpleNamespace(stations={1: {'name': 'Known'}}, coords={1: (19.1, 72.9)})
    with pytest.raises(KeyError, match='Unknown Mumbai station'):
        context(service, 19.1, 72.9, 999)
    service.station.assert_not_called()


def test_context_without_verified_coordinates_can_still_describe_its_known_station():
    service = Mock()
    service.refresh.return_value = SimpleNamespace(stations={1: {'name': 'Known'}}, coords={})
    service.station.return_value = {'station': 'Known', 'chart': []}
    result = context(service, 19.1, 72.9, 1)
    assert result['wind'] is None
    service.station.assert_called_once_with(1)


@pytest.mark.parametrize('path', ['/api/v2/context', '/api/v2/geography/point'])
def test_invalid_context_coordinates_are_rejected_before_data_access(path):
    from app import main
    with patch.object(main.service, 'refresh') as refresh:
        response = TestClient(main.app).get(path, params={'latitude': 'nan', 'longitude': 72.9})
        assert response.status_code == 422
        refresh.assert_not_called()


@pytest.mark.parametrize('name', ['=1+1', ' \t=1+1', '\t+1', '\r@SUM(1)'])
def test_station_csv_neutralizes_formulas_after_leading_whitespace(name):
    import csv
    import io
    row = dict(id=1, name=name, agency='Unknown', tier='unconfirmed', ward='L',
               latitude=None, longitude=None, coordinates_verified=False, freshness='none',
               last_reading={'aqi':None, 'observed_at_utc':None, 'source':None})
    exported = list(csv.DictReader(io.StringIO(csv_text({'stations':[row]}))))
    assert exported[0]['name'] == "'" + name
