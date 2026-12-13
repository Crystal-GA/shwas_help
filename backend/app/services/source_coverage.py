"""Explain recent measured coverage without relaxing source quality policies."""

import math
import threading
import time
from collections import Counter
from app.database.connection import connect
from app.expanded import HOUR, POLS, clean, utcnow
from app.services.inference import load
from app.services.situation import analysis_anchor

_lock = threading.Lock()
_cache = (0, None)


def coverage_reason(raw, latest, now, mapped=True):
    if not mapped:
        return "no_verified_feed"
    if latest is not None and 0 <= (now - latest).total_seconds() <= 3 * 3600:
        return "current_selected_hour"
    if raw is None:
        return "no_recent_provider_hours"
    if (now - raw["interval_end_utc"]).total_seconds() > 3 * 3600:
        return "upstream_delay"
    if (
        not isinstance(raw.get("reported_value"), (int, float))
        or not math.isfinite(raw["reported_value"])
        or raw["reported_value"] < 0
        or raw.get("has_flags") is not False
        and raw.get("has_flags") != 0
        or raw.get("percent_complete") is None
        or not math.isfinite(raw["percent_complete"])
        or raw["percent_complete"] != 100
    ):
        return "incoming_partial_or_flagged"
    return "reconciliation_or_unit_review"


def recent_coverage():
    global _cache
    with _lock:
        if time.monotonic() - _cache[0] < 60:
            return _cache[1]
        d = load(history_start=utcnow() - 12 * HOUR, include_weather=False)
        anchor = analysis_anchor(d, d.spatial)
        with connect() as db:
            with db.cursor() as c:
                c.execute(
                    "SELECT se.id,se.station_id,se.parameter_name,se.upstream_sensor_id FROM sensors se JOIN mumbai_station_catalog m ON m.station_id=se.station_id ORDER BY se.id"
                )
                sensors = {
                    (r["station_id"], r["parameter_name"]): r for r in c.fetchall()
                }
                rows = []
                for sid, station in sorted(d.stations.items()):
                    fields = {}
                    for p in POLS:
                        sensor = sensors.get((sid, p))
                        raw = None
                        if sensor:
                            c.execute(
                                "SELECT interval_end_utc,reported_value,reported_unit,percent_complete,has_flags,retrieved_at_utc FROM raw_observations WHERE sensor_id=%s AND interval_end_utc>=%s AND interval_end_utc<=%s ORDER BY interval_end_utc DESC,revision DESC,id DESC LIMIT 1",
                                (
                                    sensor["id"],
                                    d.captured_at - 12 * HOUR,
                                    d.captured_at,
                                ),
                            )
                            raw = c.fetchone()
                        hist = d.hist.get((sid, p), {})
                        last = max(hist, default=None)
                        reason = coverage_reason(
                            raw, last, d.captured_at, sensor is not None
                        )
                        fields[p] = {
                            "reason": reason,
                            "latest_selected_hour_utc": last,
                            "selected_age_minutes": (
                                (d.captured_at - last).total_seconds() / 60
                                if last
                                else None
                            ),
                            "native_latest": raw,
                            "upstream_sensor_id": (
                                sensor["upstream_sensor_id"] if sensor else None
                            ),
                            "screen_has_three_consecutive_hours": all(
                                anchor - i * HOUR in hist for i in range(3)
                            ),
                            "missing_selected_hour_ends_utc": [
                                d.origin - i * HOUR
                                for i in range(6)
                                if d.origin - i * HOUR not in hist
                            ],
                        }
                    rows.append(
                        {
                            "station_id": sid,
                            "name": station["name"],
                            "spatial_verified": sid in d.spatial,
                            "parameters": fields,
                        }
                    )
        result = clean(
            {
                "checked_at_utc": d.captured_at,
                "screen_anchor_utc": anchor,
                "stations": rows,
                "summary": {
                    p: dict(Counter(s["parameters"][p]["reason"] for s in rows))
                    for p in POLS
                },
                "policy": "Native latest values retain provider units and completeness. Selected model hours may use a separately verified quarter-hour reconstruction. Native partial hours, unresolved units and provider delays are not filled or relabelled as complete measurements.",
            }
        )
        _cache = (time.monotonic(), result)
        return result
