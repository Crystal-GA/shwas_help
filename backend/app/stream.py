"""Live-update stream + freshness report.

The collector writes reports/source_sync.json and reports/live_history.json
after each successful sync. The stream watches those files and tells every open
browser tab to refetch immediately, so the UI never waits for its poll timer.
"""
import asyncio, json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from fastapi import APIRouter, Header, HTTPException, Request
from fastapi.responses import StreamingResponse
from app.live_health import diagnose
from app.services.collection_health import read_report
from app.time_utils import utc_datetime

WATCHED = ("reports/source_sync.json", "reports/live_history.json")


def _version(backend: Path):
    marks = []
    for name in WATCHED:
        try:
            marks.append((backend / name).stat().st_mtime_ns)
        except OSError:
            marks.append(0)
    # Watch both receipts. A change to the older file must still emit an update.
    return ':'.join(str(mark) for mark in marks)


def _iso(ts):
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if ts else None


def build_router(backend: Path, collector):
    router = APIRouter(prefix="/api/v2", tags=["live"])

    @router.get("/freshness")
    def freshness():
        report = read_report(backend)
        completed = report.get('completed_at_utc') or report.get('last_completed_at_utc')
        try:
            version = utc_datetime(completed).timestamp() if completed else None
        except (ValueError, TypeError):
            version = None
        status = collector.status() if collector else {}
        interval = (status.get("interval_hours") or 1) * 3600
        return {
            "server_time_utc": _iso(datetime.now(timezone.utc).timestamp()),
            "last_sync_utc": _iso(version),
            "next_sync_expected_utc": status.get('next_poll_at_utc') or (_iso(version + interval) if version else None),
            "collector": status,
            "update_cadence": "Source stations report about once an hour; the app is told the moment a new batch lands.",
        }

    @router.get("/live-health")
    def live_health(deep: bool = False, x_admin_token: str | None = Header(None)):
        """Checklist of why data may be stale. deep=true also tests MySQL and the OpenAQ connection."""
        from app.community import _require_admin
        _require_admin(x_admin_token)
        return diagnose(backend, collector, deep=deep)

    @router.post("/sync-now")
    def sync_now(x_admin_token: str | None = Header(None)):
        from app.community import _require_admin
        _require_admin(x_admin_token)
        if collector is None:
            raise HTTPException(503, "Collector is not available.")
        accepted, message = collector.sync_now()
        if not accepted:
            raise HTTPException(429, message)
        return {"started": True, "message": message}

    @router.get("/stream")
    async def stream(request: Request):
        async def events():
            last = None
            beat = 0
            yield "retry: 5000\n\n"
            while not await request.is_disconnected():
                version = _version(backend)
                if version != last:
                    last = version
                    report = read_report(backend)
                    yield f"event: update\ndata: {json.dumps({'version': version, 'at': report.get('completed_at_utc') or report.get('last_completed_at_utc')})}\n\n"
                beat += 1
                if beat % 3 == 0:
                    yield ": keep-alive\n\n"
                await asyncio.sleep(5)
        return StreamingResponse(events(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    return router
