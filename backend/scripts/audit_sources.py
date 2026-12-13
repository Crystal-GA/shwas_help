"""Audit live source coverage without interpreting provider values or using a database."""

import csv
import hashlib
import io
import json
import socket
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from datetime import datetime, timezone, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROJECT = ROOT.parent


def credentials():
    result = {}
    for line in (ROOT / ".env").read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, value = line.split("=", 1)
        result[name.strip()] = value.strip().strip('"').strip("'")
    return result


from clients.http import request_json


def main():
    env = credentials()
    now = datetime.now(timezone.utc)
    stamp = now.strftime("%Y%m%dT%H%M%SZ")
    reports = ROOT / "reports" / "source_audit"
    reports.mkdir(parents=True, exist_ok=True)
    report = {
        "retrieved_at_utc": now.isoformat(),
        "sources": {},
        "database_used": False,
    }
    key, resource = env.get("CPCB_API_KEY"), env.get("CPCB_RESOURCE_ID")
    if key and resource:
        data, raw, error = request_json(
            "https://api.data.gov.in/resource/" + urllib.parse.quote(resource, safe=""),
            {
                "api-key": key,
                "format": "json",
                "filters[city]": "Mumbai",
                "limit": 1000,
                "offset": 0,
            },
        )
        if error:
            report["sources"]["cpcb"] = error
        else:
            rows = data.get("records") if isinstance(data, dict) else None
            if (
                not isinstance(rows, list)
                or not rows
                or not all(isinstance(row, dict) for row in rows)
            ):
                report["sources"]["cpcb"] = {"status": "invalid_or_empty_response"}
            else:
                digest = hashlib.sha256(raw).hexdigest()
                destination = PROJECT / "data" / "download" / "live"
                destination.mkdir(parents=True, exist_ok=True)
                csv_path = destination / ("cpcb_mumbai_" + stamp + ".csv")
                fields = sorted({field for row in rows for field in row})
                with csv_path.open("w", newline="", encoding="utf-8") as output:
                    writer = csv.DictWriter(output, fieldnames=fields)
                    writer.writeheader()
                    writer.writerows(rows)
                stations = sorted({str(row.get("station", "")) for row in rows})
                dates, parse_failures = [], 0
                for row in rows:
                    try:
                        dates.append(
                            datetime.strptime(row["last_update"], "%d-%m-%Y %H:%M:%S")
                            .replace(tzinfo=timezone(timedelta(hours=5, minutes=30)))
                            .astimezone(timezone.utc)
                        )
                    except (KeyError, ValueError, TypeError):
                        parse_failures += 1
                try:
                    total = int(data.get("total", len(rows)))
                except (TypeError, ValueError):
                    total = None
                report["sources"]["cpcb"] = {
                    "status": "downloaded",
                    "records": len(rows),
                    "provider_total": total,
                    "pagination_complete": total is not None and len(rows) >= total,
                    "stations": stations,
                    "station_count": len(stations),
                    "pollutants": dict(
                        Counter(str(row.get("pollutant_id", "")) for row in rows)
                    ),
                    "missing_pollutant_avg": sum(
                        str(row.get("pollutant_avg", "")).strip().lower()
                        in ("", "na", "none", "-", "null")
                        for row in rows
                    ),
                    "timestamp_parse_failures": parse_failures,
                    "latest_observed_at_utc": max(dates).isoformat() if dates else None,
                    "oldest_observed_at_utc": min(dates).isoformat() if dates else None,
                    "latest_age_hours": (
                        round((now - max(dates)).total_seconds() / 3600, 2)
                        if dates
                        else None
                    ),
                    "raw_sha256": digest,
                    "csv_sha256": hashlib.sha256(csv_path.read_bytes()).hexdigest(),
                    "csv_path": str(csv_path),
                    "provider_fields": fields,
                    "value_semantics": "unverified_provider_fields_not_converted",
                }
    else:
        report["sources"]["cpcb"] = {"status": "missing_credentials"}
    openaq_key = env.get("OPENAQ_API_KEY")
    if openaq_key:
        payload, raw, error = request_json(
            "https://api.openaq.org/v3/locations",
            {"bbox": "72.7,18.85,73.2,19.4", "limit": 100, "page": 1},
            {"X-API-Key": openaq_key},
        )
        if error:
            report["sources"]["openaq"] = error
        else:
            locations = payload.get("results", [])
            (reports / "openaq_locations.json").write_bytes(raw)
            report["sources"]["openaq"] = {
                "status": "sample_received",
                "locations_in_first_page": len(locations),
                "pagination_complete": len(locations) < 100,
                "note": "Location discovery only; hourly concentrations and metadata still need auditing.",
            }
    else:
        report["sources"]["openaq"] = {"status": "missing_api_key"}
    path = reports / "latest_audit.json"
    if path.exists():
        previous = json.loads(path.read_text(encoding="utf-8"))
        if "hourly_samples" in previous:
            report["hourly_samples"] = previous["hourly_samples"]
    path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))
    print("Report:", path)


if __name__ == "__main__":
    main()
