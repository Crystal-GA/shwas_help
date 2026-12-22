"""Retained measured-change screening and model outlooks, not causal attribution."""

import hashlib
import json
import logging
import math
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from app.database.connection import connect
from app.expanded import HOUR, clean, utcnow
from app.services.inference import load
from app.services.map_data import boundary_features, contains
from app.services.operations_planner import date

POLICY = "measured_change_v2"
# Development screening rules, not CPCB health thresholds or source diagnoses.
RISE = {"pm25": 10.0, "pm10": 20.0}


def dt(value):
    return date(value).replace(tzinfo=None)


def measured_change(history, end, parameter):
    times = [end - i * HOUR for i in (2, 1, 0)]
    values = [history.get(t) for t in times]
    valid = lambda v: isinstance(v, (int, float)) and math.isfinite(v) and v >= 0
    evidence = {
        "parameter": parameter,
        "unit": "ug/m3",
        "start_utc": times[0],
        "end_utc": end,
        "samples": [
            {"time_utc": t, "value": v if valid(v) else None}
            for t, v in zip(times, values)
        ],
    }
    if not all(valid(v) for v in values):
        return {**evidence, "status": "insufficient_history"}
    change = values[-1] - values[0]
    rising = (
        values[0] < values[1] < values[2]
        and change >= RISE[parameter]
        and change >= 0.2 * max(values[0], 5)
    )
    return {
        **evidence,
        "status": "rising" if rising else "not_rising",
        "change": change,
        "relative_change_percent": 100 * change / values[0] if values[0] > 0 else None,
    }


def extent(rows, total):
    valid = [r for r in rows if r["status"] in ("rising", "not_rising")]
    rising = [r for r in valid if r["status"] == "rising"]
    fraction = len(rising) / len(valid) if valid else None
    coverage = len(valid) / total if total else 0
    wards = {r["ward"] for r in rising if r.get("ward")}
    enough = len(valid) >= 8 and coverage >= 0.5
    label = (
        "widespread_signal"
        if enough and fraction >= 0.6 and len(wards) >= 3
        else (
            "localised_signal"
            if enough and rising and fraction <= 0.25
            else (
                "extent_uncertain"
                if rising
                else "no_sustained_rise_detected" if enough else "insufficient_coverage"
            )
        )
    )
    return {
        "classification": label,
        "reporting_stations": len(valid),
        "eligible_stations": total,
        "rising_stations": len(rising),
        "coverage_fraction": coverage,
        "rising_fraction": fraction,
        "affected_wards": sorted(wards),
        "not_causal": True,
    }


def outlook(response, now, current_aqi):
    if (
        not response
        or not response.get("issued_at_utc")
        or not timedelta(0) <= now - dt(response["issued_at_utc"]) <= 3 * HOUR
    ):
        return {
            "status": "unavailable",
            "peak": None,
            "improvement": None,
            "available_hours": 0,
        }
    rows = []
    for r in response.get("chart", []):
        t = dt(r["target_time_utc"])
        v = (r.get("aqi") or {}).get("aqi")
        if (
            now < t <= now + 24 * HOUR
            and isinstance(v, (int, float))
            and math.isfinite(v)
            and v >= 0
        ):
            rows.append({"target_time_utc": t, "aqi": v, "range": r.get("aqi_range")})
    rows = sorted(
        {r["target_time_utc"]: r for r in rows}.values(),
        key=lambda r: r["target_time_utc"],
    )
    peak = max(rows, key=lambda r: r["aqi"]) if rows else None
    improvement = None
    if isinstance(current_aqi, (int, float)) and math.isfinite(current_aqi):
        for i in range(len(rows) - 2):
            window = rows[i : i + 3]
            if (
                all(r["aqi"] <= current_aqi - 10 for r in window)
                and window[-1]["target_time_utc"] - window[0]["target_time_utc"]
                == 2 * HOUR
            ):
                improvement = window[0]
                break
    return {
        "status": (
            "available" if len(rows) == 24 else "partial" if rows else "unavailable"
        ),
        "available_hours": len(rows),
        "peak": peak,
        "improvement": improvement,
        "issued_at_utc": response["issued_at_utc"],
        "output_sha256": response.get("output_sha256"),
        "model_sha256": response.get("model_sha256"),
        "policy": "Peak refers only to available future hours. Improvement means three consecutive forecast hours at least 10 AQI below the current value; it does not mean safe air or verified recovery. AQI ranges are experimental screening ranges, not calibrated joint confidence limits.",
    }


def analysis_anchor(data, eligible):
    # Align the whole comparison to one measured hour. Prefer useful recent
    # coverage over an empty current hour while preserving the actual timestamp.
    choices = [
        data.origin - i * HOUR
        for i in range(3)
        if data.captured_at - (data.origin - i * HOUR) <= 3 * HOUR
    ]

    def coverage(t):
        return sum(
            all(t - i * HOUR in data.hist.get((s, p), {}) for i in range(3))
            for s in eligible
            for p in RISE
        )

    return max(choices, key=lambda t: (coverage(t), t), default=data.origin)


def build(data, service, forecasts, boundaries):
    rows = []
    stations = []
    eligible = [s for s in data.stations if s in data.coords and s in data.spatial]
    anchor = analysis_anchor(data, eligible)
    evidence_index = {
        (r["station_id"], r["parameter_name"], r["interval_end_utc"]): r
        for r in data.source_rows
    }
    for sid in eligible:
        s = data.stations[sid]
        lat, lon = data.coords[sid]
        ward = next(
            (f["properties"]["name"] for f in boundaries if contains(f, lon, lat)), None
        )
        signals = [
            {
                **measured_change(data.hist.get((sid, p), {}), anchor, p),
                "station_id": sid,
                "ward": ward,
            }
            for p in RISE
        ]
        for signal in signals:
            for sample in signal["samples"]:
                record = evidence_index.get(
                    (sid, signal["parameter"], sample["time_utc"])
                )
                if record:
                    sample.update(
                        reconciled_record_id=record["id"],
                        record_sha256=record["content_sha256"],
                        source=record["selected_source"],
                    )
        rows.extend(signals)
        current = service.observed_aqi(data, sid, data.origin)
        latest = max(
            (t for p in RISE for t in data.hist.get((sid, p), {}) if t <= data.origin),
            default=None,
        )
        forecast = forecasts.get(sid, {})
        risk = [r for r in signals if r["status"] == "rising"]
        stations.append(
            {
                "station_id": sid,
                "name": s["name"],
                "ward": ward,
                "latitude": lat,
                "longitude": lon,
                "current_aqi": current,
                "latest_measured_at_utc": latest,
                "signals": signals,
                "outlook": outlook(forecast, data.captured_at, current.get("aqi")),
                "attention": (
                    "sustained_rise"
                    if risk
                    else (
                        "elevated_aqi"
                        if current.get("aqi") is not None and current["aqi"] > 200
                        else "monitor"
                    )
                ),
                "public_action": "Review the next available forecast hours when planning outdoor activities.",
                "government_action": (
                    "Compare nearby monitors and check road/construction inspection logs. A rise does not establish a pollution source or justify automatic spraying."
                    if risk
                    else "Continue monitoring; use confirmed field records before scheduling treatment."
                ),
            }
        )
    scopes = {
        p: extent([r for r in rows if r["parameter"] == p], len(eligible)) for p in RISE
    }
    stations.sort(
        key=lambda s: (
            s["attention"] == "sustained_rise",
            s["current_aqi"].get("aqi") or 0,
        ),
        reverse=True,
    )
    return {
        "policy_version": POLICY,
        "observed_through_utc": anchor,
        "evaluated_at_utc": data.captured_at,
        "latest_measured_at_utc": max(
            (
                s["latest_measured_at_utc"]
                for s in stations
                if s["latest_measured_at_utc"]
            ),
            default=None,
        ),
        "input_sha256": data.sha,
        "scope": scopes,
        "stations": stations,
        "rules": {
            "analysis_anchor_policy": "Highest shared three-hour coverage within the last three hours; latest hour breaks ties. All stations compared at the same anchor.",
            "consecutive_measured_hours": 3,
            "minimum_relative_rise": 0.2,
            "minimum_absolute_rise_ug_m3": RISE,
            "widespread_minimum_stations": 8,
            "widespread_minimum_coverage": 0.5,
            "widespread_rising_fraction": 0.6,
            "widespread_minimum_wards": 3,
        },
        "policy": "Screening signals from QC-selected hourly concentrations, separately from rolling-window AQI. Spatial extent describes reporting monitors, not the entire population. Missing observations never end an episode or imply clean air. Dispatch requires confirmed operating records and officer approval.",
    }


def initialize():
    text = (
        Path(__file__).resolve().parents[2] / "sql/018_situation_awareness.sql"
    ).read_text(encoding="utf-8-sig")
    with connect() as db:
        with db.cursor() as c:
            for statement in text.split(";"):
                if statement.strip():
                    c.execute(statement)
        db.commit()


def cached_forecasts(model_sha):
    with connect() as db:
        with db.cursor() as c:
            c.execute(
                "SELECT e.sha256,e.payload_text FROM expanded_outputs e JOIN (SELECT query_key,MAX(issued_at_utc) issued FROM expanded_outputs WHERE kind='station' AND model_sha256=%s AND issued_at_utc>=UTC_TIMESTAMP()-INTERVAL 3 HOUR GROUP BY query_key) latest ON e.query_key=latest.query_key AND e.issued_at_utc=latest.issued WHERE e.kind='station' AND e.model_sha256=%s",
                (model_sha, model_sha),
            )
            rows = c.fetchall()
    result = {}
    shas = []
    for row in rows:
        p = json.loads(row["payload_text"])
        p["output_sha256"] = row["sha256"]
        result[p["station_id"]] = p
        shas.append(row["sha256"])
    return result, sorted(shas)


def persist(report):
    body = clean(report)
    encoded = json.dumps(body, sort_keys=True, allow_nan=False)
    sha = hashlib.sha256(encoded.encode()).hexdigest()
    with connect() as db:
        with db.cursor() as c:
            c.execute("SELECT GET_LOCK('shwas_v2_situation',0) acquired")
            if c.fetchone()["acquired"] != 1:
                return
            try:
                c.execute(
                    "INSERT IGNORE INTO situation_runs VALUES(%s,%s,%s,%s,%s)",
                    (
                        sha,
                        dt(body["observed_through_utc"]),
                        dt(body["evaluated_at_utc"]),
                        POLICY,
                        encoded,
                    ),
                )
                c.execute(
                    "SELECT * FROM pollution_episodes WHERE ended_at_utc IS NULL FOR UPDATE"
                )
                active = {
                    (r["station_id"], r["parameter_name"]): r for r in c.fetchall()
                }
                for station in body["stations"]:
                    for signal in station["signals"]:
                        key = (station["station_id"], signal["parameter"])
                        old = active.get(key)
                        end = dt(signal["end_utc"])
                        if old and end < old["last_observed_at_utc"]:
                            continue
                        if signal["status"] == "rising":
                            if old:
                                c.execute(
                                    "UPDATE pollution_episodes SET last_observed_at_utc=%s,status='active',evidence=%s WHERE id=%s",
                                    (end, json.dumps(signal), old["id"]),
                                )
                            else:
                                c.execute(
                                    "INSERT IGNORE INTO pollution_episodes(station_id,parameter_name,started_at_utc,last_observed_at_utc,status,evidence) VALUES(%s,%s,%s,%s,'active',%s)",
                                    (
                                        key[0],
                                        key[1],
                                        dt(signal["start_utc"]),
                                        end,
                                        json.dumps(signal),
                                    ),
                                )
                        elif old and signal["status"] == "insufficient_history":
                            c.execute(
                                "UPDATE pollution_episodes SET status='data_gap' WHERE id=%s",
                                (old["id"],),
                            )
                        elif old and end > old["last_observed_at_utc"]:
                            c.execute(
                                "UPDATE pollution_episodes SET ended_at_utc=%s,last_observed_at_utc=%s,status='ended',evidence=%s WHERE id=%s",
                                (end, end, json.dumps(signal), old["id"]),
                            )
                db.commit()
            finally:
                c.execute("SELECT RELEASE_LOCK('shwas_v2_situation')")
    return sha


class SituationMonitor:
    def __init__(self, service):
        self.service = service
        self.stop_event = threading.Event()
        self.thread = None
        self.error = None
        self.last_checked = None

    def start(self, initialize_schema=True):
        if initialize_schema:
            initialize()
        if self.thread and self.thread.is_alive():
            return
        self.thread = threading.Thread(
            target=self.loop, daemon=True, name="shwas-situation"
        )
        self.thread.start()

    def loop(self):
        last = None
        while not self.stop_event.is_set():
            try:
                self.service.artifact()
                d = load(history_start=utcnow() - 30 * HOUR, include_weather=False)
                fc, shas = cached_forecasts(self.service.model_sha)
                key = (d.origin, d.sha, tuple(shas))
                if key != last:
                    persist(
                        build(
                            d, self.service, fc, boundary_features(self.service.backend)
                        )
                    )
                    last = key
                self.error = None
                self.last_checked = utcnow()
            except Exception as e:
                self.error = type(e).__name__
                logging.exception("Situation monitoring cycle unavailable")
            self.stop_event.wait(60)

    def stop(self):
        self.stop_event.set()
        if self.thread:
            self.thread.join(timeout=3)

    def latest(self):
        with connect() as db:
            with db.cursor() as c:
                c.execute(
                    "SELECT payload FROM situation_runs ORDER BY evaluated_at_utc DESC LIMIT 1"
                )
                row = c.fetchone()
                c.execute(
                    "SELECT * FROM pollution_episodes WHERE ended_at_utc IS NULL ORDER BY last_observed_at_utc DESC LIMIT 100"
                )
                episodes = c.fetchall()
        report = (
            json.loads(row["payload"])
            if row and isinstance(row["payload"], str)
            else row["payload"] if row else None
        )
        latest = report.get("latest_measured_at_utc") if report else None
        age = (utcnow() - dt(latest)).total_seconds() / 3600 if latest else None
        return clean(
            {
                "status": (
                    "unavailable"
                    if not report or age is None
                    else "stale" if age > 3 else "available"
                ),
                "worker_running": bool(self.thread and self.thread.is_alive()),
                "last_error": self.error,
                "last_checked_at_utc": self.last_checked,
                "observation_age_hours": age,
                "report": report,
                "active_episodes": episodes,
                "runs_only_while_backend_running": True,
            }
        )
