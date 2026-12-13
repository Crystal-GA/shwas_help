"""Versioned AQI input selection; stored source QC is never changed."""

import json
import math

POLICIES = ("partial_hour_means_v1", "strict")


def eligible(row, policy):
    if policy not in POLICIES:
        raise ValueError("Unknown input quality policy")
    if row["eligible_quality_strict"]:
        return True
    if policy == "strict":
        return False
    flags = row["qc_flags"]
    flags = set(json.loads(flags) if isinstance(flags, str) else flags)
    value = row["reconstructed_value"]
    return (
        0 < row["quarter_count"] <= 4
        and value is not None
        and not isinstance(value, bool)
        and math.isfinite(value)
        and value >= 0
        and flags <= {"missing_quarters"}
    )


def prepare_history(rows, policy):
    return [{**r, "eligible_quality_strict": eligible(r, policy)} for r in rows]


def annotate_window(result, history, policy):
    selected = set(result["input_hourly_ids"])
    used = [r for r in history if r["id"] in selected]
    partial = [r["id"] for r in used if r["quarter_count"] < 4]
    result["input_quality_policy"] = policy
    result["partial_input_hour_ids"] = partial
    result["observed_source_quarters"] = sum(r["quarter_count"] for r in used)
    result["expected_source_quarters"] = 4 * result["window_hours"]
    if partial:
        result["flags"].append("includes_partial_source_hours")
    return result
