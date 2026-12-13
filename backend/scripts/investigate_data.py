"""Investigate source outliers and measured-weather quality without tuning AQI rules."""

import json, math
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from statistics import mean
from pathlib import Path
from reconcile_sources import connect, BACKEND
from reconcile_cpcb import read_export
from import_mumbai import ROOT
from app.aqi import ANCHORS, UNITS, subindex, station_result

WEATHER = {
    "AT": ("degC", -10, 60),
    "RH": ("%", 0, 100),
    "WS": ("m/s", 0, 75),
    "WD": ("degree", 0, 360),
    "SR": ("W/m2", 0, 1500),
    "BP": ("mmHg_or_hPa_unresolved", 600, 1100),
    "RF": ("mm", 0, 500),
    "MH": ("m", 0, 10000),
}
PROTOCOL = "https://cpcb.nic.in/openpdffile.php?id=UmVwb3J0RmlsZXMvMTY4OF8xNzM0NTg2NDYwX21lZGlhcGhvdG8xNTE5Ni5wZGY"


def ozone_one_hour(value):
    if value is None:
        return None
    if value <= 208:
        return subindex("o3", value, "ug/m3")["display_index"]
    return min(500, int(300 + (value - 208) * 100 / (748 - 208) + 0.5))


def source_window(export, parameter, issue, hours):
    return [
        (r["start"], r["values"][parameter])
        for r in export["rows"]
        if issue - timedelta(hours=hours) <= r["start"]
        and r["end"] <= issue
        and r["values"][parameter] is not None
        and r["values"][parameter] >= 0
    ]


def completeness_check(cursor, station, export):
    headers = ("PM2.5", "PM10", "NO2", "SO2", "CO", "OZONE", "NH3")
    histories = {
        p: {r["start"]: r["values"][p] for r in export["rows"]} for p in headers
    }
    cursor.execute(
        "SELECT issue_time_utc,official_aqi FROM mumbai_official_aqi WHERE station_id=%s AND official_aqi IS NOT NULL",
        (station,),
    )
    official = cursor.fetchall()
    cases = []
    for record in official:
        issue = record["issue_time_utc"]
        valid = []
        for parameter, history in histories.items():
            hours, minimum = (8, 8) if parameter in ("CO", "OZONE") else (24, 16)
            count = sum(
                (v := history.get(issue - timedelta(hours=i))) is not None and v >= 0
                for i in range(1, hours + 1)
            )
            if count >= minimum:
                valid.append(parameter)
        if len(valid) < 3 or not any(p in valid for p in ("PM2.5", "PM10")):
            cases.append(
                {
                    "issue_time_utc": str(issue),
                    "official_aqi": record["official_aqi"],
                    "valid_raw_components": valid,
                    "warmup_window_not_fully_supplied": issue
                    < export["start"] + timedelta(hours=24),
                }
            )
    return {
        "official_hours": len(official),
        "insufficient_under_our_rules_in_supplied_raw_hours": len(cases),
        "outside_first_day_warmup": sum(
            not r["warmup_window_not_fully_supplied"] for r in cases
        ),
        "cases": cases,
        "interpretation": "Discrepancy between supplied exports and our completeness rules; not evidence that CPCB lacked other underlying measurements.",
    }


def qc_counterfactual(station):
    pairs = []
    matches = 0
    dominant = Counter()
    for case in station["tail_cases"]:
        indices = []
        for parameter, window in case["raw_workbook_windows"].items():
            if window["count"] < (8 if parameter in ("co", "o3") else 16):
                continue
            result = subindex(parameter, window["mean"], UNITS[parameter])
            if result["display_index"] is not None:
                indices.append((parameter, result["display_index"]))
        candidate = (
            max((v for _, v in indices), default=None)
            if len(indices) >= 3 and any(p in ("pm25", "pm10") for p, _ in indices)
            else None
        )
        case["diagnostic_candidates_not_adopted"][
            "raw_window_means_without_our_qc_screens"
        ] = candidate
        if candidate is not None:
            pairs.append(
                (
                    abs(case["calculated_aqi"] - case["official_aqi"]),
                    abs(candidate - case["official_aqi"]),
                )
            )
            matches += abs(candidate - case["official_aqi"]) <= 1
        dominant.update(case["dominant_calculated"])
    station["tail_summary"]["dominant_calculated_counts"] = dict(dominant)
    station["tail_summary"]["without_our_qc_screens"] = {
        "paired_tail_hours": len(pairs),
        "current_mae_on_same_hours": mean(a for a, b in pairs) if pairs else None,
        "candidate_mae_on_same_hours": mean(b for a, b in pairs) if pairs else None,
        "within_one_point": matches,
        "not_adopted": True,
    }


def main():
    previous_path = BACKEND / "reports/data_foundation_review.json"
    previous = json.loads(previous_path.read_bytes()) if previous_path.exists() else {}
    completion = json.loads(
        (BACKEND / "reports/mumbai_data_completion.json").read_bytes()
    )
    report = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "production_aqi_rules_changed": False,
        "forecast_models_trained": False,
        "stations": [],
        "weather": [],
        "unit_audit": [],
    }
    for key in ("coordinate_discovery", "protocol_evidence", "weather_archive_summary"):
        if key in previous:
            report[key] = previous[key]
    total_sse = target_sse = 0
    with connect() as connection:
        for st in completion["stations"]:
            folder = ROOT / st["station"]
            path = folder / "pollutants" / st["files"][0]["file"]
            export = read_export(path, {st["station"]: st["cpcb_site_id"]})
            columns = export["rows"][0]["values"]
            for col in columns:
                if col not in WEATHER:
                    continue
                unit, lo, hi = WEATHER[col]
                vals = [r["values"][col] for r in export["rows"]]
                available = [v for v in vals if v is not None]
                outside = [v for v in available if not lo <= v <= hi]
                runs = 0
                flat = 0
                last = None
                for value in vals:
                    runs = runs + 1 if value is not None and value == last else 1
                    if value is not None and runs >= 12:
                        flat += 1
                    last = value
                report["weather"].append(
                    {
                        "station_id": st["station_id"],
                        "station": st["station"],
                        "column": col,
                        "returned_hours": len(vals),
                        "reported_hours": len(available),
                        "missing_hours": len(vals) - len(available),
                        "minimum": min(available) if available else None,
                        "maximum": max(available) if available else None,
                        "range_screen_failures": len(outside),
                        "flatline_screen_hours": flat,
                        "unit_candidate": unit,
                        "unit_status": "protocol_candidate_not_station_verified",
                        "unit_reference": PROTOCOL,
                        "training_eligible": False,
                        "provider_quality_flags_supplied": False,
                        "note": "Range and flatline checks are screening evidence, not instrument validation; constant zero rainfall can be legitimate.",
                    }
                )
            for profile in report["weather"]:
                if (
                    profile["station_id"] == st["station_id"]
                    and profile["column"] == "BP"
                ):
                    profile["unit_status"] = "protocol_mmHg_vs_possible_hPa_unresolved"
                    profile["unit_reference"] = (
                        "https://caqm.nic.in/WriteReadData/LINKS/SPCB_Functioning_Review1a5eb8ee-b6e5-44ac-84e7-c29d79638eec.pdf"
                    )
                    profile["note"] = (
                        "Official protocol lists mmHg. Numerical plausibility as hPa is not sufficient to relabel or convert a station measurement."
                    )
            record = {
                "station_id": st["station_id"],
                "station": st["station"],
                "files_with_rows": len(export["rows"]),
                "reported_concentration_values": sum(
                    v is not None
                    for r in export["rows"]
                    for p, v in r["values"].items()
                    if p not in WEATHER
                ),
                "status": (
                    "source_empty_for_period"
                    if all(
                        v is None for r in export["rows"] for v in r["values"].values()
                    )
                    else "source_values_present"
                ),
            }
            with connection.cursor() as c:
                c.execute(
                    "SELECT interpreted_unit,provider_column,COUNT(*) slots,SUM(reported_value IS NOT NULL) reported FROM cpcb_export_values WHERE document_id=(SELECT id FROM source_documents WHERE source_code='cpcb_export' AND sha256=%s) GROUP BY interpreted_unit,provider_column",
                    (st["files"][0]["sha256"],),
                )
                report["unit_audit"].append(
                    {"station": st["station"], "columns": c.fetchall()}
                )
                # Current source views are joined explicitly; no period is selected by its error.
                c.execute(
                    "SELECT a.run_id,a.issue_time_utc,a.aqi,o.official_aqi,a.details_text FROM mumbai_current_aqi a JOIN mumbai_official_aqi o ON o.station_id=a.station_id AND o.issue_time_utc=a.issue_time_utc WHERE a.station_id=%s AND a.aqi IS NOT NULL AND o.official_aqi IS NOT NULL ORDER BY a.issue_time_utc",
                    (st["station_id"],),
                )
                pairs = c.fetchall()
                sse = sum((r["aqi"] - r["official_aqi"]) ** 2 for r in pairs)
                total_sse += sse
                record["pairs"] = len(pairs)
                record["squared_error_sum"] = sse
                if st["cpcb_site_id"] in (5392, 5397):
                    record["official_completeness_check"] = completeness_check(
                        c, st["station_id"], export
                    )
                    target_sse += sse
                    cases = []
                    for row in pairs:
                        error = abs(row["aqi"] - row["official_aqi"])
                        if error < 20:
                            continue
                        issue = row["issue_time_utc"]
                        windows = {}
                        extremes = []
                        for header, param in {
                            "PM2.5": "pm25",
                            "PM10": "pm10",
                            "NO2": "no2",
                            "SO2": "so2",
                            "CO": "co",
                            "OZONE": "o3",
                            "NH3": "nh3",
                        }.items():
                            values = source_window(
                                export,
                                header,
                                issue,
                                8 if param in ("co", "o3") else 24,
                            )
                            windows[param] = {
                                "count": len(values),
                                "mean": mean(v for _, v in values) if values else None,
                                "minimum": min((v for _, v in values), default=None),
                                "maximum": max((v for _, v in values), default=None),
                                "values": [
                                    {"start_utc": str(t), "value": v} for t, v in values
                                ],
                            }
                            extremes.extend(
                                {"parameter": param, "start_utc": str(t), "value": v}
                                for t, v in values
                                if v >= 999
                            )
                        o = windows["o3"]
                        oz = [v["value"] for v in o["values"]]
                        candidates = {
                            "ozone_available_8h_mean_with_high_ozone_1h_scale": ozone_one_hour(
                                o["mean"]
                            ),
                            "ozone_8h_max_on_1h_scale": (
                                ozone_one_hour(max(oz)) if oz else None
                            ),
                        }
                        c.execute(
                            "SELECT parameter_name,concentration,display_index,valid_hours,minimum_valid_hours,status,details_text FROM aqi_pollutant_windows WHERE run_id=%s AND station_id=%s AND issue_time_utc=%s",
                            (row["run_id"], st["station_id"], issue),
                        )
                        production = []
                        for w in c.fetchall():
                            details = json.loads(w.pop("details_text"))
                            w["input_quality_flags"] = details.get(
                                "input_quality_flags", []
                            )
                            w["input_hourly_ids"] = details["input_hourly_ids"]
                            production.append(w)
                        cases.append(
                            {
                                "issue_time_utc": str(issue),
                                "issue_time_ist": str(
                                    issue + timedelta(hours=5, minutes=30)
                                ),
                                "official_aqi": row["official_aqi"],
                                "calculated_aqi": row["aqi"],
                                "absolute_difference": error,
                                "dominant_calculated": json.loads(row["details_text"])[
                                    "dominant_pollutants"
                                ],
                                "raw_workbook_windows": windows,
                                "production_windows": production,
                                "raw_values_ge_999": extremes,
                                "diagnostic_candidates_not_adopted": candidates,
                                "ozone_candidate_matches_official": {
                                    p: v is not None
                                    and abs(v - row["official_aqi"]) <= 1
                                    for p, v in candidates.items()
                                },
                            }
                        )
                    cases.sort(key=lambda r: r["absolute_difference"], reverse=True)
                    record["tail_cases"] = cases
                    record["tail_summary"] = {
                        "hours_abs_difference_ge_20": len(cases),
                        "squared_error_sum": sum(
                            r["absolute_difference"] ** 2 for r in cases
                        ),
                        "hours_with_values_ge_999": sum(
                            bool(r["raw_values_ge_999"]) for r in cases
                        ),
                        "ozone_available_mean_matches_within_1": sum(
                            r["ozone_candidate_matches_official"][
                                "ozone_available_8h_mean_with_high_ozone_1h_scale"
                            ]
                            for r in cases
                        ),
                        "ozone_max_matches_within_1": sum(
                            r["ozone_candidate_matches_official"][
                                "ozone_8h_max_on_1h_scale"
                            ]
                            for r in cases
                        ),
                    }
                    qc_counterfactual(record)
            report["stations"].append(record)
            print("Investigated " + st["station"], flush=True)
            connection.commit()
    report["rmse_decomposition"] = {
        "all_station_squared_error_sum": total_sse,
        "bkc_iitm_and_bhandup_squared_error_sum": target_sse,
        "share_of_squared_error": target_sse / total_sse if total_sse else None,
    }
    report["limits"] = [
        "Official monthly exports do not identify their dominant pollutant or instrument-level QC.",
        "Alternative ozone/completeness calculations are diagnostic hypotheses, not adopted production rules.",
        "Unverified weather does not enter current AQI arithmetic.",
        "No automatic rejection at 999 or 1000 is introduced.",
    ]
    (BACKEND / "reports/data_foundation_review.json").write_text(
        json.dumps(report, indent=2, default=str) + "\n", encoding="utf-8"
    )
    readiness_path = BACKEND / "reports/data_readiness.json"
    ready = json.loads(readiness_path.read_bytes())
    ready["station_truth_status"] = [
        {
            "station_id": s["station_id"],
            "station": s["station"],
            "status": s["status"],
            "training_truth_eligible": s["status"] != "source_empty_for_period",
            "spatial_truth_eligible": s["status"] != "source_empty_for_period",
            "eligibility_note": "Data-present flag only; individual hours still require QC, units and coordinates.",
        }
        for s in report["stations"]
    ]
    readiness_path.write_text(
        json.dumps(ready, indent=2, default=str) + "\n", encoding="utf-8"
    )
    print(json.dumps(report["rmse_decomposition"]))


def enrich_review():
    """Persist evidence-based source eligibility and recheck stored ozone source quarters."""
    path = BACKEND / "reports/data_foundation_review.json"
    report = json.loads(path.read_bytes())
    completion = json.loads(
        (BACKEND / "reports/mumbai_data_completion.json").read_bytes()
    )
    index = {s["station_id"]: s for s in completion["stations"]}
    statuses = []
    with connect() as connection:
        with connection.cursor() as c:
            for sql in (
                (BACKEND / "sql/007_weather_and_latency.sql")
                .read_text(encoding="utf-8-sig")
                .split(";")
            ):
                if sql.strip():
                    c.execute(sql)
            c.execute(
                "SELECT station_id,latitude,longitude FROM mumbai_station_catalog"
            )
            coordinates = {r["station_id"]: r for r in c.fetchall()}
            for station in report["stations"]:
                sid = station["station_id"]
                geo = coordinates[sid]
                source = index[sid]
                status = station["status"]
                needs_review = source["cpcb_site_id"] == 5392
                coordinate_status = (
                    "verified_existing_metadata"
                    if geo["latitude"] is not None and geo["longitude"] is not None
                    else "unverified"
                )
                if source["cpcb_site_id"] == 5392:
                    coordinate_status = "conflicting_source_metadata"
                if status == "source_empty_for_period":
                    coordinate_status = "historical_only_not_currently_verified"
                eligible = status != "source_empty_for_period" and not needs_review
                value = {
                    "station_id": sid,
                    "station": station["station"],
                    "period_start_utc": source["coverage"][0]["start_utc"],
                    "period_end_exclusive_utc": source["coverage"][0][
                        "end_exclusive_utc"
                    ],
                    "source_workbook_sha256": source["files"][0]["sha256"],
                    "status": (
                        "source_reconciliation_required" if needs_review else status
                    ),
                    "coordinate_status": coordinate_status,
                    "training_truth_eligible": eligible,
                    "spatial_truth_eligible": eligible
                    and coordinate_status == "verified_existing_metadata",
                    "eligibility_note": "Station source gate only; each pollutant/hour must independently pass unit, coverage and QC checks.",
                }
                statuses.append(value)
                evidence = {
                    "workbook_sha256": source["files"][0]["sha256"],
                    "reported_concentration_values": station[
                        "reported_concentration_values"
                    ],
                    "returned_workbook_rows": station["files_with_rows"],
                    "review_report": "data_foundation_review.json",
                    "coordinate_evidence": report.get("coordinate_discovery", {}).get(
                        "receipts", []
                    ),
                }
                c.execute(
                    "INSERT INTO station_data_reviews VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s) ON DUPLICATE KEY UPDATE source_status=VALUES(source_status),coordinate_status=VALUES(coordinate_status),training_truth_eligible=VALUES(training_truth_eligible),spatial_truth_eligible=VALUES(spatial_truth_eligible),evidence_json=VALUES(evidence_json),reviewed_at_utc=VALUES(reviewed_at_utc)",
                    (
                        sid,
                        datetime.fromisoformat(source["coverage"][0]["start_utc"]),
                        datetime.fromisoformat(
                            source["coverage"][0]["end_exclusive_utc"]
                        ),
                        value["status"],
                        coordinate_status,
                        eligible,
                        value["spatial_truth_eligible"],
                        json.dumps(evidence),
                        datetime.now(timezone.utc).replace(tzinfo=None),
                    ),
                )
                if sid == 14 and station.get("tail_cases"):
                    c.execute(
                        "SELECT q.* FROM quarter_hour_observations q JOIN sensors se ON se.id=q.sensor_id WHERE se.station_id=14 AND se.parameter_name='o3' AND q.interval_start_utc>='2026-09-02 18:15:00' AND q.interval_end_utc<='2026-09-04 18:30:00' ORDER BY q.revision,q.id"
                    )
                    quarters = {q["interval_start_utc"]: q for q in c.fetchall()}
                    for case in station["tail_cases"]:
                        issue = datetime.fromisoformat(case["issue_time_utc"])
                        qs = [
                            q
                            for t, q in quarters.items()
                            if issue - timedelta(hours=8, minutes=15) <= t
                            and q["interval_end_utc"] <= issue - timedelta(minutes=15)
                            and q["reported_value"] is not None
                            and q["reported_value"] >= 0
                        ]
                        m = mean(q["reported_value"] for q in qs) if qs else None
                        candidate = ozone_one_hour(m)
                        case["source_quarter_diagnostic"] = {
                            "count": len(qs),
                            "mean": m,
                            "candidate_aqi": candidate,
                            "matches_official_within_one": candidate is not None
                            and abs(candidate - case["official_aqi"]) <= 1,
                            "provider_flagged_count": sum(
                                bool(q["has_flags"]) for q in qs
                            ),
                            "input_quarter_ids": [q["id"] for q in qs],
                        }
                    station["tail_summary"]["quarter_candidate_matches"] = sum(
                        q["source_quarter_diagnostic"]["matches_official_within_one"]
                        for q in station["tail_cases"]
                    )
        connection.commit()
    report["station_truth_status"] = statuses
    report["coordinate_resolution"] = (
        "Existing 22 coordinates retained; four missing current coordinates remain unverified. Conflicting and historical candidates are not promoted automatically."
    )
    path.write_text(json.dumps(report, indent=2, default=str) + "\n", encoding="utf-8")
    ready_path = BACKEND / "reports/data_readiness.json"
    ready = json.loads(ready_path.read_bytes())
    ready["station_truth_status"] = statuses
    ready["source_review_report"] = "data_foundation_review.json"
    ready["regulatory_parity_fully_validated"] = False
    ready_path.write_text(
        json.dumps(ready, indent=2, default=str) + "\n", encoding="utf-8"
    )
    print(
        "Persisted 26 station source/coordinate reviews; synthetic readings added: 0",
        flush=True,
    )


DATA_POLICY = {
    "version": "mumbai_core_data_use_v1",
    "bkc_iitm": {
        "decision": "exclude_supplied_period_from_training_and_spatial_truth",
        "reason": "Unresolved concentration versus official AQI mismatch; original records retained",
        "station_id": 36,
        "reinstatement": "New source evidence plus repeated reconciliation, not lower benchmark error",
    },
    "coordinates": {
        "decision": "exclude_unverified_coordinates_from_spatial_truth",
        "station_ids": [36, 37, 38, 39],
        "acceptance": "Current site identity and operator matched to authoritative station coordinates; no neighbourhood geocoding, stale-feed substitution or map-pixel inference",
    },
    "workbook_weather": {
        "decision": "exclude_until_station_unit_verified",
        "acceptance": "Unit label or station/operator metadata linked to original workbook; protocol units and plausible ranges alone are insufficient",
        "pressure": "mmHg versus hPa unresolved; no inferred conversion",
        "qc": "Range/flatline screens do not establish instrument quality",
    },
    "historical_weather": {
        "default": "strict_verified_as_issued",
        "default_view": "weather_verified_as_issued",
        "unknown_publication": "exclude_from_primary_weather_enabled_backtests; pollutant-history-only baseline remains possible",
        "scenario_view": "weather_assumed_8h_scenario",
        "scenario_use": "Supplementary sensitivity experiment only, labelled assumed availability; never pooled into strict headline scores",
        "scenario_minimum_initialization_age_hours": 8,
        "older_fallback": "Earlier cycle permitted only with actual initialization and unchanged issue recorded; no newer-run substitution",
        "prospective_evidence": "Successful complete exact-run retrieval proves availability by retrieval time only; store receipt and never backdate it to initialization",
        "time_alignment": "UTC exact validity join only until an explicit interval alignment policy is frozen; no silent nearest-hour shift",
        "sources": [
            "https://open-meteo.com/en/docs/single-runs-api",
            "https://open-meteo.com/en/docs/model-updates",
        ],
    },
    "reporting": {
        "raw_scoreboard": "Keep original full-source reconciliation metrics and exclusion counts visible",
        "no_test_filtering": "Do not remove high errors to claim improved model accuracy",
        "station_gate": "Each pollutant/hour still requires source semantics, units, QC and completeness; these views do not certify forecast skill",
    },
    "training_views": {
        "temporal_pollutants": "mumbai_training_pollutants",
        "spatial_pollutants": "mumbai_spatial_training_pollutants",
        "calculated_aqi": "mumbai_training_aqi",
        "measured_weather": "mumbai_verified_measured_weather",
    },
    "unreviewed_periods": "fail_closed_until_reviewed",
}


def weather_review(profile):
    return {
        "unit_status": profile["unit_status"],
        "confirmed_unit": None,
        "training_eligible": False,
        "reason": "No station-specific unit evidence in supplied export; do not infer units from value range or general protocol",
        "profile": profile,
    }


def apply_data_policy():
    """Materialize safe query interfaces without altering raw values or AQI arithmetic."""
    from helpers.serialization import digest

    path = BACKEND / "reports/data_foundation_review.json"
    report = json.loads(path.read_bytes())
    completion = json.loads(
        (BACKEND / "reports/mumbai_data_completion.json").read_bytes()
    )
    sources = {s["station_id"]: s for s in completion["stations"]}
    policy_hash = digest(DATA_POLICY)
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    with connect() as connection:
        with connection.cursor() as c:
            for sql in (
                (BACKEND / "sql/008_data_use_gates.sql")
                .read_text(encoding="utf-8")
                .split(";")
            ):
                if sql.strip():
                    c.execute(sql)
            c.execute(
                "INSERT IGNORE INTO data_use_policies(policy_sha256,policy_version,definition) VALUES(%s,%s,%s)",
                (policy_hash, DATA_POLICY["version"], json.dumps(DATA_POLICY)),
            )
            c.execute(
                "SELECT definition FROM data_use_policies WHERE policy_sha256=%s",
                (policy_hash,),
            )
            if json.loads(c.fetchone()["definition"]) != DATA_POLICY:
                raise ValueError("Stored policy changed")
            for profile in report["weather"]:
                review = weather_review(profile)
                c.execute(
                    "SELECT id FROM source_documents WHERE source_code='cpcb_export' AND sha256=%s",
                    (sources[profile["station_id"]]["files"][0]["sha256"],),
                )
                doc = c.fetchone()["id"]
                c.execute(
                    "INSERT INTO station_weather_reviews VALUES(%s,%s,%s,%s,NULL,0,%s,%s) ON DUPLICATE KEY UPDATE evidence_json=IF(training_eligible=0,VALUES(evidence_json),evidence_json),reviewed_at_utc=IF(training_eligible=0,VALUES(reviewed_at_utc),reviewed_at_utc)",
                    (
                        profile["station_id"],
                        doc,
                        profile["column"],
                        review["unit_status"],
                        json.dumps(review),
                        now,
                    ),
                )
            counts = {}
            for view in (
                "mumbai_training_pollutants",
                "mumbai_spatial_training_pollutants",
                "mumbai_training_aqi",
                "mumbai_verified_measured_weather",
                "weather_verified_as_issued",
                "weather_assumed_8h_scenario",
            ):
                c.execute("SELECT COUNT(*) n FROM " + view)
                counts[view] = c.fetchone()["n"]
            for view in (
                "mumbai_training_pollutants",
                "mumbai_spatial_training_pollutants",
                "mumbai_training_aqi",
            ):
                c.execute("SELECT COUNT(*) n FROM " + view + " WHERE station_id=36")
                if c.fetchone()["n"]:
                    raise ValueError("BKC exclusion failed")
            c.execute(
                "SELECT COUNT(*) n FROM mumbai_spatial_training_pollutants WHERE station_id IN (36,37,38,39)"
            )
            if c.fetchone()["n"]:
                raise ValueError("Unverified coordinate exclusion failed")
            c.execute(
                "SELECT station_id,source_status,coordinate_status,training_truth_eligible,spatial_truth_eligible FROM station_data_reviews ORDER BY station_id"
            )
            reviews = c.fetchall()
        connection.commit()
    result = {
        "version": DATA_POLICY["version"],
        "policy_sha256": policy_hash,
        "definition": DATA_POLICY,
        "applied_at_utc": str(now),
        "view_rows": counts,
        "station_reviews": reviews,
        "raw_values_changed": False,
        "aqi_formula_changed": False,
        "models_trained": False,
    }
    report["data_use_policy"] = result
    path.write_text(json.dumps(report, indent=2, default=str) + "\n", encoding="utf-8")
    path = BACKEND / "reports/data_readiness.json"
    ready = json.loads(path.read_bytes())
    ready["data_use_policy"] = result
    path.write_text(json.dumps(ready, indent=2, default=str) + "\n", encoding="utf-8")
    print(
        json.dumps(
            {"policy_sha256": policy_hash, "views": counts, "raw_values_changed": False}
        ),
        flush=True,
    )


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--apply-policy",
        action="store_true",
        help="Apply reviewed data-use gates without rereading workbooks or running models",
    )
    args = parser.parse_args()
    if not args.apply_policy:
        main()
        enrich_review()
    apply_data_policy()
