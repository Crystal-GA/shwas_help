"""Chosen prototype models, development-only temporal routing and truthful evidence."""

import copy, hashlib, json, pickle, math
from collections import Counter
import numpy as np
import torch
from app.expanded import *
from app.expanded_service import ExpandedService
from app.comparison_models import spatial_item, spatial_inputs
from app.core_models import predict_batches, integrated_gradients

CANDIDATES = (
    "tree_core",
    "tree_geo",
    "tree_weather",
    "sarimax",
    "bigru",
    "tree_bigru_blend",
    "tree_sarimax_blend",
)


class SelectedService(ExpandedService):
    def artifact(self):
        with self.lock:
            return self._artifact_locked()

    def _artifact_locked(self):
        """Load the deployed models without reading experiment reports or checkpoints."""
        path = getattr(self, "model_path", self.backend / "models/production.pkl")
        stamp=path.stat().st_mtime_ns
        if getattr(self, "deployment_ready", False) and getattr(self,'model_stamp',None)==stamp:
            return self.bundle
        torch.set_num_threads(2)
        body = path.read_bytes()
        checksum = hashlib.sha256(body).hexdigest()
        if checksum != path.with_suffix(".sha256").read_text().strip():
            if getattr(self,'deployment_ready',False):return self.bundle
            raise RuntimeError("Production checkpoint checksum mismatch")
        saved = pickle.loads(body)
        if saved.get("version") != "production_core_v1":
            raise RuntimeError("Unsupported production checkpoint")
        self.bundle = saved["bundle"]
        self.compared = saved["compared"]
        self.sar_states = saved["sar_states"]
        self.rankings = saved["rankings"]
        self.model_intervals = saved["model_intervals"]
        self.summary = dict(saved["summary"])
        self.summary["model_sha256"] = checksum
        self.model_sha = checksum
        self.pred_cache = {}
        self.deployment_ready = True
        self.model_stamp=stamp
        return self.bundle

    def sarimax_one(self, s, p, data, t, history=None):
        if getattr(self,'sarimax_unavailable',False):return np.full(24,np.nan)
        try:
            from statsmodels.tsa.statespace.sarimax import SARIMAX
        except ImportError:
            self.sarimax_unavailable=True
            import logging
            logging.warning('SARIMAX dependency unavailable; using development-ranked available models')
            return np.full(24,np.nan)

        pars = self.compared["sarimax"].get((s, p))
        if pars is None:
            return np.full(24, np.nan)
        # Continue the exact frozen training filter through subsequent measured hours.
        begin = TRAIN_END + HOUR
        hist = data.hist.get((s, p), {}) if history is None else history
        values = [
            hist.get(begin + i * HOUR, np.nan)
            for i in range(int((t - begin) / HOUR) + 1)
        ]
        if np.isfinite(values).sum() < 8:
            return np.full(24, np.nan)
        try:
            net = SARIMAX(
                values,
                order=(1, 0, 0),
                seasonal_order=(1, 0, 0, 24),
                trend="c",
                enforce_stationarity=True,
                enforce_invertibility=True,
            )
            initial = self.sar_states["states"].get((s, p))
            if initial is None:
                return np.full(24, np.nan)
            net.initialize_known(initial["state"], initial["covariance"])
            # Only final filter state is needed; retaining every covariance matrix
            # for weeks of hourly data multiplies RAM use for each pollutant.
            state = net.filter(pars, cov_type="none", low_memory=True)
            return np.maximum(0, np.asarray(state.forecast(24)))
        except (ValueError, RuntimeError, np.linalg.LinAlgError):
            return np.full(24, np.nan)

    def predictions(self, data, ds):
        from app.services.inference import model_predictions, gate

        key = (
            data.sha,
            ds["meta"][0][0],
            ds["meta"][0][1],
            hashlib.sha256(ds["weather"].tobytes()).hexdigest(),
        )
        if key in self.pred_cache:
            return self.pred_cache[key]
        out = model_predictions(self.bundle, data, ds)
        sar = np.full_like(ds["y"], np.nan)
        for i, (s, t) in enumerate(ds["meta"]):
            for j, p in enumerate(POLS):
                sar[i, :, j] = self.sarimax_one(s, p, data, t)
        out["sarimax"] = gate(sar, ds, self.bundle["eligible"])
        out["tree_bigru_blend"] = (out["tree_weather"] + out["bigru"]) / 2
        out["tree_sarimax_blend"] = (out["tree_weather"] + out["sarimax"]) / 2
        out = {m: out[m] for m in CANDIDATES}
        if len(self.pred_cache) > 200:
            self.pred_cache.clear()
        self.pred_cache[key] = out
        return out

    def spatial_predictions(self, data, point, p, t, donors, values=None, explain=True):
        from app.services.inference import spatial_predictions

        # Use actual reading ages in current spatial features; predicted donors are explicitly age zero.
        proxy = copy.copy(data)
        future = t > data.origin

        def latest(s, param, tt, max_age=3):
            if values is not None and param == p and tt == t:
                value = values.get(s, np.nan)
                age = 0.0 if future else data.latest(s, param, tt)[1]
                return (
                    (value, age)
                    if np.isfinite(value) and np.isfinite(age) and age <= max_age
                    else (np.nan, np.nan)
                )
            return data.latest(s, param, tt, max_age)

        proxy.latest = latest
        out, q = spatial_predictions(self.bundle, proxy, point, p, t, donors)
        if q is None:
            return out, q
        if p in ("pm25", "pm10"):
            proxy.coords = dict(data.coords)
            proxy.coords[-1] = point
            proxy.donors = list(q["donors"])
            original_value = data.value
            proxy.value = lambda s, param, tt: (
                values.get(s, np.nan)
                if future and values is not None and param == p and tt == t
                else original_value(s, param, tt)
            )
            # No target history. Weather is a separate, publication-checked nearest-grid proxy.
            nearest = min(donors, key=lambda s: km(point, data.coords[s]))
            proxy.weather_vector = (
                lambda s, issue, target, live=False: data.weather_vector(
                    nearest, data.captured_at, target, live=True
                )
            )
            if self.compared['spatial']['distance'].get('pollutant_only_query'):
                proxy.weather_vector=lambda *a,**k:[np.nan]*len(WEATHER_NAMES)
            item = spatial_item(proxy, -1, t)
            if item is not None:
                ds = {
                    k: np.asarray([item[k]], np.float32)
                    for k in ("nodes", "query", "distance", "wind", "anchor", "y")
                }
                b = self.compared["spatial"]["distance"]
                inputs = spatial_inputs(ds, b["state"], "distance")
                value = b["state"]["y"].restore(predict_batches(b["model"], inputs))[
                    0, POLS.index(p)
                ]
                if np.isfinite(value):
                    out["gnn_distance"] = float(value)
                # Exact-model perturbation sensitivity, never labelled causal or normalized as weights.
                effects = []
                for k, sid in (
                    enumerate(item["ids"]) if explain and t == data.origin else []
                ):
                    altered = {key: arr.copy() for key, arr in ds.items()}
                    j = POLS.index(p)
                    altered["nodes"][0, k, 3 + j] = np.nan
                    v = b["state"]["y"].restore(
                        predict_batches(
                            b["model"], spatial_inputs(altered, b["state"], "distance")
                        )
                    )[0, j]
                    effects.append(
                        {
                            "station_id": sid,
                            "prediction_change_without_current_reading": float(
                                value - v
                            ),
                        }
                    )
                q["gnn_attribution"] = {
                    "method": "checkpoint_matched_current_donor_reading_ablation",
                    "effects": effects,
                    "not_causal": True,
                    "note": "Other donor lags and the residual anchor remain fixed; these effects are not additive weights.",
                }
        return out, q

    def explain(self, s, p, h):
        if p not in POLS or h not in HORIZONS:
            raise ValueError("Invalid pollutant or horizon")
        with self.lock:
            data = self.refresh(station_id=s)
            if s not in data.stations:
                raise KeyError("Unknown Mumbai station")
            issued = utcnow()
            out, chosen, reasons, ds, preds = self.forecast_array(s, data, issued)
            model = chosen.get((p, h))
            j = POLS.index(p)
            if not model:
                return {
                    "status": "unavailable",
                    "reason": reasons.get((p, h)),
                    "summary": "A forecast needs fresh readings and enough recent measured hours. No value has been invented.",
                }

            def component(name):
                value = float(preds[name][0, h - 1, j])
                r = {"model": name, "value": value, "unit": UNITS[p]}
                if name.startswith("tree_") and name not in (
                    "tree_bigru_blend",
                    "tree_sarimax_blend",
                ):
                    track = name[5:]
                    x, names = tree_matrix(ds, track)
                    c = np.asarray(
                        self.bundle["trees"][track][p].predict(
                            x[h - 1 : h], pred_contrib=True, num_threads=2
                        )
                    )[0]
                    ids = np.argsort(abs(c[:-1]))[-6:][::-1]
                    r.update(
                        method="exact_tree_shap",
                        baseline=float(c[-1]),
                        sum_all_contributions=float(c[:-1].sum()),
                        raw_prediction=float(c.sum()),
                        contributions=[
                            {
                                "feature": names[k],
                                "contribution": float(c[k]),
                                "input_value": clean(float(x[h - 1, k])),
                            }
                            for k in ids
                        ],
                    )
                elif name == "bigru":
                    b = self.bundle["sequence"]
                    r.update(
                        method="checkpoint_matched_integrated_gradients_fixed_anchor",
                        attribution=integrated_gradients(
                            b["model"],
                            neural_inputs(ds, b["state"]),
                            output=(h - 1) * 7 + j,
                            steps=16,
                        ),
                    )
                elif name == "sarimax":
                    hist = dict(data.hist.get((s, p), {}))
                    last = max((tt for tt in hist if tt <= data.origin), default=None)
                    if last is not None:
                        hist[last] *= 1.1
                        changed = self.sarimax_one(s, p, data, data.origin, hist)[h - 1]
                        r.update(
                            method="fixed_parameter_SARIMAX_recent_reading_sensitivity",
                            latest_reading_plus_10_percent_effect=clean(
                                float(changed - value)
                            ),
                            coefficients=self.compared["sarimax"][s, p].tolist(),
                            note="Sensitivity of this exact model; not a full additive or causal decomposition.",
                        )
                return r

            parts = (
                [
                    dict(weight=0.5, **component("tree_weather")),
                    dict(
                        weight=0.5,
                        **component(
                            "bigru" if model == "tree_bigru_blend" else "sarimax"
                        ),
                    ),
                ]
                if model in ("tree_bigru_blend", "tree_sarimax_blend")
                else [dict(weight=1.0, **component(model))]
            )
            current, age = data.latest(s, p, data.origin, 72)
            value = float(out[h - 1, j])
            direction = "higher" if value > current else "lower"
            return clean(
                {
                    "status": "available",
                    "station_id": s,
                    "pollutant": p,
                    "horizon": h,
                    "model": model,
                    "value": value,
                    "unit": UNITS[p],
                    "feature_origin_utc": data.origin,
                    "model_sha256": self.model_sha,
                    "components": parts,
                    "not_causal": True,
                    "summary": f"At this station, {p.upper()} is estimated at {value:.2f} {UNITS[p]} for {h} hours after the observation origin. That is {abs(value-current):.2f} {UNITS[p]} {direction} than the latest eligible reading. "
                    + (
                        "Two models contribute equally: a tree model using recent pollution/weather inputs and "
                        + (
                            "a sequence model reading the observed history."
                            if model == "tree_bigru_blend"
                            else "a statistical model learning short and daily patterns."
                        )
                        if len(parts) == 2
                        else "The model was chosen using earlier development comparisons."
                    ),
                    "limitations": [
                        "Input contributions describe model behaviour; they do not identify the cause of pollution.",
                        "The forecast horizon starts at the observation origin, not the time you opened this page.",
                    ],
                }
            )

    def outage(self, s):
        from app.services.inference import spatial_predictions

        with self.lock:
            data = self.refresh()
            issued = utcnow()
            t = data.origin
            if s not in data.coords:
                raise ValueError("Verified station coordinates required")
            point = data.coords[s]
            donors = [sid for sid in data.donors if sid != s]
            result = {}
            for p in POLS:
                prev, age = data.latest(s, p, t, 72)
                if np.isfinite(prev) and age + (issued - t) / HOUR <= 3:
                    result[p] = {
                        "status": "measured_recently",
                        "value": prev,
                        "unit": UNITS[p],
                    }
                    continue
                if not np.isfinite(prev):
                    result[p] = {
                        "status": "unavailable",
                        "value": None,
                        "unit": UNITS[p],
                    }
                    continue
                ref = t - age * HOUR
                now, q = spatial_predictions(self.bundle, data, point, p, t, donors)
                past, qq = spatial_predictions(self.bundle, data, point, p, ref, donors)
                if (
                    (issued - t) / HOUR > 3
                    or q is None
                    or qq is None
                    or "ordinary_kriging" not in now
                    or "idw" not in past
                ):
                    result[p] = {
                        "status": "insufficient_neighbor_support",
                        "value": None,
                        "unit": UNITS[p],
                    }
                    continue
                offset = (prev - past["idw"]) * math.exp(-age / 24)
                result[p] = {
                    "status": "estimated_outage",
                    "value": max(0, now["ordinary_kriging"] + offset),
                    "unit": UNITS[p],
                    "model": "kriging_prebias",
                    "outage_hours": age,
                    "kriging_component": now["ordinary_kriging"],
                    "decayed_station_adjustment": offset,
                    "neighbor_station_ids": q["donors"],
                    "interval90": None,
                }
            return clean(
                {
                    "station_id": s,
                    "issued_at_utc": issued,
                    "feature_origin_utc": t,
                    "pollutants": result,
                    "note": "Reconstructed concentrations remain estimates and never overwrite source measurements. Retrospective outage validation has few unique targets.",
                }
            )
