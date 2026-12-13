"""Test and calculate rolling CPCB-style AQI on the verified two-station concentration layer."""

import argparse
import hashlib
import io
import json
import math
import sys
import unittest
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from statistics import mean

import pymysql
from dotenv import dotenv_values

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))
from app.aqi import ANCHORS, UNITS, pollutant_result, station_result
from app.input_quality import POLICIES, prepare_history, annotate_window
from helpers.serialization import digest, encoded
from reconcile_cpcb import VALIDATION_SCOPES, scope_config, scope_report


def serial(value):
    if isinstance(value, datetime):
        return value.isoformat() + "Z"
    if isinstance(value, dict):
        return {k: serial(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [serial(v) for v in value]
    return value


def store(cursor, table, keys, columns, details):
    text = encoded(serial(details))
    checksum = hashlib.sha256(text.encode()).hexdigest()
    where = " AND ".join("`" + k + "`=%s" for k in keys)
    cursor.execute(
        "SELECT id,details_text,content_sha256 FROM `" + table + "` WHERE " + where,
        tuple(keys.values()),
    )
    previous = cursor.fetchone()
    if previous:
        if previous["details_text"] != text or previous["content_sha256"] != checksum:
            raise ValueError("Immutable calculation changed for the same run")
        return previous["id"], False
    values = {**keys, **columns, "details_text": text, "content_sha256": checksum}
    cursor.execute(
        "INSERT INTO `"
        + table
        + "` ("
        + ",".join("`" + k + "`" for k in values)
        + ") VALUES ("
        + ",".join(["%s"] * len(values))
        + ")",
        tuple(values.values()),
    )
    return cursor.lastrowid, True


def metrics(errors):
    return {
        "pairs": len(errors),
        "mae": mean(abs(e) for e in errors) if errors else None,
        "maximum_absolute_error": max(map(abs, errors)) if errors else None,
    }
