"""Local startup diagnostics. Never collect data, train models, or write to MySQL."""

import hashlib
from pathlib import Path


def readiness(backend=None, connector=None):
    backend = Path(backend or Path(__file__).resolve().parents[2])
    checks = {}
    model = backend / "models/production.pkl"
    checksum = model.with_suffix(".sha256")
    try:
        matches = hashlib.sha256(model.read_bytes()).hexdigest() == checksum.read_text().strip()
        checks["model"] = {"ready": matches, "status": "verified" if matches else "checksum_mismatch"}
    except OSError:
        checks["model"] = {"ready": False, "status": "missing_model_or_checksum"}

    try:
        if connector is None:
            from app.database.connection import connect
            connector = connect
        with connector() as db:
            with db.cursor() as cursor:
                cursor.execute("START TRANSACTION READ ONLY")
                cursor.execute("SELECT COUNT(*) AS stations FROM mumbai_station_catalog")
                stations = int(cursor.fetchone()["stations"])
                cursor.execute("SELECT COUNT(*) AS reviews FROM station_data_reviews")
                reviews = int(cursor.fetchone()["reviews"])
                cursor.execute("SELECT EXISTS(SELECT 1 FROM reconciled_hourly LIMIT 1) AS available")
                available = bool(cursor.fetchone()["available"])
        imported = stations > 0 and reviews > 0 and available
        checks["database"] = {
            "ready": imported,
            "status": "available" if imported else "data_import_required",
            "stations": stations,
            "station_reviews": reviews,
            "inputs_available": available,
        }
    except Exception as error:
        code = error.args[0] if error.args and isinstance(error.args[0], int) else None
        status = {
            1044: "database_permission_denied",
            1045: "database_login_rejected",
            1049: "database_setup_required",
            1146: "database_schema_required",
            2003: "database_server_unavailable",
        }.get(code, "database_unavailable")
        checks["database"] = {"ready": False, "status": status}

    ready = all(check["ready"] for check in checks.values())
    return {
        "ready": ready,
        "status": "ready" if ready else "setup_required",
        "checks": checks,
        "scope": "Local model integrity and database setup; live freshness is reported by /api/v2/sources.",
    }
