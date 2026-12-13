"""Audit all available pollutant histories; save one resumable CSV."""

import argparse
import csv
import hashlib
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from dotenv import dotenv_values

BACKEND = Path(__file__).resolve().parents[1]
OUTPUT = BACKEND / "reports/sensor_history_audit.csv"
START = "2026-08-31T18:30:00Z"
END = "2026-11-26T18:30:00Z"
WEATHER = {"relativehumidity", "temperature", "wind_direction", "wind_speed"}


def instant(text):
    return datetime.fromisoformat(text.replace("Z", "+00:00")) if text else None


from clients.openaq import Client


def save(rows):
    temporary = OUTPUT.with_suffix(".tmp")
    with temporary.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    temporary.replace(OUTPUT)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--refresh",
        action="store_true",
        help="Recheck instead of resuming successful rows.",
    )
    parser.add_argument(
        "--include-weather",
        action="store_true",
        help="Also audit station weather sensors separately from pollutants.",
    )
    args = parser.parse_args()
    env = dotenv_values(BACKEND / ".env")
    if not env.get("OPENAQ_API_KEY"):
        raise SystemExit("OPENAQ_API_KEY is missing.")
    mapping = BACKEND / "reports/station_sensor_map.csv"
    mapping_hash = hashlib.sha256(mapping.read_bytes()).hexdigest()
    with mapping.open(encoding="utf-8-sig", newline="") as file:
        candidates = [
            row
            for row in csv.DictReader(file)
            if row["candidate_for_sensor_audit"] == "True"
            and (args.include_weather or row["parameter_name"] not in WEATHER)
        ]
    previous = {}
    if OUTPUT.exists() and not args.refresh:
        with OUTPUT.open(encoding="utf-8-sig", newline="") as file:
            previous = {
                row["sensor_id"]: row
                for row in csv.DictReader(file)
                if row["mapping_sha256"] == mapping_hash
                and row["requested_start_utc"] == START
                and row["requested_end_utc"] == END
                and row["audit_status"] == "complete"
            }
    client, results = Client(env["OPENAQ_API_KEY"]), []
    station_metadata = {}
    for number, candidate in enumerate(candidates, 1):
        sid = candidate["openaq_sensor_id"]
        if sid in previous:
            results.append(previous[sid])
            continue
        row = dict(
            location_id=candidate["openaq_location_id"],
            station_name=candidate["station_name"],
            sensor_id=sid,
            parameter=candidate["parameter_name"],
            mapped_unit=candidate["original_unit"],
            sensor_unit="",
            sensor_first_utc="",
            sensor_last_utc="",
            sensor_overlaps_window="",
            requested_start_utc=START,
            requested_end_utc=END,
            hourly_probe_status="",
            hourly_count_reported="",
            first_returned_start_utc="",
            first_returned_end_utc="",
            first_returned_value="",
            first_returned_unit="",
            first_hour_completeness="",
            metadata_warnings="",
            metadata_response_sha256="",
            probe_response_sha256="",
            checked_at_utc=datetime.now(timezone.utc).isoformat(),
            mapping_sha256=mapping_hash,
            audit_status="pending",
            error="",
        )
        try:
            location_id = candidate["openaq_location_id"]
            if location_id not in station_metadata:
                station_sensors = {}
                page = 1
                while True:
                    payload, checksum = client.get(
                        f"locations/{location_id}/sensors", {"limit": 100, "page": page}
                    )
                    metadata_rows = payload["results"]
                    for item in metadata_rows:
                        if item["id"] in station_sensors:
                            raise RuntimeError(
                                "duplicate_sensor_in_metadata_pagination"
                            )
                        station_sensors[item["id"]] = (item, checksum)
                    if len(metadata_rows) < 100:
                        break
                    page += 1
                    if page > 20:
                        raise RuntimeError("metadata_pagination_not_complete")
                station_metadata[location_id] = station_sensors
            match = station_metadata[location_id].get(int(sid))
            if match is None:
                raise RuntimeError("sensor_metadata_mismatch")
            sensor, checksum = match
            parameter = sensor.get("parameter") or {}
            if parameter.get("name") != candidate["parameter_name"]:
                raise RuntimeError("parameter_mismatch")
            first = (sensor.get("datetimeFirst") or {}).get("utc", "")
            last = (sensor.get("datetimeLast") or {}).get("utc", "")
            overlap = bool(
                first
                and last
                and instant(first) < instant(END)
                and instant(last) >= instant(START)
            )
            row.update(
                sensor_unit=parameter.get("units", ""),
                sensor_first_utc=first,
                sensor_last_utc=last,
                sensor_overlaps_window=overlap,
                metadata_response_sha256=checksum,
            )
            warnings = []
            if parameter.get("units") != candidate["original_unit"]:
                warnings.append("unit_differs_from_discovery")
            completeness = (sensor.get("coverage") or {}).get("percentComplete")
            if completeness is not None and not 0 <= completeness <= 100:
                warnings.append("invalid_metadata_completeness")
            summary = sensor.get("summary") or {}
            if summary.get("min") is not None and summary["min"] < 0:
                warnings.append("metadata_has_negative_values")
            if (
                row["parameter"] in ("pm25", "pm10")
                and summary.get("max") is not None
                and summary["max"] > 1000
            ):
                warnings.append("metadata_has_extremes_requires_row_qc")
            row["metadata_warnings"] = ";".join(warnings)
            if overlap:
                history, checksum = client.get(
                    f"sensors/{sid}/hours",
                    {"datetime_from": START, "datetime_to": END, "limit": 1, "page": 1},
                )
                records = history["results"]
                row.update(
                    hourly_probe_status="present" if records else "empty",
                    hourly_count_reported=history.get("meta", {}).get("found", ""),
                    probe_response_sha256=checksum,
                )
                if records:
                    record = records[0]
                    period = record.get("period") or {}
                    record_parameter = record.get("parameter") or {}
                    if (
                        record_parameter.get("name") != row["parameter"]
                        or record_parameter.get("units") != row["sensor_unit"]
                    ):
                        raise RuntimeError("hourly_parameter_or_unit_mismatch")
                    row.update(
                        first_returned_start_utc=(period.get("datetimeFrom") or {}).get(
                            "utc", ""
                        ),
                        first_returned_end_utc=(period.get("datetimeTo") or {}).get(
                            "utc", ""
                        ),
                        first_returned_value=record.get("value"),
                        first_returned_unit=record_parameter.get("units", ""),
                        first_hour_completeness=(record.get("coverage") or {}).get(
                            "percentComplete", ""
                        ),
                    )
            else:
                row["hourly_probe_status"] = "not_requested_outside_sensor_history"
            row["audit_status"] = "complete"
        except RuntimeError as error:
            row.update(audit_status="failed", error=str(error))
        results.append(row)
        save(results)
        print(
            f"{number}/{len(candidates)} | sensor {sid} | {row['parameter']} | {row['hourly_probe_status']} | {row['audit_status']}",
            flush=True,
        )
        if row["error"].startswith("rate_limited"):
            break
    print(
        json.dumps(
            {
                "audited_sensors": len(results),
                "total_candidates": len(candidates),
                "statuses": dict(Counter(row["audit_status"] for row in results)),
                "hourly_probes": dict(
                    Counter(row["hourly_probe_status"] for row in results)
                ),
                "parameters": dict(Counter(row["parameter"] for row in results)),
                "report": str(OUTPUT),
                "database_writes": False,
            },
            indent=2,
        ),
        flush=True,
    )


if __name__ == "__main__":
    main()
