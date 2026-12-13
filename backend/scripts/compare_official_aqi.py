"""Compare supplied BKC official hourly AQI with frozen calculated results. Never tune formulas."""

import argparse
import calendar
import hashlib
import json
import math
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from statistics import mean
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import pymysql
from dotenv import dotenv_values

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))
from app.aqi import category, ANCHORS, pollutant_result, station_result, subindex
from app.input_quality import POLICIES
from reconcile_cpcb import (
    VALIDATION_SCOPES,
    scope_config,
    scope_report,
    EXPANSION_STATIONS,
)

NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
IST = timedelta(hours=5, minutes=30)


def parse_matrix(rows, year, month):
    header = rows[0]
    if header.get("A") != "Date" or any(
        header.get(chr(66 + h)) != f"{h:02}:00" for h in range(24)
    ):
        raise ValueError("Expected a Date column followed by 24 unique hourly columns")
    days = calendar.monthrange(year, month)[1]
    seen = set()
    values = {}
    for row in rows[1:]:
        day = int(row["A"])
        if not 1 <= day <= days or day in seen:
            raise ValueError("Duplicate or invalid day")
        seen.add(day)
        for hour in range(24):
            text = row.get(chr(66 + hour), "").strip()
            if text.lower() in ("", "na", "n/a", "null", "none", "--", "-"):
                value = None
            else:
                number = float(text)
                if (
                    not math.isfinite(number)
                    or not 0 <= number <= 500
                    or not number.is_integer()
                ):
                    raise ValueError("Expected a whole-number official AQI in 0..500")
                value = int(number)
            values[datetime(year, month, day, hour) - IST] = value
    if seen != set(range(1, days + 1)):
        raise ValueError("Monthly AQI date grid is incomplete")
    return values


def read_official(path, identities=None):
    prefixes = {
        5810: "Bandra_Kurla_Complex_Mumbai_MPCB",
        5104: "Kurla_Mumbai_MPCB",
        **{site: prefix for _, _, site, _, prefix in EXPANSION_STATIONS},
    }
    if identities is not None:
        prefixes = identities
    match = re.fullmatch(
        r"AQI_Data_Station_Level_Site_(?P<site>\d+)_(?P<prefix>.+)_(?P<month>[A-Za-z]+)_(?P<year>\d{4})_Hourly\.xlsx",
        path.name,
    )
    if not match or prefixes.get(int(match["site"])) != match["prefix"]:
        raise ValueError(
            "Only explicitly mapped station/site/agency exports are supported"
        )
    months = {name.lower(): i for i, name in enumerate(calendar.month_name) if name}
    month = months[match["month"].lower()]
    year = int(match["year"])
    with ZipFile(path) as z:
        strings = (
            [
                "".join(s.itertext())
                for s in ET.fromstring(z.read("xl/sharedStrings.xml")).findall(
                    "m:si", NS
                )
            ]
            if "xl/sharedStrings.xml" in z.namelist()
            else []
        )
        sheets = [
            n
            for n in z.namelist()
            if n.startswith("xl/worksheets/sheet") and n.endswith(".xml")
        ]
        if len(sheets) != 1:
            raise ValueError("Expected one AQI worksheet")
        rows = []
        for row in ET.fromstring(z.read(sheets[0])).findall("m:sheetData/m:row", NS):
            cells = {}
            for c in row.findall("m:c", NS):
                if c.find("m:f", NS) is not None or c.get("t") == "b":
                    raise ValueError("Formulas and boolean AQI cells are not accepted")
                col = "".join(x for x in c.get("r") if x.isalpha())
                if col in cells:
                    raise ValueError("Duplicate worksheet cell")
                v = c.find("m:v", NS)
                inline = c.find("m:is", NS)
                value = (
                    v.text
                    if v is not None
                    else "".join(inline.itertext()) if inline is not None else ""
                )
                cells[col] = strings[int(value)] if c.get("t") == "s" else value
            rows.append(cells)
    return parse_matrix(rows, year, month)


def summarize(pairs):
    errors = [p["calculated_aqi"] - p["official_aqi"] for p in pairs]
    return {
        "pairs": len(pairs),
        "exact_matches": sum(e == 0 for e in errors),
        "within_one_point": sum(abs(e) <= 1 for e in errors),
        "mean_signed_error": mean(errors) if errors else None,
        "mae": mean(map(abs, errors)) if errors else None,
        "rmse": math.sqrt(mean(e * e for e in errors)) if errors else None,
        "maximum_absolute_error": max(map(abs, errors)) if errors else None,
        "category_matches": sum(
            category(p["calculated_aqi"]) == category(p["official_aqi"]) for p in pairs
        ),
    }


def partial_hour_result(histories, issue, method):
    """Evaluate a fixed candidate without altering source rows or production QC."""
    if method not in ("include_partial_hour_means", "include_partial_quarter_weighted"):
        raise ValueError("Unknown partial-hour candidate")
    pollutants = []
    for parameter, history in histories.items():
        eligible = []
        for row in history:
            flags = set(
                json.loads(row["qc_flags"])
                if isinstance(row["qc_flags"], str)
                else row["qc_flags"]
            )
            allow = bool(row["eligible_quality_strict"]) or (
                row["quarter_count"] > 0
                and row["reconstructed_value"] is not None
                and row["reconstructed_value"] >= 0
                and flags <= {"missing_quarters"}
            )
            eligible.append({**row, "eligible_quality_strict": allow})
        result = pollutant_result(parameter, eligible, issue)
        if (
            method == "include_partial_quarter_weighted"
            and result["concentration"] is not None
        ):
            selected = [
                r
                for r in eligible
                if r["eligible_quality_strict"]
                and r["interval_start_utc"] >= result["window_start_utc"]
                and r["interval_end_utc"] <= issue
            ]
            result["concentration"] = sum(
                r["reconstructed_value"] * r["quarter_count"] for r in selected
            ) / sum(r["quarter_count"] for r in selected)
            index = subindex(parameter, result["concentration"], result["unit"])
            result.update(
                status=index["status"],
                display_index=index["display_index"],
                uncapped_index=index["uncapped_index"],
                category=index["category"],
            )
        pollutants.append(result)
    return station_result(pollutants, issue)


def partial_hour_diagnostics(histories, points):
    """Post-hoc explanations only. Never change the frozen headline or production rows."""
    outcomes = {}
    for method in ("include_partial_hour_means", "include_partial_quarter_weighted"):
        pairs = []
        for point in points:
            issue = datetime.fromisoformat(
                point["issue_time_utc"].replace("Z", "+00:00")
            ).replace(tzinfo=None)
            total = partial_hour_result(histories, issue, method)
            if total["aqi"] is not None:
                pairs.append(
                    {
                        "calculated_aqi": total["aqi"],
                        "official_aqi": point["official_aqi"],
                    }
                )
        outcomes[method] = summarize(pairs)
    return {
        "posthoc": True,
        "used_for_headline": False,
        "results": outcomes,
        "interpretation": "Partial-hour treatment can explain some differences. These candidates are not validated on an untouched period and are not deployed.",
    }
