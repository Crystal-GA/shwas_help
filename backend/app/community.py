"""Community air-quality reports: complaints with optional photos.

Stored in a small SQLite file (no MySQL schema needed). Photos are re-encoded
to JPEG, which also strips EXIF data such as the phone's GPS position.
Run behind the same FastAPI app:  app.include_router(community.router)
"""
import hashlib, io, os, re, secrets, sqlite3, threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import List, Optional

from fastapi import APIRouter, File, Form, Header, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from PIL import Image, ImageOps, UnidentifiedImageError

Image.MAX_IMAGE_PIXELS = 40_000_000  # refuse decompression bombs

BACKEND = Path(__file__).resolve().parents[1]
DATA_DIR = Path(os.environ.get("SHWAS_COMMUNITY_DIR", BACKEND / "data"))
PHOTO_DIR = DATA_DIR / "community_photos"
DB_PATH = DATA_DIR / "community.db"

CATEGORIES = {
    "open_burning": "Open burning",
    "garbage_burning": "Garbage burning",
    "construction_dust": "Construction dust",
    "vehicle_smoke": "Vehicle smoke",
    "industrial_smoke": "Industrial smoke",
    "odour": "Bad odour",
    "other": "Other",
}
STATUSES = ("open", "acknowledged", "resolved", "rejected")
MAX_PHOTOS, MAX_PHOTO_BYTES, MAX_BODY = 3, 8 * 1024 * 1024, 26 * 1024 * 1024
REPORTS_PER_HOUR = 5
HIDE_AFTER_FLAGS = 3
MUMBAI_BOX = (18.5, 19.6, 72.5, 73.3)  # lat_min, lat_max, lon_min, lon_max
PHOTO_NAME = re.compile(r"^[a-f0-9]{32}\.jpg$")

router = APIRouter(prefix="/api/v2/community", tags=["community"])
_lock = threading.Lock()


def _now():
    return datetime.now(timezone.utc)


def _iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _db():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    PHOTO_DIR.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(DB_PATH, timeout=10)
    db.row_factory = sqlite3.Row
    db.executescript(
        """
        CREATE TABLE IF NOT EXISTS reports(
          id INTEGER PRIMARY KEY AUTOINCREMENT, created_utc TEXT NOT NULL,
          category TEXT NOT NULL, ward TEXT, description TEXT NOT NULL,
          lat REAL, lon REAL, photos TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'open',
          support INTEGER NOT NULL DEFAULT 0, flags INTEGER NOT NULL DEFAULT 0, author_hash TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS votes(
          report_id INTEGER NOT NULL, voter_hash TEXT NOT NULL, kind TEXT NOT NULL,
          PRIMARY KEY(report_id, voter_hash, kind));
        CREATE INDEX IF NOT EXISTS reports_created ON reports(created_utc);
        """
    )
    return db


def _client_hash(request: Request):
    forwarded = request.headers.get("x-forwarded-for", "")
    ip = (forwarded.split(",")[0].strip() or (request.client.host if request.client else "unknown"))
    salt = os.environ.get("SHWAS_HASH_SALT", "shwas-community")
    return hashlib.sha256(f"{salt}:{ip}".encode()).hexdigest()[:32]


def _public(row):
    return {
        "id": row["id"], "created_utc": row["created_utc"],
        "category": row["category"], "category_label": CATEGORIES.get(row["category"], "Other"),
        "ward": row["ward"], "description": row["description"],
        "lat": row["lat"], "lon": row["lon"],
        "photos": [f"/api/v2/community/photos/{n}" for n in row["photos"].split(",") if n],
        "status": row["status"], "support": row["support"],
    }


def _clean_photo(upload_bytes: bytes) -> bytes:
    try:
        image = Image.open(io.BytesIO(upload_bytes))
        if image.format not in ("JPEG", "PNG", "WEBP"):
            raise ValueError("format")
        image.verify()
        image = Image.open(io.BytesIO(upload_bytes))  # verify() invalidates the handle
        image = ImageOps.exif_transpose(image).convert("RGB")
    except (UnidentifiedImageError, ValueError, OSError, Image.DecompressionBombError):
        raise HTTPException(422, "Photos must be JPEG, PNG or WebP images.") from None
    image.thumbnail((1280, 1280))
    out = io.BytesIO()
    image.save(out, "JPEG", quality=82, optimize=True)  # no exif= argument: metadata is dropped
    return out.getvalue()


@router.post("/reports", status_code=201)
async def create_report(
    request: Request,
    category: str = Form(...),
    description: str = Form(...),
    ward: Optional[str] = Form(None),
    lat: Optional[float] = Form(None),
    lon: Optional[float] = Form(None),
    photos: List[UploadFile] = File(default=[]),
):
    if int(request.headers.get("content-length") or 0) > MAX_BODY:
        raise HTTPException(413, "Upload is too large.")
    if category not in CATEGORIES:
        raise HTTPException(422, "Unknown category.")
    description = description.strip()
    if not 10 <= len(description) <= 1000:
        raise HTTPException(422, "Please describe the problem in 10 to 1000 characters.")
    ward = (ward or "").strip()[:40] or None
    if (lat is None) != (lon is None):
        raise HTTPException(422, "Send both latitude and longitude, or neither.")
    if lat is not None and not (MUMBAI_BOX[0] <= lat <= MUMBAI_BOX[1] and MUMBAI_BOX[2] <= lon <= MUMBAI_BOX[3]):
        raise HTTPException(422, "The location is outside the Mumbai region.")
    photos = [p for p in photos if p.filename]
    if len(photos) > MAX_PHOTOS:
        raise HTTPException(422, f"At most {MAX_PHOTOS} photos are allowed.")

    cleaned = []
    for photo in photos:
        raw = await photo.read(MAX_PHOTO_BYTES + 1)
        if len(raw) > MAX_PHOTO_BYTES:
            raise HTTPException(413, "Each photo must be under 8 MB.")
        cleaned.append(_clean_photo(raw))

    author = _client_hash(request)
    with _lock, _db() as db:
        since = _iso(_now() - timedelta(hours=1))
        recent = db.execute("SELECT COUNT(*) FROM reports WHERE author_hash=? AND created_utc>?", (author, since)).fetchone()[0]
        if recent >= REPORTS_PER_HOUR:
            raise HTTPException(429, "Too many reports from this device. Please try again later.")
        names = []
        for data in cleaned:
            name = secrets.token_hex(16) + ".jpg"
            (PHOTO_DIR / name).write_bytes(data)
            names.append(name)
        cursor = db.execute(
            "INSERT INTO reports(created_utc,category,ward,description,lat,lon,photos,author_hash) VALUES(?,?,?,?,?,?,?,?)",
            (_iso(_now()), category, ward, description, lat, lon, ",".join(names), author),
        )
        row = db.execute("SELECT * FROM reports WHERE id=?", (cursor.lastrowid,)).fetchone()
    return _public(row)


@router.get("/reports")
def list_reports(ward: Optional[str] = None, category: Optional[str] = None, limit: int = 50):
    limit = max(1, min(limit, 100))
    sql = "SELECT * FROM reports WHERE flags<? AND status!='rejected'"
    args = [HIDE_AFTER_FLAGS]
    if ward:
        sql += " AND ward=?"; args.append(ward)
    if category in CATEGORIES:
        sql += " AND category=?"; args.append(category)
    sql += " ORDER BY id DESC LIMIT ?"; args.append(limit)
    with _db() as db:
        return {"reports": [_public(r) for r in db.execute(sql, args).fetchall()]}


@router.get("/summary")
def summary():
    """Small aggregate for dashboard charts: by category, by day (7 d), by status."""
    since = _iso(_now() - timedelta(days=7))
    with _db() as db:
        rows = db.execute("SELECT category,status,substr(created_utc,1,10) day FROM reports WHERE flags<? AND created_utc>?", (HIDE_AFTER_FLAGS, since)).fetchall()
    days = [(_now() - timedelta(days=i)).strftime("%Y-%m-%d") for i in range(6, -1, -1)]
    return {
        "total_7d": len(rows),
        "by_category": [{"key": k, "label": v, "count": sum(r["category"] == k for r in rows)} for k, v in CATEGORIES.items()],
        "by_day": [{"day": d, "count": sum(r["day"] == d for r in rows)} for d in days],
        "by_status": {s: sum(r["status"] == s for r in rows) for s in STATUSES},
    }


def _vote(report_id: int, request: Request, kind: str):
    voter = _client_hash(request)
    with _lock, _db() as db:
        if not db.execute("SELECT 1 FROM reports WHERE id=?", (report_id,)).fetchone():
            raise HTTPException(404, "Report not found.")
        try:
            db.execute("INSERT INTO votes VALUES(?,?,?)", (report_id, voter, kind))
        except sqlite3.IntegrityError:
            raise HTTPException(409, "You have already responded to this report.") from None
        column = "support" if kind == "support" else "flags"
        db.execute(f"UPDATE reports SET {column}={column}+1 WHERE id=?", (report_id,))
        return _public(db.execute("SELECT * FROM reports WHERE id=?", (report_id,)).fetchone())


@router.post("/reports/{report_id}/support")
def support(report_id: int, request: Request):
    return _vote(report_id, request, "support")


@router.post("/reports/{report_id}/flag")
def flag(report_id: int, request: Request):
    return _vote(report_id, request, "flag")


@router.patch("/reports/{report_id}/status")
def set_status(report_id: int, status: str = Form(...), x_admin_token: Optional[str] = Header(None)):
    token = os.environ.get("SHWAS_ADMIN_TOKEN")
    if not token or not x_admin_token or not secrets.compare_digest(token, x_admin_token):
        raise HTTPException(403, "Not allowed.")
    if status not in STATUSES:
        raise HTTPException(422, "Unknown status.")
    with _lock, _db() as db:
        if not db.execute("UPDATE reports SET status=? WHERE id=?", (status, report_id)).rowcount:
            raise HTTPException(404, "Report not found.")
        return _public(db.execute("SELECT * FROM reports WHERE id=?", (report_id,)).fetchone())


@router.get("/photos/{name}")
def photo(name: str):
    if not PHOTO_NAME.match(name):
        raise HTTPException(404, "Not found.")
    path = PHOTO_DIR / name
    if not path.is_file():
        raise HTTPException(404, "Not found.")
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "public, max-age=604800", "X-Content-Type-Options": "nosniff"})