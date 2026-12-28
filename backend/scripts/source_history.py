"""Collect all imported OpenAQ pollutant feeds and build explicit, source-native hourly grids."""

import argparse
import hashlib
import json
import math
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

from dotenv import dotenv_values
from clients.openaq import Client
from build_cpcb_hourly import find_or_insert
from helpers.serialization import digest, encoded, utc
from normalize_observations import START, HOUR, build_slot, flag_series, finalize
from reconcile_sources import BACKEND, connect, initialize, document


def now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def poll_provider_latest(connection, env, locations=None):
    from app.services.provider_latest import initialize as init_latest, validate_reading
    from app.expanded import km
    init_latest()
    client=Client(env['OPENAQ_API_KEY'])
    with connection.cursor() as c:
        c.execute('SELECT * FROM mumbai_station_catalog WHERE latitude IS NOT NULL AND longitude IS NOT NULL ORDER BY station_id')
        stations=c.fetchall()
        c.execute('SELECT station_id,name FROM mumbai_station_catalog WHERE latitude IS NULL OR longitude IS NULL')
        unresolved=c.fetchall()
    metadata=[]
    page=1
    while True:
        payload,http_sha=client.get('locations',{'bbox':'72.75,18.85,73.02,19.32','limit':1000,'page':page})
        metadata.extend(payload['results'])
        with connection.cursor() as c:
            document(c,'openaq_live_metadata',None,encoded(payload).encode(),{'endpoint':'locations','page':page,'http_sha256':http_sha})
        connection.commit()
        found=payload.get('meta',{}).get('found')
        if isinstance(found,int) and len(metadata)>=found:break
        if len(payload['results'])<1000:break
        page+=1
        if page>10:raise ValueError('Unexpected discovery pagination')
    meta={r['id']:r for r in metadata}
    report=[]
    for station in stations:
        loc=station['upstream_location_id']
        if locations and loc not in locations:continue
        r=meta.get(loc)
        if not r or r.get('provider',{}).get('name')!='CPCB' or not r.get('isMonitor'):
            report.append(dict(station_id=station['station_id'],status='metadata_not_verified'));continue
        coord=r.get('coordinates') or {}
        if r['name']!=station['name'] or km((station['latitude'],station['longitude']),(coord.get('latitude',0),coord.get('longitude',0)))>.2:
            report.append(dict(station_id=station['station_id'],status='identity_or_coordinate_changed'));continue
        try:
            payload,http_sha=client.get(f'locations/{loc}/latest',{'limit':1000})
            if payload.get('meta',{}).get('found',len(payload['results']))>len(payload['results']):
                raise ValueError('Incomplete latest pagination')
            retrieved=now();sensors={s['id']:s for s in r['sensors']}
            values=[];rejected=0
            for raw in payload['results']:
                try:
                    p,value,unit,observed=validate_reading(raw,sensors,loc,retrieved)
                    values.append((station['station_id'],loc,raw['sensorsId'],p,value,unit,observed,retrieved))
                except (ValueError,KeyError,TypeError):rejected+=1
            with connection.cursor() as c:
                receipt=document(c,'openaq_latest',None,encoded(payload).encode(),{'endpoint':f'locations/{loc}/latest','station_id':station['station_id'],'http_sha256':http_sha,'purpose':'native source display, never automatic model truth'})
                if values:c.executemany('INSERT IGNORE INTO provider_latest_readings(station_id,upstream_location_id,upstream_sensor_id,parameter_name,reported_value,reported_unit,observed_at_utc,retrieved_at_utc,document_id) VALUES('+','.join(['%s']*9)+')',[(*v,receipt) for v in values])
                c.execute('UPDATE stations SET location_last_utc=%s,retrieved_at_utc=%s WHERE id=%s',(utc(r['datetimeLast']['utc']),retrieved,station['station_id']))
            connection.commit()
            report.append(dict(station_id=station['station_id'],station=station['name'],status='stored',readings=len(values),rejected=rejected))
            print('Provider snapshots '+station['name']+': '+str(len(values)),flush=True)
        except Exception as error:
            connection.rollback();report.append(dict(station_id=station['station_id'],status='failed',error_type=type(error).__name__))
    return dict(stations=report,mapped_stations=len(stations),unresolved_live_mappings=unresolved,policy='Latest snapshots are display evidence, not complete hourly truth. Location freshness does not imply every pollutant is current. Unresolved stations are not silently linked by neighbourhood or guessed coordinates.')


def completed_hour(at=None):
    at = at or now()
    edge = at.replace(minute=30, second=0, microsecond=0)
    return edge if edge <= at else edge - HOUR


def validate_hour(sensor, raw):
    parameter = raw.get("parameter") or {}
    if (
        parameter.get("id") != sensor["parameter_id"]
        or parameter.get("name") != sensor["parameter_name"]
        or parameter.get("units") != sensor["original_unit"]
    ):
        raise ValueError("parameter_or_unit_changed")
    period = raw["period"]
    a, b = utc(period["datetimeFrom"]["utc"]), utc(period["datetimeTo"]["utc"])
    if (
        b - a != HOUR
        or period.get("interval") != "01:00:00"
        or (a - START).total_seconds() % 3600
    ):
        raise ValueError("unsupported_hour_alignment")
    value = raw.get("value")
    if value is not None and (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
    ):
        raise ValueError("invalid_source_number")
    return a, b


def station_sensors(cursor, locations=None):
    cursor.execute(
        "SELECT se.*, st.upstream_location_id, st.name station_name, st.provider_name, st.is_monitor, st.latitude, st.longitude FROM sensors se JOIN stations st ON st.id=se.station_id JOIN sources so ON so.id=se.source_id WHERE so.code='openaq' AND EXISTS (SELECT 1 FROM station_source_identifiers m WHERE m.station_id=st.id AND m.source_code='cpcb_export') ORDER BY st.id,se.id"
    )
    sensors = [
        s
        for s in cursor.fetchall()
        if not locations or s["upstream_location_id"] in locations
    ]
    for s in sensors:
        if (
            s["provider_name"] != "CPCB"
            or s["is_monitor"] != 1
            or not 18.5 <= s["latitude"] <= 20
            or not 72.5 <= s["longitude"] <= 73.6
        ):
            raise ValueError("Unexpected station geography or provider")
    if any(
        n != 1
        for n in Counter(
            (s["station_id"], s["parameter_name"]) for s in sensors
        ).values()
    ):
        raise ValueError("Overlapping pollutant feeds require explicit reconciliation")
    return sensors


def save_hour(cursor, sensor, batch, raw, retrieved, begin, end):
    a, b = validate_hour(sensor, raw)
    checksum = digest(raw)
    cursor.execute(
        "SELECT record_sha256,revision FROM raw_observations WHERE sensor_id=%s AND interval_start_utc=%s AND interval_end_utc=%s FOR UPDATE",
        (sensor["id"], a, b),
    )
    previous = cursor.fetchall()
    if any(r["record_sha256"] == checksum for r in previous):
        cursor.execute(
            "UPDATE raw_observations SET raw_payload_text=%s WHERE sensor_id=%s AND interval_start_utc=%s AND interval_end_utc=%s AND record_sha256=%s AND raw_payload_text IS NULL",
            (encoded(raw), sensor["id"], a, b, checksum),
        )
        return False
    coverage, info = raw.get("coverage") or {}, raw.get("flagInfo") or {}
    flags = []
    if a < begin or b > end:
        flags.append("outside_or_overlapping_requested_boundary")
    if raw.get("value") is None:
        flags.append("missing_reported_value")
    elif raw["value"] < 0:
        flags.append("negative_reported_value")
    elif sensor["parameter_name"] in ("pm25", "pm10") and raw["value"] > 1000:
        flags.append("above_1000_extreme")
    if info.get("hasFlags"):
        flags.append("provider_flagged")
    pc = coverage.get("percentComplete")
    if pc is not None and (not math.isfinite(pc) or not 0 <= pc <= 100):
        flags.append("invalid_completeness")
    elif pc is not None and pc < 100:
        flags.append("partial_hour")
    values = dict(
        source_id=sensor["source_id"],
        sensor_id=sensor["id"],
        batch_id=batch,
        interval_start_utc=a,
        interval_end_utc=b,
        averaging_period_seconds=3600,
        reported_value=raw.get("value"),
        reported_unit=raw["parameter"]["units"],
        percent_complete=pc,
        has_flags=info.get("hasFlags"),
        provider_period=encoded(raw.get("period")),
        provider_coverage=encoded(raw.get("coverage")),
        provider_summary=encoded(raw.get("summary")),
        provider_flag_info=encoded(raw.get("flagInfo")),
        raw_payload=encoded(raw),
        raw_payload_text=encoded(raw),
        qc_flags=encoded(flags),
        revision=max((r["revision"] for r in previous), default=0) + 1,
        record_sha256=checksum,
        retrieved_at_utc=retrieved,
    )
    cursor.execute(
        "INSERT INTO raw_observations ("
        + ",".join(values)
        + ") VALUES ("
        + ",".join(["%s"] * len(values))
        + ")",
        tuple(values.values()),
    )
    return True


def native_request_window(checkpoint, finish, recent_hours=None):
    if recent_hours is not None:
        if not 1 <= recent_hours <= 72: raise ValueError('Recent refresh must cover 1-72 hours')
        return max(START,finish-timedelta(hours=recent_hours)),finish
    begin=max(START,min(checkpoint or START,finish)-timedelta(hours=72))
    return begin,min(finish,begin+timedelta(days=31))


def poll_native_hours(connection, env, locations=None, client=None, recent_hours=None):
    # Native hourly aggregation is kept separate from CPCB-compatible quarter-hour recipes.
    client = client or Client(env["OPENAQ_API_KEY"])
    from sync_sources import attempt

    with connection.cursor() as c:
        sensors = station_sensors(c, locations)
    finish = completed_hour()
    source_code='openaq_hours_recent' if recent_hours is not None else 'openaq_hours'
    counts = Counter()
    failures = []
    latest_observed = None
    for index, sensor in enumerate(sensors, 1):
        started = now()
        captured = []
        with connection.cursor() as c:
            c.execute(
                "SELECT MAX(interval_end_utc) last FROM raw_observations WHERE sensor_id=%s",
                (sensor["id"],),
            )
            last = c.fetchone()["last"]
            # Existing September-November history is reused. Overlap catches recent revisions.
            # For long outages, completed request checkpoints advance independently of last measurement.
            c.execute(
                "SELECT details FROM source_poll_attempts WHERE source_code='openaq_hours' AND upstream_sensor_id=%s AND status='stored' ORDER BY id DESC LIMIT 1",
                (sensor["upstream_sensor_id"],),
            )
            previous = c.fetchone()
            checkpoint = (
                datetime.fromisoformat(
                    json.loads(previous["details"])["requested_end_utc"]
                )
                if previous
                else last
            )
            # Request completion is not observation completeness: upstream data
            # and corrections can arrive later inside an already requested hour.
            begin,end=native_request_window(checkpoint,finish,recent_hours)
            if begin >= end:
                continue
            added = unchanged = 0
            seen = set()
            page = 1
            try:
                while True:
                    params = {
                        "datetime_from": begin.isoformat() + "Z",
                        "datetime_to": end.isoformat() + "Z",
                        "limit": 1000,
                        "page": page,
                    }
                    payload, checksum = client.get(
                        f"sensors/{sensor['upstream_sensor_id']}/hours", params
                    )
                    received = now()
                    captured.append((params, payload, checksum))
                    records = payload["results"]
                    limit = payload.get("meta", {}).get("limit")
                    if not isinstance(limit, int) or not 0 < limit <= 1000:
                        raise ValueError("invalid_pagination_limit")
                    request = {
                        "pipeline": "native_hours_recent_v1" if recent_hours is not None else "native_hours_live_v1",
                        "sensor_id": sensor["upstream_sensor_id"],
                        **params,
                        "hash_basis": "original_http_response_bytes",
                    }
                    batch = find_or_insert(
                        c,
                        "ingestion_batches",
                        {
                            "source_id": sensor["source_id"],
                            "request_sha256": digest(request),
                            "response_sha256": checksum,
                        },
                        {
                            "endpoint_path": f"/v3/sensors/{sensor['upstream_sensor_id']}/hours",
                            "request_parameters": encoded(request),
                            "retrieved_at_utc": received,
                            "requested_start_utc": begin,
                            "requested_end_utc": end,
                            "row_count": len(records),
                            "artifact_path": None,
                        },
                    )
                    for raw in records:
                        a, b = validate_hour(sensor, raw)
                        if (a, b) in seen:
                            raise ValueError("duplicate_or_repeated_page")
                        seen.add((a, b))
                        if save_hour(c, sensor, batch, raw, received, begin, end):
                            added += 1
                        else:
                            unchanged += 1
                    if len(records) < limit:
                        break
                    page += 1
                    if page > 5:
                        raise ValueError("unexpected_pagination_size")
                c.execute(
                    "SELECT MAX(interval_end_utc) latest FROM raw_observations WHERE sensor_id=%s AND reported_value>=0 AND has_flags=0 AND percent_complete=100 AND interval_end_utc<=%s",
                    (sensor["id"], finish),
                )
                latest = c.fetchone()["latest"]
                if latest is not None:
                    latest_observed = max(latest_observed, latest) if latest_observed is not None else latest
                details = {
                    "endpoint": "hours",
                    "requested_start_utc": begin.isoformat(),
                    "requested_end_utc": end.isoformat(),
                    "new_hours": added,
                    "unchanged_hours": unchanged,
                    "source_unit": sensor["original_unit"],
                    "native_semantics": "OpenAQ hourly mean; not CPCB quarter-hour grouping",
                    "catchup_pending": end < finish,
                    "pages": page,
                }
                attempt(
                    c,
                    source_code,
                    sensor["upstream_sensor_id"],
                    started,
                    "stored",
                    latest,
                    details,
                )
                connection.commit()
                counts.update(
                    new_hours=added,
                    unchanged_hours=unchanged,
                    successful_feeds=1,
                    catchup_pending=int(end < finish),
                    fresh_feeds=int(latest is not None and 0 <= (received-latest).total_seconds() <= 3*3600),
                    stale_or_missing_feeds=int(latest is None or (received-latest).total_seconds() > 3*3600),
                )
                print(
                    f"Hourly {index}/{len(sensors)} {sensor['upstream_location_id']} {sensor['parameter_name']}: {added} new, {unchanged} unchanged",
                    flush=True,
                )
            except Exception as error:
                # A lost database connection must not be mislabeled as a source/API failure.
                import pymysql

                if isinstance(
                    error, (pymysql.err.OperationalError, pymysql.err.InterfaceError)
                ):
                    raise RuntimeError(
                        "Local MySQL connection unavailable; completed feeds remain committed. Restart MySQL and resume."
                    ) from error
                connection.rollback()
                for params, payload, checksum in captured:
                    body = encoded(payload).encode()
                    if env["OPENAQ_API_KEY"].encode() not in body:
                        document(
                            c,
                            "openaq_hours_quarantine",
                            None,
                            body,
                            {
                                "sensor_id": sensor["upstream_sensor_id"],
                                "parameters": params,
                                "http_response_sha256": checksum,
                                "reason": type(error).__name__,
                            },
                        )
                safe = (
                    str(error)
                    if isinstance(error, RuntimeError)
                    and str(error).startswith(("http_", "rate_limited"))
                    else type(error).__name__
                )
                attempt(
                    c,
                    source_code,
                    sensor["upstream_sensor_id"],
                    started,
                    "failed",
                    None,
                    {"error": safe},
                )
                connection.commit()
                counts["failed_feeds"] += 1
                failures.append(
                    {"sensor_id": sensor["upstream_sensor_id"], "error": safe}
                )
                print(
                    f"Hourly FAILED {sensor['upstream_sensor_id']}: {safe}", flush=True
                )
                if safe.startswith(("rate_limited", "http_401", "http_403")):
                    break
    return {
        "requested_stations": len({s["station_id"] for s in sensors}),
        "requested_feeds": len(sensors),
        "latest_observed_at_utc": latest_observed.isoformat()+'Z' if latest_observed else None,
        **dict(counts),
        "failures": failures,
    }


def rebuild_history(
    connection, start=START, end=None, locations=None, report_name="source_history.json"
):
    from reconcile_sources import resolve, calculate_selected

    end = end or completed_hour()
    report = {
        "start_utc": start.isoformat(),
        "end_exclusive_utc": end.isoformat(),
        "stations": [],
    }
    with connection.cursor() as c:
        sensors = station_sensors(c, locations)
    grouped = defaultdict(list)
    for sensor in sensors:
        grouped[sensor["station_id"]].append(sensor)
    for station, feeds in grouped.items():
        all_rows = []
        fingerprint = []
        by_hour = defaultdict(dict)
        feed_reports = []
        with connection.cursor() as c:
            for sensor in feeds:
                c.execute(
                    "SELECT * FROM (SELECT r.*,ROW_NUMBER() OVER(PARTITION BY interval_start_utc,interval_end_utc ORDER BY revision DESC,id DESC) rn FROM raw_observations r WHERE sensor_id=%s AND interval_start_utc>=%s AND interval_end_utc<=%s) x WHERE rn=1 ORDER BY interval_start_utc",
                    (sensor["id"], start, end),
                )
                raws = c.fetchall()
                lookup = {}
                for raw in raws:
                    if (
                        raw["averaging_period_seconds"] != 3600
                        or raw["interval_end_utc"] - raw["interval_start_utc"] != HOUR
                        or (raw["interval_start_utc"] - start).total_seconds() % 3600
                    ):
                        raise ValueError("Unsupported raw interval")
                    lookup[raw["interval_start_utc"]] = raw
                    fingerprint.append((raw["id"], raw["record_sha256"]))
                rows = [
                    build_slot(sensor, start + i * HOUR, lookup.get(start + i * HOUR))
                    for i in range(int((end - start) / HOUR))
                ]
                flag_series(rows)
                all_rows.extend(rows)
                for row in rows:
                    by_hour[row["interval_start_utc"]][sensor["parameter_name"]] = row
                feed_reports.append(
                    {
                        "parameter": sensor["parameter_name"],
                        "upstream_sensor_id": sensor["upstream_sensor_id"],
                        "reported_unit": sensor["original_unit"],
                        "expected_hours": len(rows),
                        "recorded_hours": len(raws),
                    }
                )
            for pollutants in by_hour.values():
                a, b = pollutants.get("pm25"), pollutants.get("pm10")
                if (
                    a
                    and b
                    and a["regulatory_mass_value"] is not None
                    and b["regulatory_mass_value"] is not None
                    and a["regulatory_mass_value"] >= 0
                    and b["regulatory_mass_value"] >= 0
                    and a["regulatory_mass_value"] > 1.05 * b["regulatory_mass_value"]
                ):
                    a["qc_flags"].append("pm_size_inconsistency")
                    b["qc_flags"].append("pm_size_inconsistency")
            finalize(all_rows)
            definition = {
                "kind": "openaq_native_history_v1",
                "station_id": station,
                "start_utc": str(start),
                "end_utc": str(end),
                "input_sha256": digest(fingerprint),
                "code_sha256": hashlib.sha256(
                    Path(__file__).read_bytes()
                    + (BACKEND / "scripts/normalize_observations.py").read_bytes()
                ).hexdigest(),
                "meaning": "Source-native hourly means; unresolved gas units never converted to mass; missing slots NULL; not official CPCB parity.",
            }
            policy = find_or_insert(
                c,
                "normalization_policies",
                {"policy_sha256": digest(definition)},
                {"definition": encoded(definition)},
            )
            c.execute(
                "SELECT sensor_id,interval_start_utc,content_sha256 FROM normalized_hourly WHERE policy_id=%s",
                (policy,),
            )
            old = {
                (r["sensor_id"], r["interval_start_utc"]): r["content_sha256"]
                for r in c.fetchall()
            }
            columns = list(all_rows[0])
            pending = []
            for row in all_rows:
                key = (row["sensor_id"], row["interval_start_utc"])
                if key in old:
                    if old[key] != row["content_sha256"]:
                        raise ValueError("Immutable native grid changed")
                else:
                    pending.append(
                        (
                            policy,
                            *(
                                encoded(row[k]) if k == "qc_flags" else row[k]
                                for k in columns
                            ),
                        )
                    )
            if pending:
                names = ["policy_id"] + columns
                c.executemany(
                    "INSERT INTO normalized_hourly ("
                    + ",".join(names)
                    + ") VALUES ("
                    + ",".join(["%s"] * len(names))
                    + ")",
                    pending,
                )
            for feed in feed_reports:
                series = [
                    r
                    for r in all_rows
                    if r["sensor_id"]
                    == next(
                        s["id"]
                        for s in feeds
                        if s["upstream_sensor_id"] == feed["upstream_sensor_id"]
                    )
                ]
                missing = [r["raw_observation_id"] is None for r in series]
                runs = []
                begin = None
                for i, absent in enumerate([*missing, False]):
                    if absent and begin is None:
                        begin = i
                    if not absent and begin is not None:
                        runs.append(
                            {
                                "start_utc": (start + begin * HOUR).isoformat(),
                                "end_exclusive_utc": (start + i * HOUR).isoformat(),
                                "hours": i - begin,
                            }
                        )
                        begin = None
                measured = [r for r in series if r["raw_observation_id"] is not None]
                feed.update(
                    longest_missing_runs=sorted(
                        runs, key=lambda r: r["hours"], reverse=True
                    )[:10],
                    first_recorded_start_utc=(
                        measured[0]["interval_start_utc"].isoformat()
                        if measured
                        else None
                    ),
                    last_recorded_end_utc=(
                        measured[-1]["interval_end_utc"].isoformat()
                        if measured
                        else None
                    ),
                    missing_hours=sum(r["raw_observation_id"] is None for r in series),
                    null_value_hours=sum(
                        r["raw_observation_id"] is not None
                        and r["normalized_value"] is None
                        for r in series
                    ),
                    native_strict_hours=sum(
                        r["eligible_native_strict"] for r in series
                    ),
                    unresolved_mass_hours=sum(
                        r["raw_observation_id"] is not None
                        and r["regulatory_mass_value"] is None
                        for r in series
                    ),
                    flags=dict(Counter(f for r in series for f in r["qc_flags"])),
                )
            selection = resolve(
                c, station_id=station, native_policy=policy, start=start, end=end
            )
            aqi = calculate_selected(
                c,
                selection["policy_id"],
                issue_start=(
                    start + timedelta(hours=24)
                    if report_name == "live_history.json"
                    else None
                ),
            )
            c.execute(
                "SELECT status,COUNT(*) n FROM calculated_station_aqi WHERE run_id=%s GROUP BY status",
                (aqi["run_id"],),
            )
            statuses = {r["status"]: r["n"] for r in c.fetchall()}
        connection.commit()
        report["stations"].append(
            {
                "location_id": feeds[0]["upstream_location_id"],
                "station": feeds[0]["station_name"],
                "native_policy_id": policy,
                "feeds": feed_reports,
                "selection": selection,
                "aqi": aqi,
                "aqi_status_counts": statuses,
            }
        )
        temporary = (BACKEND / "reports" / report_name).with_suffix(".tmp")
        temporary.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        temporary.replace(BACKEND / "reports" / report_name)
        print(
            f"Reconciled {len(report['stations'])}/{len(grouped)} {feeds[0]['station_name']}: {statuses}",
            flush=True,
        )
    report["completed_at_utc"] = now().isoformat() + "Z"
    report["complete_station_processing"] = len(grouped) == len(report["stations"])
    report["missing_values_imputed"] = False
    feeds = [f for s in report["stations"] for f in s["feeds"]]
    report["totals"] = {
        k: sum(f[k] for f in feeds)
        for k in (
            "expected_hours",
            "recorded_hours",
            "missing_hours",
            "null_value_hours",
            "native_strict_hours",
            "unresolved_mass_hours",
        )
    }
    (BACKEND / "reports" / report_name).write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8"
    )
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fetch-only", action="store_true")
    parser.add_argument("--rebuild-only", action="store_true")
    args = parser.parse_args()
    if args.fetch_only and args.rebuild_only:
        raise ValueError("Choose one operation")
    env = dotenv_values(BACKEND / ".env")
    with connect() as connection:
        with connection.cursor() as c:
            initialize(c)
            c.execute("SELECT GET_LOCK('shwas_v2_source_sync',0) locked")
            if c.fetchone()["locked"] != 1:
                raise SystemExit("A source-sync worker is already running")
        if not args.rebuild_only:
            result = poll_native_hours(connection, env)
            (BACKEND / "reports/native_collection.json").write_text(
                json.dumps(result, indent=2) + "\n", encoding="utf-8"
            )
            print(json.dumps(result), flush=True)
        if not args.fetch_only:
            result = rebuild_history(connection)
            print(json.dumps(result["totals"]), flush=True)


if __name__ == "__main__":
    main()
