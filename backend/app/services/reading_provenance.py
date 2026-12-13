"""Display provenance only. Never changes observations, QC gates or model inputs."""

import json
from app.database.connection import connect

SOURCES = {
    'cpcb_export': 'CPCB downloaded concentration',
    'cpcb_export_display_only': 'CPCB downloaded concentration',
    'openaq_reconstructed': 'OpenAQ reconstructed hourly concentration',
    'openaq_native_hourly': 'OpenAQ native hourly concentration',
    'openaq_provider_latest': 'OpenAQ provider snapshot',
}


def decoded(value):
    return json.loads(value) if isinstance(value, str) else value or {}


def hour_record(row):
    details = decoded(row.get('details_text'))
    return {
        'source': row.get('selected_source', row.get('source')),
        'source_record_id': row.get('selected_record_id', row.get('source_record_id')),
        'interval_start_utc': row.get('interval_start_utc'),
        'interval_end_utc': row.get('interval_end_utc', row.get('observed_at_utc')),
        'quality_flags': details.get('flags', []),
    }


def sampling_details(stations):
    """Fetch completeness only for the exact source records being displayed."""
    records = [r for s in stations for r in s['current_pollutants'].values() if r.get('source_record_id')]
    for source, table, field in [
        ('openaq_native_hourly', 'normalized_hourly', 'percent_complete'),
        ('openaq_reconstructed', 'cpcb_compatible_hourly', 'quarter_count'),
    ]:
        selected = [r for r in records if r.get('source') == source]
        ids = sorted({r['source_record_id'] for r in selected})
        if not ids:
            continue
        with connect() as db:
            with db.cursor() as c:
                c.execute(f"SELECT id,{field} FROM {table} WHERE id IN ({','.join(['%s']*len(ids))})", ids)
                values = {r['id']: r[field] for r in c.fetchall()}
        for reading in selected:
            value = values.get(reading['source_record_id'])
            if value is None:
                continue
            reading['sampling_completeness'] = (
                {'status': 'reported', 'percent': float(value), 'basis': 'Provider-reported sampling coverage'}
                if field == 'percent_complete' else
                {'status': 'reported', 'valid_samples': int(value), 'expected_samples': 4,
                 'basis': 'Available 15-minute intervals; sample coverage inside each interval is not inferred'}
            )


def provenance(reading, basis):
    source = reading.get('source')
    snapshot = basis == 'provider_snapshot'
    return {
        'measurement_kind': 'measured',
        'source_label': SOURCES.get(source, 'Source attribution not supplied'),
        'averaging_period': 'Provider snapshot; averaging period unverified' if snapshot else 'Reported hourly concentration',
        'sampling_completeness': reading.get('sampling_completeness') or {
            'status': 'unknown', 'basis': 'Sampling completeness not supplied by this source record'},
        'quality_flags': reading.get('quality_flags', []),
        'unit_status': 'Provider native unit; conversion not inferred' if snapshot else (
            'Archive unit interpreted from verified import protocol' if 'archive_unit_protocol_inferred' in reading.get('quality_flags', [])
            else 'Unit accepted by the existing source-selection policy'),
    }
