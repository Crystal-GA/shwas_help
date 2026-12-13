"""Compare CPCB hourly Excel exports with OpenAQ raw records without changing MySQL."""

import argparse
import hashlib
import json
import math
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from statistics import mean, median
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import pymysql
from dotenv import dotenv_values

BACKEND = Path(__file__).resolve().parents[1]
PROJECT = BACKEND.parent
NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
IST = timedelta(hours=5, minutes=30)
PARAMETERS = {
    "PM2.5": "pm25",
    "PM10": "pm10",
    "NO": "no",
    "NO2": "no2",
    "NOX": "nox",
    "SO2": "so2",
    "CO": "co",
    "OZONE": "o3",
}
STATIONS = {
    "Bandra Kurla Complex, Mumbai - MPCB": 3409482,
    "Kurla, Mumbai - MPCB": 6945,
}
# Hypotheses only. Never applied to stored observations.
FACTORS = {"no": 1.23, "no2": 1.88, "so2": 2.62, "co": 0.001145}


def read_export(path, stations=None):
    """Read the inspected CPCB export layout; reject formulas and unknown layouts."""
    with ZipFile(path) as archive:
        workbook = ET.fromstring(archive.read("xl/workbook.xml"))
        if workbook.find("m:workbookPr", NS).get("date1904") not in (
            None,
            "false",
            "0",
        ):
            raise ValueError("Unsupported workbook date system")
        strings = []
        if "xl/sharedStrings.xml" in archive.namelist():
            strings = [
                "".join(x.itertext())
                for x in ET.fromstring(archive.read("xl/sharedStrings.xml")).findall(
                    "m:si", NS
                )
            ]
        sheets = [
            n
            for n in archive.namelist()
            if n.startswith("xl/worksheets/sheet") and n.endswith(".xml")
        ]
        if len(sheets) != 1:
            raise ValueError("Expected one CPCB worksheet")
        rows = []
        for row in ET.fromstring(archive.read(sheets[0])).findall(
            "m:sheetData/m:row", NS
        ):
            cells = {}
            for cell in row.findall("m:c", NS):
                if cell.find("m:f", NS) is not None:
                    raise ValueError("Formula cells require review")
                column = "".join(c for c in cell.get("r") if c.isalpha())
                value = cell.find("m:v", NS)
                inline = cell.find("m:is", NS)
                text = (
                    value.text
                    if value is not None
                    else "".join(inline.itertext()) if inline is not None else ""
                )
                cells[column] = strings[int(text)] if cell.get("t") == "s" else text
            rows.append(cells)
    metadata = {r.get("A"): r.get("C") for r in rows[:10]}
    station = metadata.get("Station")
    identities = STATIONS if stations is None else stations
    if (
        station not in identities
        or metadata.get("AvgPeriod") != "1H"
        or metadata.get("State") != "Maharashtra"
        or metadata.get("City") != "Mumbai"
    ):
        raise ValueError("Unexpected station or aggregation metadata")
    headers = rows[10]
    if headers.get("A") != "From Date" or headers.get("B") != "To Date":
        raise ValueError("Unexpected date columns")
    if any(parameter not in headers.values() for parameter in PARAMETERS):
        raise ValueError("Expected pollutant columns are missing")
    start = datetime.strptime(metadata["From"], "%Y-%m-%d %H:%M:%S") - IST
    local_end = datetime.strptime(metadata["To"], "%Y-%m-%d %H:%M:%S")
    advertised_end = local_end - IST
    # The requested 23:59 end denotes a requested inclusive day, not a returned interval.
    end = (
        advertised_end + timedelta(minutes=1)
        if local_end.minute == 59 and local_end.second == 0
        else advertised_end
    )
    parsed, seen = [], set()
    for row in rows[11:]:
        a = datetime.strptime(row["A"], "%d-%m-%Y %H:%M") - IST
        b = datetime.strptime(row["B"], "%d-%m-%Y %H:%M") - IST
        if (
            b - a != timedelta(hours=1)
            or a < start
            or b > end
            or (a - start).total_seconds() % 3600
            or a in seen
        ):
            raise ValueError("Duplicate, out-of-window or misaligned interval")
        seen.add(a)
        values = {}
        for col, header in headers.items():
            if col in ("A", "B"):
                continue
            text = row.get(col, "").strip()
            if text.lower() in ("", "na", "n/a", "none", "null", "-", "--"):
                values[header] = None
            else:
                value = float(text)
                if not math.isfinite(value):
                    raise ValueError("Nonfinite workbook value")
                values[header] = value
        parsed.append({"start": a, "end": b, "values": values})
    expected = [
        start + timedelta(hours=i)
        for i in range(int((end - start).total_seconds() / 3600))
    ]
    return {
        "station": station,
        "location_id": identities[station],
        "metadata": metadata,
        "start": start,
        "end": end,
        "rows": parsed,
        "missing_intervals": [t.isoformat() + "Z" for t in expected if t not in seen],
    }


def summarize(pairs, tolerance, factor=1):
    if not pairs:
        return {
            "pairs": 0,
            "within_tolerance": 0,
            "mae": None,
            "rmse": None,
            "median_reference_over_api": None,
        }
    errors = [x["api_value"] * factor - x["reference_value"] for x in pairs]
    ratios = [
        x["reference_value"] / x["api_value"] for x in pairs if x["api_value"] != 0
    ]
    return {
        "pairs": len(pairs),
        "within_tolerance": sum(abs(e) <= tolerance + 1e-9 for e in errors),
        "mae": mean(abs(e) for e in errors),
        "rmse": math.sqrt(mean(e * e for e in errors)),
        "median_reference_over_api": median(ratios) if ratios else None,
    }


def verify_aggregation(client, sensor_id, export, header, parameter):
    """Diagnostic conventions only: never move stored intervals to improve a score."""

    def stamp(t):
        return t.isoformat() + "Z"

    begin = export["start"] - timedelta(minutes=15)
    finish = export["end"] + timedelta(minutes=15)
    records, receipts, page = [], [], 1
    while True:
        response, checksum = client.get(
            f"sensors/{sensor_id}/measurements",
            {
                "datetime_from": stamp(begin),
                "datetime_to": stamp(finish),
                "limit": 1000,
                "page": page,
            },
        )
        fetched = response["results"]
        receipts.append(
            {"page": page, "response_sha256": checksum, "rows": len(fetched)}
        )
        records.extend(fetched)
        if len(fetched) < 1000:
            break
        page += 1
        if page > 10:
            raise RuntimeError("unexpected_aggregation_sample_size")
    values, seen, units = [], set(), set()
    for raw in records:
        a = datetime.fromisoformat(
            raw["period"]["datetimeFrom"]["utc"].replace("Z", "+00:00")
        ).replace(tzinfo=None)
        b = datetime.fromisoformat(
            raw["period"]["datetimeTo"]["utc"].replace("Z", "+00:00")
        ).replace(tzinfo=None)
        if (
            (a, b) in seen
            or b - a != timedelta(minutes=15)
            or raw["parameter"]["name"] != parameter
        ):
            raise RuntimeError("unexpected_underlying_measurement_intervals")
        seen.add((a, b))
        if raw.get("value") is not None and math.isfinite(raw["value"]):
            values.append((a, b, raw["value"]))
            units.add(raw["parameter"]["units"])
    output = {
        "checked_at_utc": datetime.now(timezone.utc).isoformat(),
        "recipe": "quarter_hour_conventions_v1",
        "sensor_id": sensor_id,
        "api_units": sorted(units),
        "http_receipts": receipts,
        "requested_start_utc": stamp(begin),
        "requested_end_utc": stamp(finish),
        "conventions": {},
        "note": "Negative 15-minute shift tests original provider timestamp/end-label interpretation; it is not a trained adjustment.",
    }
    for shift in (-15, 0, 15):
        pairs, four_point_pairs = [], []
        for row in export["rows"]:
            reference = row["values"][header]
            if reference is None:
                continue
            a, b = row["start"] + timedelta(minutes=shift), row["end"] + timedelta(
                minutes=shift
            )
            underlying = [v for x, y, v in values if a <= x and y <= b]
            if underlying:
                pair = {"api_value": mean(underlying), "reference_value": reference}
                pairs.append(pair)
                if len(underlying) == 4:
                    four_point_pairs.append(pair)
        factor = 1000 if parameter == "nox" else 1
        output["conventions"][str(shift)] = {
            "numeric_identity": summarize(pairs, 0.00500001),
            "four_points_numeric_identity": summarize(four_point_pairs, 0.00500001),
            "nox_times_1000_hypothesis": (
                summarize(pairs, 0.00500001, factor) if parameter == "nox" else None
            ),
            "four_points_nox_times_1000": (
                summarize(four_point_pairs, 0.00500001, factor)
                if parameter == "nox"
                else None
            ),
        }
    return output


VALIDATION_SCOPES = {
    "baseline": {
        "locations": (3409482, 6945),
        "start_ist": "2026-09-01",
        "stop_ist": "2026-09-09",
        "report_prefix": "",
        "official_folder": "bkc_mpcb",
        "official_site": 5810,
        "official_location": 3409482,
        "official_station": "Bandra Kurla Complex, Mumbai - MPCB",
        "evaluation_start_ist": None,
        "evaluation_stop_ist": None,
    },
    "kurla": {
        "locations": (6945,),
        "start_ist": "2026-09-09",
        "stop_ist": "2026-09-17",
        "report_prefix": "kurla_",
        "official_folder": "kurla_mpcb",
        "official_site": 5104,
        "official_location": 6945,
        "official_station": "Kurla, Mumbai - MPCB",
        "evaluation_start_ist": "2026-09-10",
        "evaluation_stop_ist": "2026-09-16",
    },
}


# Explicit provider/site identities; validation dates are fixed before comparison.
EXPANSION_STATIONS = [
    ("malad", 11611, 5402, "Malad West, Mumbai - IITM", "Malad_West_Mumbai_IITM"),
    (
        "borivali",
        11606,
        5400,
        "Borivali East, Mumbai - IITM",
        "Borivali_East_Mumbai_IITM",
    ),
    (
        "chakala",
        12024,
        5399,
        "Chakala-Andheri East, Mumbai - IITM",
        "Chakala_Andheri_East_Mumbai_IITM",
    ),
    ("sewri", 3409513, 5963, "Sewri, Mumbai - BMC", "Sewri_Mumbai_BMC"),
    (
        "bhandup",
        12039,
        5397,
        "Khindipada-Bhandup West, Mumbai - IITM",
        "Khindipada_Bhandup_West_Mumbai_IITM",
    ),
    ("byculla", 3409510, 5960, "Byculla, Mumbai - BMC", "Byculla_Mumbai_BMC"),
]
for scope, location, site, station, official_prefix in EXPANSION_STATIONS:
    STATIONS[station] = location
    VALIDATION_SCOPES[scope] = {
        "locations": (location,),
        "start_ist": "2026-09-16",
        "stop_ist": "2026-09-24",
        "report_prefix": scope + "_",
        "official_folder": "station_" + str(location),
        "official_site": site,
        "official_location": location,
        "official_station": station,
        "official_prefix": official_prefix,
        "evaluation_start_ist": "2026-09-17",
        "evaluation_stop_ist": "2026-09-24",
        "parameters": tuple(
            p for p in PARAMETERS.values() if not (location == 11606 and p == "so2")
        ),
    }


LEGACY_STATION_FOLDERS = {
    "bkc_mpcb": "Bandra Kurla Complex, Mumbai - MPCB",
    "kurla_mpcb": "Kurla, Mumbai - MPCB",
    **{
        "station_" + str(location): station
        for _, location, _, station, _ in EXPANSION_STATIONS
    },
}
# Use full station names for new downloads while retaining historical receipt identities.
for config in VALIDATION_SCOPES.values():
    config["official_folder"] = "Mumbai/" + config["official_station"] + "/aqi"


def cpcb_artifact(relative):
    """Resolve immutable older receipt paths after a file-only folder reorganisation."""
    base = (PROJECT / "data/download/cpcb").resolve()
    original = (PROJECT / relative).resolve()
    if not original.is_relative_to(base):
        raise ValueError("CPCB artifact outside download directory")
    if original.exists():
        return original
    parts = original.relative_to(base).parts
    if len(parts) != 2 or parts[0] not in LEGACY_STATION_FOLDERS:
        raise FileNotFoundError(original)
    category = "aqi" if parts[1].startswith("AQI_Data_") else "pollutants"
    destination = (
        base / "Mumbai" / LEGACY_STATION_FOLDERS[parts[0]] / category / parts[1]
    ).resolve()
    if not destination.is_relative_to(base):
        raise ValueError("CPCB artifact outside download directory")
    if not destination.is_file():
        raise FileNotFoundError(destination)
    return destination


def scope_config(name):
    config = dict(VALIDATION_SCOPES[name])
    config.setdefault("parameters", tuple(PARAMETERS.values()))
    offset = timedelta(hours=5, minutes=30)
    config["start_utc"] = datetime.fromisoformat(config["start_ist"]) - offset
    config["stop_utc"] = datetime.fromisoformat(config["stop_ist"]) - offset
    config["hours"] = int(
        (config["stop_utc"] - config["start_utc"]).total_seconds() / 3600
    )
    return config


def scope_report(name, filename):
    return BACKEND / "reports" / (VALIDATION_SCOPES[name]["report_prefix"] + filename)


def scope_exports(name):
    config = scope_config(name)
    selected = []
    receipt = scope_report(name, "cpcb_reconciliation.json")
    files = (
        [
            cpcb_artifact(f["path"])
            for f in json.loads(receipt.read_bytes())["source_files"]
        ]
        if receipt.exists()
        else sorted((PROJECT / "data/download/cpcb").rglob("Advance_Search_*.xlsx"))
    )
    for path in files:
        export = read_export(path)
        if (
            export["location_id"] in config["locations"]
            and export["start"] == config["start_utc"]
            and export["end"] == config["stop_utc"]
        ):
            selected.append((path, export))
    if len(selected) != len(config["locations"]) or {
        e["location_id"] for _, e in selected
    } != set(config["locations"]):
        raise ValueError(
            "Need exactly one concentration export for each station in the selected scope"
        )
    return selected
