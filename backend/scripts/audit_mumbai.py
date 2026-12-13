"""Verify complete Mumbai archive imports against every original workbook value."""

import argparse
import time
import hashlib
import json
from collections import Counter
from datetime import datetime, timezone

from import_mumbai import ROOT, identity, UNITS, PARAMS
from reconcile_sources import connect, BACKEND, PROJECT, document
from reconcile_cpcb import read_export
from compare_official_aqi import read_official


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wait-for-import", action="store_true")
    args = parser.parse_args()
    completion = json.loads(
        (BACKEND / "reports/mumbai_data_completion.json").read_bytes()
    )
    if not completion.get("complete_station_processing") and not args.wait_for_import:
        raise RuntimeError("Mumbai import has not completed")
    report = {
        "started_at_utc": datetime.now(timezone.utc).isoformat(),
        "stations": [],
        "verified_documents": 0,
        "verified_values": 0,
    }
    with connect() as connection:
        with connection.cursor() as c:
            for migration in (
                "006_mumbai_data.sql",
                "007_weather_and_latency.sql",
                "008_data_use_gates.sql",
            ):
                for sql in (
                    (BACKEND / "sql" / migration)
                    .read_text(encoding="utf-8-sig")
                    .split(";")
                ):
                    if sql.strip():
                        c.execute(sql)
            for station in completion["stations"]:
                first = station["files"][0]
                c.execute(
                    "SELECT id FROM source_documents WHERE source_code='cpcb_export' AND sha256=%s",
                    (first["sha256"],),
                )
                doc = c.fetchone()["id"]
                c.execute(
                    "SELECT * FROM station_source_identifiers WHERE source_code=%s AND provider_station_id=%s",
                    ("cpcb_export", str(station["cpcb_site_id"])),
                )
                old = c.fetchone()
                if old:
                    if (
                        old["station_id"] != station["station_id"]
                        or old["provider_station_name"] != station["station"]
                    ):
                        raise ValueError("Station identifier changed")
                else:
                    c.execute(
                        "INSERT INTO station_source_identifiers VALUES(%s,%s,%s,%s,%s)",
                        (
                            "cpcb_export",
                            str(station["cpcb_site_id"]),
                            station["station_id"],
                            station["station"],
                            doc,
                        ),
                    )
        connection.commit()
        for station_name in sorted(p.name for p in ROOT.iterdir() if p.is_dir()):
            while True:
                try:
                    completion = json.loads(
                        (BACKEND / "reports/mumbai_data_completion.json").read_bytes()
                    )
                except json.JSONDecodeError:
                    if not args.wait_for_import:
                        raise
                    time.sleep(0.2)
                    continue
                station = next(
                    (s for s in completion["stations"] if s["station"] == station_name),
                    None,
                )
                if station is not None:
                    break
                if not args.wait_for_import:
                    raise RuntimeError("Missing station in completed import")
                time.sleep(10)
            connection.commit()  # Refresh MySQL REPEATABLE READ after waiting for a newly committed station.
            station_report = {
                "station": station["station"],
                "verified_values": 0,
                "missing_values": 0,
                "negative_values_preserved": 0,
                "parameters": {},
            }
            folder = ROOT / station["station"]
            identities, _ = identity(folder)
            with connection.cursor() as c:
                for item in station["files"]:
                    category = (
                        "aqi" if item["file"].startswith("AQI_Data_") else "pollutants"
                    )
                    path = folder / category / item["file"]
                    body = path.read_bytes()
                    checksum = hashlib.sha256(body).hexdigest()
                    if checksum != item["sha256"]:
                        raise ValueError("Workbook changed after import")
                    source = "cpcb_official_aqi" if category == "aqi" else "cpcb_export"
                    c.execute(
                        "SELECT id,payload FROM source_documents WHERE source_code=%s AND sha256=%s",
                        (source, checksum),
                    )
                    doc = c.fetchone()
                    if not doc or bytes(doc["payload"]) != body:
                        raise ValueError("Original workbook not retained exactly")
                    if category == "aqi":
                        expected = {
                            (t, "AQI"): v
                            for t, v in read_official(path, identities).items()
                        }
                    else:
                        parsed = read_export(
                            path, {station["station"]: station["cpcb_site_id"]}
                        )
                        expected = {
                            (r["start"], p): v
                            for r in parsed["rows"]
                            for p, v in r["values"].items()
                        }
                    c.execute(
                        "SELECT * FROM cpcb_export_values WHERE document_id=%s AND station_id=%s",
                        (doc["id"], station["station_id"]),
                    )
                    records = c.fetchall()
                    if len(records) != len(expected):
                        raise ValueError("Missing or extra imported fields")
                    for r in records:
                        key = (r["interval_start_utc"], r["provider_column"])
                        if (
                            key not in expected
                            or expected.pop(key) != r["reported_value"]
                        ):
                            raise ValueError("Imported value does not match original")
                        if (
                            r["interval_end_utc"] != r["interval_start_utc"]
                            and (
                                r["interval_end_utc"] - r["interval_start_utc"]
                            ).total_seconds()
                            != 3600
                        ):
                            raise ValueError("Wrong hourly interval")
                        if category != "aqi" and (
                            r["reported_unit"] is not None
                            or r["interpreted_unit"] != UNITS.get(r["provider_column"])
                        ):
                            raise ValueError("Invented or inconsistent archive unit")
                        station_report["missing_values"] += r["reported_value"] is None
                        station_report["negative_values_preserved"] += (
                            r["reported_value"] is not None and r["reported_value"] < 0
                        )
                        p = station_report["parameters"].setdefault(
                            r["parameter_name"],
                            {"slots": 0, "reported": 0, "missing": 0},
                        )
                        p["slots"] += 1
                        p["reported"] += r["reported_value"] is not None
                        p["missing"] += r["reported_value"] is None
                    if expected:
                        raise ValueError("Source values omitted")
                    report["verified_documents"] += 1
                    report["verified_values"] += len(records)
                    station_report["verified_values"] += len(records)
                policy = station["selection"]["policy_id"]
                run = station["aqi"]["run_id"]
                c.execute(
                    "SELECT selected_source,COUNT(*) n,SUM(selected_value IS NULL) missing,SUM(eligible) eligible FROM reconciled_hourly WHERE policy_id=%s GROUP BY selected_source",
                    (policy,),
                )
                station_report["selection_counts"] = c.fetchall()
                c.execute(
                    "SELECT status,COUNT(*) n FROM calculated_station_aqi WHERE run_id=%s GROUP BY status",
                    (run,),
                )
                station_report["aqi_statuses"] = c.fetchall()
                c.execute(
                    "SELECT COUNT(*) n FROM aqi_pollutant_windows WHERE run_id=%s AND ((status='available' AND (valid_hours<minimum_valid_hours OR concentration IS NULL)) OR window_start_utc>issue_time_utc)",
                    (run,),
                )
                if c.fetchone()["n"]:
                    raise ValueError("AQI window completeness violation")
            report["stations"].append(station_report)
            print("Verified every imported value: " + station["station"], flush=True)
        with connection.cursor() as c:
            c.execute(
                "SELECT TABLE_NAME FROM information_schema.TABLES WHERE TABLE_SCHEMA='shwas_v2' AND TABLE_TYPE='BASE TABLE'"
            )
            tables = [r["TABLE_NAME"] for r in c.fetchall()]
            counts = {}
            for table in tables:
                c.execute("SELECT COUNT(*) n FROM `" + table + "`")
                counts[table] = c.fetchone()["n"]
            report["table_counts"] = counts
            discovery_path = BACKEND / "reports/source_audit/openaq_locations.json"
            if discovery_path.exists():
                discovery = json.loads(discovery_path.read_bytes())
                doc = document(
                    c,
                    "openaq",
                    discovery_path.relative_to(PROJECT).as_posix(),
                    discovery_path.read_bytes(),
                    {
                        "purpose": "original station discovery metadata; name matches alone do not establish physical site identity"
                    },
                )
                report["station_discovery_document_id"] = doc
                c.execute(
                    "SELECT name FROM stations WHERE latitude IS NULL OR longitude IS NULL"
                )
                unresolved = {r["name"] for r in c.fetchall()}
                report["unresolved_coordinate_candidates"] = [
                    {
                        k: s.get(k)
                        for k in (
                            "id",
                            "name",
                            "coordinates",
                            "provider",
                            "isMonitor",
                            "datetimeLast",
                        )
                    }
                    for s in discovery["results"]
                    if s["name"] in unresolved
                ]
            c.execute(
                "SELECT source_code,current_state,COUNT(*) feeds,MIN(latest_observed_at_utc) oldest,MAX(latest_observed_at_utc) newest FROM mumbai_source_health GROUP BY source_code,current_state"
            )
            report["source_health"] = c.fetchall()
            c.execute(
                "SELECT COUNT(*) n,SUM(raw_payload_text IS NOT NULL) lossless_payload_text FROM raw_observations"
            )
            report["legacy_raw_payload_availability"] = c.fetchone()
        connection.commit()
        report["completed_at_utc"] = datetime.now(timezone.utc).isoformat()
        report["status"] = "passed"
        report["all_imported_workbook_values_match"] = True
        report["limitations"] = [
            "Source gaps remain NULL; complete import does not mean complete measurement coverage.",
            "No official November AQI export supplied; November calculated AQI cannot be directly reconciled.",
            "NH3 is included using government calculator anchors and protocol-interpreted units; Pb was not supplied.",
            "NO/NOx and weather units without independent evidence remain unresolved.",
            "CPCB protocol-inferred mass units are not explicit labels in the supplied workbooks.",
            "Four CPCB-only station coordinates are absent from these workbooks and remain NULL.",
            "Legacy OpenAQ payloads without lossless text retain their original checksums; original byte equality cannot be asserted from MySQL JSON alone.",
        ]
        (BACKEND / "reports/mumbai_data_audit.json").write_text(
            json.dumps(report, indent=2, default=str) + "\n", encoding="utf-8"
        )
        print(
            json.dumps(
                {k: v for k, v in report.items() if k != "stations"}, default=str
            ),
            flush=True,
        )


def audit_native_comparisons():
    """Compare source-native hours without changing units or timestamp conventions."""
    completion = json.loads(
        (BACKEND / "reports/mumbai_data_completion.json").read_bytes()
    )
    target = BACKEND / "reports/mumbai_data_audit.json"
    report = json.loads(target.read_bytes())
    comparisons = []
    diagnostics = []
    with connect() as connection:
        with connection.cursor() as c:
            for station in completion["stations"]:
                c.execute(
                    "SELECT definition FROM normalization_policies WHERE id=%s",
                    (station["selection"]["policy_id"],),
                )
                definition = json.loads(c.fetchone()["definition"])
                native = definition.get("native_policy_id")
                if native:
                    c.execute(
                        "SELECT definition FROM normalization_policies WHERE id=%s",
                        (native,),
                    )
                    nd = json.loads(c.fetchone()["definition"])
                    if datetime.fromisoformat(nd["start_utc"]) > datetime.fromisoformat(
                        station["coverage"][0]["start_utc"]
                    ):
                        raise ValueError("Native fallback covers only recent history")
                    c.execute(
                        "SELECT id FROM source_documents WHERE source_code='cpcb_export' AND sha256=%s",
                        (station["files"][0]["sha256"],),
                    )
                    doc = c.fetchone()["id"]
                    c.execute(
                        "SELECT se.parameter_name,se.original_unit,e.interpreted_unit,COUNT(*) paired_hours,AVG(ABS(n.normalized_value-e.reported_value)) numeric_mae,SUM(ABS(n.normalized_value-e.reported_value)<=0.00500001) within_005 FROM normalized_hourly n JOIN sensors se ON se.id=n.sensor_id JOIN cpcb_export_values e ON e.station_id=se.station_id AND e.parameter_name=se.parameter_name AND e.interval_start_utc=n.interval_start_utc AND e.interval_end_utc=n.interval_end_utc WHERE n.policy_id=%s AND e.document_id=%s AND n.normalized_value IS NOT NULL AND e.reported_value IS NOT NULL GROUP BY se.parameter_name,se.original_unit,e.interpreted_unit",
                        (native, doc),
                    )
                    comparisons.append(
                        {
                            "station": station["station"],
                            "native_policy_id": native,
                            "native_start_utc": nd["start_utc"],
                            "native_end_utc": nd["end_utc"],
                            "pollutants": c.fetchall(),
                        }
                    )
                c.execute(
                    "SELECT interval_start_utc,reported_value FROM cpcb_export_values WHERE station_id=%s AND value_kind='official_aqi' AND reported_value IS NOT NULL ORDER BY id",
                    (station["station_id"],),
                )
                official = {
                    r["interval_start_utc"]: r["reported_value"] for r in c.fetchall()
                }
                c.execute(
                    "SELECT issue_time_utc,aqi,details_text FROM calculated_station_aqi WHERE run_id=%s AND aqi IS NOT NULL",
                    (station["aqi"]["run_id"],),
                )
                errors = []
                for row in c.fetchall():
                    if row["issue_time_utc"] not in official:
                        continue
                    expected = official[row["issue_time_utc"]]
                    detail = json.loads(row["details_text"])
                    errors.append(
                        {
                            "issue_time_utc": str(row["issue_time_utc"]),
                            "calculated": row["aqi"],
                            "official": expected,
                            "absolute_difference": abs(row["aqi"] - expected),
                            "dominant_pollutants": detail["dominant_pollutants"],
                            "quality_flags": detail.get("source_quality_flags", []),
                        }
                    )
                errors.sort(key=lambda r: r["absolute_difference"], reverse=True)
                diagnostics.append(
                    {
                        "station": station["station"],
                        "pairs": len(errors),
                        "differences_over_5": sum(
                            r["absolute_difference"] > 5 for r in errors
                        ),
                        "differences_over_10": sum(
                            r["absolute_difference"] > 10 for r in errors
                        ),
                        "largest_differences": errors[:3],
                    }
                )
            c.execute(
                "SELECT source_code,current_state,COUNT(*) feeds,MIN(latest_observed_at_utc) oldest,MAX(latest_observed_at_utc) newest FROM mumbai_source_health GROUP BY source_code,current_state"
            )
            report["source_health"] = c.fetchall()
    matrix = [s["official_aqi_comparison"] for s in completion["stations"]]
    pairs = sum(m["pairs"] for m in matrix)
    report["official_aqi_aggregate"] = {
        "paired_hours": pairs,
        "exact_matches": sum(m["exact_matches"] for m in matrix),
        "within_one_point": sum(m["within_one_point"] for m in matrix),
        "mae": sum(m["mae"] * m["pairs"] for m in matrix if m["pairs"]) / pairs,
        "rmse": (sum(m["rmse"] ** 2 * m["pairs"] for m in matrix if m["pairs"]) / pairs)
        ** 0.5,
        "official_hours_without_calculated": sum(
            m["official_without_calculated"] for m in matrix
        ),
        "stations_with_no_official_values": [
            s["station"]
            for s in completion["stations"]
            if not s["official_aqi_comparison"]["official_nonmissing"]
        ],
    }
    report["full_history_fallback_verified"] = True
    report["native_hour_comparisons"] = comparisons
    report["aqi_difference_diagnostics"] = diagnostics
    report["native_comparison_warning"] = (
        "Numeric differences compare two source aggregation conventions; they are not forecast errors and do not authorize unit relabeling or time shifts."
    )
    report["warmup_warning"] = (
        "Early September rolling AQI can require August 31 observations, which are outside the supplied pollutant exports."
    )
    target.write_text(
        json.dumps(report, indent=2, default=str) + "\n", encoding="utf-8"
    )
    missing = sum(station["missing_values"] for station in report["stations"])
    readiness_path = BACKEND / "reports/data_readiness.json"
    prior_readiness = (
        json.loads(readiness_path.read_bytes()) if readiness_path.exists() else {}
    )
    readiness = {
        **prior_readiness,
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "scope": "26 verified Mumbai stations",
        "stage": "all supplied workbooks imported and audited; source consistency review remains",
        "workbook_import_exact": True,
        "verified_fields": report["verified_values"],
        "reported_fields": report["verified_values"] - missing,
        "missing_fields": missing,
        "official_aqi_aggregate": report["official_aqi_aggregate"],
        "regulatory_parity_fully_validated": False,
        "forecast_accuracy_tested": False,
        "source_health": report["source_health"],
        "limitations": report["limitations"],
        "reports": ["mumbai_data_completion.json", "mumbai_data_audit.json"],
    }
    (BACKEND / "reports/data_readiness.json").write_text(
        json.dumps(readiness, indent=2, default=str) + "\n", encoding="utf-8"
    )
    print(json.dumps(report["official_aqi_aggregate"]), flush=True)


if __name__ == "__main__":
    main()
    audit_native_comparisons()
