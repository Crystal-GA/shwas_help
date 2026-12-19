"""Ward directory: locality names, representative points and which stations sit inside each ward."""
import csv
import logging
import threading
from pathlib import Path

from fastapi import APIRouter, HTTPException


class WardDirectory:
    def __init__(self, backend, features_loader=None, contains_fn=None, representative_fn=None):
        self.backend = Path(backend)
        self._features_loader = features_loader
        self._contains, self._representative = contains_fn, representative_fn
        self._features = None
        self._names = None
        self._lock = threading.Lock()

    def features(self):
        with self._lock:
            if self._features is None:
                loader = self._features_loader
                if loader is None:
                    from app.services.map_data import boundary_features
                    loader = lambda: boundary_features(self.backend)
                self._features = loader()
            return self._features

    def _geometry_helpers(self):
        if self._contains is None or self._representative is None:
            from app.services.map_data import contains, representative
            self._contains = self._contains or contains
            self._representative = self._representative or representative
        return self._contains, self._representative

    def names(self):
        with self._lock:
            if self._names is None:
                path = self.backend.parent / "frontend/public/data/ward_level_collated.csv"
                names = {}
                if path.exists():
                    with path.open(encoding="utf-8", newline="") as f:
                        for row in csv.DictReader(f):
                            if row.get("Ward_Alphabet") and row.get("Ward_Names"):
                                names[row["Ward_Alphabet"].strip()] = row["Ward_Names"].strip()
                self._names = names
            return self._names

    def codes(self):
        return [f["properties"]["name"] for f in self.features()]

    def display_name(self, code):
        if code not in self.codes():
            return None
        locality = self.names().get(code)
        return f"{locality}, ward {code}" if locality else f"Ward {code}"

    def point(self, code):
        for feature in self.features():
            if feature["properties"]["name"] == code:
                lat, lon = self._geometry_helpers()[1](feature)
                return lat, lon, self.display_name(code)
        return None

    def ward_of(self, lat, lon):
        contains = self._geometry_helpers()[0]
        for feature in self.features():
            if contains(feature, lon, lat):
                return feature["properties"]["name"]
        return None

    def membership(self, stations):
        out = {code: [] for code in self.codes()}
        for s in stations:
            if not s.get("coordinates_verified") or s.get("latitude") is None or s.get("longitude") is None:
                continue
            code = self.ward_of(s["latitude"], s["longitude"])
            if code:
                out[code].append(s["id"])
        return out

    def directory(self, stations):
        members = self.membership(stations)
        rows = []
        for feature in self.features():
            p = feature["properties"]
            lat, lon = self._geometry_helpers()[1](feature)
            rows.append({"code": p["name"], "name": self.names().get(p["name"]), "display_name": self.display_name(p["name"]),
                         "population": p.get("population"), "latitude": lat, "longitude": lon,
                         "station_ids": members.get(p["name"], [])})
        return rows


def build_router(directory, stations_source):
    router = APIRouter(prefix="/api/v2/directory", tags=["directory"])

    @router.get("/wards")
    def wards():
        try:
            stations = stations_source()
        except Exception:
            logging.getLogger("shwas.wards").exception("Ward directory could not read stations")
            stations = []
        return {"wards": directory.directory(stations)}

    return router