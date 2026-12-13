"""Download audited station pollutants, import and verify local reruns."""

import argparse
import csv
import hashlib
import json
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pymysql
from dotenv import dotenv_values

from clients.openaq import Client
from audit_sensor_history import START, END, WEATHER
from import_samples import BACKEND, PROJECT, encoded, load, parse_row, utc


def save_json(path, value):
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(value, indent=2), encoding="utf-8")
    temporary.replace(path)


def get_manifest(path, location_id):
    stations = json.loads(path.read_bytes()) if path.exists() else {}
    return stations.get(str(location_id), {})


def save_manifest(path, manifest):
    stations = json.loads(path.read_bytes()) if path.exists() else {}
    stations[str(manifest["location_id"])] = manifest
    save_json(path, stations)


def audited_feeds(location_id):
    with (BACKEND / "reports/sensor_history_audit.csv").open(
        encoding="utf-8-sig", newline=""
    ) as file:
        candidates = [
            row
            for row in csv.DictReader(file)
            if row["location_id"] == str(location_id)
            and row["audit_status"] == "complete"
            and row["hourly_probe_status"] == "present"
            and row["parameter"] not in WEATHER
        ]
    counts = Counter(row["parameter"] for row in candidates)
    if not counts or any(count != 1 for count in counts.values()):
        raise ValueError("No unambiguous audited pollutant feeds for this station")
    return candidates


def download(location_id, manifest_path, env, client=None):
    candidates = audited_feeds(location_id)
    previous = get_manifest(manifest_path, location_id)
    cached = (
        {item["sensor_id"]: item for item in previous.get("files", [])}
        if previous.get("start_utc") == START
        and previous.get("end_exclusive_utc") == END
        else {}
    )
    client = client or Client(env["OPENAQ_API_KEY"])
    manifest = {
        "location_id": location_id,
        "station_name": candidates[0]["station_name"],
        "start_utc": START,
        "end_exclusive_utc": END,
        "expected_hours": 2088,
        "files": [],
    }
    folder = PROJECT / "data/download/openaq" / str(location_id)
    folder.mkdir(parents=True, exist_ok=True)
    for candidate in candidates:
        sensor_id = int(candidate["sensor_id"])
        existing = cached.get(sensor_id)
        if (
            existing
            and Path(existing["csv_path"]).exists()
            and hashlib.sha256(Path(existing["csv_path"]).read_bytes()).hexdigest()
            == existing["csv_sha256"]
        ):
            manifest["files"].append(existing)
            save_manifest(manifest_path, manifest)
            print(f"Reused verified {candidate['parameter']} download", flush=True)
            continue
        rows, receipts, page_hashes = [], [], set()
        page = 1
        while True:
            params = {
                "datetime_from": START,
                "datetime_to": END,
                "limit": 1000,
                "page": page,
            }
            payload, checksum = client.get(f"sensors/{sensor_id}/hours", params)
            records = payload["results"]
            if records and checksum in page_hashes:
                raise ValueError("Repeated API page; pagination aborted")
            page_hashes.add(checksum)
            receipts.append(
                {
                    "page": page,
                    "rows": len(records),
                    "sha256": checksum,
                    "retrieved_at_utc": datetime.now(timezone.utc).isoformat(),
                }
            )
            rows.extend(records)
            print(
                f"{candidate['parameter']} page {page}: {len(records)} rows", flush=True
            )
            effective_limit = payload.get("meta", {}).get("limit")
            if not isinstance(effective_limit, int) or not 0 < effective_limit <= 1000:
                raise ValueError("Unexpected API pagination limit")
            if len(records) < effective_limit:
                break
            page += 1
            if page > 100:
                raise ValueError("Pagination limit exceeded")
        if not rows:
            raise ValueError("Audited feed returned no history; download not imported")
        for record in rows:
            parameter = record.get("parameter") or {}
            if (
                parameter.get("name") != candidate["parameter"]
                or parameter.get("units") != candidate["sensor_unit"]
            ):
                raise ValueError("Downloaded parameter or unit changed")
            parse_row({key: encoded(value) for key, value in record.items()})
        fields = sorted({key for row in rows for key in row})
        # Hash-addressed filenames retain evidence if a provider later revises history.
        content_hash = hashlib.sha256(encoded(rows).encode()).hexdigest()[:16]
        path = (
            folder
            / f"{sensor_id}_{candidate['parameter']}_20260901_20261126_{content_hash}.csv"
        )
        with path.open("w", encoding="utf-8", newline="") as file:
            writer = csv.DictWriter(file, fieldnames=fields)
            writer.writeheader()
            writer.writerows(
                {
                    key: encoded(value) if isinstance(value, (dict, list)) else value
                    for key, value in row.items()
                }
                for row in rows
            )
        entry = {
            "location_id": location_id,
            "sensor_id": sensor_id,
            "parameter": candidate["parameter"],
            "unit": candidate["sensor_unit"],
            "rows": len(rows),
            "csv_path": str(path),
            "csv_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "retrieved_at_utc": receipts[-1]["retrieved_at_utc"],
            "requested_start_utc": START,
            "requested_end_utc": END,
            "http_page_receipts": receipts,
        }
        manifest["files"].append(entry)
        save_manifest(manifest_path, manifest)
    return manifest


def report(cursor, location_id):
    cursor.execute(
        """SELECT sn.parameter_name, r.interval_start_utc, r.interval_end_utc,
                     r.reported_value, r.reported_unit, r.percent_complete, r.has_flags,
                     r.averaging_period_seconds
                     FROM (SELECT o.sensor_id, o.interval_start_utc, o.interval_end_utc, o.reported_value,
                           o.reported_unit, o.percent_complete, o.has_flags, o.averaging_period_seconds, ROW_NUMBER() OVER (PARTITION BY o.sensor_id, o.interval_start_utc,
                           o.interval_end_utc ORDER BY o.revision DESC) AS rn FROM raw_observations o
                           JOIN sensors scope_sensor ON scope_sensor.id=o.sensor_id
                           JOIN stations scope_station ON scope_station.id=scope_sensor.station_id
                           WHERE scope_station.source_id=(SELECT id FROM sources WHERE code='openaq')
                           AND scope_station.upstream_location_id=%s
                           AND o.interval_start_utc >= %s AND o.interval_end_utc <= %s) r
                     JOIN sensors sn ON sn.id=r.sensor_id WHERE r.rn=1""",
        (location_id, utc(START), utc(END)),
    )
    rows = cursor.fetchall()
    expected = {utc(START) + timedelta(hours=hour) for hour in range(2088)}
    results = []
    for parameter in sorted({row[0] for row in rows}):
        records = [row for row in rows if row[0] == parameter]
        if any(row[7] != 3600 or row[1] not in expected for row in records):
            raise ValueError("Unexpected hourly alignment; review raw intervals")
        slots = {row[1] for row in records}
        valid = {
            row[1]
            for row in records
            if row[3] is not None and row[3] >= 0 and not row[6]
        }
        full = {
            row[1]
            for row in records
            if row[3] is not None and row[3] >= 0 and not row[6] and row[5] == 100
        }
        longest = current = 0
        for hour in sorted(expected):
            current = current + 1 if hour not in slots else 0
            longest = max(longest, current)
        results.append(
            {
                "parameter": parameter,
                "units": sorted({row[4] for row in records}),
                "expected_hours": 2088,
                "recorded_hours": len(slots),
                "missing_hours": 2088 - len(slots),
                "recorded_percent": round(100 * len(slots) / 2088, 2),
                "nonnull_nonnegative_unflagged_hours": len(valid),
                "fully_complete_unflagged_hours": len(full),
                "partial_hour_records": sum(
                    row[5] is not None and row[5] < 100 for row in records
                ),
                "invalid_completeness_records": sum(
                    row[5] is not None and not 0 <= row[5] <= 100 for row in records
                ),
                "negative_records": sum(
                    row[3] is not None and row[3] < 0 for row in records
                ),
                "provider_flagged_records": sum(bool(row[6]) for row in records),
                "missing_value_records": sum(row[3] is None for row in records),
                "longest_missing_run_hours": longest,
            }
        )
    return results


def run_station(location_id, env, import_only=False, client=None):
    manifest_path = BACKEND / "reports/station_downloads.json"
    manifest = (
        get_manifest(manifest_path, location_id)
        if import_only
        else download(location_id, manifest_path, env, client)
    )
    if not manifest:
        raise ValueError("No saved download for this station")
    candidates = audited_feeds(location_id)
    expected = {int(item["sensor_id"]) for item in candidates}
    actual = {item["sensor_id"] for item in manifest["files"]}
    if (
        manifest["location_id"] != location_id
        or manifest["start_utc"] != START
        or manifest["end_exclusive_utc"] != END
        or actual != expected
        or len(manifest["files"]) != len(expected)
    ):
        raise ValueError(
            "Download manifest does not match this station audit and window"
        )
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
                first = load(cursor, manifest["files"])
            connection.commit()
            with connection.cursor() as cursor:
                second = load(cursor, manifest["files"])
                if second["inserted"] != 0:
                    raise ValueError("Duplicate-safe rerun verification failed")
                coverage = report(cursor, location_id)
            connection.commit()
        except Exception:
            connection.rollback()
            raise
    manifest["verification"] = {
        "first_import": first,
        "offline_rerun": second,
        "coverage": coverage,
        "verified_at_utc": datetime.now(timezone.utc).isoformat(),
    }
    save_manifest(manifest_path, manifest)
    return manifest


def save_coverage(manifests, failures):
    rows = []
    for manifest in manifests:
        for coverage in manifest["verification"]["coverage"]:
            row = {
                "location_id": manifest["location_id"],
                "station_name": manifest["station_name"],
                "status": "verified",
            }
            row.update(coverage)
            row["units"] = ";".join(coverage["units"])
            row["error"] = ""
            rows.append(row)
    columns = [
        "location_id",
        "station_name",
        "status",
        "parameter",
        "units",
        "expected_hours",
        "recorded_hours",
        "missing_hours",
        "recorded_percent",
        "nonnull_nonnegative_unflagged_hours",
        "fully_complete_unflagged_hours",
        "partial_hour_records",
        "invalid_completeness_records",
        "negative_records",
        "provider_flagged_records",
        "missing_value_records",
        "longest_missing_run_hours",
        "error",
    ]
    for location_id, error in failures.items():
        rows.append({"location_id": location_id, "status": "failed", "error": error})
    path = BACKEND / "reports/station_coverage.csv"
    temporary = path.with_suffix(".tmp")
    with temporary.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)
    temporary.replace(path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--location-id", type=int)
    selection.add_argument(
        "--all", action="store_true", help="Expand across every audited location."
    )
    parser.add_argument(
        "--import-only",
        action="store_true",
        help="Reuse saved manifests; no API requests.",
    )
    args = parser.parse_args()
    env = dotenv_values(BACKEND / ".env")
    if (
        env.get("MYSQL_HOST") not in ("localhost", "127.0.0.1")
        or env.get("MYSQL_PORT") != "3306"
        or env.get("MYSQL_DATABASE") != "shwas_v2"
    ):
        raise ValueError("Refusing an unexpected database target")
    if args.all:
        with (BACKEND / "reports/sensor_history_audit.csv").open(
            encoding="utf-8-sig", newline=""
        ) as file:
            locations = sorted(
                {
                    int(row["location_id"])
                    for row in csv.DictReader(file)
                    if row["audit_status"] == "complete"
                    and row["hourly_probe_status"] == "present"
                    and row["parameter"] not in WEATHER
                }
            )
    else:
        locations = [args.location_id or 3409482]
    client = None if args.import_only else Client(env["OPENAQ_API_KEY"])
    manifests, failures = [], {}
    for index, location_id in enumerate(locations, 1):
        print(
            f"STATION {index}/{len(locations)} | OpenAQ location {location_id}",
            flush=True,
        )
        try:
            manifest = run_station(location_id, env, args.import_only, client)
            manifests.append(manifest)
            print(
                f"VERIFIED {location_id}: {len(manifest['files'])} pollutants | "
                f"{sum(item['rows'] for item in manifest['files'])} downloaded rows | "
                f"{manifest['verification']['first_import']['inserted']} new rows",
                flush=True,
            )
        except pymysql.MySQLError as error:
            code = (
                error.args[0]
                if error.args and isinstance(error.args[0], int)
                else "unknown"
            )
            failures[location_id] = f"MySQL error {code}"
            print(f"FAILED {location_id}: {failures[location_id]}", flush=True)
        except (ValueError, RuntimeError, OSError) as error:
            failures[location_id] = str(error)
            print(f"FAILED {location_id}: {error}", flush=True)
        if args.all:
            save_coverage(manifests, failures)
        if location_id in failures and failures[location_id].startswith("rate_limited"):
            break
    print(
        json.dumps(
            {
                "requested_stations": len(locations),
                "verified_stations": len(manifests),
                "failed_stations": failures,
                "verified_pollutant_feeds": sum(len(m["files"]) for m in manifests),
                "downloaded_rows": sum(
                    item["rows"] for m in manifests for item in m["files"]
                ),
                "new_observations": sum(
                    m["verification"]["first_import"]["inserted"] for m in manifests
                ),
                "offline_rerun_inserted": sum(
                    m["verification"]["offline_rerun"]["inserted"] for m in manifests
                ),
            },
            indent=2,
        ),
        flush=True,
    )
    return 0 if len(manifests) == len(locations) else 1


if __name__ == "__main__":
    raise SystemExit(main())
