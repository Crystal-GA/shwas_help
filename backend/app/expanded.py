"""All-pollutant hourly forecasting and spatial estimation; separate from frozen trials."""

import bisect, hashlib, json, math
from collections import defaultdict
from datetime import datetime, timedelta, timezone
import numpy as np
from app.aqi import UNITS, pollutant_result, station_result
from app.core_models import predict_batches, finite_quantile

POLS = tuple(UNITS)
HORIZONS = tuple(range(1, 25))
HOUR = timedelta(hours=1)
TRAIN_END = datetime(2026, 11, 7, 18, 30)
DEV_END = datetime(2026, 11, 14, 18, 30)
CAL_END = datetime(2026, 11, 21, 18, 30)
STOP = datetime(2026, 11, 27, 18, 30)
START = datetime(2026, 8, 31, 18, 30)
FINAL_GEO = (3, 8, 35)
DEV_GEO = (1, 12, 17)
LAGS = (0, 1, 2, 3, 6, 12, 24, 48)
WEATHER_NAMES = (
    "temperature",
    "humidity",
    "wind_u",
    "wind_v",
    "pressure",
    "rain",
    "blh",
    "radiation",
    "ventilation",
    "cloud",
)


def utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def clean(value):
    if isinstance(value, dict):
        return {str(k): clean(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [clean(v) for v in value]
    if isinstance(value, np.ndarray):
        return clean(value.tolist())
    if isinstance(value, (np.floating, float)):
        return float(value) if math.isfinite(value) else None
    if isinstance(value, np.integer):
        return int(value)
    if isinstance(value, datetime):
        value = value.astimezone(timezone.utc) if value.tzinfo else value.replace(tzinfo=timezone.utc)
        return value.isoformat().replace("+00:00", "Z")
    return value


def calendar(t):
    t = t + timedelta(hours=5, minutes=30)
    return [
        math.sin(2 * math.pi * t.hour / 24),
        math.cos(2 * math.pi * t.hour / 24),
        math.sin(2 * math.pi * t.weekday() / 7),
        math.cos(2 * math.pi * t.weekday() / 7),
    ]


def km(a, b):
    la, lo, lb, lob = map(math.radians, (*a, *b))
    return 12742 * math.asin(
        math.sqrt(
            min(
                1,
                math.sin((la - lb) / 2) ** 2
                + math.cos(la) * math.cos(lb) * math.sin((lo - lob) / 2) ** 2,
            )
        )
    )


def scores(actual, predicted):
    a = np.asarray(actual, float)
    p = np.asarray(predicted, float)
    ok = np.isfinite(a) & np.isfinite(p)
    if not ok.any():
        return dict(n=0, mae=None, rmse=None, bias=None)
    e = p[ok] - a[ok]
    return dict(
        n=int(ok.sum()),
        mae=float(abs(e).mean()),
        rmse=float(np.sqrt((e * e).mean())),
        bias=float(e.mean()),
    )


class Data:
    def __init__(self, stations, rows, reviews, weather_rows=(), weather_runs=()):
        self.stations = {r["station_id"]: r for r in stations}
        self.hist = defaultdict(dict)
        self.source_rows = list(rows)
        self.coords = {
            s: (r["latitude"], r["longitude"])
            for s, r in self.stations.items()
            if r["latitude"] is not None and r["longitude"] is not None
        }
        self.spatial = sorted(
            {r["station_id"] for r in reviews if r["spatial_truth_eligible"]}
            & self.coords.keys()
        )
        digest = hashlib.sha256()
        for r in rows:
            p = r["parameter_name"]
            if (
                p not in POLS
                or r["selected_unit"] != UNITS[p]
                or r["selected_value"] is None
            ):
                continue
            v = float(r["selected_value"])
            if not math.isfinite(v) or v < 0:
                raise ValueError("Invalid eligible value")
            t = r["interval_end_utc"]
            sid = r["station_id"]
            if t.minute != 30 or t.second or t.microsecond:
                raise ValueError("Unexpected hourly alignment")
            if t in self.hist[sid, p]:
                raise ValueError("Duplicate station pollutant hour")
            self.hist[sid, p][t] = v
            digest.update((r["content_sha256"] + "\n").encode())
        self.sha = digest.hexdigest()
        self.times = {k: sorted(v) for k, v in self.hist.items()}
        self.temporal = sorted({s for s, p in self.hist} - set(FINAL_GEO))
        self.donors = sorted(set(self.spatial) - set(FINAL_GEO) - set(DEV_GEO))
        self.weather_runs = {r["id"]: r for r in weather_runs}
        self.weather = {}
        for r in weather_rows:
            self.weather[r["run_id"], r["station_id"], r["valid_time_utc"]] = (
                json.loads(r["values_json"])
                if isinstance(r["values_json"], str)
                else r["values_json"]
            )
        self.weather_order = sorted(
            self.weather_runs.values(),
            key=lambda r: (r["forecast_issue_time_utc"], r["id"]),
            reverse=True,
        )

    def value(self, s, p, t):
        return self.hist.get((s, p), {}).get(t, np.nan)

    def latest(self, s, p, t, max_age=3):
        ts = self.times.get((s, p), ())
        i = bisect.bisect_right(ts, t) - 1
        if i < 0:
            return np.nan, np.nan
        age = (t - ts[i]).total_seconds() / 3600
        return (self.hist[s, p][ts[i]], age) if age <= max_age else (np.nan, np.nan)

    def weather_vector(self, s, issue, target, live=False):
        for r in self.weather_order:
            if r["model_initialization_time_utc"] > issue:
                continue
            if live:
                receipt = r["provider_available_at_utc"]
                if (
                    r["availability_status"]
                    not in ("verified_publication", "observed_available")
                    or receipt is None
                    or receipt > issue
                ):
                    continue
            elif r["availability_status"] == "historical_publication_unverified":
                if (
                    r["forecast_issue_time_utc"] > issue
                    or r["availability_assumption_hours"] != 8
                ):
                    continue
            elif (
                r["provider_available_at_utc"] is None
                or r["provider_available_at_utc"] > issue
            ):
                continue
            # Pick the latest eligible run once; missing targets remain missing.
            v = self.weather.get(
                (r["id"], s, target.replace(minute=0, second=0, microsecond=0)), {}
            )
            get = lambda k: float(v[k]) if v.get(k) is not None else np.nan
            speed = get("wind_speed_10m")
            theta = math.radians(get("wind_direction_10m"))
            blh = get("boundary_layer_height")
            u, vv = (
                (-speed * math.sin(theta), -speed * math.cos(theta))
                if speed != 0
                else (0.0, 0.0)
            )
            return [
                get("temperature_2m"),
                get("relative_humidity_2m"),
                u,
                vv,
                get("surface_pressure"),
                get("precipitation"),
                blh,
                get("shortwave_radiation"),
                blh * speed,
                get("cloud_cover"),
            ]
        return [np.nan] * len(WEATHER_NAMES)

    def features(self, s, t):
        f = []
        names = []
        for p in POLS:
            for lag in LAGS:
                f.append(self.value(s, p, t - lag * HOUR))
                names.append(f"{p}_lag{lag}")
            a = np.array([self.value(s, p, t - i * HOUR) for i in range(24)])
            a = a[np.isfinite(a)]
            f.extend(
                [
                    a.mean() if len(a) else np.nan,
                    a.std() if len(a) else np.nan,
                    len(a) / 24,
                    self.latest(s, p, t, 72)[1],
                ]
            )
            names.extend([p + "_mean24", p + "_std24", p + "_coverage24", p + "_age"])
        pos = self.coords.get(s, (np.nan, np.nan))
        f.extend(calendar(t))
        names.extend(["hour_sin", "hour_cos", "weekday_sin", "weekday_cos"])
        # Geography and observed-neighbor summaries form an explicit ablation group.
        geo = list(pos)
        gn = ["latitude", "longitude"]
        neighbors = (
            sorted((km(pos, self.coords[o]), o) for o in self.donors if o != s)
            if s in self.coords
            else []
        )
        for p in POLS:
            obs = [(d, *self.latest(o, p, t)) for d, o in neighbors]
            obs = [x for x in obs if np.isfinite(x[1])][:6]
            if obs:
                ds, vs, ages = np.asarray(obs).T
                w = 1 / np.maximum(ds, 0.1) ** 2
                geo.extend([w @ vs / w.sum(), vs.std(), ds.min(), len(vs), max(ages)])
            else:
                geo.extend([np.nan, np.nan, np.nan, 0, np.nan])
            gn.extend(
                [
                    p + "_" + k
                    for k in (
                        "neighbor_idw",
                        "neighbor_spread",
                        "nearest_km",
                        "neighbor_count",
                        "neighbor_age",
                    )
                ]
            )
        seq = np.asarray(
            [
                [self.value(s, p, t - i * HOUR) for p in POLS] + calendar(t - i * HOUR)
                for i in reversed(range(25))
            ],
            np.float32,
        )
        return f, geo, seq, names, gn


def make_dataset(data, times, stations, end):
    base = []
    geo = []
    seq = []
    y = []
    meta = []
    weather = []
    for t in times:
        for s in stations:
            f, g, q, fn, gn = data.features(s, t)
            if not any(np.isfinite(data.latest(s, p, t, 24)[0]) for p in POLS):
                continue
            base.append(f)
            geo.append(g)
            seq.append(q)
            meta.append((s, t))
            y.append(
                [
                    [
                        (
                            data.value(s, p, t + h * HOUR)
                            if t + h * HOUR <= end
                            else np.nan
                        )
                        for p in POLS
                    ]
                    for h in HORIZONS
                ]
            )
            weather.append([data.weather_vector(s, t, t + h * HOUR) for h in HORIZONS])
    if not meta:
        raise ValueError("Empty dataset")
    return dict(
        base=np.asarray(base, np.float32),
        geo=np.asarray(geo, np.float32),
        seq=np.asarray(seq, np.float32),
        y=np.asarray(y, np.float32),
        meta=meta,
        weather=np.asarray(weather, np.float32),
        base_names=fn,
        geo_names=gn,
    )


def tree_matrix(ds, track):
    n = len(ds["base"])
    a = np.repeat(ds["base"], 24, axis=0)
    names = list(ds["base_names"])
    if track != "core":
        a = np.c_[a, np.repeat(ds["geo"], 24, axis=0)]
        names += ds["geo_names"]
    a = np.c_[a, np.tile(np.arange(1, 25), n)]
    names += ["horizon"]
    if track == "weather":
        a = np.c_[a, ds["weather"].reshape(-1, len(WEATHER_NAMES))]
        names += ["forecast_" + v for v in WEATHER_NAMES]
    return a.astype(np.float32), names


def predict_trees(models, ds, track):
    x, _ = tree_matrix(ds, track)
    a = np.full((len(ds["meta"]), 24, len(POLS)), np.nan)
    for j, p in enumerate(POLS):
        if p in models:
            a[:, :, j] = np.maximum(
                0, models[p].predict(x, num_threads=2).reshape(-1, 24)
            )
    return a


def neural_inputs(ds, state):
    # Raw anchors may be missing; normalization fills network inputs only, never truth.
    anchor = np.tile(ds["seq"][:, -1, : len(POLS)], (1, 24))
    return [
        state["seq"].fill(ds["seq"]),
        state["ctx"].fill(ds["base"]),
        np.nan_to_num(state["y"].target(anchor), nan=0.0).astype(np.float32),
    ]


def predict_sequence(bundle, ds):
    return (
        bundle["state"]["y"]
        .restore(predict_batches(bundle["model"], neural_inputs(ds, bundle["state"])))
        .reshape(-1, 24, len(POLS))
    )


def rolling_aqi(history, path, origin):
    """Measured/estimated past + hourly predicted future; no future truth is read."""
    if len(path) != 24:
        raise ValueError("Exactly 24 forecast hours required")
    merged = {p: dict(history.get(p, {})) for p in POLS}
    if any(t > origin for hist in merged.values() for t in hist):
        raise ValueError("Future observations supplied to forecast AQI")
    result = []
    for h, row in enumerate(path, 1):
        t = origin + h * HOUR
        parts = []
        for p in POLS:
            value = row.get(p)
            if (
                value is not None
                and not isinstance(value, bool)
                and math.isfinite(value)
                and value >= 0
            ):
                merged[p][t] = float(value)
            rows = [
                dict(
                    id=f"{p}:{tt}",
                    interval_start_utc=tt - HOUR,
                    interval_end_utc=tt,
                    reconstructed_value=v,
                    reconstructed_unit=UNITS[p],
                    eligible_quality_strict=True,
                )
                for tt, v in merged[p].items()
                if t - 24 * HOUR < tt <= t
            ]
            part = pollutant_result(p, rows, t)
            part["forecast_hours_used"] = sum(
                origin < tt <= t
                for tt in merged[p]
                if t - part["window_hours"] * HOUR < tt <= t
            )
            part["past_hours_used"] = part["valid_hours"] - part["forecast_hours_used"]
            parts.append(part)
        a = station_result(parts, t)
        a["pollutants"] = parts
        a["label"] = "Experimental rolling AQI forecast; not official CPCB AQI"
        result.append(a)
    return result


def spatial_features(data, point, p, t, donors, values=None):
    obs = []
    for s in donors:
        if s not in data.coords:
            continue
        value, age = (
            (values.get(s, np.nan), 0.0) if values is not None else data.latest(s, p, t)
        )
        if np.isfinite(value):
            obs.append((km(point, data.coords[s]), s, float(value), float(age)))
    obs.sort()
    obs = obs[:8]
    if len(obs) < 3:
        return None
    d = np.array([r[0] for r in obs])
    v = np.array([r[2] for r in obs])
    w = 1 / np.maximum(d, 0.1) ** 2
    w /= w.sum()
    idw = float(w @ v)
    x = np.array(
        [
            *point,
            *calendar(t),
            idw,
            v.mean(),
            v.std(),
            v.min(),
            v.max(),
            d.min(),
            d.mean(),
            len(v),
            max(r[3] for r in obs),
        ],
        np.float32,
    )
    return {
        "x": x,
        "idw": idw,
        "donors": [r[1] for r in obs],
        "weights": w.tolist(),
        "distances_km": d.tolist(),
        "values": v.tolist(),
        "reading_ages_hours": [r[3] for r in obs],
        "nearest_km": float(d.min()),
        "spread": float(v.std()),
    }


def ordinary_kriging(data, point, query, params):
    nugget, sill, scale = params
    ids = query["donors"]
    ds = np.array([[km(data.coords[a], data.coords[b]) for b in ids] for a in ids])
    d = np.array(query["distances_km"])
    n = len(ids)
    cov = sill * np.exp(-ds / scale)
    cov.flat[:: n + 1] += nugget + max(1e-8, sill * 1e-8)
    matrix = np.zeros((n + 1, n + 1))
    matrix[:n, :n] = cov
    matrix[:n, n] = 1
    matrix[n, :n] = 1
    weights = np.linalg.solve(matrix, np.r_[sill * np.exp(-d / scale), 1])[:n]
    return max(0, float(weights @ query["values"]))
