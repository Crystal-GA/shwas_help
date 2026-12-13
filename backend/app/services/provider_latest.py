"""Display provider snapshots independently of complete, unit-verified AQI inputs."""

import math
from pathlib import Path
from app.database.connection import connect


def initialize():
    with connect() as db:
        with db.cursor() as c:
            for sql in (Path(__file__).resolve().parents[2]/'sql/016_provider_latest.sql').read_text().split(';'):
                if sql.strip():c.execute(sql)
        db.commit()


def validate_reading(raw, sensors, location, now):
    from datetime import datetime
    sensor=sensors.get(raw.get('sensorsId'))
    if sensor is None or raw.get('locationsId')!=location:
        raise ValueError('Unmapped provider sensor or location')
    value=raw.get('value')
    if isinstance(value,bool) or not isinstance(value,(float,int)) or not math.isfinite(value) or value<0:
        raise ValueError('Invalid provider value')
    observed=datetime.fromisoformat(raw['datetime']['utc'].replace('Z','+00:00')).replace(tzinfo=None)
    if observed>now:raise ValueError('Future provider reading')
    p=sensor['parameter']
    if not p.get('units') or not p.get('name'):raise ValueError('Missing provider unit')
    return p['name'],float(value),p['units'],observed


def readings(cutoff):
    with connect() as db:
        with db.cursor() as c:
            c.execute('SELECT * FROM (SELECT p.*,ROW_NUMBER() OVER(PARTITION BY station_id,parameter_name '
                      'ORDER BY observed_at_utc DESC,retrieved_at_utc DESC,id DESC) rn '
                      'FROM provider_latest_readings p WHERE observed_at_utc<=%s) x WHERE rn=1',(cutoff,))
            rows=c.fetchall()
    result={}
    for r in rows:
        result.setdefault(r['station_id'],{})[r['parameter_name']]=dict(
            value=r['reported_value'],unit=r['reported_unit'],observed_at_utc=r['observed_at_utc'],
            retrieved_at_utc=r['retrieved_at_utc'],age_hours=(cutoff-r['observed_at_utc']).total_seconds()/3600,
            upstream_sensor_id=r['upstream_sensor_id'],document_id=r['document_id'],
            source='openaq_provider_latest',averaging_period_verified=False,
            completeness=None,model_input_eligible=False,
            note='Provider snapshot, not a verified complete hourly mean; native gas units retained.')
    return result
