"""Community air-quality reports: complaints with optional photos, plus a moderation desk.

Stored in a small SQLite file (no MySQL schema needed). Photos are re-encoded
to JPEG, which also strips EXIF data such as the phone's GPS position.
Run behind the same FastAPI app:  app.include_router(community.router)
"""
import io, logging, os, re, secrets, sqlite3, threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from contextlib import contextmanager
from dotenv import dotenv_values
from typing import List, Optional

from fastapi import APIRouter, File, Form, Header, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from PIL import Image, ImageOps, UnidentifiedImageError
from app.security import client_hash as _client_hash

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


@contextmanager
def _db():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    PHOTO_DIR.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(DB_PATH, timeout=10)
    try:
        db.row_factory = sqlite3.Row
        _initialize_db(db)
        with db:
            yield db
    finally:
        db.close()


def _initialize_db(db):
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
        CREATE TABLE IF NOT EXISTS status_events(
          id INTEGER PRIMARY KEY AUTOINCREMENT, report_id INTEGER NOT NULL,
          status TEXT NOT NULL, at_utc TEXT NOT NULL, note TEXT);
        CREATE INDEX IF NOT EXISTS status_events_report ON status_events(report_id);
        """
    )
    _migrate(db)


@contextmanager
def _photo_batch():
    """Remove only newly written photos if the surrounding DB write fails."""
    names = []
    try:
        yield names
    except Exception:
        for name in names:
            try:
                (PHOTO_DIR / name).unlink(missing_ok=True)
            except OSError:
                logging.warning('Could not clean up an uncommitted report photo', exc_info=True)
        raise


# Columns added after the first release. Older community.db files are upgraded in place;
# existing rows and every existing column are untouched.
_ADDED_COLUMNS = (
    ("acknowledged_utc", "TEXT"),
    ("resolved_utc", "TEXT"),
    ("fixed_photo", "TEXT"),
    ("resolution_note", "TEXT"),
)


def _migrate(db):
    have = {row["name"] for row in db.execute("PRAGMA table_info(reports)")}
    for name, kind in _ADDED_COLUMNS:
        if name not in have:
            db.execute(f"ALTER TABLE reports ADD COLUMN {name} {kind}")


def _parse(value):
    return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc) if value else None


def _hours(start, end):
    return max(0.0, round((end - start).total_seconds() / 3600, 2))


def _public(row):
    created = _parse(row["created_utc"])
    resolved = _parse(row["resolved_utc"])
    acknowledged = _parse(row["acknowledged_utc"])
    return {
        "id": row["id"], "created_utc": row["created_utc"],
        "category": row["category"], "category_label": CATEGORIES.get(row["category"], "Other"),
        "ward": row["ward"], "description": row["description"],
        "lat": row["lat"], "lon": row["lon"],
        "photos": [f"/api/v2/community/photos/{n}" for n in row["photos"].split(",") if n],
        "status": row["status"], "support": row["support"],
        "acknowledged_utc": row["acknowledged_utc"], "resolved_utc": row["resolved_utc"],
        "fixed_photo": f"/api/v2/community/photos/{row['fixed_photo']}" if row["fixed_photo"] else None,
        "resolution_note": row["resolution_note"],
        "age_hours": _hours(created, resolved or _now()),
        "hours_to_acknowledge": _hours(created, acknowledged) if acknowledged else None,
        "hours_to_resolve": _hours(created, resolved) if resolved else None,
    }


def _clean_photo(upload_bytes: bytes) -> bytes:
    try:
        image = Image.open(io.BytesIO(upload_bytes), formats=("JPEG", "PNG", "WEBP"))
        if image.format not in ("JPEG", "PNG", "WEBP") or image.width * image.height > Image.MAX_IMAGE_PIXELS:
            raise ValueError("format")
        image.verify()
        image = Image.open(io.BytesIO(upload_bytes), formats=("JPEG", "PNG", "WEBP"))  # verify() invalidates the handle
        image = ImageOps.exif_transpose(image).convert("RGB")
    except (UnidentifiedImageError, ValueError, OSError, Image.DecompressionBombError):
        raise HTTPException(422, "Photos must be JPEG, PNG or WebP images.") from None
    image.thumbnail((1280, 1280))
    out = io.BytesIO()
    image.save(out, "JPEG", quality=82, optimize=True)  # no exif= argument: metadata is dropped
    return out.getvalue()


@router.post("/reports", status_code=201)
def create_report(
    request: Request,
    category: str = Form(...),
    description: str = Form(...),
    ward: Optional[str] = Form(None),
    lat: Optional[float] = Form(None),
    lon: Optional[float] = Form(None),
    photos: List[UploadFile] = File(default=[]),
):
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
        raw = photo.file.read(MAX_PHOTO_BYTES + 1)
        if len(raw) > MAX_PHOTO_BYTES:
            raise HTTPException(413, "Each photo must be under 8 MB.")
        cleaned.append(_clean_photo(raw))

    author = _client_hash(request)
    with _lock, _photo_batch() as names, _db() as db:
        since = _iso(_now() - timedelta(hours=1))
        recent = db.execute("SELECT COUNT(*) FROM reports WHERE author_hash=? AND created_utc>?", (author, since)).fetchone()[0]
        if recent >= REPORTS_PER_HOUR:
            raise HTTPException(429, "Too many reports from this device. Please try again later.")
        for data in cleaned:
            name = secrets.token_hex(16) + ".jpg"
            names.append(name)
            (PHOTO_DIR / name).write_bytes(data)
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
        rows = db.execute("SELECT category,status,substr(created_utc,1,10) day FROM reports WHERE flags<? AND status!='rejected' AND created_utc>?", (HIDE_AFTER_FLAGS, since)).fetchall()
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
        if not db.execute("SELECT 1 FROM reports WHERE id=? AND flags<? AND status!='rejected'", (report_id, HIDE_AFTER_FLAGS)).fetchone():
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


# ───────────── Moderation desk ─────────────
def _require_admin(token_header: Optional[str]):
    token = os.environ.get("SHWAS_ADMIN_TOKEN") or dotenv_values(BACKEND / '.env').get("SHWAS_ADMIN_TOKEN")
    if not token or not token_header or not secrets.compare_digest(token.encode(), token_header.encode()):
        raise HTTPException(403, "Not allowed.")


def _transition(db, report_id: int, status: str, note: Optional[str] = None, fixed_photo: Optional[str] = None):
    """Move a report to a new status, stamping the time once and keeping an audit trail."""
    row = db.execute("SELECT * FROM reports WHERE id=?", (report_id,)).fetchone()
    if not row:
        raise HTTPException(404, "Report not found.")
    if row["status"] == status:
        return _public(row)
    now = _iso(_now())
    note = (note or "").strip()[:500] or None
    fields = {"status": status}
    if status == "open":
        fields.update(acknowledged_utc=None, resolved_utc=None, resolution_note=None, fixed_photo=None)
    elif status == "acknowledged":
        fields.update(acknowledged_utc=row["acknowledged_utc"] or now, resolved_utc=None, resolution_note=None, fixed_photo=None)
    elif status == "resolved":
        fields.update(acknowledged_utc=row["acknowledged_utc"] or now, resolved_utc=now,
                      resolution_note=note, fixed_photo=fixed_photo or row["fixed_photo"])
    db.execute(f"UPDATE reports SET {','.join(k + '=?' for k in fields)} WHERE id=?", (*fields.values(), report_id))
    db.execute("INSERT INTO status_events(report_id,status,at_utc,note) VALUES(?,?,?,?)", (report_id, status, now, note))
    return _public(db.execute("SELECT * FROM reports WHERE id=?", (report_id,)).fetchone())


@router.patch("/reports/{report_id}/status")
def set_status(report_id: int, status: str = Form(...), x_admin_token: Optional[str] = Header(None)):
    _require_admin(x_admin_token)
    if status not in STATUSES:
        raise HTTPException(422, "Unknown status.")
    with _lock, _db() as db:
        return _transition(db, report_id, status)


@router.get("/admin/check")
def admin_check(x_admin_token: Optional[str] = Header(None)):
    """Lets the desk confirm a token before showing the queue."""
    _require_admin(x_admin_token)
    return {"ok": True}


@router.get("/admin/reports")
def admin_reports(status: Optional[str] = None, limit: int = 100, x_admin_token: Optional[str] = Header(None)):
    """Every report including hidden and rejected ones. Unresolved reports come first, oldest first."""
    _require_admin(x_admin_token)
    if status is not None and status not in STATUSES:
        raise HTTPException(422, "Unknown status.")
    limit = max(1, min(limit, 300))
    sql, args = "SELECT * FROM reports", []
    if status:
        sql += " WHERE status=?"; args.append(status)
    sql += (" ORDER BY CASE status WHEN 'open' THEN 0 WHEN 'acknowledged' THEN 1 WHEN 'resolved' THEN 2 ELSE 3 END,"
            " CASE WHEN status IN ('open','acknowledged') THEN id END ASC, id DESC LIMIT ?")
    args.append(limit)
    with _db() as db:
        rows = db.execute(sql, args).fetchall()
    return {"reports": [{**_public(r), "flags": r["flags"], "hidden": r["flags"] >= HIDE_AFTER_FLAGS} for r in rows]}


@router.get("/reports/{report_id}")
def report_detail(report_id: int):
    """One report with its public timeline. Hidden (heavily flagged) and rejected reports stay hidden."""
    with _db() as db:
        row = db.execute("SELECT * FROM reports WHERE id=? AND flags<? AND status!='rejected'", (report_id, HIDE_AFTER_FLAGS)).fetchone()
        if not row:
            raise HTTPException(404, "Report not found.")
        events = db.execute("SELECT status,at_utc,note FROM status_events WHERE report_id=? ORDER BY id", (report_id,)).fetchall()
    timeline = [{"status": "open", "at_utc": row["created_utc"], "note": None}] + [dict(e) for e in events]
    return {**_public(row), "timeline": timeline}


@router.post("/reports/{report_id}/acknowledge")
def acknowledge(report_id: int, note: Optional[str] = Form(None), x_admin_token: Optional[str] = Header(None)):
    _require_admin(x_admin_token)
    with _lock, _db() as db:
        return _transition(db, report_id, "acknowledged", note)


@router.post("/reports/{report_id}/reject")
def reject(report_id: int, note: Optional[str] = Form(None), x_admin_token: Optional[str] = Header(None)):
    _require_admin(x_admin_token)
    with _lock, _db() as db:
        return _transition(db, report_id, "rejected", note)


@router.post("/reports/{report_id}/resolve")
def resolve(
    report_id: int,
    request: Request,
    note: Optional[str] = Form(None),
    fixed_photo: Optional[UploadFile] = File(None),
    x_admin_token: Optional[str] = Header(None),
):
    """Mark a report fixed. A photo of the fixed site is optional but encouraged."""
    _require_admin(x_admin_token)
    cleaned = None
    if fixed_photo is not None and fixed_photo.filename:
        raw = fixed_photo.file.read(MAX_PHOTO_BYTES + 1)
        if len(raw) > MAX_PHOTO_BYTES:
            raise HTTPException(413, "The photo must be under 8 MB.")
        cleaned = _clean_photo(raw)
    with _lock, _photo_batch() as names, _db() as db:
        row = db.execute("SELECT * FROM reports WHERE id=?", (report_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Report not found.")
        if row["status"] == "resolved":
            return _public(row)
        name = None
        if cleaned:
            name = secrets.token_hex(16) + ".jpg"
            names.append(name)
            (PHOTO_DIR / name).write_bytes(cleaned)
        return _transition(db, report_id, "resolved", note, name)


@router.get("/response-stats")
def response_stats():
    """Public accountability numbers: how quickly reports get a response."""
    with _db() as db:
        rows = db.execute("SELECT status,created_utc,acknowledged_utc,resolved_utc FROM reports WHERE flags<? AND status!='rejected'", (HIDE_AFTER_FLAGS,)).fetchall()

    def median(values):
        values = sorted(values)
        if not values:
            return None
        mid = len(values) // 2
        return round(values[mid] if len(values) % 2 else (values[mid - 1] + values[mid]) / 2, 1)

    created = [_parse(r["created_utc"]) for r in rows]
    ack = [_hours(c, _parse(r["acknowledged_utc"])) for c, r in zip(created, rows) if r["acknowledged_utc"]]
    done = [_hours(c, _parse(r["resolved_utc"])) for c, r in zip(created, rows) if r["resolved_utc"]]
    counts = {s: sum(r["status"] == s for r in rows) for s in STATUSES if s != "rejected"}
    return {"total": len(rows), "by_status": counts, "median_hours_to_acknowledge": median(ack),
            "median_hours_to_resolve": median(done), "responded_share": round(len(ack) / len(rows), 3) if rows else None}


@router.get("/photos/{name}")
def photo(name: str, x_admin_token: Optional[str] = Header(None)):
    if not PHOTO_NAME.fullmatch(name):
        raise HTTPException(404, "Not found.")
    path = PHOTO_DIR / name
    if not path.is_file():
        raise HTTPException(404, "Not found.")
    with _db() as db:
        visible = db.execute(
            "SELECT 1 FROM reports WHERE flags<? AND status!='rejected' "
            "AND (instr(',' || photos || ',', ',' || ? || ',')>0 OR fixed_photo=?) LIMIT 1",
            (HIDE_AFTER_FLAGS, name, name),
        ).fetchone()
    if not visible:
        try:
            _require_admin(x_admin_token)
        except HTTPException:
            raise HTTPException(404, "Not found.") from None
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})
