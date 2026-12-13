"""Import exact daily Open-Meteo model runs; keep historical publication uncertainty explicit."""

import argparse, hashlib, json, math, time, urllib.request, urllib.parse, urllib.error
from datetime import datetime, timedelta, timezone
from pathlib import Path
from reconcile_sources import BACKEND, connect, document
from helpers.serialization import encoded, digest

VARIABLES = {
    "temperature_2m": "\u00b0C",
    "relative_humidity_2m": "%",
    "wind_speed_10m": "m/s",
    "wind_direction_10m": "\u00b0",
    "precipitation": "mm",
    "shortwave_radiation": "W/m\u00b2",
    "surface_pressure": "hPa",
    "cloud_cover": "%",
    "boundary_layer_height": "m",
}
ENDPOINT = "https://single-runs-api.open-meteo.com/v1/forecast"


def validate_response(payload, stations, initialization, hours=36):
    items = payload if isinstance(payload, list) else [payload]
    if len(items) != len(stations):
        raise ValueError("Incorrect location count")
    result = []
    for index, (item, station) in enumerate(zip(items, stations)):
        if item.get("utc_offset_seconds") != 0:
            raise ValueError("Non-UTC forecast response")
        if item.get("location_id", index) != index:
            raise ValueError("Unexpected response location order")
        lat, lon = item["latitude"], item["longitude"]
        distance = 111 * math.sqrt(
            (lat - station["latitude"]) ** 2
            + ((lon - station["longitude"]) * math.cos(math.radians(lat))) ** 2
        )
        if distance > 30:
            raise ValueError("Returned grid point is too far from requested station")
        times = item["hourly"]["time"]
        expected = [
            (initialization + timedelta(hours=h)).strftime("%Y-%m-%dT%H:%M")
            for h in range(hours)
        ]
        if times != expected:
            raise ValueError("Requested model run or hourly horizon not honored")
        for variable, unit in VARIABLES.items():
            if item["hourly_units"].get(variable) != unit:
                raise ValueError("Unexpected unit: " + variable)
            values = item["hourly"].get(variable)
            if not isinstance(values, list) or len(values) != hours:
                raise ValueError("Incomplete variable horizon")
            if any(
                v is not None
                and (
                    isinstance(v, bool)
                    or not isinstance(v, (int, float))
                    or not math.isfinite(v)
                )
                for v in values
            ):
                raise ValueError("Nonfinite forecast value")
        result.append((station, item))
    return result


def can_use_strict(run, issue_time):
    available = run.get("provider_available_at_utc")
    return (
        run.get("availability_status") in ("verified_publication", "observed_available")
        and available is not None
        and available <= issue_time
        and run["model_initialization_time_utc"] <= issue_time
    )


def fetch(params):
    url = ENDPOINT + "?" + urllib.parse.urlencode(params)
    for attempt in range(3):
        try:
            with urllib.request.urlopen(url, timeout=60) as response:
                body = response.read()
            return json.loads(body), body
        except urllib.error.HTTPError as error:
            if error.code == 429:
                delay = min(60, float(error.headers.get("Retry-After", "60")))
                time.sleep(delay)
            elif error.code >= 500:
                time.sleep(3 * (attempt + 1))
            else:
                try:
                    reason = json.loads(error.read()).get("reason", "")
                except (ValueError, UnicodeError):
                    reason = ""
                if (
                    error.code == 400
                    and "requested model run is not available" in reason
                ):
                    raise RuntimeError("weather_model_run_unavailable") from None
                raise RuntimeError(
                    "weather_http_" + str(error.code) + ": " + reason[:240]
                ) from None
        except (TimeoutError, urllib.error.URLError):
            if attempt == 2:
                raise RuntimeError("weather_request_timeout") from None
            time.sleep(3)
    raise RuntimeError("weather_request_failed")
