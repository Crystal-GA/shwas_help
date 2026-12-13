"""Build versioned hourly grids; optionally recheck selected source hours. Never impute."""

import argparse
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
END = datetime(2026, 11, 26, 18, 30)
LOCATIONS = (3409482, 6945)
HOUR = timedelta(hours=1)
MASS_UNITS = {
    "co": "mg/m3",
    "no": "ug/m3",
    "no2": "ug/m3",
    "nox": None,
    "so2": "ug/m3",
    "o3": "ug/m3",
    "pm25": "ug/m3",
    "pm10": "ug/m3",
}
BLOCKING = {
    "missing_hour",
    "missing_reported_value",
    "negative_reported_value",
    "nonfinite_value",
    "provider_flagged",
    "provider_flag_status_unknown",
    "invalid_completeness",
    "completeness_unknown",
    "partial_hour",
    "unsupported_unit",
    "suspect_flatline_12h",
    "pm_size_inconsistency",
}


def encoded(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def sha(value):
    return hashlib.sha256(encoded(value).encode()).hexdigest()


def unit_name(unit):
    return (
        unit.strip()
        .lower()
        .replace("\u00b5", "u")
        .replace("\u03bc", "u")
        .replace("\u00b3", "3")
        .replace(" ", "")
    )


def transform(parameter, value, unit):
    """Keep gases in native mixing-ratio units until reference conditions are verified."""
    unit = unit_name(unit)
    target = MASS_UNITS.get(parameter)
    if parameter not in MASS_UNITS:
        return None, unit, None, target, "unsupported_unit"
    if unit in ("ppb", "ppm") and parameter not in ("pm25", "pm10"):
        native = value * 1000 if value is not None and unit == "ppm" else value
        status = (
            "nox_mass_basis_unverified"
            if parameter == "nox"
            else "gas_reference_conditions_unverified"
        )
        return native, "ppb", None, target, status
    if target and unit in ("ug/m3", "mg/m3"):
        factor = 1 if unit == target else (1000 if unit == "mg/m3" else 0.001)
        mass = value * factor if value is not None else None
        return mass, target, mass, target, "mass_unit_only_no_provider_reconciliation"
    return None, unit, None, target, "unsupported_unit"


def flag_series(rows):
    """Trailing-only exact flatline warning: never inspect later hours."""
    last_value = last_time = None
    run = 0
    for row in rows:
        value = row["normalized_value"]
        continuous = (
            last_time is not None and row["interval_start_utc"] - last_time == HOUR
        )
        run = (
            run + 1
            if value is not None and value == last_value and continuous
            else (1 if value is not None else 0)
        )
        if run >= 12:
            row["qc_flags"].append("suspect_flatline_12h")
        last_value, last_time = value, row["interval_start_utc"]


def build_slot(sensor, start, raw):
    flags = []
    value = raw["reported_value"] if raw else None
    if raw is None:
        flags.append("missing_hour")
    else:
        flags.extend(json.loads(raw["qc_flags"]))
        if value is None:
            flags.append("missing_reported_value")
        elif not math.isfinite(value):
            flags.append("nonfinite_value")
            value = None
        elif value < 0:
            flags.append("negative_reported_value")
        if raw["has_flags"] is None:
            flags.append("provider_flag_status_unknown")
        elif raw["has_flags"]:
            flags.append("provider_flagged")
        completeness = raw["percent_complete"]
        if completeness is None:
            flags.append("completeness_unknown")
        elif not math.isfinite(completeness) or not 0 <= completeness <= 100:
            flags.append("invalid_completeness")
        elif completeness < 100:
            flags.append("partial_hour")
    native, unit, mass, mass_unit, status = transform(
        sensor["parameter_name"],
        value,
        raw["reported_unit"] if raw else sensor["original_unit"],
    )
    if status == "unsupported_unit":
        flags.append(status)
    if (
        sensor["parameter_name"] in ("pm25", "pm10")
        and value is not None
        and value > 1000
    ):
        flags.append("above_1000_extreme")
    return dict(
        sensor_id=sensor["id"],
        raw_observation_id=raw["id"] if raw else None,
        interval_start_utc=start,
        interval_end_utc=start + HOUR,
        normalized_value=native,
        normalized_unit=unit,
        regulatory_mass_value=mass,
        regulatory_mass_unit=mass_unit,
        conversion_status=status,
        percent_complete=raw["percent_complete"] if raw else None,
        qc_flags=flags,
    )


def finalize(rows):
    for row in rows:
        row["qc_flags"] = sorted(set(row["qc_flags"]))
        row["eligible_native_strict"] = row[
            "normalized_value"
        ] is not None and not BLOCKING.intersection(row["qc_flags"])
        row["eligible_mass_strict"] = (
            row["eligible_native_strict"] and row["regulatory_mass_value"] is not None
        )
        content = {k: str(v) if isinstance(v, datetime) else v for k, v in row.items()}
        row["content_sha256"] = sha(content)


def verify_sources(cursor, env):
    """Small live audit: same-provider agreement does not establish official parity."""
    from clients.openaq import Client

    client = Client(env["OPENAQ_API_KEY"])
    checks = []
    targets = [
        (6945, "pm25", datetime(2026, 9, 8, 10, 30)),
        (6945, "pm10", datetime(2026, 9, 8, 10, 30)),
        (6945, "co", datetime(2026, 9, 1, 5, 30)),
        (3409482, "co", datetime(2026, 9, 1, 5, 30)),
    ]

    def stamp(t):
        return t.isoformat() + "Z"

    for location, parameter, start in targets:
        cursor.execute(
            """SELECT r.*, se.upstream_sensor_id FROM raw_observations r
            JOIN sensors se ON se.id=r.sensor_id JOIN stations st ON st.id=se.station_id
            WHERE st.upstream_location_id=%s AND se.parameter_name=%s AND r.interval_start_utc=%s
            AND r.interval_end_utc=%s ORDER BY r.revision DESC LIMIT 1""",
            (location, parameter, start, start + HOUR),
        )
        raw = cursor.fetchone()
        if raw is None:
            raise ValueError("Source audit target is missing")
        check = {
            "location_id": location,
            "parameter": parameter,
            "sensor_id": raw["upstream_sensor_id"],
            "start_utc": stamp(start),
            "end_utc": stamp(start + HOUR),
            "stored_value": raw["reported_value"],
            "stored_unit": raw["reported_unit"],
            "checked_at_utc": datetime.now(timezone.utc).isoformat(),
        }
        for endpoint in ("hours", "measurements"):
            try:
                response, checksum = client.get(
                    f"sensors/{raw['upstream_sensor_id']}/{endpoint}",
                    {
                        "datetime_from": stamp(start),
                        "datetime_to": stamp(start + HOUR),
                        "limit": 1000,
                        "page": 1,
                    },
                )
                records = response["results"]
                if len(records) >= 1000:
                    raise RuntimeError("sample_pagination_unverified")
                compact = [
                    {
                        "value": r.get("value"),
                        "unit": r["parameter"]["units"],
                        "parameter": r["parameter"]["name"],
                        "period": r["period"],
                        "coverage": r.get("coverage"),
                        "flagInfo": r.get("flagInfo"),
                    }
                    for r in records
                ]
                check[endpoint] = {"response_sha256": checksum, "records": compact}
                if endpoint == "hours":
                    exact = [
                        r
                        for r in records
                        if r["period"]["datetimeFrom"]["utc"] == stamp(start)
                        and r["period"]["datetimeTo"]["utc"] == stamp(start + HOUR)
                    ]
                    check["hourly_value_unit_match"] = (
                        len(exact) == 1
                        and exact[0]["value"] == raw["reported_value"]
                        and exact[0]["parameter"]["units"] == raw["reported_unit"]
                        and exact[0]["parameter"]["name"] == parameter
                    )
            except RuntimeError as error:
                check[endpoint] = {"error": str(error)}
                if "rate_limited" in str(error):
                    checks.append(check)
                    return checks
        checks.append(check)
    return checks
