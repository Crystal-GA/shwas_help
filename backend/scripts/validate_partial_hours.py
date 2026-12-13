"""Validate frozen partial-hour candidates on new Kurla dates; never deploy them."""

import argparse
import hashlib
import json
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pymysql
from dotenv import dotenv_values

from clients.openaq import Client
from build_cpcb_hourly import QUARTER, HOUR, build_hour, finalize, fetch_quarters
from compare_official_aqi import (
    BACKEND,
    IST,
    read_official,
    summarize,
    partial_hour_result,
)
from app.aqi import ANCHORS, pollutant_result, station_result
from helpers.serialization import digest

REPORT = BACKEND / "reports/kurla_partial_hour_holdout.json"
METHODS = ("strict", "include_partial_hour_means", "include_partial_quarter_weighted")


def write_report(report):
    temporary = REPORT.with_suffix(".tmp")
    temporary.write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    temporary.replace(REPORT)


def score(records):
    """Include availability and compare errors only where official AQI exists."""
    pairs = [
        {"calculated_aqi": r["calculated_aqi"], "official_aqi": r["official_aqi"]}
        for r in records
        if r["calculated_aqi"] is not None and r["official_aqi"] is not None
    ]
    return {
        **summarize(pairs),
        "scheduled_hours": len(records),
        "official_available": sum(r["official_aqi"] is not None for r in records),
        "calculated_available": sum(r["calculated_aqi"] is not None for r in records),
        "official_only": sum(
            r["official_aqi"] is not None and r["calculated_aqi"] is None
            for r in records
        ),
        "calculated_only": sum(
            r["official_aqi"] is None and r["calculated_aqi"] is not None
            for r in records
        ),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--fetch",
        action="store_true",
        help="Store original API quarter-hours; default reruns offline.",
    )
    parser.add_argument(
        "--verify-recorded",
        action="store_true",
        help="Reproduce the frozen results after later implementation changes; never overwrite frozen scores.",
    )
    args = parser.parse_args()
    if args.verify_recorded and args.fetch:
        raise ValueError("Recorded verification must use stored sources offline")
    start = datetime(2026, 9, 17) - IST
    stop = datetime(2026, 9, 24) - IST
    evaluation_start = datetime(2026, 9, 18) - IST
    official_file = next(
        (BACKEND.parent / "data/download/cpcb/Mumbai/Kurla, Mumbai - MPCB/aqi").glob(
            "AQI_Data_Station_Level_Site_5104*_September_2026_Hourly.xlsx"
        )
    )
    protocol = {
        "station": "Kurla, Mumbai - MPCB",
        "location_id": 6945,
        "source_start_ist": "2026-09-17T00:00:00+05:30",
        "source_stop_exclusive_ist": "2026-09-24T00:00:00+05:30",
        "evaluation_start_ist": "2026-09-18T00:00:00+05:30",
        "evaluation_stop_exclusive_ist": "2026-09-24T00:00:00+05:30",
        "scheduled_hours": 144,
        "methods": list(METHODS),
        "candidate_rule": "Allow nonnegative nonmissing partial-hour means only when the sole possible QC flag is missing_quarters. Keep other QC, min16/24 and8/8, min3 includingPM, formula and rounding unchanged.",
        "quarter_weighted_rule": "Same eligibility; weight eligible hourly concentrations by observed quarter count.",
        "comparison": "Report all-hour availability and paired errors on the identical timestamp intersection. No date selection or rule tuning after seeing outcomes.",
        "pass_gate": "On common available timestamps, candidate MAE and maximum error must not increase; candidate MAE must strictly decrease and available pairs must not decrease. Passing is limited to this station/period, not automatic deployment.",
        "official_file_sha256": hashlib.sha256(official_file.read_bytes()).hexdigest(),
        "code_sha256": {
            p.name: hashlib.sha256(p.read_bytes()).hexdigest()
            for p in (
                Path(__file__),
                BACKEND / "app/aqi.py",
                BACKEND / "scripts/build_cpcb_hourly.py",
                BACKEND / "scripts/compare_official_aqi.py",
            )
        },
    }
    protocol_hash = digest(protocol)
    if REPORT.exists():
        previous = json.loads(REPORT.read_bytes())
        if previous["protocol_sha256"] != protocol_hash:
            if not args.verify_recorded or {
                k: v for k, v in previous["protocol"].items() if k != "code_sha256"
            } != {k: v for k, v in protocol.items() if k != "code_sha256"}:
                raise ValueError(
                    "Frozen protocol or implementation changed; use --verify-recorded for offline exact-result verification"
                )
        report = previous
    else:
        report = {
            "protocol": protocol,
            "protocol_sha256": protocol_hash,
            "frozen_at_utc": datetime.now(timezone.utc).isoformat(),
            "status": "frozen_before_fetch_and_scoring",
            "production_policy_changed": False,
        }
        write_report(report)
    env = dotenv_values(BACKEND / ".env")
    if (
        env.get("MYSQL_HOST") not in ("localhost", "127.0.0.1")
        or env.get("MYSQL_PORT") != "3306"
        or env.get("MYSQL_DATABASE") != "shwas_v2"
    ):
        raise ValueError("Unexpected database target")
    export = {"start": start, "end": stop}
    histories = defaultdict(list)
    raw_hash = hashlib.sha256()
    counts = {}
    inserted = unchanged = 0
    client = Client(env["OPENAQ_API_KEY"]) if args.fetch else None
    with pymysql.connect(
        host=env["MYSQL_HOST"],
        port=3306,
        user=env["MYSQL_USER"],
        password=env["MYSQL_PASSWORD"],
        database="shwas_v2",
        charset="utf8mb4",
        cursorclass=pymysql.cursors.DictCursor,
        read_timeout=60,
        write_timeout=60,
    ) as connection:
        with connection.cursor() as cursor:
            cursor.execute("SET time_zone = '+00:00'")
            cursor.execute(
                "SELECT se.* FROM sensors se JOIN stations st ON st.id=se.station_id JOIN sources so ON so.id=se.source_id WHERE st.upstream_location_id=6945 AND st.name='Kurla, Mumbai - MPCB' AND so.code='openaq' ORDER BY se.id"
            )
            sensors = [s for s in cursor.fetchall() if s["parameter_name"] in ANCHORS]
            if Counter(s["parameter_name"] for s in sensors) != Counter(ANCHORS.keys()):
                raise ValueError("Expected exactly six AQI constituent sensors")
            for sensor in sensors:
                if client:
                    added, skipped = fetch_quarters(cursor, client, sensor, export)
                    inserted += added
                    unchanged += skipped
                    connection.commit()
                cursor.execute(
                    "SELECT COUNT(*) n FROM ingestion_batches WHERE source_id=%s AND endpoint_path=%s AND requested_start_utc=%s AND requested_end_utc=%s AND JSON_UNQUOTE(JSON_EXTRACT(request_parameters,'$.pipeline'))='cpcb_compatible_v1'",
                    (
                        sensor["source_id"],
                        f"/v3/sensors/{sensor['upstream_sensor_id']}/measurements",
                        start - QUARTER,
                        stop,
                    ),
                )
                if not cursor.fetchone()["n"]:
                    raise ValueError("Missing source fetch; run with --fetch")
                cursor.execute(
                    "SELECT * FROM (SELECT q.*,ROW_NUMBER() OVER(PARTITION BY interval_start_utc,interval_end_utc ORDER BY revision DESC,id DESC) rn FROM quarter_hour_observations q WHERE sensor_id=%s AND interval_start_utc>=%s AND interval_end_utc<=%s) ranked WHERE rn=1 ORDER BY interval_start_utc",
                    (sensor["id"], start - QUARTER, stop),
                )
                raw = cursor.fetchall()
                quarters = {q["interval_start_utc"]: q for q in raw}
                if len(quarters) != len(raw):
                    raise ValueError("Duplicate source intervals")
                for q in raw:
                    payload = json.loads(q["raw_payload_text"])
                    if (
                        digest(payload) != q["record_sha256"]
                        or payload.get("value") != q["reported_value"]
                        or payload["parameter"]["units"] != sensor["original_unit"]
                    ):
                        raise ValueError("Source integrity mismatch")
                    raw_hash.update(f"{q['id']}:{q['record_sha256']}\n".encode())
                rows = [
                    build_hour(sensor, start + i * HOUR, quarters, None)
                    for i in range(168)
                ]
                histories[sensor["parameter_name"]] = rows
                counts[sensor["parameter_name"]] = len(raw)
                print(
                    f"Prepared {sensor['parameter_name']}: {len(raw)} source quarter-hours",
                    flush=True,
                )
    for fine, coarse in zip(histories["pm25"], histories["pm10"]):
        a, b = fine["reconstructed_value"], coarse["reconstructed_value"]
        if a is not None and b is not None and a >= 0 and b >= 0 and a > 1.05 * b:
            fine["qc_flags"].append("pm_size_inconsistency")
            coarse["qc_flags"].append("pm_size_inconsistency")
    for rows in histories.values():
        finalize(rows)
        for i, row in enumerate(rows):
            row["id"] = (
                i + 1
            )  # In-memory window labels only; no derived database rows are written.
    official = read_official(official_file)
    records = {method: [] for method in METHODS}
    for i in range(144):
        issue = evaluation_start + i * HOUR
        for method in METHODS:
            result = (
                station_result(
                    [pollutant_result(p, h, issue) for p, h in histories.items()], issue
                )
                if method == "strict"
                else partial_hour_result(histories, issue, method)
            )
            records[method].append(
                {
                    "issue_time_ist": (issue + IST).isoformat() + "+05:30",
                    "official_aqi": official.get(issue),
                    "calculated_aqi": result["aqi"],
                    "status": result["status"],
                }
            )
    metrics = {m: score(rs) for m, rs in records.items()}
    paired = {}
    gates = {}
    for method in METHODS[1:]:
        common = [
            i
            for i in range(144)
            if records["strict"][i]["official_aqi"] is not None
            and records["strict"][i]["calculated_aqi"] is not None
            and records[method][i]["calculated_aqi"] is not None
        ]
        baseline = score([records["strict"][i] for i in common])
        candidate = score([records[method][i] for i in common])
        paired[method] = {"strict": baseline, "candidate": candidate}
        gates[method] = bool(
            common
            and candidate["mae"] < baseline["mae"]
            and candidate["maximum_absolute_error"]
            <= baseline["maximum_absolute_error"]
            and metrics[method]["pairs"] >= metrics["strict"]["pairs"]
        )
    if args.verify_recorded:
        if (
            records != report["records"]
            or metrics != report["metrics"]
            or raw_hash.hexdigest() != report["source_input_sha256"]
        ):
            raise ValueError("Current implementation does not reproduce frozen results")
        report["latest_recorded_result_verification"] = {
            "verified_at_utc": datetime.now(timezone.utc).isoformat(),
            "runtime_code_sha256": protocol["code_sha256"],
            "all_432_predictions_and_source_hash_match": True,
        }
        write_report(report)
        print(
            "All 432 recorded predictions and source fingerprint reproduced. Frozen scores unchanged."
        )
        return
    report.update(
        status="completed",
        completed_at_utc=datetime.now(timezone.utc).isoformat(),
        source_quarter_counts=counts,
        source_input_sha256=raw_hash.hexdigest(),
        raw_rows_inserted=inserted,
        raw_rows_unchanged=unchanged,
        metrics=metrics,
        paired_comparisons=paired,
        passes_frozen_gate=gates,
        records=records,
        limitations=[
            "No concentration export covers these new dates; aggregation/unit conventions are transferred unchanged from prior validated dates and checked against official AQI only.",
            "This is independent in time from candidate development, but the same station and month. It is not independent station or seasonal validation.",
            "No forecast, severe-range, or certification claim follows from this comparison. Candidates remain experimental; production AQI rows and policy are unchanged.",
        ],
    )
    write_report(report)
    print(
        json.dumps(
            {"metrics": metrics, "passes_frozen_gate": gates, "report": str(REPORT)},
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
