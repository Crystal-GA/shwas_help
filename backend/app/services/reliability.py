"""Versioned rolling range challengers; only feedback known before issue is used.

No old prediction or outcome is updated. Small, temporally clustered samples
cannot qualify a new calibration group. The 90% target is not a guarantee. The batched/clipped adaptive challenger is
inspired by Gibbs & Candes (2021), https://arxiv.org/abs/2106.00170; its
engineering modifications do not inherit the original theorem automatically.
"""

import math
import os
import threading
import time
from datetime import timedelta
from collections import defaultdict
from app.database.connection import connect

VERSION = "rolling_matured_v2"
MIN_CASES = 30
MIN_DAYS = 3
WINDOW_DAYS = 14
_cache = (0, [])
_lock = threading.Lock()
_refreshing = False


def feedback(wait=True):
    global _cache, _refreshing
    if not wait:
        # Ordinary chart GETs use completed feedback only. A city-wide audit
        # competes with live input queries even when it runs in another thread.
        if os.environ.get('SHWAS_BACKGROUND_VALIDATION', '0') != '1':
            return _cache[1]
        if not _lock.acquire(blocking=False):
            return _cache[1]
        try:
            if time.monotonic() - _cache[0] < 60 or _refreshing:
                return _cache[1]
            _refreshing = True
            def refresh_in_background():
                global _refreshing
                try:
                    feedback()
                except Exception:
                    import logging
                    logging.exception('Rolling range feedback unavailable; frozen ranges retained')
                finally:
                    with _lock:
                        _refreshing = False
            threading.Thread(target=refresh_in_background, daemon=True, name='shwas-range-feedback').start()
            return _cache[1]
        finally:
            _lock.release()
    with _lock:
        if time.monotonic() - _cache[0] < 60:
            return _cache[1]
        with connect() as db:
            with db.cursor() as c:
                # First scoring receipt is the first time this feedback was known.
                # Use that original revision, not a later corrected truth retroactively.
                c.execute(
                    "SELECT r.*,o.error,o.evaluated_at_utc available_at,aci.lower_bound aci_lower,aci.upper_bound aci_upper FROM "
                    "(SELECT p.*,e.model_sha256,ROW_NUMBER() OVER(PARTITION BY "
                    "p.station_id,p.parameter_name,p.horizon_hours,p.target_time_utc,e.model_sha256 "
                    "ORDER BY p.registered_at_utc,p.id) rn FROM serving_forecast_predictions p "
                    "JOIN expanded_outputs e ON e.sha256=p.output_sha256 "
                    "WHERE p.target_time_utc>UTC_TIMESTAMP()-INTERVAL 15 DAY) r "
                    "JOIN serving_forecast_outcomes o ON o.prediction_id=r.id "
                    "AND o.id=(SELECT MIN(o2.id) FROM serving_forecast_outcomes o2 WHERE o2.prediction_id=r.id) "
                    "LEFT JOIN forecast_range_candidates aci ON aci.prediction_id=r.id AND aci.method='rolling_aci_batched_v1' "
                    "WHERE r.rn=1 ORDER BY o.evaluated_at_utc,r.id"
                )
                rows = c.fetchall()
        _cache = (time.monotonic(), rows)
        return rows


def quantile90(values):
    """Finite sample rank ceil((n+1)*.9); do not interpolate a narrower rank."""
    n = len(values)
    rank = math.ceil((n + 1) * 0.9)
    return sorted(values)[rank - 1] if n and rank <= n else None


def finite_radius(values, alpha):
    rank = math.ceil((len(values) + 1) * (1 - alpha))
    return sorted(values)[rank - 1] if values and 1 <= rank <= len(values) else None


def adaptive_alpha(rows, target=0.1, step=0.01):
    """Only misses of this method's actually registered intervals update alpha.

    Batch by first feedback availability hour to avoid treating a delayed multi-
    station upload as hundreds of independent adaptation steps. Clipping is an
    engineering safeguard; the paper's asymptotic guarantee is not claimed here.
    """
    batches = defaultdict(list)
    for r in rows:
        lo, hi = r.get("aci_lower"), r.get("aci_upper")
        if (
            lo is None
            or hi is None
            or not all(math.isfinite(v) for v in (lo, hi))
            or lo > hi
        ):
            continue
        actual = r["point_estimate"] - r["error"]
        bucket = r["available_at"].replace(minute=0, second=0, microsecond=0)
        batches[bucket].append(not lo <= actual <= hi)
    alpha = target
    for bucket, misses in sorted(batches.items()):
        alpha = max(0.02, min(0.3, alpha + step * (target - sum(misses) / len(misses))))
    return alpha, len(batches)


def candidates(
    rows,
    *,
    pollutant,
    horizon,
    model,
    model_sha,
    issued,
    value,
    base_radius,
    station_id=None
):
    selected = [
        r
        for r in rows
        if r["parameter_name"] == pollutant
        and r["horizon_hours"] == horizon
        and r["model"] == model
        and r["model_sha256"] == model_sha
        and issued - timedelta(days=WINDOW_DAYS) <= r["target_time_utc"] < issued
        and r["target_time_utc"] <= r["available_at"] < issued
        and math.isfinite(r["error"])
    ]
    days = len({r["target_time_utc"].date() for r in selected})
    if len(selected) < MIN_CASES or days < MIN_DAYS:
        return [], dict(
            status="insufficient_matured_feedback",
            calibration_n=len(selected),
            distinct_target_days=days,
            required_n=MIN_CASES,
            required_days=MIN_DAYS,
        )
    # A relative scale is an explicit challenger, not a physics-derived variance.
    scale = lambda v: math.sqrt(max(0.0, v) + (0.1 if pollutant == "co" else 1.0))
    radii = {
        "rolling_absolute_v1": quantile90([abs(r["error"]) for r in selected]),
        "rolling_scaled_v1": quantile90(
            [abs(r["error"]) / scale(r["point_estimate"]) for r in selected]
        )
        * scale(value),
    }
    if base_radius is not None:
        radii["rolling_conservative_v1"] = max(
            base_radius, radii["rolling_absolute_v1"]
        )
    alpha, batches = adaptive_alpha(selected)
    radius = finite_radius([abs(r["error"]) for r in selected], alpha)
    if radius is not None:
        radii["rolling_aci_batched_v1"] = radius
    local = [
        r
        for r in selected
        if station_id is not None and r.get("station_id") == station_id
    ]
    local_days = len({r["target_time_utc"].date() for r in local})
    local_ready = len(local) >= MIN_CASES and local_days >= MIN_DAYS
    if local_ready:
        local_radius = quantile90([abs(r["error"]) for r in local])
        if local_radius is not None:
            radii["rolling_station_conservative_v1"] = max(
                local_radius, base_radius or 0
            )
    receipt = dict(
        adaptive_alpha=alpha,
        adaptive_feedback_batches=batches,
        adaptive_policy="Clipped, receipt-time-batched ACI-inspired challenger; no distribution-free coverage guarantee is claimed.",
        calibration_n=len(selected),
        distinct_target_days=days,
        calibration_cutoff_utc=issued,
        calibration_last_available_utc=max(r["available_at"] for r in selected),
        window_days=WINDOW_DAYS,
        coverage_guaranteed=False,
    )
    intervals = []
    for method, radius in radii.items():
        entry = dict(
            method=method,
            lower=max(0.0, value - radius),
            upper=value + radius,
            **receipt
        )
        if method == "rolling_station_conservative_v1":
            entry.update(
                calibration_scope="station",
                station_id=station_id,
                calibration_n=len(local),
                distinct_target_days=local_days,
                calibration_last_available_utc=max(r["available_at"] for r in local),
            )
        else:
            entry["calibration_scope"] = "pooled_same_model_pollutant_horizon"
        intervals.append(entry)
    return intervals, dict(
        status="experimental_rolling_ready",
        station_calibration_ready=local_ready,
        **receipt
    )


def prospective_summary(cursor):
    cursor.execute(
        "SELECT e.model_sha256,x.method,p.parameter_name,p.horizon_hours,COUNT(*) n,"
        "AVG(o.actual_value BETWEEN x.lower_bound AND x.upper_bound) coverage90,"
        "AVG(x.upper_bound-x.lower_bound) mean_width "
        "FROM forecast_range_candidates x JOIN serving_forecast_predictions p ON p.id=x.prediction_id "
        "JOIN expanded_outputs e ON e.sha256=p.output_sha256 "
        "JOIN serving_forecast_outcomes o ON o.prediction_id=p.id AND o.id="
        "(SELECT MAX(o2.id) FROM serving_forecast_outcomes o2 WHERE o2.prediction_id=p.id) "
        "WHERE NOT EXISTS (SELECT 1 FROM serving_forecast_predictions earlier "
        "JOIN expanded_outputs ee ON ee.sha256=earlier.output_sha256 "
        "WHERE earlier.station_id=p.station_id AND earlier.parameter_name=p.parameter_name "
        "AND earlier.horizon_hours=p.horizon_hours AND earlier.target_time_utc=p.target_time_utc "
        "AND ee.model_sha256=e.model_sha256 AND (earlier.registered_at_utc<p.registered_at_utc "
        "OR (earlier.registered_at_utc=p.registered_at_utc AND earlier.id<p.id))) "
        "GROUP BY e.model_sha256,x.method,p.parameter_name,p.horizon_hours"
    )
    return dict(
        version=VERSION,
        metrics=cursor.fetchall(),
        policy="Only candidates registered before their target, on the earliest registered case. Old intervals retained. Insufficient feedback does not qualify a rolling group; no new coverage claim before future outcomes.",
    )


def diagnostic_report():
    """Prequential replay respects actual feedback receipt times, not just targets."""
    from datetime import datetime
    from app.services.forward_validation import ensure_schema

    ensure_schema()
    rows = feedback()
    now = datetime.utcnow()
    groups = defaultdict(list)
    for row in rows:
        groups[
            (
                row["parameter_name"],
                row["horizon_hours"],
                row["model"],
                row["model_sha256"],
            )
        ].append(row)
    readiness = []
    replay = defaultdict(list)
    for (p, h, m, sha), group in sorted(groups.items()):
        _, status = candidates(
            rows,
            pollutant=p,
            horizon=h,
            model=m,
            model_sha=sha,
            issued=now,
            value=group[-1]["point_estimate"],
            base_radius=None,
        )
        readiness.append(
            dict(pollutant=p, horizon_hours=h, model=m, model_sha256=sha, **status)
        )
        for row in group:
            radius = (
                None
                if row["upper90"] is None
                else row["upper90"] - row["point_estimate"]
            )
            choices, _ = candidates(
                rows,
                pollutant=p,
                horizon=h,
                model=m,
                model_sha=sha,
                issued=row["issued_at_utc"],
                value=row["point_estimate"],
                base_radius=radius,
            )
            for choice in choices:
                actual = row["point_estimate"] - row["error"]
                replay[(p, h, choice["method"])].append(
                    (
                        choice["lower"] <= actual <= choice["upper"],
                        choice["upper"] - choice["lower"],
                    )
                )
    with connect() as db:
        with db.cursor() as c:
            prospective = prospective_summary(c)
    return dict(
        version=VERSION,
        completed_feedback_cases=len(rows),
        groups=readiness,
        ready_groups=sum(
            r["status"] == "experimental_rolling_ready" for r in readiness
        ),
        replay=[
            dict(
                pollutant=p,
                horizon_hours=h,
                method=m,
                n=len(v),
                coverage90=sum(x[0] for x in v) / len(v),
                mean_width=sum(x[1] for x in v) / len(v),
            )
            for (p, h, m), v in replay.items()
        ],
        future_evaluation=prospective,
        policy="Existing opened outcomes are development feedback. Revised intervals are only assessed on forecasts registered before new future outcomes. First truth receipts, artifact-matched errors, 14-day window, 30 cases and three distinct target dates per group. Existing bands remain when feedback is insufficient.",
    )
