"""Bounded public OSRM preview requests; no invented straight-line road routes."""

import hashlib
import json
import math
import threading
import time
from datetime import datetime, timezone
import httpx

_lock = threading.Lock()
_last_request = 0.0


def utcnow():
    return datetime.now(timezone.utc)


def coordinate(p):
    return (float(p["longitude"]), float(p["latitude"]))


class RoadNetwork:
    """One directed road matrix per plan, then geometry for selected trips only.

    Public driving routes do not establish tanker height/weight access or traffic.
    Failed/unreachable routes remain unavailable and block the relevant job.
    """

    def __init__(self, locations):
        self.points = list(dict.fromkeys(coordinate(p) for p in locations))
        if len(self.points) > 48:
            raise ValueError(
                "Limit a ward plan to 16 jobs and 8 fleet/water locations."
            )
        self.index = {p: i for i, p in enumerate(self.points)}
        self.receipts = []
        self.matrix = self._get("table", self.points, annotations="distance,duration")

    def _get(self, service, points, **params):
        global _last_request
        coords = ";".join(f"{lon:.6f},{lat:.6f}" for lon, lat in points)
        with _lock:
            time.sleep(max(0, 1.1 - (time.monotonic() - _last_request)))
            try:
                response = httpx.get(
                    f"https://router.project-osrm.org/{service}/v1/driving/{coords}",
                    params=params,
                    timeout=25,
                    headers={"User-Agent": "Shwas-v2-local-ward-planning-prototype"},
                )
                response.raise_for_status()
                data = response.json()
            finally:
                _last_request = time.monotonic()
        if data.get("code") != "Ok":
            raise ValueError(
                "Road routing is unavailable; no straight-line substitute was used."
            )
        self.receipts.append(
            {
                "service": service,
                "coordinates": points,
                "retrieved_at_utc": utcnow().isoformat(),
                "response_sha256": hashlib.sha256(response.content).hexdigest(),
                "response": data,
            }
        )
        # Do not quietly snap a quay/building/water coordinate to a distant road.
        waypoints = (
            data.get("sources", [])
            + data.get("destinations", [])
            + data.get("waypoints", [])
        )
        if any(w.get("distance", math.inf) > 100 for w in waypoints):
            raise ValueError(
                "A location is more than 100 m from the routing network; correct its road access point."
            )
        return data

    def leg(self, start, end):
        i, j = self.index[coordinate(start)], self.index[coordinate(end)]
        seconds, metres = self.matrix["durations"][i][j], self.matrix["distances"][i][j]
        if (
            seconds is None
            or metres is None
            or not math.isfinite(seconds)
            or seconds < 0
        ):
            return None
        return {"minutes": seconds / 60, "km": metres / 1000}

    def geometry(self, locations):
        data = self._get(
            "route",
            [coordinate(p) for p in locations],
            overview="full",
            geometries="geojson",
        )
        return data["routes"][0]["geometry"]
