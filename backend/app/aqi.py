"""CPCB-style rolling AQI calculations with explicit completeness and method limits."""

import math
from datetime import timedelta
from decimal import Decimal, ROUND_HALF_UP
from statistics import mean

# Continuous upper anchors match the government-hosted reference calculator.
ANCHORS = {
    "pm25": (30, 60, 90, 120, 250),
    "pm10": (50, 100, 250, 350, 430),
    "no2": (40, 80, 180, 280, 400),
    "so2": (40, 80, 380, 800, 1600),
    "co": (1, 2, 10, 17, 34),
    "o3": (50, 100, 168, 208),
    "nh3": (200, 400, 800, 1200, 1800),
}
INDICES = (50, 100, 200, 300, 400)
UNITS = {p: "mg/m3" if p == "co" else "ug/m3" for p in ANCHORS}
CATEGORIES = (
    (50, "Good"),
    (100, "Satisfactory"),
    (200, "Moderate"),
    (300, "Poor"),
    (400, "Very Poor"),
    (500, "Severe"),
)
HOUR = timedelta(hours=1)


def round_half_up(value):
    return int(Decimal(str(value)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def category(index):
    if index is None:
        return None
    if not math.isfinite(index) or not 0 <= index <= 500:
        raise ValueError("Display AQI must be between zero and 500")
    return next(label for upper, label in CATEGORIES if index <= upper)


def subindex(parameter, concentration, unit):
    """Convert an already averaged concentration, never an hourly screening reading."""
    if parameter not in ANCHORS:
        raise ValueError("Not an implemented AQI constituent: " + parameter)
    if unit != UNITS[parameter]:
        raise ValueError("Wrong unit for " + parameter)
    result = {
        "status": "missing_concentration",
        "uncapped_index": None,
        "display_index": None,
        "category": None,
        "flags": [],
    }
    if concentration is None:
        return result
    if (
        isinstance(concentration, bool)
        or not math.isfinite(concentration)
        or concentration < 0
    ):
        result["status"] = "invalid_concentration"
        return result
    if parameter == "o3" and concentration > 208:
        result.update(
            status="ozone_1h_method_review_required",
            flags=["high_ozone_requires_1h_convention_review"],
        )
        return result
    previous_c = previous_i = 0
    for upper_c, upper_i in zip(ANCHORS[parameter], INDICES):
        if concentration <= upper_c:
            value = previous_i + (concentration - previous_c) * (
                upper_i - previous_i
            ) / (upper_c - previous_c)
            break
        previous_c, previous_i = upper_c, upper_i
    else:
        # Verified last-segment continuation: PM2.5 reaches 500 at 380, PM10 at 510.
        bounds = ANCHORS[parameter]
        value = 400 + (concentration - bounds[-1]) * 100 / (bounds[-1] - bounds[-2])
    display = min(500, round_half_up(value))
    result.update(
        status="available",
        uncapped_index=value,
        display_index=display,
        category=category(display),
    )
    if value > 500:
        result["flags"].append("display_capped_at_500")
    return result


def average_window(rows, issue_time, hours, minimum_valid):
    """Use only full hourly intervals ending by issue_time; quality is supplied explicitly."""
    if hours not in (8, 24) or not 1 <= minimum_valid <= hours:
        raise ValueError("Invalid averaging window")
    begin = issue_time - hours * HOUR
    selected, seen = [], set()
    for row in rows:
        start, end = row["interval_start_utc"], row["interval_end_utc"]
        if end - start != HOUR:
            raise ValueError("Expected hourly inputs")
        if start < begin or end > issue_time:
            continue
        if (start - begin).total_seconds() % 3600:
            raise ValueError("Hourly input is not aligned to issue time")
        if start in seen:
            raise ValueError("Duplicate input hour")
        seen.add(start)
        value = row["reconstructed_value"]
        if (
            row["eligible_quality_strict"]
            and value is not None
            and not isinstance(value, bool)
            and math.isfinite(value)
            and value >= 0
        ):
            selected.append(row)
    selected.sort(key=lambda row: row["interval_start_utc"])
    count = len(selected)
    valid = count >= minimum_valid
    latest = selected[-1]["interval_end_utc"] if selected else None
    flags = []
    if count < hours:
        flags.append("incomplete_window")
    if not valid:
        flags.append("insufficient_valid_hours")
    if latest is not None and latest < issue_time:
        flags.append("latest_hour_unavailable")
    return {
        "window_start_utc": begin,
        "window_end_utc": issue_time,
        "window_hours": hours,
        "minimum_valid_hours": minimum_valid,
        "valid_hours": count,
        "excluded_or_missing_hours": hours - count,
        "concentration": (
            mean(row["reconstructed_value"] for row in selected) if valid else None
        ),
        "latest_valid_end_utc": latest,
        "reading_age_hours": (
            (issue_time - latest).total_seconds() / 3600 if latest else None
        ),
        "input_hourly_ids": [row["id"] for row in selected],
        "status": "available" if valid else "insufficient_valid_hours",
        "flags": flags,
    }


def pollutant_result(parameter, rows, issue_time):
    hours, minimum = (8, 8) if parameter in ("co", "o3") else (24, 16)
    if parameter not in ANCHORS:
        raise ValueError(
            "NO and NOx are not NAQI components; Pb is unavailable in this layer"
        )
    if any(row["reconstructed_unit"] != UNITS[parameter] for row in rows):
        raise ValueError("Source unit mismatch")
    result = average_window(rows, issue_time, hours, minimum)
    result.update(parameter=parameter, unit=UNITS[parameter], issue_time_utc=issue_time)
    index = subindex(parameter, result["concentration"], UNITS[parameter])
    result.update(
        uncapped_index=index["uncapped_index"],
        display_index=index["display_index"],
        category=index["category"],
    )
    result["flags"].extend(index["flags"])
    if result["status"] == "available":
        result["status"] = index["status"]
    return result


def station_result(pollutants, issue_time):
    if len({p["parameter"] for p in pollutants}) != len(pollutants):
        raise ValueError("Duplicate pollutant result")
    if any(p["issue_time_utc"] != issue_time for p in pollutants):
        raise ValueError("Mixed issue times")
    available = [p for p in pollutants if p["status"] == "available"]
    have_pm = any(p["parameter"] in ("pm25", "pm10") for p in available)
    flags = []
    if len(available) < 3:
        flags.append("fewer_than_three_valid_pollutants")
    if not have_pm:
        flags.append("no_valid_pm_component")
    review = any(p["status"] == "ozone_1h_method_review_required" for p in pollutants)
    if review:
        flags.append("high_ozone_method_unresolved")
    status = (
        "method_review_required"
        if review
        else "insufficient_data" if flags else "calculated"
    )
    value = (
        max((p["display_index"] for p in available), default=None)
        if status == "calculated"
        else None
    )
    dominant = sorted(
        p["parameter"]
        for p in available
        if value is not None and p["display_index"] == value
    )
    return {
        "issue_time_utc": issue_time,
        "status": status,
        "aqi": value,
        "category": category(value),
        "valid_pollutants": len(available),
        "dominant_pollutants": dominant,
        "flags": flags,
        "label": "Calculated CPCB-style AQI from reconstructed concentrations; not official CPCB AQI",
    }
