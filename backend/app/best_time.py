"""Best time to go out today: walks, exercise and school sports. Reads the existing hourly AQI forecast."""
import threading
import time
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, HTTPException, Query

IST = timezone(timedelta(hours=5, minutes=30))

# Guideline values (not medical advice). Stricter for hard breathing and for children.
ACTIVITIES = {
    "walk": {"label": "Walk", "hours": (5, 21), "ideal": 75, "fine": 100, "limit": 150,
             "who": "an easy stroll or a walk to the shop"},
    "exercise": {"label": "Exercise", "hours": (5, 21), "ideal": 50, "fine": 75, "limit": 100,
                 "who": "a run, a cycle or a workout outdoors, when you breathe harder"},
    "school": {"label": "School sports", "hours": (7, 17), "ideal": 50, "fine": 75, "limit": 100,
               "who": "children's PE, practice and matches, when young lungs are working hard"},
}
CATEGORIES = ((50, "Good"), (100, "Satisfactory"), (200, "Moderate"), (300, "Poor"), (400, "Very Poor"), (500, "Severe"))


def category(aqi):
    return next((name for upper, name in CATEGORIES if aqi <= upper), "Severe")


def _utc(value):
    if isinstance(value, datetime):
        return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)
    return datetime.fromisoformat(str(value).replace("Z", "+00:00")).astimezone(timezone.utc)


def _iso(dt):
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def normalise(chart):
    rows = []
    for row in chart or []:
        aqi_block = row.get("aqi")
        value = aqi_block.get("aqi") if isinstance(aqi_block, dict) else aqi_block
        if not isinstance(value, (int, float)) or isinstance(value, bool) or value != value or value < 0:
            continue
        rng = row.get("aqi_range") or {}
        upper = rng.get("upper")
        upper = upper if isinstance(upper, (int, float)) and upper >= value else value
        stamp = row.get("target_time_utc") or row.get("timestamp") or row.get("time")
        if stamp is None:
            continue
        rows.append({"time": _utc(stamp), "aqi": float(value), "upper": float(upper)})
    return sorted(rows, key=lambda r: r["time"])


def verdict(value, spec):
    if value <= spec["ideal"]:
        return "great"
    if value <= spec["fine"]:
        return "fine"
    if value <= spec["limit"]:
        return "easy"
    return "skip"


def _window(rows, spec):
    return {
        "start_utc": _iso(rows[0]["time"] - timedelta(hours=1)),
        "end_utc": _iso(rows[-1]["time"]),
        "aqi": round(sum(r["aqi"] for r in rows) / len(rows)),
        "upper_aqi": round(max(r["upper"] for r in rows)),
    }


def best_windows(rows, spec, hours=1, now=None, limit=3):
    start_h, end_h = spec["hours"]
    usable = []
    for r in rows:
        begin = r["time"].astimezone(IST) - timedelta(hours=1)
        if start_h <= begin.hour < end_h and (now is None or r["time"] > now):
            usable.append(r)
    candidates = []
    for i in range(len(usable) - hours + 1):
        chunk = usable[i:i + hours]
        contiguous = all(chunk[k + 1]["time"] - chunk[k]["time"] == timedelta(hours=1) for k in range(len(chunk) - 1))
        if contiguous:
            candidates.append(chunk)
    candidates.sort(key=lambda c: (sum(r["aqi"] for r in c) / len(c), c[0]["time"]))
    picked = []
    for chunk in candidates:
        if all(chunk[-1]["time"] <= p[0]["time"] - timedelta(hours=1) or chunk[0]["time"] >= p[-1]["time"] + timedelta(hours=1) for p in picked):
            picked.append(chunk)
        if len(picked) >= limit:
            break
    return picked


def describe(spec, windows, rows, now):
    if not windows:
        return {"verdict": "unknown", "best": None, "also": [], "headline": "Not enough forecast hours to say yet."}
    best = _window(windows[0], spec)
    best["verdict"] = verdict(best["aqi"], spec)
    best["category"] = category(best["aqi"])
    also = []
    for w in windows[1:]:
        item = _window(w, spec)
        if item["aqi"] <= spec["fine"]:
            item["verdict"] = verdict(item["aqi"], spec)
            item["category"] = category(item["aqi"])
            also.append(item)
    nowish = next((r for r in rows if r["time"] > now), None)
    return {"verdict": best["verdict"], "best": best, "also": also,
            "right_now": ({"aqi": round(nowish["aqi"]), "verdict": verdict(nowish["aqi"], spec), "category": category(nowish["aqi"])} if nowish else None)}


def timeline(rows, now):
    out = []
    for r in rows:
        if r["time"] <= now:
            continue
        out.append({"time_utc": _iso(r["time"]), "aqi": round(r["aqi"]), "upper": round(r["upper"]), "category": category(r["aqi"]),
                    "verdicts": {key: verdict(r["aqi"], spec) for key, spec in ACTIVITIES.items()}})
    return out


def build(chart, now=None):
    now = _utc(now) if now is not None else datetime.now(timezone.utc)
    rows = [r for r in normalise(chart) if r["time"] > now][:24]
    activities = {}
    for key, spec in ACTIVITIES.items():
        windows = best_windows(rows, spec, hours=1, now=now)
        activities[key] = {**describe(spec, windows, rows, now), "label": spec["label"], "who": spec["who"],
                           "thresholds": {"ideal": spec["ideal"], "fine": spec["fine"], "limit": spec["limit"]},
                           "allowed_hours_ist": list(spec["hours"])}
    return {"generated_at_utc": _iso(now), "hours_covered": len(rows), "activities": activities, "timeline": timeline(rows, now),
            "method": ("Built from the hourly AQI forecast. Each activity looks for its calmest hour inside its usual daytime hours, "
                       "using stricter AQI limits for hard breathing and for children. Forecasts can be wrong; the upper figure shows the top of the forecast range where one exists. Guideline values, not medical advice.")}


_cache = {}
_cache_lock = threading.Lock()
CACHE_SECONDS = 600


def _cached(key, producer):
    with _cache_lock:
        hit = _cache.get(key)
        if hit and time.monotonic() - hit[0] < CACHE_SECONDS:
            return hit[1]
    value = producer()
    with _cache_lock:
        _cache[key] = (time.monotonic(), value)
        if len(_cache) > 200:
            for stale in sorted(_cache, key=lambda k: _cache[k][0])[:100]:
                _cache.pop(stale, None)
    return value


def _slim(result, field):
    chart = result.get("chart") if field == "station" else result.get("forecast")
    return {"chart": chart or [], "name": result.get("station") if field == "station" else None}


def build_router(service, boundary_lookup):
    router = APIRouter(prefix="/api/v2/best-time", tags=["best-time"])

    @router.get("")
    def best_time(
        station_id: int | None = None,
        ward: str | None = None,
        latitude: float | None = Query(default=None, ge=18.85, le=19.35),
        longitude: float | None = Query(default=None, ge=72.75, le=73.05),
    ):
        chosen = [station_id is not None, ward is not None, latitude is not None or longitude is not None]
        if sum(chosen) != 1:
            raise HTTPException(422, "Give exactly one of station_id, ward, or latitude with longitude.")
        place = {}
        try:
            if station_id is not None:
                data = _cached(("station", station_id), lambda: _slim(service.station(station_id), "station"))
                chart, place = data["chart"], {"kind": "station", "station_id": station_id, "name": data.get("name")}
            else:
                if ward is not None:
                    found = boundary_lookup(ward)
                    if not found:
                        raise HTTPException(404, "Unknown ward.")
                    latitude, longitude, name = found
                    place = {"kind": "ward", "ward": ward, "name": name or ward}
                else:
                    if latitude is None or longitude is None:
                        raise HTTPException(422, "Send both latitude and longitude.")
                    place = {"kind": "point", "latitude": latitude, "longitude": longitude}
                key = ("point", round(latitude, 3), round(longitude, 3))
                data = _cached(key, lambda: _slim(service.point(latitude, longitude, True), "forecast"))
                chart = data["chart"]
        except HTTPException:
            raise
        except KeyError as e:
            raise HTTPException(404, str(e)) from None
        except ValueError as e:
            raise HTTPException(422, str(e)) from None
        except Exception:
            raise HTTPException(503, "The forecast is unavailable right now. Please try again shortly.") from None
        result = build(chart)
        if not result["timeline"]:
            raise HTTPException(503, "No forecast hours are available for this place right now.")
        return {"place": place, **result}

    return router