"""Store quarter-hour provenance and reconstruct only the reference-verified CPCB scope."""

import argparse
import hashlib
import json
import math
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from statistics import mean

import pymysql
from dotenv import dotenv_values

from clients.openaq import Client
from helpers.serialization import digest, encoded, utc
from reconcile_cpcb import (
    BACKEND,
    PROJECT,
    PARAMETERS,
    read_export,
    VALIDATION_SCOPES,
    scope_config,
    scope_report,
    cpcb_artifact,
)

QUARTER = timedelta(minutes=15)
HOUR = timedelta(hours=1)
UNITS = {
    p: "mg/m3" if p == "co" else "ppb" if p == "nox" else "ug/m3"
    for p in PARAMETERS.values()
}
BLOCKING = {
    "missing_quarters",
    "missing_value",
    "negative_value",
    "provider_flagged",
    "provider_flags_unknown",
    "incomplete_quarter",
    "invalid_completeness",
    "suspect_flatline_12h",
    "pm_size_inconsistency",
}


def find_or_insert(cursor, table, keys, values):
    where = " AND ".join("`" + k + "`=%s" for k in keys)
    cursor.execute(
        "SELECT id FROM `" + table + "` WHERE " + where + " FOR UPDATE",
        tuple(keys.values()),
    )
    existing = cursor.fetchone()
    if existing:
        return existing["id"]
    data = {**keys, **values}
    cursor.execute(
        "INSERT INTO `"
        + table
        + "` ("
        + ",".join("`" + k + "`" for k in data)
        + ") VALUES ("
        + ",".join(["%s"] * len(data))
        + ")",
        tuple(data.values()),
    )
    return cursor.lastrowid


def fetch_quarters(cursor, client, sensor, export):
    begin, finish = export["start"] - QUARTER, export["end"]
    page, added, unchanged, seen = 1, 0, 0, set()
    while True:
        params = {
            "datetime_from": begin.isoformat() + "Z",
            "datetime_to": finish.isoformat() + "Z",
            "limit": 1000,
            "page": page,
        }
        payload, checksum = client.get(
            f"sensors/{sensor['upstream_sensor_id']}/measurements", params
        )
        if payload.get("meta", {}).get("limit") not in (None, 1000):
            raise ValueError("API changed requested pagination limit")
        results = payload["results"]
        request = {
            "pipeline": "cpcb_compatible_v1",
            "sensor_id": sensor["upstream_sensor_id"],
            **params,
            "hash_basis": "original_http_response_bytes",
            "response_meta": payload.get("meta"),
        }
        batch = find_or_insert(
            cursor,
            "ingestion_batches",
            {
                "source_id": sensor["source_id"],
                "request_sha256": digest(
                    {k: v for k, v in request.items() if k != "response_meta"}
                ),
                "response_sha256": checksum,
            },
            {
                "endpoint_path": f"/v3/sensors/{sensor['upstream_sensor_id']}/measurements",
                "request_parameters": encoded(request),
                "retrieved_at_utc": datetime.now(timezone.utc).replace(tzinfo=None),
                "requested_start_utc": begin,
                "requested_end_utc": finish,
                "row_count": len(results),
                "artifact_path": None,
            },
        )
        for raw in results:
            a, b = utc(raw["period"]["datetimeFrom"]["utc"]), utc(
                raw["period"]["datetimeTo"]["utc"]
            )
            parameter = raw["parameter"]
            if (
                b - a != QUARTER
                or (a - begin).total_seconds() % 900
                or parameter["name"] != sensor["parameter_name"]
                or parameter["units"] != sensor["original_unit"]
            ):
                raise ValueError("Unexpected quarter-hour unit, parameter or timestamp")
            if (a, b) in seen:
                raise ValueError("Duplicate or repeated API page")
            seen.add((a, b))
            value = raw.get("value")
            if value is not None and (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
            ):
                raise ValueError("Invalid source number")
            cursor.execute(
                "SELECT record_sha256,revision FROM quarter_hour_observations WHERE sensor_id=%s AND interval_start_utc=%s AND interval_end_utc=%s FOR UPDATE",
                (sensor["id"], a, b),
            )
            previous = cursor.fetchall()
            record_hash = digest(raw)
            if any(r["record_sha256"] == record_hash for r in previous):
                unchanged += 1
                continue
            coverage, flags = raw.get("coverage") or {}, raw.get("flagInfo") or {}
            cursor.execute(
                """INSERT INTO quarter_hour_observations
                (source_id,sensor_id,batch_id,interval_start_utc,interval_end_utc,reported_value,reported_unit,
                 percent_complete,has_flags,raw_payload,raw_payload_text,revision,record_sha256,retrieved_at_utc)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (
                    sensor["source_id"],
                    sensor["id"],
                    batch,
                    a,
                    b,
                    value,
                    parameter["units"],
                    coverage.get("percentComplete"),
                    flags.get("hasFlags"),
                    encoded(raw),
                    encoded(raw),
                    max((r["revision"] for r in previous), default=0) + 1,
                    record_hash,
                    datetime.now(timezone.utc).replace(tzinfo=None),
                ),
            )
            added += 1
        if len(results) < 1000:
            break
        page += 1
        if page > 10:
            raise ValueError("Unexpected API pagination size")
    return added, unchanged


def _unit(name):
    return (
        (name or "").strip().lower().replace("\u00b5", "u").replace("\u03bc", "u")
        .replace("\u00b3", "3").replace(" ", "")
    )


def _to_target(value, reported_unit, target):
    """Convert a reported mass unit to the regulatory target unit.

    Legacy rows labelled ppb keep their stored numeric scale (their numbers were
    already in the target unit); only genuine mass-unit differences convert.
    """
    src, tgt = _unit(reported_unit), _unit(target)
    if src == tgt or src not in ("ug/m3", "mg/m3") or tgt not in ("ug/m3", "mg/m3"):
        return value
    return value * (0.001 if src == "ug/m3" else 1000)


def build_hour(sensor, start, quarters, reference_row):
    expected = [start - QUARTER + i * QUARTER for i in range(4)]
    selected = [quarters[t] for t in expected if t in quarters]
    flags = []
    if len(selected) < 4:
        flags.append("missing_quarters")
    usable = []
    parameter = sensor["parameter_name"]
    for raw in selected:
        if raw["reported_value"] is None:
            flags.append("missing_value")
        else:
            usable.append(
                _to_target(raw["reported_value"], raw.get("reported_unit"), UNITS[parameter])
            )
            if raw["reported_value"] < 0:
                flags.append("negative_value")
        if raw["has_flags"] is None:
            flags.append("provider_flags_unknown")
        elif raw["has_flags"]:
            flags.append("provider_flagged")
        pc = raw["percent_complete"]
        if pc is None or not math.isfinite(pc) or not 0 <= pc <= 100:
            flags.append("invalid_completeness")
        elif pc != 100:
            flags.append("incomplete_quarter")
    value = mean(usable) * (1000 if parameter == "nox" else 1) if usable else None
    if parameter in ("pm25", "pm10") and value is not None and value > 1000:
        flags.append("above_1000_extreme")
    header = next(h for h, p in PARAMETERS.items() if p == parameter)
    reference = reference_row["values"][header] if reference_row is not None else None
    ref_status = (
        "missing_hour"
        if reference_row is None
        else "missing_value" if reference is None else "present"
    )
    comparison = (
        "unavailable"
        if value is None or reference is None
        else "match" if abs(value - reference) <= 0.00500001 else "mismatch"
    )
    return {
        "sensor_id": sensor["id"],
        "interval_start_utc": start,
        "interval_end_utc": start + HOUR,
        "reconstructed_value": value,
        "reconstructed_unit": UNITS[parameter],
        "quarter_count": len(selected),
        "reference_status": ref_status,
        "reference_value": reference,
        "comparison_status": comparison,
        "qc_flags": flags,
        "inputs": [r["id"] for r in selected],
    }


def finalize(rows):
    last, run = None, 0
    for row in rows:
        value = row["reconstructed_value"]
        run = (
            run + 1
            if value is not None and value == last
            else 1 if value is not None else 0
        )
        if run >= 12:
            row["qc_flags"].append("suspect_flatline_12h")
        last = value
        row["qc_flags"] = sorted(set(row["qc_flags"]))
        row["eligible_quality_strict"] = (
            value is not None and not BLOCKING.intersection(row["qc_flags"])
        )
        content = {k: str(v) if isinstance(v, datetime) else v for k, v in row.items()}
        row["content_sha256"] = digest(content)
