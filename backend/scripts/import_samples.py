"""Import saved OpenAQ samples into shwas_v2; no network requests."""

import csv
import hashlib
import json
import math
from datetime import datetime, timezone
from pathlib import Path

import pymysql
from dotenv import dotenv_values

BACKEND = Path(__file__).resolve().parents[1]
PROJECT = BACKEND.parent


from helpers.serialization import encoded, digest, utc


def insert(cursor, table, values):
    columns = ", ".join("`" + key + "`" for key in values)
    placeholders = ", ".join(["%s"] * len(values))
    cursor.execute(
        f"INSERT INTO `{table}` ({columns}) VALUES ({placeholders})",
        tuple(values.values()),
    )
    return cursor.lastrowid


def find_or_insert(cursor, table, keys, values):
    where = " AND ".join("`" + key + "`=%s" for key in keys)
    cursor.execute(
        f"SELECT id FROM `{table}` WHERE {where} FOR UPDATE", tuple(keys.values())
    )
    existing = cursor.fetchone()
    return existing[0] if existing else insert(cursor, table, {**keys, **values})


def parse_row(row):
    result = {key: json.loads(value) if value else None for key, value in row.items()}
    period = result["period"]
    start, end = utc(period["datetimeFrom"]["utc"]), utc(period["datetimeTo"]["utc"])
    hours, minutes, seconds = map(float, period["interval"].split(":"))
    duration = hours * 3600 + minutes * 60 + seconds
    if (
        duration <= 0
        or duration != int(duration)
        or (end - start).total_seconds() != duration
    ):
        raise ValueError("Inconsistent averaging period")
    value = result.get("value")
    if value is not None and (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
    ):
        raise ValueError("Invalid reported value")
    return result, start, end, int(duration)


def load(cursor, samples=None):
    audit = json.loads(
        (BACKEND / "reports/source_audit/latest_audit.json").read_bytes()
    )
    locations = json.loads(
        (BACKEND / "reports/source_audit/openaq_locations.json").read_bytes()
    )["results"]
    lookup = {row["id"]: row for row in locations}
    source_id = find_or_insert(
        cursor,
        "sources",
        {"code": "openaq"},
        {"name": "OpenAQ v3", "base_url": "https://api.openaq.org/v3"},
    )
    added = skipped = 0
    if samples is None:
        samples = [
            sample for sample in audit["hourly_samples"] if sample.get("csv_path")
        ]
    if not samples:
        raise ValueError("No saved samples to import")
    for sample in samples:
        path = Path(sample["csv_path"]).resolve()
        if not path.is_relative_to((PROJECT / "data/download/openaq").resolve()):
            raise ValueError("Sample path outside the download directory")
        raw = path.read_bytes()
        if (
            sample.get("csv_sha256")
            and hashlib.sha256(raw).hexdigest() != sample["csv_sha256"]
        ):
            raise ValueError("Download checksum mismatch")
        with path.open(encoding="utf-8-sig", newline="") as file:
            rows = list(csv.DictReader(file))
        if len(rows) != sample["rows"]:
            raise ValueError("Sample row count differs from audit receipt")
        station = lookup[sample["location_id"]]
        sensor = next(s for s in station["sensors"] if s["id"] == sample["sensor_id"])
        # The sample filename records retrieval time; observation times come from each period.
        retrieved = (
            utc(sample["retrieved_at_utc"])
            if sample.get("retrieved_at_utc")
            else datetime.strptime(path.stem.rsplit("_", 1)[1], "%Y%m%dT%H%M%SZ")
        )
        coordinates = station.get("coordinates") or {}
        station_id = find_or_insert(
            cursor,
            "stations",
            {"source_id": source_id, "upstream_location_id": station["id"]},
            {
                "name": station["name"],
                "provider_name": (station.get("provider") or {}).get("name"),
                "owner_name": (station.get("owner") or {}).get("name"),
                "latitude": coordinates.get("latitude"),
                "longitude": coordinates.get("longitude"),
                "timezone": station.get("timezone"),
                "is_monitor": station.get("isMonitor"),
                "is_mobile": station.get("isMobile"),
                "location_first_utc": (
                    utc(station["datetimeFirst"]["utc"])
                    if station.get("datetimeFirst")
                    else None
                ),
                "location_last_utc": (
                    utc(station["datetimeLast"]["utc"])
                    if station.get("datetimeLast")
                    else None
                ),
                "metadata": encoded(station),
                "retrieved_at_utc": utc(audit["retrieved_at_utc"]),
            },
        )
        sensor_id = find_or_insert(
            cursor,
            "sensors",
            {"source_id": source_id, "upstream_sensor_id": sensor["id"]},
            {
                "station_id": station_id,
                "parameter_id": sensor["parameter"]["id"],
                "parameter_name": sensor["parameter"]["name"],
                "original_unit": sensor["parameter"]["units"],
                "sensor_name": sensor.get("name"),
                "metadata": encoded(sensor),
                "retrieved_at_utc": retrieved,
            },
        )
        start, end = utc(sample["requested_start_utc"]), utc(
            sample["requested_end_utc"]
        )
        request = {
            "sensor_id": sensor["id"],
            "datetime_from": sample["requested_start_utc"],
            "datetime_to": sample["requested_end_utc"],
            "import_format": "saved_api_csv",
            "hash_basis": "csv_file_bytes",
            "original_http_sha256": sample.get("raw_sha256"),
            "http_page_receipts": sample.get("http_page_receipts", []),
        }
        batch_id = find_or_insert(
            cursor,
            "ingestion_batches",
            {
                "source_id": source_id,
                "request_sha256": digest(request),
                "response_sha256": hashlib.sha256(raw).hexdigest(),
            },
            {
                "endpoint_path": f"/v3/sensors/{sensor['id']}/hours",
                "request_parameters": encoded(request),
                "retrieved_at_utc": retrieved,
                "requested_start_utc": start,
                "requested_end_utc": end,
                "row_count": len(rows),
                "artifact_path": path.relative_to(PROJECT).as_posix(),
            },
        )
        for row in rows:
            payload, interval_start, interval_end, duration = parse_row(row)
            if (
                payload["parameter"]["id"] != sensor["parameter"]["id"]
                or payload["parameter"]["units"] != sensor["parameter"]["units"]
            ):
                raise ValueError("Sensor parameter or unit mismatch")
            flags = []
            # Preserve boundary-overlapping samples; flag them for later canonical-window selection.
            if interval_start < start or interval_end > end:
                flags.append("outside_or_overlapping_requested_boundary")
            if payload["value"] is None:
                flags.append("missing_reported_value")
            elif payload["value"] < 0:
                flags.append("negative_reported_value")
            elif (
                sensor["parameter"]["name"] in ("pm25", "pm10")
                and payload["value"] > 1000
            ):
                flags.append("above_1000_extreme")
            coverage, info = (
                payload.get("coverage") or {},
                payload.get("flagInfo") or {},
            )
            if info.get("hasFlags"):
                flags.append("provider_flagged")
            if (
                coverage.get("percentComplete") is not None
                and not 0 <= coverage["percentComplete"] <= 100
            ):
                flags.append("invalid_completeness")
            if (
                coverage.get("percentComplete") is not None
                and coverage["percentComplete"] < 100
            ):
                flags.append("partial_hour")
            record_hash = digest(payload)
            window = (sensor_id, interval_start, interval_end)
            cursor.execute(
                "SELECT record_sha256, revision FROM raw_observations WHERE sensor_id=%s AND interval_start_utc=%s AND interval_end_utc=%s FOR UPDATE",
                window,
            )
            previous = cursor.fetchall()
            if any(item[0] == record_hash for item in previous):
                skipped += 1
                continue
            revision = max((item[1] for item in previous), default=0) + 1
            insert(
                cursor,
                "raw_observations",
                {
                    "source_id": source_id,
                    "sensor_id": sensor_id,
                    "batch_id": batch_id,
                    "interval_start_utc": interval_start,
                    "interval_end_utc": interval_end,
                    "averaging_period_seconds": duration,
                    "reported_value": payload["value"],
                    "reported_unit": payload["parameter"]["units"],
                    "percent_complete": coverage.get("percentComplete"),
                    "has_flags": info.get("hasFlags"),
                    "provider_period": encoded(payload.get("period")),
                    "provider_coverage": encoded(payload.get("coverage")),
                    "provider_summary": encoded(payload.get("summary")),
                    "provider_flag_info": encoded(payload.get("flagInfo")),
                    "raw_payload": encoded(payload),
                    "qc_flags": encoded(flags),
                    "revision": revision,
                    "record_sha256": record_hash,
                    "retrieved_at_utc": retrieved,
                },
            )
            added += 1
    print(
        f"Files: {len(samples)} | Observations inserted: {added} | Unchanged skipped: {skipped}",
        flush=True,
    )
    return {"files": len(samples), "inserted": added, "unchanged_skipped": skipped}


def main():
    env = dotenv_values(BACKEND / ".env")
    if (
        env.get("MYSQL_HOST") not in ("localhost", "127.0.0.1")
        or env.get("MYSQL_PORT") != "3306"
        or env.get("MYSQL_DATABASE") != "shwas_v2"
    ):
        raise ValueError("Refusing an unexpected database target")
    try:
        with pymysql.connect(
            host=env["MYSQL_HOST"],
            port=3306,
            user=env["MYSQL_USER"],
            password=env["MYSQL_PASSWORD"],
            database="shwas_v2",
            charset="utf8mb4",
            connect_timeout=5,
            read_timeout=30,
            write_timeout=30,
        ) as connection:
            try:
                with connection.cursor() as cursor:
                    cursor.execute("SET time_zone = '+00:00'")
                    load(cursor)
                connection.commit()
                print("Import committed to shwas_v2. No API requests made.")
            except Exception:
                connection.rollback()
                raise
    except pymysql.MySQLError as error:
        code = (
            error.args[0]
            if error.args and isinstance(error.args[0], int)
            else "unknown"
        )
        print(
            f"MySQL error {code}; import rolled back. Check database permissions and schema."
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
