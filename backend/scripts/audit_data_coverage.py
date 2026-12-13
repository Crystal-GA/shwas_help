"""Audit imported MMR data and forecast sample availability; read-only MySQL, no API calls."""

import csv
import hashlib
import json
import math
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pymysql
from dotenv import dotenv_values

BACKEND = Path(__file__).resolve().parents[1]
START = datetime(2026, 8, 31, 18, 30)
STOP = datetime(2026, 11, 26, 18, 30)
HOURS = 2088
LAGS = (0, 1, 2, 3, 6, 12, 24, 48)
HORIZONS = (1, 6, 12, 24)
IST = timedelta(hours=5, minutes=30)
OUTPUT = BACKEND / "reports/data_readiness.json"


def longest_false_run(mask):
    longest = current = 0
    for value in mask:
        current = 0 if value else current + 1
        longest = max(longest, current)
    return longest


def low_coverage_runs(counts, threshold=3):
    runs = []
    begin = None
    for i, n in enumerate([*counts, threshold]):
        if n < threshold and begin is None:
            begin = i
        if n >= threshold and begin is not None:
            runs.append(
                {
                    "start_ist": (START + IST + timedelta(hours=begin)).isoformat()
                    + "+05:30",
                    "end_exclusive_ist": (START + IST + timedelta(hours=i)).isoformat()
                    + "+05:30",
                    "hours": i - begin,
                }
            )
            begin = None
    return sorted(runs, key=lambda r: r["hours"], reverse=True)


def forecast_origins(mask, horizon, lags=LAGS):
    """An observed issue hour and prior lags are inputs; only the target is future."""
    if horizon < 1 or not lags or min(lags) < 0:
        raise ValueError("Invalid horizon or lag")
    return [
        i
        for i in range(max(lags), len(mask) - horizon)
        if mask[i + horizon] and all(mask[i - lag] for lag in lags)
    ]


def finite_nonnegative(value):
    return (
        value is not None
        and not isinstance(value, bool)
        and math.isfinite(value)
        and value >= 0
    )


def main():
    env = dotenv_values(BACKEND / ".env")
    if (
        env.get("MYSQL_DATABASE") != "shwas_v2"
        or env.get("MYSQL_HOST") not in ("localhost", "127.0.0.1")
        or env.get("MYSQL_PORT") != "3306"
    ):
        raise ValueError("Unexpected database target")
    mapping_path = BACKEND / "reports/station_sensor_map.csv"
    with mapping_path.open(encoding="utf-8-sig", newline="") as f:
        mapping = list(csv.DictReader(f))
    mapped = {int(r["openaq_location_id"]) for r in mapping}
    source_report = json.loads((BACKEND / "reports/normalization.json").read_bytes())
    policy = source_report["policy_id"]
    feeds = []
    by_station = defaultdict(list)
    masks = {}
    fingerprint = hashlib.sha256()
    with pymysql.connect(
        host=env["MYSQL_HOST"],
        port=3306,
        user=env["MYSQL_USER"],
        password=env["MYSQL_PASSWORD"],
        database="shwas_v2",
        charset="utf8mb4",
        cursorclass=pymysql.cursors.DictCursor,
        read_timeout=90,
    ) as connection:
        with connection.cursor() as c:
            c.execute("SET time_zone = '+00:00'")
            c.execute("START TRANSACTION READ ONLY")
            c.execute(
                "SELECT policy_sha256,definition FROM normalization_policies WHERE id=%s",
                (policy,),
            )
            parent = c.fetchone()
            if not parent or parent["policy_sha256"] != source_report["policy_sha256"]:
                raise ValueError("Normalization report fingerprint mismatch")
            definition = json.loads(parent["definition"])
            if definition["start_utc"] != str(START) or definition[
                "end_exclusive_utc"
            ] != str(STOP):
                raise ValueError("Unexpected normalization dates")
            c.execute("SELECT COUNT(*) n FROM raw_observations")
            raw_count = c.fetchone()["n"]
            c.execute("SELECT COUNT(*) n FROM normalized_hourly")
            normalized_count = c.fetchone()["n"]
            c.execute(
                "SELECT se.*,st.upstream_location_id,st.name station_name,st.latitude,st.longitude,st.provider_name FROM sensors se JOIN stations st ON st.id=se.station_id ORDER BY st.upstream_location_id,se.parameter_name"
            )
            sensors = c.fetchall()
            for sensor in sensors:
                c.execute(
                    "SELECT interval_start_utc,interval_end_utc,raw_observation_id,normalized_value,normalized_unit,regulatory_mass_value,conversion_status,eligible_native_strict,eligible_mass_strict,qc_flags,content_sha256 FROM normalized_hourly WHERE policy_id=%s AND sensor_id=%s ORDER BY interval_start_utc",
                    (policy, sensor["id"]),
                )
                rows = c.fetchall()
                if len(rows) != HOURS or any(
                    r["interval_start_utc"] != START + timedelta(hours=i)
                    or r["interval_end_utc"] != START + timedelta(hours=i + 1)
                    for i, r in enumerate(rows)
                ):
                    raise ValueError(
                        "Incomplete, duplicate or misaligned normalized grid"
                    )
                for row in rows:
                    fingerprint.update(
                        f"{sensor['id']}:{row['content_sha256']}\n".encode()
                    )
                recorded = [r["raw_observation_id"] is not None for r in rows]
                native = [
                    bool(r["eligible_native_strict"])
                    and finite_nonnegative(r["normalized_value"])
                    for r in rows
                ]
                mass = [
                    bool(r["eligible_mass_strict"])
                    and finite_nonnegative(r["regulatory_mass_value"])
                    for r in rows
                ]
                flags = Counter(f for r in rows for f in json.loads(r["qc_flags"]))
                monthly = {}
                for month in ("2026-09", "2026-10", "2026-11"):
                    ids = [
                        i
                        for i, r in enumerate(rows)
                        if (r["interval_start_utc"] + IST).strftime("%Y-%m") == month
                    ]
                    monthly[month] = {
                        "expected_hours": len(ids),
                        "recorded_hours": sum(recorded[i] for i in ids),
                        "native_strict_hours": sum(native[i] for i in ids),
                        "native_strict_percent": round(
                            100 * sum(native[i] for i in ids) / len(ids), 2
                        ),
                    }
                samples = {str(h): len(forecast_origins(native, h)) for h in HORIZONS}
                feed = {
                    "location_id": sensor["upstream_location_id"],
                    "station": sensor["station_name"],
                    "parameter": sensor["parameter_name"],
                    "sensor_id": sensor["id"],
                    "upstream_sensor_id": sensor["upstream_sensor_id"],
                    "reported_unit": sensor["original_unit"],
                    "normalized_units": sorted({r["normalized_unit"] for r in rows}),
                    "expected_hours": HOURS,
                    "recorded_hours": sum(recorded),
                    "native_strict_hours": sum(native),
                    "native_strict_percent": round(100 * sum(native) / HOURS, 2),
                    "mass_strict_hours": sum(mass),
                    "longest_missing_record_run_hours": longest_false_run(recorded),
                    "longest_unusable_native_run_hours": longest_false_run(native),
                    "first_recorded_start_ist": next(
                        (
                            (r["interval_start_utc"] + IST).isoformat() + "+05:30"
                            for r in rows
                            if r["raw_observation_id"] is not None
                        ),
                        None,
                    ),
                    "last_recorded_end_ist": next(
                        (
                            (r["interval_end_utc"] + IST).isoformat() + "+05:30"
                            for r in reversed(rows)
                            if r["raw_observation_id"] is not None
                        ),
                        None,
                    ),
                    "conversion_status_counts": dict(
                        Counter(r["conversion_status"] for r in rows)
                    ),
                    "qc_flag_counts": dict(flags),
                    "monthly": monthly,
                    "potential_forecast_samples_strict_lags": samples,
                    "coverage_candidate": sum(native) / HOURS >= 0.70
                    and samples["24"] >= 168,
                }
                if (len(feeds) + 1) % 50 == 0:
                    print(
                        f"Audited {len(feeds)+1}/{len(sensors)} pollutant feeds",
                        flush=True,
                    )
                feeds.append(feed)
                by_station[sensor["upstream_location_id"]].append(feed)
                masks[(sensor["upstream_location_id"], sensor["parameter_name"])] = (
                    native
                )
            c.execute("SELECT COUNT(*) n FROM raw_observations")
            assert c.fetchone()["n"] == raw_count
            c.execute("SELECT COUNT(*) n FROM normalized_hourly")
            assert c.fetchone()["n"] == normalized_count
            connection.rollback()
    stations = []
    empty_mask = (False,) * HOURS
    for location, fs in by_station.items():
        pm = {f["parameter"]: f for f in fs if f["parameter"] in ("pm25", "pm10")}
        paired = [
            all(masks.get((location, p), empty_mask)[i] for p in ("pm25", "pm10"))
            for i in range(HOURS)
        ]
        native_three = [
            sum(
                masks.get((location, p), empty_mask)[i]
                for p in ("pm25", "pm10", "no2", "so2", "co", "o3")
            )
            >= 3
            and any(masks.get((location, p), empty_mask)[i] for p in ("pm25", "pm10"))
            for i in range(HOURS)
        ]
        station = {
            "location_id": location,
            "station": fs[0]["station"],
            "pollutants": [f["parameter"] for f in fs],
            "pm25_strict_percent": pm.get("pm25", {}).get("native_strict_percent", 0),
            "pm10_strict_percent": pm.get("pm10", {}).get("native_strict_percent", 0),
            "simultaneous_strict_pm_hours": sum(paired),
            "simultaneous_three_criteria_native_hours": sum(native_three),
            "both_pm_coverage_candidates": len(pm) == 2
            and all(f["coverage_candidate"] for f in pm.values()),
            "mass_conversion_pending_pollutants": [
                f["parameter"]
                for f in fs
                if any(
                    "unverified" in status for status in f["conversion_status_counts"]
                )
            ],
            "reference_reconciliation": (
                "limited_reference_dates_only"
                if location in (6945, 3409482)
                else "not_yet_reconciled_against_CPCB_export"
            ),
            "ward_assignment": "unverified",
            "geographic_scope": "MMR_discovery_box_not_BMC_boundary_validation",
            "request_pollutants": [
                "PM2.5",
                "PM10",
                "NO2",
                "SO2",
                "CO",
                "OZONE",
                "NH3 if available",
            ],
            "request_dates": "1 September to 26 November 2026 inclusive; hourly concentrations plus official hourly AQI",
            "feeds": fs,
        }
        stations.append(station)
    stations.sort(
        key=lambda s: (
            not s["both_pm_coverage_candidates"],
            -min(s["pm25_strict_percent"], s["pm10_strict_percent"]),
        )
    )
    spatial = {}
    for parameter in ("pm25", "pm10"):
        counts = [
            sum(mask[i] for (loc, p), mask in masks.items() if p == parameter)
            for i in range(HOURS)
        ]
        spatial[parameter] = {
            "minimum_simultaneous_stations": min(counts),
            "maximum_simultaneous_stations": max(counts),
            "hours_with_at_least_3_stations": sum(n >= 3 for n in counts),
            "hours_with_at_least_10_stations": sum(n >= 10 for n in counts),
            "hours_all_35_stations": sum(n == 35 for n in counts),
            "longest_periods_below_three_stations": low_coverage_runs(counts)[:10],
        }
    weather = {
        p: {
            "mapped_sensors": sum(r["parameter_name"] == p for r in mapping),
            "imported_sensors": sum(s["parameter_name"] == p for s in sensors),
        }
        for p in ("wind_speed", "wind_direction", "temperature", "relativehumidity")
    }
    not_imported = []
    for location in sorted(mapped - set(by_station)):
        rs = [r for r in mapping if int(r["openaq_location_id"]) == location]
        not_imported.append(
            {
                "location_id": location,
                "station": rs[0]["station_name"],
                "mapping_exclusion_reasons": sorted(
                    {r["exclusion_reasons"] for r in rs}
                ),
                "requires_recheck_before_import": True,
            }
        )
    summary = {
        "mapped_locations": len(mapped),
        "imported_stations": len(stations),
        "pollutant_feeds": len(feeds),
        "raw_observations": raw_count,
        "selected_policy_grid_rows": sum(f["expected_hours"] for f in feeds),
        "recorded_grid_hours": sum(f["recorded_hours"] for f in feeds),
        "native_strict_grid_hours": sum(f["native_strict_hours"] for f in feeds),
        "mass_strict_grid_hours": sum(f["mass_strict_hours"] for f in feeds),
        "both_pm_coverage_candidate_stations": sum(
            s["both_pm_coverage_candidates"] for s in stations
        ),
        "candidate_feeds_by_pollutant": dict(
            Counter(f["parameter"] for f in feeds if f["coverage_candidate"])
        ),
        "mapped_but_not_imported_locations": len(not_imported),
    }
    report = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "window_start_ist": "2026-09-01T00:00:00+05:30",
        "window_stop_exclusive_ist": "2026-11-27T00:00:00+05:30",
        "normalization_policy_id": policy,
        "normalization_policy_sha256": parent["policy_sha256"],
        "input_sha256": fingerprint.hexdigest(),
        "code_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "mapping_sha256": hashlib.sha256(mapping_path.read_bytes()).hexdigest(),
        "database_modified": False,
        "api_requests": 0,
        "screening_criteria": {
            "minimum_native_strict_coverage_percent": 70,
            "minimum_24h_target_samples": 168,
            "lags_hours": LAGS,
            "horizons_hours": HORIZONS,
            "meaning": "Planning thresholds only. Candidate does not mean validated forecast accuracy, correct gas semantics, or official AQI.",
        },
        "summary": summary,
        "download_priorities": {
            "coverage_repair": [
                {
                    "location_id": s["location_id"],
                    "station": s["station"],
                    "pm25_strict_percent": s["pm25_strict_percent"],
                    "pm10_strict_percent": s["pm10_strict_percent"],
                    "request": s["request_dates"],
                    "parameters": s["request_pollutants"],
                }
                for s in reversed(stations)
                if not s["both_pm_coverage_candidates"]
            ],
            "reference_validation": [
                {
                    "location_id": s["location_id"],
                    "station": s["station"],
                    "destination": f"data/download/cpcb/Mumbai/{s['station']}/pollutants",
                    "request": "Hourly concentration export for 16 to 23 September 2026 inclusive, with official hourly AQI for September; score 17 to 23 September after preceding history",
                }
                for s in stations
                if s["both_pm_coverage_candidates"] and ", Mumbai -" in s["station"]
            ][:6],
        },
        "stations": stations,
        "simultaneous_spatial_coverage": spatial,
        "station_weather": weather,
        "mapped_not_imported": not_imported,
        "limitations": [
            "Native-strict screening uses the bulk normalization policy. The adopted partial-quarter AQI rule is not blindly transferred to unverified hourly feeds.",
            "Gas mixing-ratio to mass semantics remain pending; ppm/ppb must not be silently treated as concentration mass units.",
            "No weather is imported. Weather availability and historical issue-time forecasting provenance still need validation.",
            "A forecast sample count checks pollutant lag and target availability only; rolling features, weather and chronological split boundaries can reduce it.",
            "MMR search bounds do not establish Mumbai municipal jurisdiction, ward identity or precise station-coordinate accuracy.",
            "This is a stored historical snapshot through 26 November, not proof of a current live feed. No model was trained or evaluated.",
        ],
    }
    temp = OUTPUT.with_suffix(".tmp")
    temp.write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    temp.replace(OUTPUT)
    print(
        json.dumps(
            {
                "summary": summary,
                "spatial": spatial,
                "weather": weather,
                "pm_candidates": [
                    s["station"] for s in stations if s["both_pm_coverage_candidates"]
                ],
                "report": str(OUTPUT),
            },
            indent=2,
        ),
        flush=True,
    )


if __name__ == "__main__":
    main()
