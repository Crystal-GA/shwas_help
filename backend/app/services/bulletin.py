"""Dated display records. Historical fallbacks never enter forecasting inputs."""

import math
from datetime import datetime
from app.aqi import category
from app.expanded import POLS, HOUR, clean
from app.database.connection import connect
from app.services.reading_provenance import provenance


def date(value):
    if isinstance(value, datetime):
        return value
    return datetime.fromisoformat(value.replace('Z', '+00:00')).replace(tzinfo=None) if value else None


def finite(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value >= 0


def area_references(stations):
    """A separate named-locality reference; never replaces a station observation."""
    by_name = {s['name']: s for s in stations}
    station = by_name.get('Bandra, Mumbai - MPCB')
    donor = by_name.get('Kherwadi_Bandra East, Mumbai - MPCB')
    if station and donor and station['display_aqi']['value'] is None and finite(donor['display_aqi']['value']):
        station['display_reference'] = dict(donor['display_aqi'], kind='reference',
            label='Bandra area reference', current_available=False,
            source_label=donor['name'], reference_station_id=donor['id'],
            description=f"Area reference from {donor['name']} at the observation time shown.")
        station['reference_pollutants'] = donor.get('display_pollutants', {})
    return stations


def display_record(station, now):
    aqi = station['aqi']
    value = aqi.get('aqi')
    historical = aqi.get('status') == 'last_available'
    available = finite(value)
    as_of = date(aqi.get('issue_time_utc')) if available else None
    kind = 'historical' if historical else 'current' if available else 'unavailable'
    source = aqi.get('source') or 'calculated_station_aqi'
    source_label = 'CPCB downloaded station AQI' if source == 'official_export_last_available' else 'Shwas calculated station AQI'
    reason = 'A current AQI needs at least three qualified pollutant windows, including particulate matter.'
    if aqi.get('valid_pollutants', 0) >= 3:
        reason = 'Current inputs do not satisfy every AQI quality and method check.'
    record = {
        'value': value if available else None, 'category': category(value) if available else None,
        'kind': kind, 'label': 'Latest available record' if historical else 'Current calculated AQI' if available else 'Station record pending',
        'as_of_utc': as_of, 'age_hours': (now-as_of)/HOUR if as_of else None,
        'source': source if available else None, 'source_label': source_label if available else 'No verified station AQI supplied',
        'current_available': available and not historical,
        'description': (f"{reason} The most recent recorded AQI is shown with its original date; conditions may have changed." if historical else
                        'Calculated from the latest qualified rolling pollutant windows.' if available else
                        'This station has neither a qualified current AQI nor a reported historical AQI. The city overview remains available as context; it is not a station reading.'),
    }
    displayed = {}
    for p in POLS:
        candidates = []
        for reading, basis in [(station.get('current_pollutants', {}).get(p), 'verified_hourly'), (station.get('provider_readings', {}).get(p), 'provider_snapshot')]:
            if not reading or not finite(reading.get('value')):
                continue
            observed = date(reading.get('observed_at_utc'))
            if observed is not None and observed <= now:
                candidates.append((observed, basis, reading))
        if not candidates:
            displayed[p] = {'value': None, 'status': 'not_reported', 'label': 'Record not supplied'}
            continue
        observed, basis, reading = max(candidates, key=lambda item: (item[0], item[1]=='verified_hourly'))
        age = (now-observed)/HOUR
        displayed[p] = {
            **reading, 'observed_at_utc': observed, 'age_hours': age,
            **provenance(reading,basis),
            'basis': basis, 'status': 'recent' if age <= 3 else 'historical',
            'label': 'Latest provider reading' if basis == 'provider_snapshot' and age <= 3 else 'Latest verified reading' if age <= 3 else 'Historical reading',
            'note': 'As reported by OpenAQ; averaging completeness and gas-unit conversion are not inferred.' if basis == 'provider_snapshot' else 'Verified source units; retained as a dated record when live inputs are unavailable.',
        }
    return record, displayed


def history(station_id, limit=48):
    """Read actual recorded timestamps; never shift old values into the future."""
    with connect() as db:
        with db.cursor() as c:
            c.execute('SELECT station_id,name FROM mumbai_station_catalog WHERE station_id=%s', (station_id,))
            station = c.fetchone()
            if not station:
                raise KeyError('Unknown Mumbai station')
            c.execute('SELECT UTC_TIMESTAMP(3) clock')
            now = c.fetchone()['clock']
            c.execute("SELECT a.aqi value,a.issue_time_utc time FROM calculated_station_aqi a WHERE station_id=%s AND status='calculated' AND aqi IS NOT NULL AND issue_time_utc<=%s AND run_id=(SELECT MAX(n.run_id) FROM calculated_station_aqi n WHERE n.station_id=a.station_id AND n.issue_time_utc=a.issue_time_utc) ORDER BY issue_time_utc DESC LIMIT %s", (station_id, now, limit))
            calculated = c.fetchall() if station_id != 36 else []
            c.execute("SELECT reported_value value,interval_start_utc time FROM cpcb_export_values WHERE station_id=%s AND value_kind='official_aqi' AND reported_value>=0 AND interval_start_utc<=%s ORDER BY interval_start_utc DESC,id DESC LIMIT %s", (station_id, now, limit))
            official = c.fetchall()
            indexed = {r['time']: {**r, 'source': 'Shwas calculated AQI'} for r in calculated}
            for row in reversed(official):
                indexed[row['time']] = {**row, 'source': 'CPCB downloaded AQI'}
            aqis = sorted(indexed.values(), key=lambda r:r['time'])[-limit:]
            if aqis:
                begin = aqis[-1]['time']-(limit-1)*HOUR
                aqis = [r for r in aqis if r['time']>=begin]
            parameters = {}
            for p in POLS:
                c.execute("SELECT r.selected_value value,r.selected_unit unit,r.interval_end_utc time,r.selected_source source FROM reconciled_hourly r WHERE station_id=%s AND parameter_name=%s AND eligible=1 AND selected_value>=0 AND interval_end_utc<=%s AND policy_id=(SELECT MAX(n.policy_id) FROM reconciled_hourly n WHERE n.station_id=r.station_id AND n.parameter_name=r.parameter_name AND n.interval_start_utc=r.interval_start_utc) ORDER BY interval_start_utc DESC LIMIT %s", (station_id, p, now, limit))
                rows = c.fetchall()
                if not rows:
                    c.execute("SELECT reported_value value,interpreted_unit unit,interval_end_utc time,'CPCB downloaded concentration' source FROM cpcb_export_values WHERE station_id=%s AND parameter_name=%s AND value_kind='concentration' AND semantics_verified=1 AND reported_value>=0 AND interval_end_utc<=%s ORDER BY interval_start_utc DESC,id DESC LIMIT %s", (station_id, p, now, limit))
                    rows = c.fetchall()
                unique = {}
                for row in rows:
                    unique.setdefault(row['time'], row)
                parameters[p] = sorted(unique.values(), key=lambda r:r['time'])[-limit:]
                if parameters[p]:
                    begin=parameters[p][-1]['time']-(limit-1)*HOUR
                    parameters[p]=[r for r in parameters[p] if r['time']>=begin]
    return clean({'station_id': station_id, 'station': station['name'], 'checked_at_utc': now,
                  'aqi': aqis, 'pollutants': parameters,
                  'policy': 'Recorded observations at their original dates. Historical values are display context, not live measurements or future forecasts.'})
