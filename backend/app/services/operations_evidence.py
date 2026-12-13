"""Issue-time weather and optional existing-model receipts for dispatch review."""

import hashlib
import json
import math
from datetime import datetime, timedelta, timezone
import httpx
from app.database.connection import connect
from app.services.operations_planner import date


def distance(a, b):
    lat1, lat2 = math.radians(a[0]), math.radians(b[0])
    dlat, dlon = lat2 - lat1, math.radians(b[1] - a[1])
    return (
        6371
        * 2
        * math.asin(
            min(
                1,
                math.sqrt(
                    math.sin(dlat / 2) ** 2
                    + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
                ),
            )
        )
    )


def nearest_fresh_pm10(stations, midpoint):
    """Road context may use a named fresh neighbour; never substitute a station's identity."""
    eligible = []
    for station in stations:
        reading = station.get("current_pollutants", {}).get("pm10", {})
        value, age = reading.get("value"), reading.get("age_hours")
        if (
            station.get("coordinates_verified")
            and reading.get("unit") == "ug/m3"
            and isinstance(value, (float, int))
            and not isinstance(value, bool)
            and math.isfinite(value)
            and value >= 0
            and isinstance(age, (float, int))
            and math.isfinite(age)
            and 0 <= age <= 3
            and reading.get("status") != "last_available"
        ):
            km = distance(midpoint, (station["latitude"], station["longitude"]))
            if km <= 5:
                eligible.append((km, station["id"], station))
    return min(eligible, key=lambda item: item[:2])[2] if eligible else None


def collect(jobs, request):
    now = datetime.now(timezone.utc)
    evidence = {
        j["id"]: {
            "weather": [],
            "weather_status": "unavailable",
            "model_status": "unavailable",
            "review_required": True,
        }
        for j in jobs
    }
    # Only received and publication-verified forecasts may inform the plan.
    with connect() as db:
        with db.cursor() as c:
            c.execute(
                """SELECT h.*,r.model,r.model_initialization_time_utc,r.retrieved_at_utc,
                         r.provider_available_at_utc FROM weather_forecast_hours h
                         JOIN weather_forecast_runs r ON r.id=h.run_id
                         WHERE r.availability_status IN ('observed_available','verified_publication')
                         AND r.retrieved_at_utc<=%s AND r.provider_available_at_utc<=%s
                         AND r.model_initialization_time_utc>=%s
                         AND h.valid_time_utc>=%s AND h.valid_time_utc<%s
                         ORDER BY r.model_initialization_time_utc DESC,r.id DESC""",
                (
                    now.replace(tzinfo=None),
                    now.replace(tzinfo=None),
                    (now - timedelta(hours=48)).replace(tzinfo=None),
                    (date(request["window_start"]) - timedelta(hours=1)).replace(
                        tzinfo=None
                    ),
                    date(request["window_end"]).replace(tzinfo=None),
                ),
            )
            weather = c.fetchall()
    for job in jobs:
        midpoint = (
            (job["start"]["latitude"] + job["end"]["latitude"]) / 2,
            (job["start"]["longitude"] + job["end"]["longitude"]) / 2,
        )
        seen = set()
        # Choose nearest station forecast coordinate; retain latest run per hour.
        positions = {
            (r["station_id"], r["requested_latitude"], r["requested_longitude"])
            for r in weather
        }
        nearest = min(positions, key=lambda p: distance(midpoint, p[1:]), default=None)
        if nearest and distance(midpoint, nearest[1:]) <= 10:
            for row in weather:
                if row["station_id"] != nearest[0] or row["valid_time_utc"] in seen:
                    continue
                values, units = json.loads(row["values_json"]), json.loads(
                    row["units_json"]
                )
                rain, wind = values.get("precipitation"), values.get("wind_speed_10m")
                if (
                    units.get("precipitation") != "mm"
                    or units.get("wind_speed_10m") != "m/s"
                    or any(
                        not isinstance(v, (int, float)) or not math.isfinite(v) or v < 0
                        for v in (rain, wind)
                    )
                ):
                    continue
                seen.add(row["valid_time_utc"])
                evidence[job["id"]]["weather"].append(
                    {
                        "valid_time_utc": date(row["valid_time_utc"]).isoformat(),
                        "rain_mm": rain,
                        "wind_mps": wind,
                        "run_id": row["run_id"],
                        "station_id": row["station_id"],
                        "requested_distance_km": round(
                            distance(midpoint, nearest[1:]), 2
                        ),
                        "model_grid_latitude": row["model_grid_latitude"],
                        "model_grid_longitude": row["model_grid_longitude"],
                        "retrieved_at_utc": date(row["retrieved_at_utc"]).isoformat(),
                        "provider_available_at_utc": date(
                            row["provider_available_at_utc"]
                        ).isoformat(),
                    }
                )
            evidence[job["id"]]["weather_status"] = (
                "partial_verified_hours" if seen else "unavailable"
            )
    try:
        response = httpx.get("http://127.0.0.1:8001/api/v2/stations", timeout=15)
        response.raise_for_status()
        snapshot = response.json()
        origin = date(snapshot["feature_origin_utc"])
        if not timedelta(0) <= now - origin <= timedelta(hours=3):
            return evidence
        stations = [s for s in snapshot["stations"] if s.get("coordinates_verified")]
        forecasts = {}
        for job in jobs:
            midpoint = (
                (job["start"]["latitude"] + job["end"]["latitude"]) / 2,
                (job["start"]["longitude"] + job["end"]["longitude"]) / 2,
            )
            station = nearest_fresh_pm10(stations, midpoint)
            if not station:
                continue
            km = distance(midpoint, (station["latitude"], station["longitude"]))
            if km > 5:
                continue
            pollutant = station["current_pollutants"].get("pm10", {})
            value = pollutant.get("value")
            if (
                value is None
                or pollutant.get("age_hours") is None
                or not 0 <= pollutant["age_hours"] <= 3
            ):
                continue
            e = evidence[job["id"]]
            e.update(
                model_status="nearby_station_screening",
                current_pm10=value,
                station_id=station["id"],
                station_name=station["name"],
                station_distance_km=round(km, 2),
                feature_origin_utc=origin.isoformat(),
                input_sha256=snapshot.get("input_sha256"),
                model_use="Nearby particulate context; not proof of road dust or treatment effectiveness.",
            )
            if station["id"] not in forecasts and len(forecasts) < 3:
                try:
                    f = httpx.get(
                        f"http://127.0.0.1:8001/api/v2/forecast/{station['id']}",
                        timeout=8,
                    )
                    f.raise_for_status()
                    forecasts[station["id"]] = f.json()
                except (httpx.HTTPError, ValueError):
                    forecasts[station["id"]] = {}
            forecast = forecasts.get(station["id"], {})
            e["forecast_model_sha256"] = forecast.get("model_sha256")
            e["forecast_receipt_sha256"] = (
                hashlib.sha256(
                    json.dumps(forecast, sort_keys=True).encode()
                ).hexdigest()
                if forecast
                else None
            )
            e["forecast_chart"] = forecast.get("chart", [])
            # Forecast context is relevant only within the actual job window.
            projected = [
                r.get("pollutants", {}).get("pm10", {}).get("value")
                for r in e["forecast_chart"]
                if date(job["window_start"])
                <= date(r["target_time_utc"])
                <= date(job["window_end"])
            ]
            projected = [
                v for v in projected if isinstance(v, (float, int)) and math.isfinite(v)
            ]
            e["window_peak_pm10"] = max(projected) if projected else None
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        pass
    return evidence
