"""Map saved OpenAQ station/sensor metadata; no network or database writes."""

import csv
import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
SOURCE = BACKEND / "reports/source_audit/openaq_locations.json"
OUTPUT = BACKEND / "reports/station_sensor_map.csv"
START = datetime.fromisoformat("2026-08-31T18:30:00+00:00")
END = datetime.fromisoformat("2026-11-26T18:30:00+00:00")


def timestamp(value):
    text = (value or {}).get("utc")
    return datetime.fromisoformat(text.replace("Z", "+00:00")) if text else None


def main():
    payload = json.loads(SOURCE.read_bytes())
    locations = payload["results"]
    meta = payload.get("meta", {})
    found = meta.get("found")
    if (
        not locations
        or not isinstance(found, int)
        or found != len(locations)
        or meta.get("page") != 1
    ):
        raise ValueError(
            "Expected a complete single-page discovery result; refresh/paginate discovery first."
        )

    rows, seen = [], set()
    now = datetime.now(timezone.utc)
    for station in locations:
        provider = station.get("provider") or {}
        owner = station.get("owner") or {}
        coordinates = station.get("coordinates") or {}
        lat, lon = coordinates.get("latitude"), coordinates.get("longitude")
        valid_coordinates = (
            isinstance(lat, (int, float))
            and isinstance(lon, (int, float))
            and 18.85 <= lat <= 19.4
            and 72.7 <= lon <= 73.2
        )
        first, last = timestamp(station.get("datetimeFirst")), timestamp(
            station.get("datetimeLast")
        )
        overlaps = (
            first is not None and last is not None and first < END and last >= START
        )
        sensors = station.get("sensors") or []
        parameter_counts = Counter(sensor["parameter"]["name"] for sensor in sensors)
        reasons = []
        if provider.get("name") != "CPCB":
            reasons.append("non_cpcb_provider")
        if station.get("isMonitor") is not True or station.get("isMobile") is not False:
            reasons.append("not_verified_stationary_monitor")
        if not valid_coordinates:
            reasons.append("coordinates_outside_discovery_bounds")
        if not overlaps:
            reasons.append("location_history_outside_window_or_unknown")
        for sensor in sensors:
            sensor_id = sensor["id"]
            if sensor_id in seen:
                raise ValueError(f"Duplicate upstream sensor ID: {sensor_id}")
            seen.add(sensor_id)
            parameter = sensor["parameter"]
            age = (now - last).total_seconds() / 3600 if last else None
            rows.append(
                {
                    "station_key": f"openaq:{station['id']}",
                    "openaq_location_id": station["id"],
                    "station_name": station["name"],
                    "provider_id": provider.get("id"),
                    "provider_name": provider.get("name"),
                    "owner_name": owner.get("name"),
                    "is_monitor": station.get("isMonitor"),
                    "is_mobile": station.get("isMobile"),
                    "latitude": lat,
                    "longitude": lon,
                    "timezone": station.get("timezone"),
                    "geographic_scope": "MMR_search_box_not_verified_ward_assignment",
                    "location_first_utc": first.isoformat() if first else "",
                    "location_last_utc": last.isoformat() if last else "",
                    "location_age_hours": round(age, 2) if age is not None else "",
                    "location_updated_within_24h": age is not None and 0 <= age <= 24,
                    "location_overlaps_requested_window": overlaps,
                    "candidate_for_sensor_audit": not reasons,
                    "exclusion_reasons": ";".join(reasons),
                    "openaq_sensor_id": sensor_id,
                    "sensor_name": sensor.get("name"),
                    "parameter_id": parameter["id"],
                    "parameter_name": parameter["name"],
                    "original_unit": parameter["units"],
                    "same_parameter_sensor_count": parameter_counts[parameter["name"]],
                    "sensor_history_status": "unverified_requires_sensor_level_audit",
                    "license_status": (
                        "metadata_present_requires_review"
                        if station.get("licenses")
                        else "not_supplied"
                    ),
                }
            )
    if not rows:
        raise ValueError("No sensors found; mapping was not written.")
    rows.sort(
        key=lambda row: (
            row["openaq_location_id"],
            row["parameter_name"],
            row["openaq_sensor_id"],
        )
    )
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    with OUTPUT.open("w", newline="", encoding="utf-8") as output:
        writer = csv.DictWriter(output, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    candidates = {
        row["openaq_location_id"] for row in rows if row["candidate_for_sensor_audit"]
    }
    print(f"Mapped {len(locations)} locations and {len(rows)} sensor IDs.")
    print(
        f"{len(candidates)} locations qualify for sensor-level history checks; none selected automatically."
    )
    print(f"Window: {START.isoformat()} to {END.isoformat()} (exclusive end).")
    print(f"Saved: {OUTPUT}")


if __name__ == "__main__":
    main()
