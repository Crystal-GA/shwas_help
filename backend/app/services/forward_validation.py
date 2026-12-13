"""Register forecasts before their targets; score only exact measured hours.

No training, retrospective forecast manufacture, or imputed truth is allowed.
The immutable serving output remains the evidence for each registration.
"""

import json
import math
import threading
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from app.database.connection import connect
from app.expanded import POLS, UNITS, HOUR, WEATHER_NAMES, clean

_ready = False
_schema_lock = threading.Lock()
_cycle_lock = threading.Lock()


def ensure_schema():
    global _ready
    with _schema_lock:
        if _ready:
            return
        root = Path(__file__).resolve().parents[2] / 'sql'
        sql = '\n'.join((root / name).read_text(encoding='utf-8') for name in ('013_serving_validation.sql', '015_prediction_reliability.sql'))
        with connect() as db:
            with db.cursor() as c:
                for statement in sql.split(';'):
                    if statement.strip():
                        c.execute(statement)
            db.commit()
        _ready = True


def as_datetime(value):
    if isinstance(value, datetime):
        return value
    return datetime.fromisoformat(value.replace('Z', '+00:00')).replace(tzinfo=None)


def registrations(response, registered_at):
    """Reject passed targets, invalid units and any inputs captured after issue."""
    issued = as_datetime(response['issued_at_utc'])
    captured = as_datetime(response['input_captured_at_utc'])
    if captured > issued or issued > registered_at:
        return []
    result = []
    for row in response.get('chart', []):
        target = as_datetime(row['target_time_utc'])
        if target <= registered_at:
            continue
        for p, reading in row['pollutants'].items():
            value = reading.get('value')
            if p not in POLS or reading.get('unit') != UNITS[p] or value is None or not math.isfinite(value) or value < 0 or not reading.get('model'):
                continue
            interval = reading.get('interval90') or {}
            lower, upper = interval.get('lower'), interval.get('upper')
            if not (lower is not None and upper is not None and math.isfinite(lower) and math.isfinite(upper) and 0 <= lower <= value <= upper):
                lower, upper = None, None
            result.append((response['station_id'], row['horizon_hours'], p, UNITS[p], reading['model'], issued, registered_at, target, float(value), lower, upper))
    return result


def register(cursor, output_sha, response):
    cursor.execute('SELECT UTC_TIMESTAMP(3) clock')
    now = cursor.fetchone()['clock']
    rows = registrations(response, now)
    if rows:
        cursor.executemany(
            'INSERT IGNORE INTO serving_forecast_predictions(output_sha256,station_id,horizon_hours,parameter_name,unit,model,issued_at_utc,registered_at_utc,target_time_utc,point_estimate,lower90,upper90) VALUES('+','.join(['%s']*12)+')',
            [(output_sha, *row) for row in rows],
        )
        cursor.execute('SELECT id,horizon_hours,parameter_name FROM serving_forecast_predictions WHERE output_sha256=%s', (output_sha,))
        ids = {(r['horizon_hours'],r['parameter_name']):r['id'] for r in cursor.fetchall()}
        candidates = []
        for hour in response.get('chart', []):
            for p, reading in hour['pollutants'].items():
                pid = ids.get((hour['horizon_hours'],p))
                if pid is None:
                    continue
                for item in reading.get('interval_candidates', []):
                    cutoff = as_datetime(item['calibration_cutoff_utc'])
                    last = as_datetime(item['calibration_last_available_utc']) if item.get('calibration_last_available_utc') else None
                    eligible_feedback = last < cutoff if last else item['method']=='frozen_original_v1'
                    if eligible_feedback and cutoff <= as_datetime(response['issued_at_utc']) and 0 <= item['lower'] <= reading['value'] <= item['upper']:
                        candidates.append((pid,item['method'],item['lower'],item['upper'],item['calibration_n'],cutoff,last))
        if candidates:
            cursor.executemany('INSERT IGNORE INTO forecast_range_candidates VALUES(%s,%s,%s,%s,%s,%s,%s)', candidates)
    return len(rows)


def score(prediction, truth):
    p = prediction['parameter_name']
    if truth is None or truth['station_id'] != prediction['station_id'] or truth['parameter_name'] != p or truth['interval_end_utc'] != prediction['target_time_utc'] or truth['selected_unit'] != prediction['unit']:
        return None
    actual = truth['selected_value']
    if actual is None or not math.isfinite(actual) or actual < 0:
        return None
    error = prediction['point_estimate'] - actual
    lo, hi = prediction['lower90'], prediction['upper90']
    return dict(actual=actual, error=error, covered=None if lo is None or hi is None else lo <= actual <= hi, width=None if lo is None or hi is None else hi-lo)


def summarize_scores(values):
    """Pool cases only within a single pollutant/unit, never average station MAEs."""
    intervals = [v for v in values if v['covered'] is not None]
    return dict(
        n=len(values),
        mae=sum(abs(v['error']) for v in values)/len(values),
        rmse=math.sqrt(sum(v['error']**2 for v in values)/len(values)),
        interval_n=len(intervals),
        empirical_coverage90=sum(v['covered'] for v in intervals)/len(intervals) if intervals else None,
        mean_interval_width90=sum(v['width'] for v in intervals)/len(intervals) if intervals else None,
    )


def input_readiness(data):
    """Audit the exact serving snapshot; excluded or absent history stays absent."""
    rows = []
    for sid, station in sorted(data.stations.items()):
        parameters = {}
        for p in POLS:
            history = data.hist.get((sid, p), {})
            last = max((t for t in history if t <= data.origin), default=None)
            parameters[p] = dict(
                unit=UNITS[p], latest_usable_at_utc=last,
                age_hours=(data.origin-last).total_seconds()/3600 if last else None,
                missing_usable_hours_last72=sum(data.origin-i*HOUR not in history for i in range(72)),
            )
        vectors = [data.weather_vector(sid, data.captured_at, data.origin+h*HOUR, live=True) for h in range(1,25)]
        counts = {name:sum(math.isfinite(v[i]) for v in vectors) for i,name in enumerate(WEATHER_NAMES)}
        rows.append(dict(
            station_id=sid, station=station['name'],
            coordinates_available=station['latitude'] is not None and station['longitude'] is not None,
            spatial_truth_eligible=sid in data.spatial,
            pollutants=parameters,
            weather=dict(publication_checked=True, complete_target_hours=sum(all(math.isfinite(x) for x in v) for v in vectors), parameters=counts),
        ))
    return clean(dict(
        captured_at_utc=data.captured_at, feature_origin_utc=data.origin,
        stations_with_complete_24h_weather=sum(r['weather']['complete_target_hours']==24 for r in rows),
        stations=rows,
        policy='Counts concern QC-selected, canonical serving inputs, not raw source availability. Missing usable history can reflect absence, QC, unresolved units or a source exclusion. Weather completeness does not establish forecast accuracy.',
    ))


def evaluate(serving_sha=None):
    """Serialize CLI/startup/collector scoring across processes, not only threads."""
    with connect() as lease:
        with lease.cursor() as cursor:
            cursor.execute("SELECT GET_LOCK('shwas_v2_forward_scoring',30) acquired")
            if cursor.fetchone()['acquired'] != 1:
                raise RuntimeError('Another forward-scoring pass is still running')
        try:
            return _evaluate(serving_sha)
        finally:
            with lease.cursor() as cursor:
                cursor.execute("SELECT RELEASE_LOCK('shwas_v2_forward_scoring')")


def _evaluate(serving_sha=None):
    """Recheck newest reconciled QC revisions; missing truth is never scored."""
    from app.services.inference import load
    ensure_schema()
    with connect() as db:
        with db.cursor() as c:
            # Repeated UI requests must not inflate the score with the same case.
            c.execute('SELECT ranked.* FROM (SELECT p.*,e.model_sha256,ROW_NUMBER() OVER(PARTITION BY p.station_id,p.parameter_name,p.horizon_hours,p.target_time_utc,e.model_sha256 ORDER BY p.registered_at_utc,p.id) case_rank FROM serving_forecast_predictions p JOIN expanded_outputs e ON e.sha256=p.output_sha256 WHERE p.target_time_utc<=UTC_TIMESTAMP(3)) ranked ORDER BY id')
            predictions = c.fetchall()
    if not predictions:
        return {'registered_matured_cases': 0, 'matched_measured_cases': 0, 'missing_measured_cases': 0, 'metrics': [], 'pollutant_summary': [], 'horizon_summary': []}
    data = load(history_start=min(r['target_time_utc'] for r in predictions)-HOUR, include_weather=False)
    truth = {(r['station_id'], r['parameter_name'], r['interval_end_utc']): r for r in data.source_rows}
    groups = defaultdict(list)
    pollutant_groups = defaultdict(list)
    horizon_groups = defaultdict(list)
    scored = []
    for prediction in predictions:
        key = (prediction['station_id'], prediction['parameter_name'], prediction['target_time_utc'])
        row = truth.get(key)
        result = score(prediction, row)
        if result is None:
            continue
        result['effective_lead_hours'] = (prediction['target_time_utc'] - prediction['issued_at_utc']).total_seconds()/3600
        scored.append((prediction['id'], row['id'], row['content_sha256'], result['actual'], result['error'], result['covered'], data.captured_at))
        if prediction['case_rank']!=1 or (serving_sha and prediction['model_sha256']!=serving_sha):
            continue
        groups[(prediction['station_id'], prediction['parameter_name'], prediction['horizon_hours'], prediction['model'])].append(result)
        pollutant_groups[prediction['parameter_name']].append(result)
        horizon_groups[(prediction['parameter_name'],prediction['horizon_hours'])].append(result)
    with connect() as db:
        with db.cursor() as c:
            if scored:
                c.executemany('INSERT IGNORE INTO serving_forecast_outcomes(prediction_id,truth_record_id,truth_sha256,actual_value,error,covered90,evaluated_at_utc) VALUES(%s,%s,%s,%s,%s,%s,%s)', scored)
        db.commit()
    metrics = []
    for (sid, p, h, model), values in sorted(groups.items()):
        intervals = [v for v in values if v['covered'] is not None]
        metrics.append(dict(station_id=sid, pollutant=p, unit=UNITS[p], horizon_hours=h, mean_effective_lead_hours=sum(v['effective_lead_hours'] for v in values)/len(values), model=model, n=len(values), mae=sum(abs(v['error']) for v in values)/len(values), rmse=math.sqrt(sum(v['error']**2 for v in values)/len(values)), interval_n=len(intervals), empirical_coverage90=sum(v['covered'] for v in intervals)/len(intervals) if intervals else None, mean_interval_width90=sum(v['width'] for v in intervals)/len(intervals) if intervals else None))
    selected=[p for p in predictions if p['case_rank']==1 and (not serving_sha or p['model_sha256']==serving_sha)]
    matched=sum(len(v) for v in pollutant_groups.values())
    return dict(model_sha256=serving_sha,registered_matured_cases=len(selected), matched_measured_cases=matched, missing_measured_cases=len(selected)-matched, metrics=metrics,
                pollutant_summary=[dict(pollutant=p,unit=UNITS[p],**summarize_scores(v)) for p,v in sorted(pollutant_groups.items())],
                horizon_summary=[dict(pollutant=p,unit=UNITS[p],horizon_hours=h,**summarize_scores(v)) for (p,h),v in sorted(horizon_groups.items())])


def run_cycle(service):
    """Called after each successful source sync, while the backend runs."""
    if not _cycle_lock.acquire(blocking=False):
        return {'status': 'already_running'}
    try:
        ensure_schema()
        service.artifact()
        service.loaded_at = 0
        data = service.refresh()
        stations = sorted(data.stations)
        outcomes = []
        for sid in stations:
            try:
                response = service.station(sid)
                n = sum(r['value'] is not None and math.isfinite(r['value']) for hour in response['chart'] for r in hour['pollutants'].values())
                outcomes.append({'station_id': sid, 'available_forecast_values': n})
            except (ValueError, KeyError) as error:
                outcomes.append({'station_id': sid, 'status': 'unavailable', 'reason': str(error)})
        report = dict(completed_at_utc=datetime.utcnow(), status='completed', station_forecasts=outcomes, input_readiness=input_readiness(data), evaluation=evaluate(service.model_sha), policy='Only forecasts registered before target time; exact measured, QC-selected concentration truth; no imputation. Marginal intervals are experimental, not guaranteed coverage.')
        with connect() as db:
            with db.cursor() as c:
                c.execute('INSERT INTO serving_validation_cycles(completed_at_utc,report) VALUES(%s,%s)', (report['completed_at_utc'], json.dumps(clean(report))))
            db.commit()
        return clean(report)
    finally:
        _cycle_lock.release()


def latest_report():
    ensure_schema()
    with connect() as db:
        with db.cursor() as c:
            c.execute('SELECT report FROM serving_validation_cycles ORDER BY id DESC LIMIT 1')
            row = c.fetchone()
            c.execute('SELECT COUNT(*) n,MIN(target_time_utc) first_target,MAX(target_time_utc) last_target FROM serving_forecast_predictions')
            registered = c.fetchone()
            c.execute('SELECT COUNT(*) n FROM (SELECT p.station_id,p.parameter_name,p.horizon_hours,p.target_time_utc,e.model_sha256 FROM serving_forecast_predictions p JOIN expanded_outputs e ON e.sha256=p.output_sha256 GROUP BY p.station_id,p.parameter_name,p.horizon_hours,p.target_time_utc,e.model_sha256) unique_cases')
            registered['unique_cases'] = c.fetchone()['n']
            from app.services.reliability import prospective_summary
            rolling = prospective_summary(c)
    return clean({'registered': registered, 'last_cycle': json.loads(row['report']) if row else None, 'rolling_intervals': rolling})
