"""History and comparison: "this week vs last year" and ward vs ward.
Reads AQI values the backend already stores (same tables as /api/v2/history)."""
import threading
import time
import math
from datetime import date, datetime, timedelta, timezone

from fastapi import APIRouter, HTTPException, Query

IST = timezone(timedelta(hours=5, minutes=30))
MIN_HOURS = 12
YEAR_SHIFT = timedelta(days=364)
MAX_WARDS = 4
CACHE_SECONDS = 300
EXCLUDED_CALCULATED_STATIONS = {36}


def ist_day(moment):
    moment = moment.replace(tzinfo=timezone.utc) if moment.tzinfo is None else moment
    return moment.astimezone(IST).date()


def period_days(end_day: date, days: int):
    return [end_day - timedelta(days=days - 1 - i) for i in range(days)]


def utc_bounds(days):
    start = datetime.combine(days[0], datetime.min.time(), tzinfo=IST).astimezone(timezone.utc)
    end = datetime.combine(days[-1] + timedelta(days=1), datetime.min.time(), tzinfo=IST).astimezone(timezone.utc)
    return start.replace(tzinfo=None), end.replace(tzinfo=None)


def merge_sources(calculated, official):
    merged = {t: v for t, v in calculated}
    merged.update({t: v for t, v in official})
    return merged


def station_daily(hourly, days):
    wanted = set(days)
    sums = {}
    for stamp, value in hourly.items():
        if not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(value) or value < 0:
            continue
        day = ist_day(stamp)
        if day in wanted:
            total, count = sums.get(day, (0.0, 0))
            sums[day] = (total + value, count + 1)
    return {d: {"aqi": total / n, "hours": n} for d, (total, n) in sums.items() if n >= MIN_HOURS}


def ward_series(per_station, days):
    out = []
    for day in days:
        values = [s[day]["aqi"] for s in per_station if day in s]
        out.append({"day": day.isoformat(), "aqi": round(sum(values) / len(values)) if values else None, "stations": len(values)})
    return out


def shift_series(series, delta):
    return [{**p, "day": (date.fromisoformat(p["day"]) + delta).isoformat()} for p in series]


def summarise(this, last):
    pairs = [(a["aqi"], b["aqi"]) for a, b in zip(this, last) if a["aqi"] is not None and b["aqi"] is not None]
    mine = [p["aqi"] for p in this if p["aqi"] is not None]
    theirs = [p["aqi"] for p in last if p["aqi"] is not None]
    mean = lambda xs: round(sum(xs) / len(xs)) if xs else None
    change = None
    if len(pairs) >= 3:
        base = sum(b for _, b in pairs) / len(pairs)
        change = round((sum(a for a, _ in pairs) / len(pairs) - base) / base * 100, 1) if base else None
    worst = max((p for p in this if p["aqi"] is not None), key=lambda p: p["aqi"], default=None)
    best = min((p for p in this if p["aqi"] is not None), key=lambda p: p["aqi"], default=None)
    return {"mean": mean(mine), "last_year_mean": mean(theirs), "days_with_data": len(mine), "last_year_days_with_data": len(theirs),
            "paired_days": len(pairs), "change_pct": change,
            "worst_day": worst and {"day": worst["day"], "aqi": worst["aqi"]},
            "best_day": best and {"day": best["day"], "aqi": best["aqi"]},
            "days_above_100": sum(v > 100 for v in mine), "days_above_200": sum(v > 200 for v in mine)}


def compare(station_loader, membership, names, codes, days, today):
    this_days = period_days(today, days)
    last_days = [d - YEAR_SHIFT for d in this_days]
    all_ids = sorted({sid for ids in membership.values() for sid in ids})
    start_a, end_a = utc_bounds(this_days)
    start_b, end_b = utc_bounds(last_days)
    now_data = station_loader(all_ids, start_a, end_a) if all_ids else {}
    then_data = station_loader(all_ids, start_b, end_b) if all_ids else {}
    daily_now = {sid: station_daily(now_data.get(sid, {}), this_days) for sid in all_ids}
    daily_then = {sid: station_daily(then_data.get(sid, {}), last_days) for sid in all_ids}

    def build(label_code, label_name, ids, note=None):
        this = ward_series([daily_now[i] for i in ids], this_days)
        last = shift_series(ward_series([daily_then[i] for i in ids], last_days), YEAR_SHIFT)
        summary = summarise(this, last) if ids else summarise([], [])
        return {"code": label_code, "name": label_name, "has_stations": bool(ids), "station_ids": ids,
                "this": this, "last_year": last, "summary": summary,
                "note": note or (None if ids else "No monitoring station sits inside this ward, so there is no history of its own to show.")}

    wards = [build(code, names.get(code), membership.get(code, [])) for code in codes]
    city = build("city", "All stations", all_ids, "Average of every monitoring station inside the ward boundaries that has data.")
    return {"days": days, "period": {"start": this_days[0].isoformat(), "end": this_days[-1].isoformat()},
            "last_year_period": {"start": last_days[0].isoformat(), "end": last_days[-1].isoformat()},
            "wards": wards, "city": city, "min_hours_per_day": MIN_HOURS,
            "method": ("Daily average of hourly AQI per station, in Indian Standard Time; days with fewer than "
                       f"{MIN_HOURS} hours are left out. A ward is the equal-weight average of the stations inside it. "
                       "Last year is the same days 364 days earlier so weekdays line up. Station networks have changed over time, "
                       "so a year-on-year difference can partly reflect which stations were reporting.")}


def load_station_hourly(ids, start, end):
    from app.database.connection import connect
    out = {i: {} for i in ids}
    if not ids:
        return out
    marks = ",".join(["%s"] * len(ids))
    with connect() as db:
        with db.cursor() as c:
            calc_ids = [i for i in ids if i not in EXCLUDED_CALCULATED_STATIONS]
            if calc_ids:
                m = ",".join(["%s"] * len(calc_ids))
                c.execute("SELECT a.station_id sid,a.issue_time_utc t,a.aqi v FROM calculated_station_aqi a "
                          f"WHERE a.station_id IN ({m}) AND a.status='calculated' AND a.aqi IS NOT NULL "
                          "AND a.issue_time_utc>=%s AND a.issue_time_utc<%s "
                          "AND a.run_id=(SELECT MAX(n.run_id) FROM calculated_station_aqi n WHERE n.station_id=a.station_id AND n.issue_time_utc=a.issue_time_utc)",
                          (*calc_ids, start, end))
                for r in c.fetchall():
                    out[r["sid"]][r["t"]] = float(r["v"])
            c.execute("SELECT station_id sid,interval_start_utc t,reported_value v FROM cpcb_export_values "
                      f"WHERE station_id IN ({marks}) AND value_kind='official_aqi' AND reported_value>=0 "
                      "AND interval_start_utc>=%s AND interval_start_utc<%s", (*ids, start, end))
            for r in c.fetchall():
                out[r["sid"]][r["t"]] = float(r["v"])
    return out


_cache = {}
_lock = threading.Lock()


def build_router(directory, stations_source, loader=load_station_hourly, clock=lambda: datetime.now(timezone.utc)):
    router = APIRouter(prefix="/api/v2/trends", tags=["trends"])

    @router.get("/compare")
    def compare_wards(wards: str = Query(min_length=1, max_length=120), days: int = Query(default=7)):
        if days not in (7, 14, 30):
            raise HTTPException(422, "Choose 7, 14 or 30 days.")
        codes = list(dict.fromkeys(c.strip() for c in wards.split(",") if c.strip()))
        if not 1 <= len(codes) <= MAX_WARDS:
            raise HTTPException(422, f"Choose between 1 and {MAX_WARDS} wards.")
        known = set(directory.codes())
        unknown = [c for c in codes if c not in known]
        if unknown:
            raise HTTPException(404, f"Unknown ward: {unknown[0]}")
        today = ist_day(clock())
        key = (tuple(codes), days, today)
        with _lock:
            hit = _cache.get(key)
            if hit and time.monotonic() - hit[0] < CACHE_SECONDS:
                return hit[1]
        try:
            membership = directory.membership(stations_source())
            result = compare(loader, membership, directory.names(), codes, days, today)
        except HTTPException:
            raise
        except Exception:
            import logging
            logging.getLogger("shwas.trends").exception("Trend comparison failed")
            raise HTTPException(503, "History is unavailable right now. Please try again shortly.") from None
        with _lock:
            _cache[key] = (time.monotonic(), result)
            if len(_cache) > 100:
                _cache.clear()
        return result

    return router
