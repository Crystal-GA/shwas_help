"""Shared station and map-point responses. Estimates never overwrite measurements."""

import hashlib, json, pickle, threading, time
from datetime import timedelta
from pathlib import Path
import numpy as np
from app.expanded import *


class ExpandedService:
    def __init__(self, backend):
        self.backend = Path(backend)
        self.bundle = None
        self.data = None
        self.lock = threading.RLock()
        self.loaded_at = 0
        self.station_cache = {}

    def artifact(self):
        """Production loading belongs to SelectedService; this class shares response assembly."""
        if self.bundle is None:
            raise RuntimeError("Load production models through SelectedService")
        return self.bundle

    def refresh(self, station_id=None, current_only=False):
        with self.lock:
            self.artifact()
            # One station needs its full SARIMAX continuation history. Neighbour
            # features only use recent lags; point forecasts still load all donors'
            # full histories. Every loaded source row remains in the input digest.
            scope = ('current',) if current_only else ('station', station_id) if station_id is not None else ('all',)
            compatible = current_only or getattr(self, 'data_scope', ('all',)) in (scope, ('all',))
            cache = getattr(self, '_data_cache', {})
            if self.loaded_at == 0:
                cache = {}
            self._data_cache = cache
            if self.data is None or time.monotonic() - self.loaded_at > 300 or not compatible:
                for candidate in (('all',), scope):
                    cached = cache.get(candidate)
                    if cached and time.monotonic() - cached[0] < 300:
                        self.loaded_at, self.data = cached
                        self.data_scope = candidate
                        return self.data
                from app.services.inference import load

                history_ids = set() if current_only else {station_id} if station_id is not None else None
                self.data = load(live=True, station_history_ids=history_ids)
                self.data_scope = scope
                self.loaded_at = time.monotonic()
                if len(cache) >= 16:
                    cache.pop(min(cache, key=lambda key: cache[key][0]))
                cache[scope] = (self.loaded_at, self.data)
            return self.data

    @staticmethod
    def forecast_aqi(history, path, origin):
        rows = rolling_aqi(history, path, origin)
        for row, prediction in zip(rows, path):
            valid = [
                p for p, v in prediction.items() if v is not None and np.isfinite(v)
            ]
            if len(valid) < 3 or not any(p in ("pm25", "pm10") for p in valid):
                row.update(
                    aqi=None,
                    category=None,
                    status="insufficient_target_hour_forecast_components",
                )
                row["flags"].append("insufficient_target_hour_forecast_components")
        return rows

    def predictions(self, data, ds):
        from app.services.inference import model_predictions

        return model_predictions(self.bundle, data, ds)

    def spatial_predictions(self, data, point, p, t, donors, values=None):
        from app.services.inference import spatial_predictions

        return spatial_predictions(self.bundle, data, point, p, t, donors, values)

    @staticmethod
    def observed_aqi(data, s, t):
        from app.aqi import pollutant_result, station_result

        parts = []
        for p in POLS:
            rows = [
                dict(
                    id=f"{s}:{p}:{tt}",
                    interval_start_utc=tt - HOUR,
                    interval_end_utc=tt,
                    reconstructed_value=v,
                    reconstructed_unit=UNITS[p],
                    eligible_quality_strict=True,
                )
                for tt, v in data.hist.get((s, p), {}).items()
                if t - 24 * HOUR < tt <= t
            ]
            parts.append(pollutant_result(p, rows, t))
        result = station_result(parts, t)
        result["pollutants"] = parts
        return result

    def forecast_array(self, s, data, issued):
        t = data.origin
        ds = make_dataset(data, [t], [s], t + 24 * HOUR)
        if not ds['meta']:
            raise ValueError('No readings from the last 24 hours are available for a forecast at this station.')
        ds["weather"] = np.asarray(
            [
                [
                    data.weather_vector(s, issued, t + h * HOUR, live=True)
                    for h in HORIZONS
                ]
            ],
            np.float32,
        )
        preds = self.predictions(data, ds)
        out = np.full((24, len(POLS)), np.nan)
        chosen = {}
        reasons = {}
        for j, p in enumerate(POLS):
            value, age = data.latest(s, p, t)
            count = sum(np.isfinite(data.value(s, p, t - i * HOUR)) for i in range(24))
            reason = (
                "not_training_supported"
                if (s, p) not in self.bundle["eligible"]
                else (
                    "stale_or_missing_inputs"
                    if not np.isfinite(value) or age + (issued - t) / HOUR > 3
                    else "fewer_than_8_recent_hours" if count < 8 else None
                )
            )
            for h in HORIZONS:
                if reason:
                    reasons[p, h] = reason
                    continue
                if t + h * HOUR <= issued + timedelta(minutes=5):
                    reasons[p, h] = "target_too_close_or_passed"
                    continue
                route = self.bundle["routes"].get((p, h))
                if route is None:
                    reasons[p, h] = "no_validated_development_route"
                    continue
                available = next(
                    (
                        m
                        for m in self.rankings.get((p, h), [route])
                        if m in preds and np.isfinite(preds[m][0, h - 1, j])
                    ),
                    None,
                )
                if available is not None:
                    out[h - 1, j] = preds[available][0, h - 1, j]
                    chosen[p, h] = available
                else:
                    reasons[p, h] = "all_development_ranked_model_inputs_unavailable"
        return out, chosen, reasons, ds, preds

    def station(self, s, persist=True):
        with self.lock:
            data = self.refresh(station_id=s)
            issued = utcnow()
            self.artifact()
            if s not in data.stations:
                raise KeyError("Unknown Mumbai station")
            if s not in {k[0] for k in data.hist}:
                raise ValueError("No recent eligible readings for this station")
            key = (s, data.sha, self.model_sha, persist)
            hit = self.station_cache.get(key)
            if hit and time.monotonic() - hit[0] < 60:
                return clean(hit[1])
            arr, chosen, reasons, ds, preds = self.forecast_array(s, data, issued)
            from app.services.reliability import feedback, candidates
            # Frozen calibrated bands remain available while optional rolling
            # diagnostics refresh. Do not put a city-wide SQL audit on a UI GET.
            completed_feedback = feedback(wait=False)
            from app.services.inference import aqi_history, path_rows

            aqis = self.forecast_aqi(
                aqi_history(data, s, data.origin), path_rows(arr), data.origin
            )
            chart = []
            for h in HORIZONS:
                row = {
                    "target_time_utc": data.origin + h * HOUR,
                    "horizon_hours": h,
                    "effective_lead_minutes": (
                        data.origin + h * HOUR - issued
                    ).total_seconds()
                    / 60,
                    "pollutants": {},
                    "aqi": aqis[h - 1],
                }
                for j, p in enumerate(POLS):
                    v = arr[h - 1, j]
                    model = chosen.get((p, h))
                    primary = self.bundle["routes"].get((p, h))
                    spec = self.model_intervals.get(
                        f"{p}|{h}|{model}",
                        (
                            self.bundle["intervals"].get((p, h), {})
                            if model == primary
                            else {}
                        ),
                    )
                    radius = spec.get("radius90")
                    row["pollutants"][p] = {
                        "value": v,
                        "unit": UNITS[p],
                        "model": model,
                        "primary_development_model": primary,
                        "fallback_used": model is not None and model != primary,
                        "status": (
                            "estimated"
                            if np.isfinite(v)
                            else reasons.get((p, h), "unavailable")
                        ),
                        "interval90": (
                            {
                                "lower": max(0, float(v - radius)),
                                "upper": float(v + radius),
                                "calibration_n": spec["n"],
                                "diagnostic_coverage": spec.get("diagnostic_coverage"),
                                "status": spec.get(
                                    "status", "experimental_marginal_interval"
                                ),
                                "coverage_guaranteed": False,
                            }
                            if np.isfinite(v) and radius is not None
                            else None
                        ),
                    }
                    if np.isfinite(v) and model:
                        reading = row['pollutants'][p]
                        alternatives, diagnostic = candidates(
                            completed_feedback, pollutant=p, horizon=h, model=model,
                            model_sha=self.model_sha, issued=issued, value=float(v), base_radius=radius, station_id=s)
                        reading['interval_candidates'] = alternatives
                        reading['rolling_calibration'] = diagnostic
                        reading['original_interval90'] = reading['interval90']
                        if reading['original_interval90']:
                            alternatives.append(dict(method='frozen_original_v1',
                                lower=reading['original_interval90']['lower'],upper=reading['original_interval90']['upper'],
                                calibration_n=spec.get('n',0),calibration_cutoff_utc=issued,
                                calibration_last_available_utc=None))
                        conservative = next((a for a in alternatives if a['method']=='rolling_conservative_v1'), None)
                        if conservative:
                            reading['interval90'] = dict(conservative, status='experimental_rolling_marginal_interval')
                fine = arr[h - 1, POLS.index("pm25")]
                total = arr[h - 1, POLS.index("pm10")]
                row["quality_flags"] = (
                    ["pm25_exceeds_pm10"]
                    if np.isfinite(fine) and np.isfinite(total) and fine > 1.05 * total
                    else []
                )
                row["estimated_coarse_pm_ug_m3"] = (
                    float(total - fine)
                    if np.isfinite(fine) and np.isfinite(total) and total >= fine
                    else None
                )
                chart.append(row)
            from app.services.prediction_ranges import attach_aqi_ranges
            attach_aqi_ranges(chart, aqi_history(data, s, data.origin), data.origin)
            response = {
                "version": self.bundle["version"],
                "station_id": s,
                "station": data.stations[s]["name"],
                "issued_at_utc": issued,
                "feature_origin_utc": data.origin,
                "input_captured_at_utc": data.captured_at,
                "input_sha256": data.sha,
                "model_sha256": self.model_sha,
                "evaluation_status": "retrospective candidate; not prospectively validated",
                "weather_input_coverage": {
                    "publication_checked": True,
                    "required_target_hours": 24,
                    "complete_target_hours": int(
                        np.isfinite(ds["weather"][0]).all(axis=1).sum()
                    ),
                    "target_hours_with_weather": int(
                        np.isfinite(ds["weather"][0]).any(axis=1).sum()
                    ),
                    "parameters": {
                        name: int(np.isfinite(ds["weather"][0, :, i]).sum())
                        for i, name in enumerate(WEATHER_NAMES)
                    },
                },
                "chart": chart,
                "current_aqi": self.observed_aqi(data, s, data.origin),
                "current_pollutants": {
                    p: {
                        "value": data.latest(s, p, data.origin, 72)[0],
                        "unit": UNITS[p],
                        "observed_at_utc": (
                            data.origin - data.latest(s, p, data.origin, 72)[1] * HOUR
                            if np.isfinite(data.latest(s, p, data.origin, 72)[1])
                            else None
                        ),
                        "age_hours_at_issue": data.latest(s, p, data.origin, 72)[1]
                        + (issued - data.origin) / HOUR,
                    }
                    for p in POLS
                },
                "notes": [
                    "Intervals are marginal per pollutant/horizon; no joint 24h or AQI coverage guarantee.",
                    "Live values are quality-selected reconciled concentrations, not new official CPCB certification.",
                    "Forecast targets with stale or insufficient inputs remain unavailable.",
                ],
            }
            if persist:
                self.persist("station", str(s), response, data)
            result = clean(response)
            # Keep a bounded cache; these evidence-rich payloads are large.
            if len(self.station_cache) >= 8:
                self.station_cache.pop(next(iter(self.station_cache)))
            self.station_cache[key] = (time.monotonic(), result)
            return clean(result)

    def point(self, lat, lon, include_forecast=True, persist=True):
        from app.services.inference import path_rows
        from scipy.spatial import Delaunay

        if not (18.85 <= lat <= 19.35 and 72.75 <= lon <= 73.05):
            raise ValueError("Point is outside the Mumbai prototype domain")
        with self.lock:
            data = self.refresh(current_only=not include_forecast)
            issued = utcnow()
            t = data.origin
            point = (lat, lon)
            try:
                inside = bool(
                    Delaunay(
                        np.asarray([data.coords[s] for s in data.donors])
                    ).find_simplex(np.array(point))
                    >= 0
                )
            except Exception:
                inside = False
            # Respect receipt-to-issue freshness, not just age relative to interval origin.
            donors = [s for s in data.donors if s in data.coords]
            history = {p: {} for p in POLS}
            current = {}
            details = {}
            for p in POLS:
                model = self.bundle["spatial_routes"].get(p)
                for ago in reversed(range(24)):
                    tt = t - ago * HOUR
                    values = {
                        s: data.latest(s, p, tt, max(0, 3 - (issued - t) / HOUR))[0]
                        for s in donors
                    }
                    out, q = self.spatial_predictions(
                        data, point, p, tt, donors, values
                    )
                    if model in out:
                        history[p][tt] = out[model]
                    if ago == 0:
                        value = out.get(model)
                        spec = self.bundle["spatial_intervals"].get(p, {})
                        r = spec.get("radius90")
                        reliable = q is not None and inside and q["nearest_km"] <= 10
                        current[p] = {
                            "value": value,
                            "unit": UNITS[p],
                            "model": model,
                            "status": (
                                "estimated" if value is not None else "unavailable"
                            ),
                            "reliability": (
                                "limited_support"
                                if reliable
                                else "unreliable_or_extrapolated"
                            ),
                            "interval90": (
                                {
                                    "lower": max(0, value - r),
                                    "upper": value + r,
                                    "coverage_guaranteed": False,
                                }
                                if value is not None and r is not None
                                else None
                            ),
                        }
                        if q is not None:
                            q["reading_ages_hours"] = [
                                float(data.latest(s, p, t)[1]) for s in q["donors"]
                            ]
                            q["explanation"] = (
                                f"{len(q['donors'])} nearby stations support this estimate. The nearest is {q['nearest_km']:.1f} km away. Their {p} readings have a spread of {q['spread']:.2f} {UNITS[p]}."
                            )
                            if model == "gnn_distance":
                                q["model_attribution"] = q.get("gnn_attribution")
                            elif model == "spatial_tree":
                                tree = self.bundle["spatial"]["trees"][p]
                                shap = np.asarray(
                                    tree.predict(
                                        q["x"][None, :],
                                        pred_contrib=True,
                                        num_threads=2,
                                    )
                                )[0]
                                q["model_attribution"] = {
                                    "method": "IDW_plus_exact_residual_tree_SHAP",
                                    "idw_component": q["idw"],
                                    "tree_baseline": float(shap[-1]),
                                    "tree_contributions": shap[:-1].tolist(),
                                    "feature_names": [
                                        "latitude",
                                        "longitude",
                                        "hour_sin",
                                        "hour_cos",
                                        "weekday_sin",
                                        "weekday_cos",
                                        "idw",
                                        "neighbor_mean",
                                        "neighbor_std",
                                        "neighbor_min",
                                        "neighbor_max",
                                        "nearest_km",
                                        "mean_km",
                                        "neighbor_count",
                                        "maximum_age",
                                    ],
                                    "raw_prediction": q["idw"] + float(shap.sum()),
                                    "not_causal": True,
                                }
                            elif model == "idw":
                                q["model_attribution"] = {
                                    "method": "exact_IDW_station_weights",
                                    "station_ids": q["donors"],
                                    "weights": q["weights"],
                                    "not_causal": True,
                                }
                            elif model == "ordinary_kriging":
                                nugget, sill, scale = self.bundle["spatial"][
                                    "variograms"
                                ][p]
                                ids = q["donors"]
                                n = len(ids)
                                dd = np.array(
                                    [
                                        [
                                            km(data.coords[a], data.coords[b])
                                            for b in ids
                                        ]
                                        for a in ids
                                    ]
                                )
                                cov = sill * np.exp(-dd / scale)
                                cov.flat[:: n + 1] += nugget + max(1e-8, sill * 1e-8)
                                mat = np.zeros((n + 1, n + 1))
                                mat[:n, :n] = cov
                                mat[:n, n] = 1
                                mat[n, :n] = 1
                                weights = np.linalg.solve(
                                    mat,
                                    np.r_[
                                        sill
                                        * np.exp(-np.array(q["distances_km"]) / scale),
                                        1,
                                    ],
                                )[:n]
                                q["model_attribution"] = {
                                    "method": "exact_kriging_station_weights",
                                    "station_ids": ids,
                                    "weights": weights.tolist(),
                                    "not_causal": True,
                                }
                        details[p] = q
            # Reuse existing rolling calculation for current AQI, labelled spatially estimated.
            from app.aqi import pollutant_result, station_result

            parts = []
            for p in POLS:
                rows = [
                    dict(
                        id=f"{p}:{tt}",
                        interval_start_utc=tt - HOUR,
                        interval_end_utc=tt,
                        reconstructed_value=v,
                        reconstructed_unit=UNITS[p],
                        eligible_quality_strict=True,
                    )
                    for tt, v in history[p].items()
                ]
                parts.append(pollutant_result(p, rows, t))
            aqi = station_result(parts, t)
            aqi["label"] = (
                "Spatially estimated rolling AQI; not a measured station or official CPCB AQI"
            )
            aqi["pollutants"] = parts
            future = []
            if include_forecast:
                donor_forecasts = {}
                for s in donors:
                    try:
                        donor_forecasts[s] = self.forecast_array(s, data, issued)[0]
                    except ValueError:
                        continue
                path = []
                for h in HORIZONS:
                    row = {}
                    for j, p in enumerate(POLS):
                        vals = {s: a[h - 1, j] for s, a in donor_forecasts.items()}
                        out, q = self.spatial_predictions(
                            data, point, p, t + h * HOUR, donors, vals
                        )
                        row[p] = out.get(self.bundle["spatial_routes"].get(p))
                    path.append(row)
                aqis = self.forecast_aqi(history, path, t)
                for h, row in enumerate(path, 1):
                    future.append(
                        {
                            "target_time_utc": t + h * HOUR,
                            "horizon_hours": h,
                            "pollutants": {
                                p: {
                                    "value": v,
                                    "unit": UNITS[p],
                                    "model": self.bundle["spatial_routes"].get(p),
                                    "status": (
                                        "experimental_forecast_spatial_cascade"
                                        if v is not None
                                        else "unavailable"
                                    ),
                                    "interval90": None,
                                    "uncertainty_status": "joint_forecast_spatial_calibration_insufficient",
                                }
                                for p, v in row.items()
                            },
                            "aqi": aqis[h - 1],
                        }
                    )
            evidence = {
                p: (
                    None
                    if q is None
                    else {
                        "station_ids": q["donors"],
                        "station_names": [
                            data.stations[s]["name"] for s in q["donors"]
                        ],
                        "concentrations": q["values"],
                        "units": UNITS[p],
                        "distances_km": q["distances_km"],
                        "reading_ages_hours": [
                            a + (issued - t) / HOUR for a in q["reading_ages_hours"]
                        ],
                        "idw_reference_weights": q["weights"],
                        "idw_reference": q["idw"],
                        "neighbor_spread": q["spread"],
                        "nearest_km": q["nearest_km"],
                        "explanation": q.get("explanation"),
                        "model_attribution": q.get("model_attribution"),
                    }
                )
                for p, q in details.items()
            }
            response = {
                "latitude": lat,
                "longitude": lon,
                "issued_at_utc": issued,
                "feature_origin_utc": t,
                "input_captured_at_utc": data.captured_at,
                "input_sha256": data.sha,
                "model_sha256": self.model_sha,
                "inside_station_convex_hull": inside,
                "land_boundary_verified": False,
                "current_pollutants": current,
                "current_aqi": aqi,
                "evidence": evidence,
                "forecast": future,
                "notes": [
                    "Point values and their past histories are estimates, not observations.",
                    "Future-point predictions combine station forecasting and spatial estimation errors.",
                    "No causal source identification; IDW reference weights are not attribution weights for another model.",
                    "Coordinates are checked against prototype bounds and station support, not a verified Mumbai land polygon.",
                ],
            }
            if persist:
                self.persist("point", f"{lat:.6f},{lon:.6f}", response, data)
            return clean(response)

    def explain(self, s, p, h):
        if p not in POLS or h not in HORIZONS:
            raise ValueError("Invalid pollutant or horizon")
        with self.lock:
            data = self.refresh()
            issued = utcnow()
            out, chosen, reasons, ds, preds = self.forecast_array(s, data, issued)
            model = chosen.get((p, h))
            j = POLS.index(p)
            if not model:
                return {"status": "unavailable", "reason": reasons.get((p, h))}
            value = float(out[h - 1, j])
            result = {
                "station_id": s,
                "pollutant": p,
                "horizon": h,
                "model": model,
                "value": value,
                "unit": UNITS[p],
                "not_causal": True,
                "feature_origin_utc": data.origin,
                "model_sha256": self.model_sha,
            }
            if model.startswith("tree_"):
                track = model[5:]
                x, names = tree_matrix(ds, track)
                tree = self.bundle["trees"][track][p]
                contrib = np.asarray(
                    tree.predict(x[h - 1 : h], pred_contrib=True, num_threads=2)
                )[0]
                top = np.argsort(abs(contrib[:-1]))[-8:][::-1]
                result.update(
                    method="exact_tree_shap",
                    baseline=float(contrib[-1]),
                    contributions=[
                        {
                            "feature": names[k],
                            "value": float(x[h - 1, k]),
                            "contribution": float(contrib[k]),
                        }
                        for k in top
                    ],
                    sum_all_contributions=float(contrib[:-1].sum()),
                    raw_prediction=float(contrib.sum()),
                    clipping_applied=bool(contrib.sum() < 0),
                    summary=f"The {h}-hour {p} forecast is {value:.2f} {UNITS[p]}. The listed inputs moved this model above or below its reference prediction; they do not prove a pollution source.",
                )
            elif model == "bigru":
                from app.core_models import integrated_gradients

                b = self.bundle["sequence"]
                inputs = neural_inputs(ds, b["state"])
                ig = integrated_gradients(
                    b["model"], inputs, output=(h - 1) * len(POLS) + j, steps=16
                )
                result.update(
                    method="checkpoint_matched_integrated_gradients_fixed_anchor",
                    attribution=ig,
                    summary=f"The sequence model used the past 25 observed hours and missing-data masks to estimate {value:.2f} {UNITS[p]}. Attributions are in normalized model units and hold the current-reading anchor fixed.",
                )
            elif model in ("persistence", "seasonal_persistence"):
                result.update(
                    method="exact_reference_reading",
                    reference_time_utc=(
                        data.origin
                        if model == "persistence"
                        else data.origin + (h - 24) * HOUR
                    ),
                    summary="This benchmark repeats the latest hour or the corresponding hour from yesterday; it is retained when development testing preferred it.",
                )
            else:
                m = self.bundle["ar"].get((s, p))
                result.update(
                    method="recursive_seasonal_autoregression",
                    coefficients=m["beta"].tolist() if m else None,
                    summary="This statistical model recursively combines recent readings, the daily lag and calendar terms. It is seasonal autoregression, not SARIMAX.",
                )
            return clean(result)

    def persist(self, kind, key, response, data):
        from app.database.connection import connect
        from app.services.forward_validation import ensure_schema, register
        if kind == 'station' and response.get('chart'):
            ensure_schema()

        payload = json.dumps(
            clean(response), sort_keys=True, separators=(",", ":"), allow_nan=False
        )
        sha = hashlib.sha256(payload.encode()).hexdigest()
        # A refreshed Data object is immutable during serving. Store its large receipt once.
        input_sha = getattr(data, "expanded_receipt_sha", None)
        if input_sha is None:
            inputs = {
                "receipt_version": "immutable_database_references_v2",
                "captured_at": data.captured_at,
                "origin": data.origin,
                # Values and full upstream payloads already exist in immutable SQL rows.
                # Ordered IDs plus the aggregate content checksum preserve reconstruction
                # without SQL-escaping the same large raw JSON documents on every refresh.
                "selected_row_ids": [r["id"] for r in data.source_rows],
                "weather_run_ids": sorted(data.weather_runs),
                "weather_hour_keys": list(data.weather),
                "input_sha256": data.sha,
            }
            text = json.dumps(
                clean(inputs), sort_keys=True, separators=(",", ":"), allow_nan=False
            )
            input_sha = hashlib.sha256(text.encode()).hexdigest()
        with connect() as db:
            with db.cursor() as c:
                if getattr(data, "expanded_receipt_sha", None) is None:
                    c.execute(
                        "INSERT IGNORE INTO expanded_input_receipts(sha256,captured_at_utc,payload_text) VALUES(%s,%s,%s)",
                        (input_sha, data.captured_at, text),
                    )
                c.execute(
                    "INSERT IGNORE INTO expanded_outputs(sha256,input_receipt_sha256,kind,query_key,issued_at_utc,model_sha256,payload_text) VALUES(%s,%s,%s,%s,%s,%s,%s)",
                    (
                        sha,
                        input_sha,
                        kind,
                        key,
                        response["issued_at_utc"],
                        self.model_sha,
                        payload,
                    ),
                )
                if kind == 'station' and response.get('chart'):
                    register(c, sha, response)
            db.commit()
        data.expanded_receipt_sha = input_sha
