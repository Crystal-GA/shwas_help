"""Station provenance and exports, using the same stored records as the map."""
import csv
import io
import json
import logging
import re
from collections import Counter
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Response


def catalogue(directory, stations, registry, now=None):
    now = now or datetime.now(timezone.utc)
    rows = []
    for station in stations:
        match = re.search(r"-\s*([A-Z]+)\s*$", station["name"])
        agency = match[1] if match else "Unknown"
        entry = {**registry.get("agencies", {}).get(agency, {}),
                 **registry.get("stations", {}).get(str(station["id"]), {})}
        tier = entry.get("tier", "unconfirmed")
        if tier not in ("official", "low_cost", "unconfirmed"):
            tier = "unconfirmed"
        # A nearby station reference is not this station's reading.
        display = station.get("display_aqi") or {}
        observed = display.get("as_of_utc")
        try:
            stamp = datetime.fromisoformat(observed.replace("Z", "+00:00")) if observed else None
            age = (now - stamp.replace(tzinfo=stamp.tzinfo or timezone.utc)).total_seconds() / 3600 if stamp else None
        except (ValueError, TypeError):
            age = None
        value = display.get("value")
        freshness = "none" if value is None or age is None or age < 0 else "live" if age <= 3 and display.get('kind') == 'current' else "recent" if age <= 24 else "stale"
        verified = bool(station.get("coordinates_verified"))
        ward = directory.ward_of(station["latitude"], station["longitude"]) if verified else None
        rows.append({"id": station["id"], "name": station["name"], "agency": agency,
                     "agency_name": entry.get("name"), "tier": tier,
                     "tier_label": {"official": "Official", "low_cost": "Low-cost", "unconfirmed": "To confirm"}[tier],
                     "tier_basis": entry.get("basis", "Monitor type has not been confirmed in project records."),
                     "tier_source": "Maintained station registry", "ward": ward,
                     "latitude": station.get("latitude"), "longitude": station.get("longitude"),
                     "coordinates_verified": verified, "freshness": freshness,
                     "last_reading": {"aqi": value, "category": display.get("category"),
                                      "kind": "current" if freshness == "live" else "historical",
                                      "observed_at_utc": observed, "age_hours": age,
                                      "source": display.get("source") or station.get("aqi", {}).get("source")},
                     "pollutants": {p: r for p, r in (station.get("display_pollutants") or station.get("current_pollutants") or {}).items()
                                    if r.get("value") is not None}})
    tiers = Counter(r["tier"] for r in rows)
    agencies = Counter(r["agency"] for r in rows)
    return {"stations": rows, "generated_at_utc": now.isoformat().replace("+00:00", "Z"),
            "summary": {"total": len(rows), "with_current_reading": sum(r["freshness"] == "live" for r in rows),
                        "by_tier": {t: tiers[t] for t in ("official", "low_cost", "unconfirmed")},
                        "by_agency": [{"agency": a, "count": n} for a, n in sorted(agencies.items())]},
            "method": {"title": "Stored observations, with their original dates", "sections": [
                {"id": "sources", "heading": "Sources and monitor types", "body": ["Monitor types come from backend/config/station_registry.json. Unknown types remain unconfirmed; operator identity alone does not establish sensor quality."]},
                {"id": "freshness", "heading": "Freshness and missing data", "body": ["Reporting now means the AQI observation is no more than three hours old. Older records retain their original dates. Nearby station references do not count as this station's measurements."]},
                {"id": "method", "heading": "How AQI is produced", "body": ["Quality-selected pollutant windows are used to calculate AQI where sufficient inputs exist. Downloaded official AQI and calculated AQI keep their source labels. Forecasts are estimates and are separate from this table."]}]}}


def csv_text(data):
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(["id", "name", "agency", "tier", "ward", "latitude", "longitude", "coordinates_verified", "aqi", "observed_at_utc", "freshness", "source"])
    for s in data["stations"]:
        def cell(v):
            return "'" + v if isinstance(v, str) and v.lstrip().startswith(("=", "+", "-", "@")) else v
        writer.writerow([cell(v) for v in [s["id"], s["name"], s["agency"], s["tier"], s["ward"], s["latitude"], s["longitude"], s["coordinates_verified"], s["last_reading"]["aqi"], s["last_reading"]["observed_at_utc"], s["freshness"], s["last_reading"]["source"]]])
    return output.getvalue()


def build_router(directory, stations_source):
    router = APIRouter(prefix="/api/v2/data", tags=["data"])

    def read():
        try:
            registry = json.loads((directory.backend / "config/station_registry.json").read_text(encoding="utf-8"))
            return catalogue(directory, stations_source(), registry)
        except Exception:
            logging.exception("Station catalogue unavailable")
            raise HTTPException(503, "Station records are unavailable right now. Please try again shortly.") from None

    @router.get("/stations")
    def stations():
        return read()

    @router.get("/stations.csv")
    def stations_csv():
        return Response("\ufeff" + csv_text(read()), media_type="text/csv",
                        headers={"Content-Disposition": 'attachment; filename="shwas-stations.csv"'})

    return router
