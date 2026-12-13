"""Collect publication-received 96-hour weather runs for verified Mumbai stations."""

import argparse
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.database.connection import connect
from reconcile_sources import document
from helpers.serialization import digest, encoded
from weather_forecasts import VARIABLES, ENDPOINT, fetch, validate_response

VERSION = "shwas_live_weather_v1"
HOUR = timedelta(hours=1)


def now():
    return datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)


def grid_origin(t):
    # CPCB/OpenAQ Mumbai hours end on UTC :30 (IST whole hours).
    return (t - timedelta(minutes=30)).replace(
        minute=0, second=0, microsecond=0
    ) + timedelta(minutes=30)


def complete_weather(item, initialization, cutoff):
    """Require every hourly weather field from origin through +24h, not just endpoints."""
    begin = grid_origin(cutoff).replace(minute=0)
    for i in range(25):
        index = int(((begin + i * HOUR) - initialization) / HOUR)
        for variable in VARIABLES:
            values = item["hourly"][variable]
            if index < 0 or index >= len(values) or values[index] is None:
                return False
    return True


def collect_weather(db, stations):
    clock = now()
    base = clock.replace(hour=(clock.hour // 6) * 6, minute=0, second=0, microsecond=0)
    status = []
    for offset in reversed(range(4)):
        init = base - offset * 6 * HOUR
        params = {
            "latitude": ",".join(str(s["latitude"]) for s in stations),
            "longitude": ",".join(str(s["longitude"]) for s in stations),
            "models": "gfs_global",
            "run": init.strftime("%Y-%m-%dT%H:%M"),
            "forecast_hours": 96,
            "hourly": ",".join(VARIABLES),
            "wind_speed_unit": "ms",
            "timezone": "UTC",
        }
        sha = digest({"collection": "prospective_weather_96h_v1", "parameters": params})
        with db.cursor() as c:
            c.execute(
                """SELECT r.id FROM weather_forecast_runs r WHERE r.request_sha256 IN (%s,%s) AND r.availability_status='observed_available' AND (SELECT COUNT(*) FROM weather_forecast_hours h WHERE h.run_id=r.id)=%s LIMIT 1""",
                (
                    sha,
                    digest({"collection": "prospective_v1", "parameters": params}),
                    len(stations) * 96,
                ),
            )
            old = c.fetchone()
        db.commit()
        if old:
            status.append(
                {
                    "initialization": str(init),
                    "run_id": old["id"],
                    "status": "already_received",
                }
            )
            continue
        print("Checking exact weather run " + str(init), flush=True)
        try:
            payload, body = fetch(params)
            received = (
                now()
            )  # Complete body received; never backdated to model initialization.
            validated = validate_response(payload, stations, init, 96)
            if not all(complete_weather(item, init, received) for _, item in validated):
                raise ValueError("Incomplete current-to-24h forecast fields")
            with db.cursor() as c:
                doc = document(
                    c,
                    "open_meteo_single_runs",
                    None,
                    body,
                    {
                        "endpoint": ENDPOINT,
                        "parameters": params,
                        "collection": VERSION,
                        "observed_available_by_utc": str(received),
                        "publication_time_verified": False,
                    },
                )
                c.execute(
                    """INSERT INTO weather_forecast_runs
                 (model,model_initialization_time_utc,forecast_issue_time_utc,provider_available_at_utc,
                  availability_status,availability_assumption_hours,source_document_id,retrieved_at_utc,request_sha256)
                 VALUES('gfs_global',%s,%s,%s,'observed_available',NULL,%s,%s,%s)""",
                    (init, received, received, doc, received, sha),
                )
                rid = c.lastrowid
                rows = []
                for station, item in validated:
                    for i in range(96):
                        valid = init + i * HOUR
                        values = {v: item["hourly"][v][i] for v in VARIABLES}
                        content = digest(
                            {
                                "station_id": station["station_id"],
                                "run": str(init),
                                "valid": str(valid),
                                "values": values,
                                "units": VARIABLES,
                            }
                        )
                        rows.append(
                            (
                                rid,
                                station["station_id"],
                                valid,
                                station["latitude"],
                                station["longitude"],
                                item["latitude"],
                                item["longitude"],
                                encoded(values),
                                encoded(VARIABLES),
                                content,
                            )
                        )
                c.executemany(
                    "INSERT INTO weather_forecast_hours VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                    rows,
                )
            db.commit()
            status.append(
                {
                    "initialization": str(init),
                    "run_id": rid,
                    "status": "stored",
                    "station_hours": len(rows),
                }
            )
            print("Stored 96h weather run " + str(rid), flush=True)
        except Exception as error:
            db.rollback()
            status.append(
                {
                    "initialization": str(init),
                    "status": "unavailable",
                    "error": str(error)[:250],
                }
            )
            print(
                "Weather unavailable " + str(init) + ": " + str(error)[:180], flush=True
            )
    return status


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--watch", action="store_true")
    parser.add_argument("--poll-minutes", type=int, default=240)
    args = parser.parse_args()
    if args.poll_minutes < 15:
        raise ValueError("Use at least 15 minutes")
    while True:
        with connect() as db:
            with db.cursor() as cursor:
                cursor.execute(
                    "SELECT station_id,name,latitude,longitude FROM mumbai_station_catalog WHERE latitude IS NOT NULL AND longitude IS NOT NULL ORDER BY station_id"
                )
                stations = cursor.fetchall()
            db.commit()
            print(collect_weather(db, stations), flush=True)
        if not args.watch:
            break
        time.sleep(args.poll_minutes * 60)


if __name__ == "__main__":
    main()
