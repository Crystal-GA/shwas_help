"""Data catalogue routes.

Placeholder so the API can start: main.py imports build_router from this module
and mounts it alongside alerts, best_time, trends and wards. The catalogue
endpoints themselves are not implemented here yet — replace this file with the
real implementation when it is written. No data, no behaviour, no logic.
"""
from fastapi import APIRouter


def build_router(directory, stations_source):
    """Return the catalogue router (no routes yet)."""
    return APIRouter(prefix="/api/v2/catalog", tags=["catalog"])
