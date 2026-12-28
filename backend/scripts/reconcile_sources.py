"""Import original CPCB archives and select source-labelled historical hours in shwas_v2."""

import argparse
import hashlib
import json
import math
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pymysql
from dotenv import dotenv_values

from reconcile_cpcb import (
    BACKEND,
    PROJECT,
    PARAMETERS,
    VALIDATION_SCOPES,
    scope_exports,
    scope_report,
)
from compare_official_aqi import read_official
from build_cpcb_hourly import find_or_insert
from helpers.serialization import digest, encoded
from app.input_quality import eligible


def connect():
    env = dotenv_values(BACKEND / ".env")
    if (
        env.get("MYSQL_DATABASE") != "shwas_v2"
        or env.get("MYSQL_HOST") not in ("localhost", "127.0.0.1")
        or env.get("MYSQL_PORT") != "3306"
    ):
        raise ValueError("Unexpected database target")
    return pymysql.connect(
        host=env["MYSQL_HOST"],
        port=3306,
        user=env["MYSQL_USER"],
        password=env["MYSQL_PASSWORD"],
        database="shwas_v2",
        charset="utf8mb4",
        cursorclass=pymysql.cursors.DictCursor,
        connect_timeout=5,
        read_timeout=90,
        write_timeout=90,
    )


def initialize(cursor):
    for sql in (
        (BACKEND / "sql/005_source_reconciliation.sql")
        .read_text(encoding="utf-8")
        .split(";")
    ):
        if sql.strip():
            cursor.execute(sql)
    cursor.execute("SHOW COLUMNS FROM raw_observations LIKE 'raw_payload_text'")
    if not cursor.fetchone():
        cursor.execute(
            "ALTER TABLE raw_observations ADD COLUMN raw_payload_text LONGTEXT NULL"
        )
    cursor.executemany(
        "INSERT IGNORE INTO sources(code,name,base_url) VALUES(%s,%s,%s)",
        [
            (
                "cpcb_export",
                "CPCB CCR downloaded original records",
                "https://airquality.cpcb.gov.in",
            ),
            (
                "cpcb_datagov",
                "CPCB through data.gov.in; summary semantics pending",
                "https://api.data.gov.in",
            ),
        ],
    )


def document(cursor, source, path, body, metadata):
    checksum = hashlib.sha256(body).hexdigest()
    cursor.execute(
        "SELECT id,payload FROM source_documents WHERE source_code=%s AND sha256=%s",
        (source, checksum),
    )
    old = cursor.fetchone()
    if old:
        if bytes(old["payload"]) != body:
            raise ValueError("Source payload checksum collision")
        return old["id"]
    cursor.execute(
        "INSERT INTO source_documents(source_code,artifact_path,sha256,retrieved_at_utc,payload,metadata) VALUES(%s,%s,%s,%s,%s,%s)",
        (
            source,
            path,
            checksum,
            datetime.now(timezone.utc).replace(tzinfo=None),
            body,
            encoded(metadata),
        ),
    )
    return cursor.lastrowid


def save_export(cursor, values):
    checksum = digest(
        {k: str(v) if isinstance(v, datetime) else v for k, v in values.items()}
    )
    keys = ("document_id", "station_id", "provider_column", "interval_start_utc")
    cursor.execute(
        "SELECT content_sha256 FROM cpcb_export_values WHERE document_id=%s AND station_id=%s AND provider_column=%s AND interval_start_utc=%s",
        tuple(values[k] for k in keys),
    )
    old = cursor.fetchone()
    if old:
        if old["content_sha256"] != checksum:
            raise ValueError("Immutable archive interpretation changed")
        return False
    values = {**values, "content_sha256": checksum}
    cursor.execute(
        "INSERT INTO cpcb_export_values ("
        + ",".join(values)
        + ") VALUES ("
        + ",".join(["%s"] * len(values))
        + ")",
        tuple(values.values()),
    )
    return True


def import_archives(cursor):
    count = skipped = 0
    seen = set()
    official_seen = set()
    for scope, config in VALIDATION_SCOPES.items():
        review = json.loads(
            scope_report(scope, "cpcb_reconciliation.json").read_bytes()
        )
        for path, export in scope_exports(scope):
            checksum = hashlib.sha256(path.read_bytes()).hexdigest()
            if checksum in seen:
                continue
            seen.add(checksum)
            receipts = {f["sha256"] for f in review["source_files"]}
            if checksum not in receipts:
                raise ValueError("Archive differs from verified reconciliation")
            cursor.execute(
                "SELECT id FROM stations WHERE upstream_location_id=%s AND name=%s",
                (export["location_id"], export["station"]),
            )
            station = cursor.fetchone()["id"]
            doc = document(
                cursor,
                "cpcb_export",
                path.relative_to(PROJECT).as_posix(),
                path.read_bytes(),
                export["metadata"],
            )
            decisions = {
                d["parameter"]: d
                for d in review["unit_decisions"]
                if d["location_id"] == export["location_id"]
                and d["status"] == "numeric_parity_for_complete_hours"
            }
            for row in export["rows"]:
                for header, value in row["values"].items():
                    parameter = PARAMETERS.get(header, header.lower())
                    decision = decisions.get(parameter)
                    kind = (
                        "concentration"
                        if header in PARAMETERS
                        or header in ("NH3", "PB", "BENZENE", "TOLUENE")
                        else "weather_or_other"
                    )
                    added = save_export(
                        cursor,
                        dict(
                            document_id=doc,
                            station_id=station,
                            provider_column=header,
                            parameter_name=parameter,
                            value_kind=kind,
                            interval_start_utc=row["start"],
                            interval_end_utc=row["end"],
                            reported_value=value,
                            reported_unit=None,
                            interpreted_unit=(
                                decision["inferred_export_unit_from_cpcb_protocol"]
                                if decision
                                else None
                            ),
                            semantics_verified=bool(decision),
                        ),
                    )
                    count += added
                    skipped += not added
        folder = PROJECT / "data/download/cpcb" / config["official_folder"]
        for path in folder.glob(
            f"AQI_Data_Station_Level_Site_{config['official_site']}_*_Hourly.xlsx"
        ):
            if path in official_seen:
                continue
            official_seen.add(path)
            cursor.execute(
                "SELECT id FROM stations WHERE upstream_location_id=%s AND name=%s",
                (config["official_location"], config["official_station"]),
            )
            station = cursor.fetchone()["id"]
            doc = document(
                cursor,
                "cpcb_official_aqi",
                path.relative_to(PROJECT).as_posix(),
                path.read_bytes(),
                {
                    "station": config["official_station"],
                    "site": config["official_site"],
                    "timestamp_basis": "IST as-of hour; not a concentration averaging interval",
                },
            )
            for issue, value in read_official(path).items():
                added = save_export(
                    cursor,
                    dict(
                        document_id=doc,
                        station_id=station,
                        provider_column="AQI",
                        parameter_name="aqi",
                        value_kind="official_aqi",
                        interval_start_utc=issue,
                        interval_end_utc=issue,
                        reported_value=value,
                        reported_unit="index",
                        interpreted_unit="index",
                        semantics_verified=True,
                    ),
                )
                count += added
                skipped += not added
    return {
        "inserted": count,
        "unchanged": skipped,
        "concentration_files": len(seen),
        "official_aqi_files": len(official_seen),
    }


def select_hour(archives, api, native=None):
    """Archive priority applies only to verified measured concentrations; never average sources."""
    good = [
        x
        for x in archives
        if x["value_kind"] == "concentration"
        and x["semantics_verified"]
        and x["interpreted_unit"] in ("ug/m3", "mg/m3", "ppb")
        and x["reported_value"] is not None
        and not isinstance(x["reported_value"], bool)
        and math.isfinite(x["reported_value"])
        and x["reported_value"] >= 0
    ]
    flags = []
    chosen = None
    source = None
    if len({(x["reported_value"], x["interpreted_unit"]) for x in good}) > 1:
        flags.append("conflicting_archive_revisions")
        reason = "quarantined_conflicting_archive_revisions"
    elif good:
        chosen = good[-1]
        source = "cpcb_export"
        reason = "verified_original_archive_hour"
        flags.append("archive_sampling_completeness_not_supplied")
        if chosen.get("reported_unit") is None:
            flags.append("archive_unit_protocol_inferred")
        if (
            api
            and api["reconstructed_value"] is not None
            and abs(api["reconstructed_value"] - chosen["reported_value"]) > 0.00500001
        ):
            flags.append("cross_source_difference")
    elif api and eligible(api, "partial_hour_means_v1"):
        chosen = api
        source = "openaq_reconstructed"
        reason = "archive_unavailable_use_verified_api_recipe"
        if api["quarter_count"] < 4:
            flags.append("includes_partial_source_hours")
    elif native and native["normalized_value"] is not None:
        chosen = native
        source = "openaq_native_hourly"
        reason = "source_native_hour_not_regulatory_reconciled"
        flags.extend(json.loads(native["qc_flags"]))
        flags.append("native_hour_not_cpcb_reconciled")
        if native["regulatory_mass_value"] is None:
            flags.append("regulatory_unit_unresolved")
    else:
        reason = "no_eligible_measured_source"
        if native:
            flags.extend(json.loads(native["qc_flags"]))
    return {
        "value": (
            chosen["reported_value"]
            if source == "cpcb_export"
            else (
                chosen["normalized_value"]
                if source == "openaq_native_hourly"
                else chosen["reconstructed_value"] if chosen else None
            )
        ),
        "unit": (
            chosen["interpreted_unit"]
            if source == "cpcb_export"
            else (
                chosen["normalized_unit"]
                if source == "openaq_native_hourly"
                else chosen["reconstructed_unit"] if chosen else None
            )
        ),
        "source": source,
        "record_id": chosen["id"] if chosen else None,
        "eligible": (
            bool(native["eligible_mass_strict"])
            if source == "openaq_native_hourly"
            else chosen is not None
        ),
        "flags": flags,
        "reason": reason,
        "archive_record_ids": [x["id"] for x in archives],
        "api_hourly_id": api["id"] if api else None,
        "native_hourly_id": native["id"] if native else None,
        "native_raw_id": native["raw_observation_id"] if native else None,
    }


def resolve(cursor, station_id=None, native_policy=None, start=None, end=None):
    archive_sql = "SELECT e.* FROM cpcb_export_values e WHERE value_kind='concentration' AND parameter_name IN ('pm25','pm10','no','no2','nox','so2','co','o3','nh3')"
    params = []
    if station_id is not None:
        archive_sql += " AND e.station_id=%s"
        params.append(station_id)
    if start is not None:
        archive_sql += " AND e.interval_start_utc>=%s"
        params.append(start)
    if end is not None:
        archive_sql += " AND e.interval_end_utc<=%s"
        params.append(end)
    cursor.execute(archive_sql + " ORDER BY id", tuple(params))
    archives = defaultdict(list)
    for row in cursor.fetchall():
        archives[
            (
                row["station_id"],
                row["parameter_name"],
                row["interval_start_utc"],
                row["interval_end_utc"],
            )
        ].append(row)
    filters = ""
    params = []
    if station_id is not None:
        filters += " AND se.station_id=%s"
        params.append(station_id)
    if start is not None:
        filters += " AND h.interval_start_utc>=%s"
        params.append(start)
    if end is not None:
        filters += " AND h.interval_end_utc<=%s"
        params.append(end)
    cursor.execute(
        "SELECT * FROM (SELECT h.*,se.station_id,se.parameter_name,ROW_NUMBER() OVER(PARTITION BY se.station_id,se.parameter_name,h.interval_start_utc ORDER BY h.policy_id DESC) rn FROM cpcb_compatible_hourly h JOIN sensors se ON se.id=h.sensor_id JOIN normalization_policies p ON p.id=h.policy_id WHERE JSON_UNQUOTE(JSON_EXTRACT(p.definition,'$.kind')) IN ('cpcb_compatible_hourly_v1','live_verified_hourly_v1')"
        + filters
        + ") r WHERE rn=1",
        tuple(params),
    )
    apis = {
        (
            x["station_id"],
            x["parameter_name"],
            x["interval_start_utc"],
            x["interval_end_utc"],
        ): x
        for x in cursor.fetchall()
    }
    natives = {}
    if native_policy is not None:
        cursor.execute(
            "SELECT n.*,se.station_id,se.parameter_name FROM normalized_hourly n JOIN sensors se ON se.id=n.sensor_id WHERE n.policy_id=%s",
            (native_policy,),
        )
        natives = {
            (
                x["station_id"],
                x["parameter_name"],
                x["interval_start_utc"],
                x["interval_end_utc"],
            ): x
            for x in cursor.fetchall()
        }
    keys = sorted(set(archives) | set(apis) | set(natives))
    choices = {k: select_hour(archives[k], apis.get(k), natives.get(k)) for k in keys}
    # Same trailing-only flatline and paired-PM screens as the existing prototype.
    previous = {}
    runs = {}
    for key in keys:
        station, parameter, start, end = key
        c = choices[key]
        group = (station, parameter)
        old = previous.get(group)
        runs[group] = (
            runs.get(group, 0) + 1
            if old
            and start - old[0] == timedelta(hours=1)
            and c["value"] is not None
            and c["value"] == old[1]
            else 1
        )
        if c["value"] is not None and runs[group] >= 12:
            c["flags"].append("suspect_flatline_12h")
            c["eligible"] = False
        previous[group] = (start, c["value"])
        if parameter == "pm25":
            other = choices.get((station, "pm10", start, end))
            if (
                c["value"] is not None
                and other
                and other["value"] is not None
                and c["value"] > 1.05 * other["value"]
            ):
                for v in (c, other):
                    v["flags"].append("pm_size_inconsistency")
                    v["eligible"] = False
    definition = {
        "kind": "reconciled_measured_hours_v1",
        "priority": "verified CPCB exported concentration, then verified OpenAQ reconstruction; unresolved archive revisions quarantined; reported indices never eligible",
        "native_policy_id": native_policy,
        "station_id": station_id,
        "quality": "Existing trailing 12-hour flatline and PM-size screens. Archive sampling completeness is unknown, never declared 100 percent.",
        "input_sha256": digest([(str(k), choices[k]) for k in keys]),
        "code_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
    }
    policy = find_or_insert(
        cursor,
        "normalization_policies",
        {"policy_sha256": digest(definition)},
        {"definition": encoded(definition)},
    )
    cursor.execute(
        "SELECT station_id,parameter_name,interval_start_utc,content_sha256 FROM reconciled_hourly WHERE policy_id=%s",
        (policy,),
    )
    previous = {
        (r["station_id"], r["parameter_name"], r["interval_start_utc"]): r[
            "content_sha256"
        ]
        for r in cursor.fetchall()
    }
    unchanged = 0
    counts = defaultdict(int)
    pending = []
    for key in keys:
        station, parameter, start, end = key
        c = choices[key]
        text = encoded(c)
        checksum = hashlib.sha256(text.encode()).hexdigest()
        old = previous.get((station, parameter, start))
        if old:
            if old != checksum:
                raise ValueError("Immutable selection changed")
            unchanged += 1
        else:
            pending.append(
                (
                    policy,
                    station,
                    parameter,
                    start,
                    end,
                    c["value"],
                    c["unit"],
                    c["source"],
                    c["record_id"],
                    c["eligible"],
                    text,
                    checksum,
                )
            )
        counts[c["source"] or "unavailable"] += 1
    if pending:
        cursor.executemany(
            "INSERT INTO reconciled_hourly(policy_id,station_id,parameter_name,interval_start_utc,interval_end_utc,selected_value,selected_unit,selected_source,selected_record_id,eligible,details_text,content_sha256) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            pending,
        )
    return {
        "policy_id": policy,
        "inserted": len(pending),
        "unchanged": unchanged,
        "source_counts": dict(counts),
    }


def calculate_selected(cursor, policy, issue_start=None):
    from app.aqi import ANCHORS, UNITS, pollutant_result, station_result
    from calculate_aqi import serial

    cursor.execute(
        "SELECT policy_sha256 FROM normalization_policies WHERE id=%s", (policy,)
    )
    parent = cursor.fetchone()["policy_sha256"]
    definition = {
        "kind": "reconciled_measured_aqi_v3",
        "issue_start_utc": str(issue_start) if issue_start else None,
        "source_table": "reconciled_hourly",
        "source_policy_id": policy,
        "source_policy_sha256": parent,
        "windows": "24h minimum16; CO/O3 8h minimum8; minimum3 includingPM; same unmodified AQI formulas",
        "excluded": ["no", "nox", "pb"],
        "code_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "formula_sha256": hashlib.sha256(
            (BACKEND / "app/aqi.py").read_bytes()
        ).hexdigest(),
    }
    cursor.execute(
        "SELECT id FROM aqi_calculation_runs WHERE policy_sha256=%s",
        (digest(definition),),
    )
    old = cursor.fetchone()
    if old:
        run = old["id"]
    else:
        cursor.execute(
            "INSERT INTO aqi_calculation_runs(source_policy_id,policy_sha256,definition) VALUES(%s,%s,%s)",
            (policy, digest(definition), encoded(definition)),
        )
        run = cursor.lastrowid
    cursor.execute(
        "SELECT * FROM reconciled_hourly WHERE policy_id=%s ORDER BY station_id,parameter_name,interval_start_utc",
        (policy,),
    )
    source = cursor.fetchall()
    groups = defaultdict(dict)
    times = defaultdict(set)
    lookup = {}
    for row in source:
        parameter = row["parameter_name"]
        if parameter not in ANCHORS:
            continue
        matched = row["selected_unit"] == UNITS[parameter]
        adapted = {
            **row,
            "reconstructed_value": row["selected_value"] if matched else None,
            "reconstructed_unit": UNITS[parameter],
            "eligible_quality_strict": bool(row["eligible"]) and matched,
        }
        groups[(row["station_id"], parameter)][row["interval_start_utc"]] = adapted
        times[row["station_id"]].add(row["interval_end_utc"])
        lookup[row["id"]] = row

    def bulk(table, rows, keys):
        if not rows:
            return 0
        cursor.execute(
            "SELECT "
            + ",".join(keys)
            + ",content_sha256 FROM "
            + table
            + " WHERE run_id=%s",
            (run,),
        )
        existing = {
            tuple(r[k] for k in keys): r["content_sha256"] for r in cursor.fetchall()
        }
        pending = []
        for row in rows:
            key = tuple(row[k] for k in keys)
            if key in existing:
                if existing[key] != row["content_sha256"]:
                    raise ValueError("Immutable calculation changed")
            else:
                pending.append(tuple(row.values()))
        if pending:
            cursor.executemany(
                "INSERT INTO "
                + table
                + " ("
                + ",".join(rows[0])
                + ") VALUES ("
                + ",".join(["%s"] * len(rows[0]))
                + ")",
                pending,
            )
        return len(pending)

    windows = []
    prepared = []
    for station, issues in times.items():
        for issue in sorted(issues):
            if issue_start is not None and issue < issue_start:
                continue
            ps = []
            for parameter in ANCHORS:
                hours = 8 if parameter in ("co", "o3") else 24
                history = groups[(station, parameter)]
                # Exact same averaging formulas, bounded to the observed trailing window.
                rows = [
                    history[t]
                    for i in range(hours)
                    if (t := issue - timedelta(hours=hours - i)) in history
                ]
                result = pollutant_result(parameter, rows, issue)
                used = [lookup[i] for i in result["input_hourly_ids"]]
                result["input_table"] = "reconciled_hourly"
                result["input_sources"] = sorted({x["selected_source"] for x in used})
                result["input_quality_flags"] = sorted(
                    {
                        flag
                        for x in used
                        for flag in json.loads(x["details_text"])["flags"]
                    }
                )
                result["unit_unresolved_hours"] = sum(
                    "regulatory_unit_unresolved"
                    in json.loads(r["details_text"])["flags"]
                    for r in rows
                )
                text = encoded(serial(result))
                windows.append(
                    {
                        "run_id": run,
                        "station_id": station,
                        "parameter_name": parameter,
                        "issue_time_utc": issue,
                        **{
                            k: result[k]
                            for k in (
                                "window_start_utc",
                                "window_hours",
                                "valid_hours",
                                "minimum_valid_hours",
                                "concentration",
                                "unit",
                                "uncapped_index",
                                "display_index",
                                "status",
                            )
                        },
                        "details_text": text,
                        "content_sha256": hashlib.sha256(text.encode()).hexdigest(),
                    }
                )
                ps.append(result)
            prepared.append((station, issue, ps))
    new_windows = bulk(
        "aqi_pollutant_windows",
        windows,
        ("station_id", "parameter_name", "issue_time_utc"),
    )
    cursor.execute(
        "SELECT id,station_id,parameter_name,issue_time_utc FROM aqi_pollutant_windows WHERE run_id=%s",
        (run,),
    )
    ids = {
        (r["station_id"], r["parameter_name"], r["issue_time_utc"]): r["id"]
        for r in cursor.fetchall()
    }
    totals = []
    for station, issue, ps in prepared:
        total = station_result(ps, issue)
        total["pollutant_window_ids"] = [ids[(station, p, issue)] for p in ANCHORS]
        total["missing_pollutants"] = [
            x["parameter"] for x in ps if x["status"] != "available"
        ]
        total["source_table"] = "reconciled_hourly"
        total["latest_input_time_utc"] = max(
            (lookup[i]["interval_end_utc"] for x in ps for i in x["input_hourly_ids"]),
            default=None,
        )
        total["source_quality_flags"] = sorted(
            {f for x in ps for f in x["input_quality_flags"]}
        )
        text = encoded(serial(total))
        totals.append(
            {
                "run_id": run,
                "station_id": station,
                "issue_time_utc": issue,
                **{
                    k: total[k]
                    for k in ("aqi", "category", "status", "valid_pollutants")
                },
                "details_text": text,
                "content_sha256": hashlib.sha256(text.encode()).hexdigest(),
            }
        )
    new_stations = bulk(
        "calculated_station_aqi", totals, ("station_id", "issue_time_utc")
    )
    return {
        "run_id": run,
        "new_pollutant_windows": new_windows,
        "new_station_results": new_stations,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--resolve-only", action="store_true")
    args = parser.parse_args()
    with connect() as connection:
        with connection.cursor() as cursor:
            initialize(cursor)
            archive = {} if args.resolve_only else import_archives(cursor)
            selection = resolve(cursor)
            aqi = calculate_selected(cursor, selection["policy_id"])
        connection.commit()
    report = {
        "archive_import": archive,
        "selection": selection,
        "aqi": aqi,
        "raw_records_overwritten": False,
        "api_indices_used_as_concentrations": False,
        "limitations": [
            "Archive units are interpreted from verified reconciliation, not claimed to be printed in the file.",
            "NH3 uses verified government calculator anchors; weather fields without verified units remain excluded.",
        ],
    }
    (BACKEND / "reports/source_reconciliation.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
