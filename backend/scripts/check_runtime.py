"""Check local runtime and database setup without exposing credentials or changing data."""

import importlib
import json
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))


def main():
    missing = []
    for module in ("dotenv", "pymysql", "numpy", "scipy", "statsmodels", "lightgbm", "torch", "fastapi", "uvicorn", "httpx", "shapely", "pypdf"):
        try:
            importlib.import_module(module)
        except Exception:
            missing.append(module)
    if missing:
        print(json.dumps({"ready": False, "status": "dependencies_required", "modules": missing}))
        return 1
    from app.services.runtime import readiness
    result = readiness(BACKEND)
    print(json.dumps(result, indent=2))
    return 0 if result["ready"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
