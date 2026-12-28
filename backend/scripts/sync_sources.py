"""Collect all imported OpenAQ feeds; retain CPCB retries and verified reconstruction separately."""

import argparse
import hashlib
import json
import os
import time
import urllib.parse
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

from dotenv import dotenv_values

from reconcile_sources import connect, initialize, document, resolve, calculate_selected
from reconcile_cpcb import BACKEND, VALIDATION_SCOPES, scope_report
from build_cpcb_hourly import (
    fetch_quarters,
    build_hour,
    finalize,
    find_or_insert,
    QUARTER,
    HOUR,
)
from clients.openaq import Client
from clients.http import request_json
from helpers.serialization import digest, encoded
from app.services.collection_health import collection_result, read_report, write_report


class RecordingClient(Client):
    def __init__(self, key):
        super().__init__(key)
        self.captured = []

    def get(self, path, parameters=None):
        payload, checksum = super().get(path, parameters)
        self.captured.append((path, parameters, payload, checksum))
        return payload, checksum


def now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def attempt(cursor, source, sensor, start, status, latest, details):
    cursor.execute(
        "INSERT INTO source_poll_attempts(source_code,upstream_sensor_id,attempted_at_utc,completed_at_utc,status,latest_observed_at_utc,details) VALUES(%s,%s,%s,%s,%s,%s,%s)",
        (source, sensor, start, now(), status, latest, encoded(details)),
    )


def poll_cpcb(connection, env):
    started = now()
    records = 0
    seen = set()
    offset = 0
    if not env.get("CPCB_API_KEY") or not env.get("CPCB_RESOURCE_ID"):
        with connection.cursor() as c:
            attempt(c, "cpcb_datagov", None, started, "missing_credentials", None, {})
        connection.commit()
        return {"status": "missing_credentials"}
    while True:
        payload, body, error = request_json(
            "https://api.data.gov.in/resource/"
            + urllib.parse.quote(env["CPCB_RESOURCE_ID"], safe=""),
            {
                "api-key": env["CPCB_API_KEY"],
                "format": "json",
                "filters[city]": "Mumbai",
                "limit": 1000,
                "offset": offset,
            },
        )
        if error:
            with connection.cursor() as c:
                attempt(c, "cpcb_datagov", None, started, "failed", None, error)
            connection.commit()
            return {"status": "failed", **error}
        rows = payload.get("records") if isinstance(payload, dict) else None
        if (
            not isinstance(rows, list)
            or not rows
            or env["CPCB_API_KEY"].encode() in body
        ):
            with connection.cursor() as c:
                attempt(
                    c,
                    "cpcb_datagov",
                    None,
                    started,
                    "invalid_response",
                    None,
                    {"offset": offset},
                )
            connection.commit()
            return {"status": "invalid_response"}
        checksum = hashlib.sha256(body).hexdigest()
        if checksum in seen:
            raise ValueError("Repeated CPCB pagination page")
        seen.add(checksum)
        with connection.cursor() as c:
            document(
                c,
                "cpcb_datagov",
                None,
                body,
                {
                    "offset": offset,
                    "city": "Mumbai",
                    "semantics": "Unverified provider summary/index fields; excluded from concentration selection",
                    "records": len(rows),
                },
            )
        connection.commit()
        records += len(rows)
        try:
            total = int(payload["total"])
        except (KeyError, TypeError, ValueError):
            total = None
        if total is not None and records >= total:
            break
        if len(rows) < 1000 and total is None:
            break
        offset += len(rows)
        if offset > 10000:
            raise ValueError("Unexpected CPCB pagination size")
        time.sleep(2)
    with connection.cursor() as c:
        attempt(
            c,
            "cpcb_datagov",
            None,
            started,
            "stored_semantics_pending",
            None,
            {
                "records": records,
                "pagination_complete": total is not None and records >= total,
                "excluded_from_concentrations": True,
            },
        )
    connection.commit()
    return {"status": "stored_semantics_pending", "records": records}


def verified_recipes():
    recipes = {}
    for scope in VALIDATION_SCOPES:
        path = scope_report(scope, "cpcb_reconciliation.json")
        if not path.exists():
            continue
        review = json.loads(path.read_bytes())
        for d in review["unit_decisions"]:
            if (
                d["status"] == "numeric_parity_for_complete_hours"
                and d["quarter_hour_grouping_offset_minutes"] == -15
                and d["factor_to_export_numeric_scale"]
                == (1000 if d["parameter"] == "nox" else 1)
            ):
                recipes[(d["location_id"], d["parameter"])] = {
                    "report_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                    "reference_scope": scope,
                }
    return recipes


def poll_openaq(connection, env, locations, recent_hours=None):
    if not env.get("OPENAQ_API_KEY"):
        with connection.cursor() as c:
            attempt(c, "openaq", None, now(), "missing_credentials", None, {})
        connection.commit()
        return {"status": "missing_credentials"}
    recipes = verified_recipes()
    client = RecordingClient(env["OPENAQ_API_KEY"])
    rows = []
    counts = {"inserted_quarters": 0, "unchanged_quarters": 0, "failed_feeds": 0}
    grouped = defaultdict(dict)
    finish = now().replace(minute=30, second=0, microsecond=0)
    if finish > now():
        finish -= HOUR
    # Last completed IST-aligned hour. Historical provider timestamp grouping is applied explicitly.
    with connection.cursor() as c:
        c.execute(
            "SELECT se.*,st.upstream_location_id FROM sensors se JOIN stations st ON st.id=se.station_id ORDER BY se.id"
        )
        sensors = c.fetchall()
    for sensor in sensors:
        key = (sensor["upstream_location_id"], sensor["parameter_name"])
        if key not in recipes or locations and key[0] not in locations:
            continue
        client.captured = []
        started = now()
        begin = finish - timedelta(hours=recent_hours or 72)
        with connection.cursor() as c:
            c.execute(
                "SELECT details FROM source_poll_attempts WHERE source_code='openaq' AND upstream_sensor_id=%s AND status='stored' ORDER BY id DESC LIMIT 1",
                (sensor["upstream_sensor_id"],),
            )
            previous = c.fetchone()
            if previous and recent_hours is None:
                prior = datetime.fromisoformat(
                    json.loads(previous["details"])["requested_end_utc"]
                )
                begin = min(begin, prior - timedelta(hours=72))
            end = min(finish, begin + timedelta(days=7))
            try:
                added, unchanged = fetch_quarters(
                    c, client, sensor, {"start": begin, "end": end}
                )
                c.execute(
                    "SELECT * FROM (SELECT q.*,ROW_NUMBER() OVER(PARTITION BY interval_start_utc,interval_end_utc ORDER BY revision DESC,id DESC) rn FROM quarter_hour_observations q WHERE sensor_id=%s AND interval_start_utc>=%s AND interval_end_utc<=%s) x WHERE rn=1 ORDER BY interval_start_utc",
                    (sensor["id"], begin - QUARTER, end),
                )
                qs = c.fetchall()
                quarters = {q["interval_start_utc"]: q for q in qs}
                for q in qs:
                    if digest(json.loads(q["raw_payload_text"])) != q["record_sha256"]:
                        raise ValueError("Source integrity mismatch")
                hours = [
                    build_hour(sensor, begin + i * HOUR, quarters, None)
                    for i in range(int((end - begin) / HOUR))
                ]
                latest = max(
                    (
                        q["interval_end_utc"]
                        for q in qs
                        if q["reported_value"] is not None
                        and q["reported_value"] >= 0
                        and q["has_flags"] == 0
                        and q["percent_complete"] == 100
                    ),
                    default=None,
                )
                age = (now() - latest).total_seconds() / 3600 if latest else None
                attempt(
                    c,
                    "openaq_recent" if recent_hours is not None else "openaq",
                    sensor["upstream_sensor_id"],
                    started,
                    "stored",
                    latest,
                    {
                        "requested_start_utc": begin.isoformat(),
                        "requested_end_utc": end.isoformat(),
                        "new_quarters": added,
                        "unchanged_quarters": unchanged,
                        "reading_age_hours": age,
                        "stale": age is None or age > 3,
                        "recipe": recipes[key],
                        "recipe_transferred_from_reference_dates": True,
                    },
                )
                connection.commit()
                counts["inserted_quarters"] += added
                counts["unchanged_quarters"] += unchanged
                rows.extend(hours)
                for hour in hours:
                    grouped[(sensor["station_id"], hour["interval_start_utc"])][
                        sensor["parameter_name"]
                    ] = hour
                print(
                    f"Stored {key[0]} {key[1]}: {added} new, {unchanged} unchanged quarters",
                    flush=True,
                )
            except Exception as error:
                connection.rollback()
                counts["failed_feeds"] += 1
                for path, params, payload, checksum in client.captured:
                    body = json.dumps(
                        payload,
                        sort_keys=True,
                        separators=(",", ":"),
                        ensure_ascii=True,
                    ).encode()
                    if env["OPENAQ_API_KEY"].encode() not in body:
                        document(
                            c,
                            "openaq_quarantine",
                            None,
                            body,
                            {
                                "endpoint": path,
                                "parameters": params,
                                "http_response_sha256": checksum,
                                "stored_hash_basis": "canonical_parsed_payload",
                                "reason": type(error).__name__,
                            },
                        )
                safe = (
                    str(error)
                    if isinstance(error, RuntimeError)
                    and str(error).startswith(
                        ("http_", "rate_limited", "request_failed")
                    )
                    else type(error).__name__
                )
                attempt(
                    c,
                    "openaq_recent" if recent_hours is not None else "openaq",
                    sensor["upstream_sensor_id"],
                    started,
                    "failed",
                    None,
                    {"error": safe},
                )
                connection.commit()
                if "rate_limited" in safe or safe in ("http_401", "http_403"):
                    break
    for pollutants in grouped.values():
        fine, coarse = pollutants.get("pm25"), pollutants.get("pm10")
        if (
            fine
            and coarse
            and fine["reconstructed_value"] is not None
            and coarse["reconstructed_value"] is not None
            and fine["reconstructed_value"] >= 0
            and coarse["reconstructed_value"] >= 0
            and fine["reconstructed_value"] > 1.05 * coarse["reconstructed_value"]
        ):
            fine["qc_flags"].append("pm_size_inconsistency")
            coarse["qc_flags"].append("pm_size_inconsistency")
    by_sensor = defaultdict(list)
    for row in rows:
        by_sensor[row["sensor_id"]].append(row)
    for series in by_sensor.values():
        finalize(series)
    if rows:
        definition = {
            "kind": "live_verified_hourly_v1",
            "input_sha256": digest(
                [
                    {
                        k: str(v) if isinstance(v, datetime) else v
                        for k, v in row.items()
                    }
                    for row in rows
                ]
            ),
            "recipe_basis": recipes_to_json(recipes),
            "code_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
            "status": "Measured source records using historically reconciled recipes; current-date reference parity is not established.",
        }
        with connection.cursor() as c:
            policy = find_or_insert(
                c,
                "normalization_policies",
                {"policy_sha256": digest(definition)},
                {"definition": encoded(definition)},
            )
            for row in rows:
                values = {
                    k: encoded(v) if k == "qc_flags" else v
                    for k, v in row.items()
                    if k != "inputs"
                }
                hour = find_or_insert(
                    c,
                    "cpcb_compatible_hourly",
                    {
                        "policy_id": policy,
                        "sensor_id": row["sensor_id"],
                        "interval_start_utc": row["interval_start_utc"],
                    },
                    {
                        k: v
                        for k, v in values.items()
                        if k not in ("sensor_id", "interval_start_utc")
                    },
                )
                for q in row["inputs"]:
                    c.execute(
                        "INSERT IGNORE INTO cpcb_hourly_inputs(hourly_id,quarter_id) VALUES(%s,%s)",
                        (hour, q),
                    )
        connection.commit()
        counts["live_policy_id"] = policy
        counts["hourly_rows"] = len(rows)
    return counts


def recipes_to_json(recipes):
    return {str(k): v for k, v in recipes.items()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--watch", action="store_true")
    parser.add_argument(
        "--wait-for-lock",
        action="store_true",
        help="Wait for the current data import to release its lease",
    )
    parser.add_argument("--poll-minutes", type=int, default=240)
    parser.add_argument("--poll-offset-minutes", type=int, default=10)
    parser.add_argument(
        "--locations",
        help="Comma-separated imported OpenAQ location IDs; default verified Mumbai station registry",
    )
    parser.add_argument('--recent-hours',type=int,help='Refresh a recent 1-72 hour window without advancing historical catch-up checkpoints')
    args = parser.parse_args()
    if args.recent_hours is not None and not 1<=args.recent_hours<=72:
        raise ValueError('Recent refresh must cover 1-72 hours')
    if args.poll_minutes < 15:
        raise ValueError("Polling interval must be at least 15 minutes")
    if not 0 <= args.poll_offset_minutes < args.poll_minutes:
        raise ValueError("Invalid polling offset")
    locations = {int(x) for x in args.locations.split(",")} if args.locations else None
    env = dotenv_values(BACKEND / ".env")
    with connect() as lock:
        with lock.cursor() as c:
            initialize(c)
            lock.commit()
            while True:
                c.execute(
                    "SELECT GET_LOCK('shwas_v2_source_sync',%s) locked",
                    (10 if args.wait_for_lock else 0,),
                )
                if c.fetchone()["locked"] == 1:
                    break
                if not args.wait_for_lock:
                    raise SystemExit("A source-sync worker is already running")
        lock.commit()  # Release registry row locks; the connection-scoped worker lease remains held.
        status_path = BACKEND / "reports/source_sync.json"
        previous = read_report(BACKEND)
        write_report(status_path,
                {
                    "worker_pid": os.getpid(),
                    "watch_mode": args.watch,
                    "primary_source": "openaq",
                    "phase": "collecting",
                    "started_at_utc": now().isoformat() + "Z",
                    "last_completed_at_utc": previous.get("completed_at_utc") or previous.get("last_completed_at_utc"),
                    "last_successful_at_utc": previous.get('last_successful_at_utc'),
                }
        )
        while True:
            with lock.cursor() as c:
                c.execute(
                    "SELECT IS_USED_LOCK('shwas_v2_source_sync')=CONNECTION_ID() owns_lock"
                )
                owns = c.fetchone()["owns_lock"]
            if not owns:
                raise RuntimeError("Lost source-sync lease")
            with connect() as connection:
                # OpenAQ is primary; a slow CPCB endpoint cannot delay its collection.
                from source_history import (
                    poll_native_hours,
                    rebuild_history,
                    completed_hour,
                    poll_provider_latest,
                )

                try:
                    provider_latest=poll_provider_latest(connection,env,locations)
                except Exception as error:
                    connection.rollback()
                    provider_latest={'status':'failed','error_type':type(error).__name__}
                native = poll_native_hours(connection, env, locations, recent_hours=args.recent_hours)
                try:
                    cpcb = poll_cpcb(connection, env)
                except Exception as error:
                    connection.rollback()
                    cpcb = {"status": "failed", "error_type": type(error).__name__}
                    with connection.cursor() as c:
                        attempt(c, "cpcb_datagov", None, now(), "failed", None, cpcb)
                    connection.commit()
                limited = any(
                    f["error"].startswith(("rate_limited", "http_401", "http_403"))
                    for f in native["failures"]
                )
                openaq = (
                    {"status": "skipped_after_primary_rate_or_auth_failure"}
                    if limited
                    else poll_openaq(connection, env, locations, recent_hours=args.recent_hours)
                )
                # Only recent hours are rebuilt each cycle; the September history stays immutable.
                history = rebuild_history(
                    connection,
                    start=completed_hour() - timedelta(hours=96),
                    locations=locations,
                    report_name="live_history.json",
                )
                try:
                    from collect_weather import collect_weather

                    with connection.cursor() as weather_cursor:
                        weather_cursor.execute(
                            "SELECT station_id,name,latitude,longitude FROM mumbai_station_catalog WHERE latitude IS NOT NULL AND longitude IS NOT NULL ORDER BY station_id"
                        )
                        weather_stations = weather_cursor.fetchall()
                    connection.commit()
                    weather_status = collect_weather(connection, weather_stations)
                except Exception as weather_error:
                    connection.rollback()
                    weather_status = {
                        "status": "unavailable",
                        "error_type": type(weather_error).__name__,
                    }

            outcome = collection_result(native, openaq)
            completed = now().isoformat() + 'Z'
            report = {
                "worker_pid": os.getpid(),
                "watch_mode": args.watch,
                "completed_at_utc": completed,
                "last_successful_at_utc": completed if outcome['status'] == 'ok' else previous.get('last_successful_at_utc'),
                "primary_source": "openaq",
                "phase": "waiting" if args.watch else "completed",
                "native_hourly_collection": native,
                "collection_result": outcome,
                "provider_latest_collection": provider_latest,
                "weather_collection": weather_status,
                "cpcb": cpcb,
                "verified_quarter_collection": openaq,
                "live_reconciliation": {
                    "stations": len(history["stations"]),
                    "totals": history["totals"],
                },
                "next_poll_minutes": args.poll_minutes if args.watch else None,
            }
            write_report(status_path, report)
            print(json.dumps(report), flush=True)
            previous = report
            if not args.watch:
                if outcome['status'] == 'failed':
                    raise SystemExit(1)
                break
            clock = time.time()
            period = args.poll_minutes * 60
            offset = args.poll_offset_minutes * 60
            next_tick = (int((clock - offset) // period) + 1) * period + offset
            while time.time() < next_tick:
                time.sleep(min(60, max(0.1, next_tick - time.time())))
                with lock.cursor() as c:
                    c.execute("SELECT 1")
                lock.commit()


if __name__ == "__main__":
    main()
