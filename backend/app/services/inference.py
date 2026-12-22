"""Live input loading and inference only; no experiment or training entrypoints."""

from datetime import timedelta
import numpy as np
from app.database.connection import connect
from app.expanded import (
    Data,
    TRAIN_END,
    HOUR,
    POLS,
    predict_trees,
    predict_sequence,
    spatial_features,
    ordinary_kriging,
)


def read_concentrations(cursor, start, end, station_ids, full_history_ids=None):
    """Select the newest revision before filtering QC; use the station/time index."""
    rows = []
    fields = 'r.id,r.policy_id,r.station_id,r.parameter_name,r.interval_start_utc,r.interval_end_utc,r.selected_value,r.selected_unit,r.selected_source,r.selected_record_id,r.details_text,r.content_sha256'
    for sid in sorted(station_ids):
        station_start = start if full_history_ids is None or sid in full_history_ids else max(start, end - 73 * HOUR)
        cursor.execute(
            f"SELECT {fields} FROM reconciled_hourly r JOIN ("
            "SELECT parameter_name,interval_start_utc,MAX(policy_id) policy_id FROM reconciled_hourly "
            "WHERE station_id=%s AND interval_start_utc>=%s AND interval_start_utc<%s "
            "GROUP BY parameter_name,interval_start_utc) newest "
            "ON r.station_id=%s AND r.parameter_name=newest.parameter_name "
            "AND r.interval_start_utc=newest.interval_start_utc AND r.policy_id=newest.policy_id "
            "WHERE r.eligible=1 ORDER BY r.parameter_name,r.interval_start_utc",
            (sid, station_start, end, sid),
        )
        rows.extend(cursor.fetchall())
    return rows


def load(live=True, history_start=None, include_weather=True, weather_history_start=None, station_history_ids=None):
    if not live:
        raise ValueError("The serving loader only reads live-quality-selected inputs")
    with connect() as db:
        with db.cursor() as c:
            c.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
            c.execute("START TRANSACTION WITH CONSISTENT SNAPSHOT, READ ONLY")
            c.execute("SELECT * FROM mumbai_station_catalog ORDER BY station_id")
            stations = c.fetchall()
            c.execute("SELECT * FROM station_data_reviews ORDER BY station_id")
            reviews = c.fetchall()
            c.execute("SELECT UTC_TIMESTAMP(3) clock")
            cutoff = c.fetchone()["clock"]
            origin = cutoff.replace(minute=30, second=0, microsecond=0)
            if origin > cutoff:
                origin -= HOUR
            allowed = {
                r["station_id"] for r in reviews if r["training_truth_eligible"]
            } & {r['station_id'] for r in stations} - {36, 37}
            rows = read_concentrations(c, (history_start or TRAIN_END) - HOUR, origin, allowed, station_history_ids)
            # Interval starts map exactly to the previous end-time filter:
            # start < interval_end <= origin.
            rows = [r for r in rows if (history_start or TRAIN_END) < r['interval_end_utc'] <= origin]
            c.execute(
                "SELECT * FROM weather_forecast_runs WHERE availability_status IN ('observed_available','verified_publication') AND provider_available_at_utc<=%s AND model_initialization_time_utc>=%s ORDER BY id",
                (cutoff, weather_history_start or cutoff - 3 * timedelta(days=1)),
            )
            runs = c.fetchall() if include_weather else []
            hours = []
            if runs:
                ids = [r["id"] for r in runs]
                c.execute(
                    "SELECT run_id,station_id,valid_time_utc,values_json FROM weather_forecast_hours WHERE run_id IN ("
                    + ",".join(["%s"] * len(ids))
                    + ") ORDER BY run_id,station_id,valid_time_utc",
                    ids,
                )
                hours = c.fetchall()
    result = Data(stations, rows, reviews, hours, runs)
    result.captured_at = cutoff
    result.origin = origin
    return result


def gate(y, ds, eligible):
    y = y.copy()
    for i, (station, origin) in enumerate(ds["meta"]):
        for j, p in enumerate(POLS):
            if (station, p) not in eligible:
                y[i, :, j] = np.nan
    return y


def model_predictions(bundle, data, ds):
    out = {
        "tree_" + track: predict_trees(models, ds, track)
        for track, models in bundle["trees"].items()
    }
    out["bigru"] = predict_sequence(bundle["sequence"], ds)
    return {name: gate(a, ds, bundle["eligible"]) for name, a in out.items()}


def spatial_predictions(bundle, data, point, p, t, donors, values=None):
    q = spatial_features(data, point, p, t, donors, values)
    if q is None:
        return {}, None
    out = {"idw": q["idw"]}
    if p in bundle["spatial"]["trees"]:
        out["spatial_tree"] = max(
            0,
            q["idw"]
            + float(
                bundle["spatial"]["trees"][p].predict(q["x"][None, :], num_threads=2)[0]
            ),
        )
    if p in bundle["spatial"]["variograms"]:
        try:
            out["ordinary_kriging"] = ordinary_kriging(
                data, point, q, bundle["spatial"]["variograms"][p]
            )
        except np.linalg.LinAlgError:
            pass
    return out, q


def aqi_history(data, station, origin):
    return {
        p: {
            t: value
            for t, value in data.hist.get((station, p), {}).items()
            if origin - 24 * HOUR < t <= origin
        }
        for p in POLS
    }


def path_rows(array):
    return [
        {p: float(row[j]) if np.isfinite(row[j]) else None for j, p in enumerate(POLS)}
        for row in array
    ]
