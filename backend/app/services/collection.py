"""Run the existing verified ingestion pipeline while this backend is running."""

import json
import os
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2]


class LiveCollector:
    def __init__(self, backend=BACKEND, interval_seconds=60 * 60):
        self.backend = Path(backend)
        self.interval_seconds = interval_seconds
        self.stop_event = threading.Event()
        self.thread = None
        self.process = None
        self.last_exit_code = None
        self.on_success = None
        self.wake_event = threading.Event()   # set by sync_now() to skip the wait
        self.last_finished_utc = None
        self.last_requested_utc = None
    def start(self):
        if self.thread and self.thread.is_alive():
            return
        self.stop_event.clear()
        self.thread = threading.Thread(
            target=self._run, name="shwas-live-collector", daemon=True
        )
        self.thread.start()

    def _sleep(self, seconds):
        """Wait for the next cycle. Returns True if the collector must stop.
        A call to sync_now() ends the wait early so a person can force a refresh."""
        end = time.monotonic() + max(0, seconds)
        while True:
            left = end - time.monotonic()
            if left <= 0:
                return False
            if self.stop_event.wait(min(left, 1)):
                return True
            if self.wake_event.is_set():
                self.wake_event.clear()
                return False

    def sync_now(self, cooldown_seconds=300):
        """Ask for an immediate sync. Returns (accepted, reason)."""
        if self.process is not None and self.process.poll() is None:
            return False, "A sync is already running."
        now = time.monotonic()
        if self.last_requested_utc and now - self.last_requested_utc < cooldown_seconds:
            wait = int(cooldown_seconds - (now - self.last_requested_utc))
            return False, f"A refresh was just requested. Try again in {wait} s."
        self.last_requested_utc = now
        if not (self.thread and self.thread.is_alive()):
            self.start()
        self.wake_event.set()
        return True, "Refresh started."

    def _run(self):
        reports = self.backend / "reports"
        reports.mkdir(exist_ok=True)
        # Optional cold-start refresh uses the pipeline's existing bounded-window
        # flag. Later cycles retain the normal incremental collection behavior.
        initial_recent = os.environ.get("SHWAS_INITIAL_RECENT_HOURS")
        if initial_recent is not None and (not initial_recent.isdigit() or not 1 <= int(initial_recent) <= 72):
            import logging
            logging.error('SHWAS_INITIAL_RECENT_HOURS must be between 1 and 72')
            self.last_exit_code = -1
            return
        # A manual sync may just have finished. Reuse its schedule rather than
        # downloading the same records immediately when the API starts.
        try:
            report = json.loads(
                (reports / "source_sync.json").read_text(encoding="utf-8")
            )
            completed = report.get("completed_at_utc") or report.get(
                "last_completed_at_utc"
            )
            if completed:
                elapsed = (
                    datetime.now(timezone.utc)
                    - datetime.fromisoformat(completed.replace("Z", "+00:00"))
                ).total_seconds()
                if self._sleep(self.interval_seconds - elapsed):
                    return
        except (OSError, ValueError, TypeError):
            pass
        while not self.stop_event.is_set():
            # GET_LOCK inside the existing script serializes this worker with manual runs.
            with (reports / "source_sync.log").open("a", encoding="utf-8") as log:
                try:
                    command = [
                            sys.executable,
                            "-B",
                            "scripts/sync_sources.py",
                            "--wait-for-lock",
                        ]
                    if initial_recent is not None:
                        command += ['--recent-hours', initial_recent]
                    self.process = subprocess.Popen(
                        command,
                        cwd=self.backend,
                        stdout=log,
                        stderr=subprocess.STDOUT,
                        creationflags=(
                            subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
                        ),
                    )
                    # A hung network call used to block the collector forever, so data went stale
                    # with no error. A sync now gets a time limit (default 120 min) and is retried.
                    limit = float(os.environ.get("SHWAS_SYNC_TIMEOUT_MINUTES", "120")) * 60
                    deadline = time.monotonic() + limit
                    timed_out = False
                    while self.process.poll() is None:
                        if self.stop_event.wait(1):
                            self.process.terminate()
                            break
                        if time.monotonic() > deadline:
                            timed_out = True
                            self.process.kill()
                            log.write("Sync ran longer than the time limit and was stopped. It will retry in 5 minutes.\n")
                            break
                    self.last_exit_code = self.process.wait()
                    if timed_out and self.last_exit_code == 0:
                        self.last_exit_code = -9
                    self.last_finished_utc = datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z')
                    if self.last_exit_code == 0:
                        initial_recent = None
                except OSError as exc:
                    log.write(f"Collector could not start: {type(exc).__name__}\n")
                    self.last_exit_code = -1
                finally:
                    self.process = None
            if self.last_exit_code == 0 and not self.stop_event.is_set() and self.on_success:
                try:
                    self.on_success()
                except Exception:
                    import logging
                    logging.exception('Post-sync forecast registration/evaluation failed')
            if self.last_exit_code == 0 and not self.stop_event.is_set():
                try:
                    self.refresh_thermal_if_due()
                except Exception:
                    import logging
                    logging.exception('Optional thermal collection failed; air-quality sync remains complete')
                try:
                    if os.environ.get('SHWAS_AUTO_RETRAIN', '0') == '1':
                        self.retrain_if_due()
                except Exception:
                    import logging
                    logging.exception('Model maintenance failed; incumbent models retained')
            if self._sleep(self.interval_seconds if self.last_exit_code == 0 else 5 * 60):
                break

    def refresh_thermal_if_due(self):
        """Refresh optional NASA context at most every four hours; reuse local geography."""
        from app.database.connection import connect
        with connect() as db:
            with db.cursor() as cursor:
                cursor.execute("SELECT MAX(completed_at_utc) last_attempt FROM spatial_evidence_audits WHERE kind='thermal_collection'")
                previous=cursor.fetchone()['last_attempt']
        if previous and (datetime.now(timezone.utc).replace(tzinfo=None)-previous).total_seconds()<4*3600:
            return
        with (self.backend/'reports/source_sync.log').open('a',encoding='utf-8') as log:
            subprocess.run([sys.executable,'-B','scripts/collect_spatial_evidence.py','thermal'],cwd=self.backend,stdout=log,stderr=subprocess.STDOUT,timeout=150,check=True,creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)

    def retrain_if_due(self):
        """Weekly while this backend runs; never installs a Windows startup task."""
        from app.database.connection import connect
        with connect() as db:
            with db.cursor() as c:
                c.execute("SELECT MAX(completed_at_utc) last_run FROM spatial_evidence_audits WHERE kind='model_retraining'")
                last=c.fetchone()['last_run']
        if last and (datetime.now(timezone.utc).replace(tzinfo=None)-last).total_seconds()<7*86400:return
        with (self.backend/'reports/source_sync.log').open('a',encoding='utf-8') as log:
            subprocess.run([sys.executable,'-B','scripts/retrain_models.py'],cwd=self.backend,stdout=log,stderr=subprocess.STDOUT,timeout=1800,check=True,creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)

    def stop(self):
        self.stop_event.set()
        if self.thread:
            self.thread.join(timeout=5)

    def status(self):
        return {
            "running": bool(self.thread and self.thread.is_alive()),
            "collecting": self.process is not None and self.process.poll() is None,
            "interval_hours": self.interval_seconds / 3600,
            "last_exit_code": self.last_exit_code,
            "last_finished_utc": self.last_finished_utc,
            "runs_only_while_backend_running": True,
        }


def source_status(collector):
    """Expose operational metadata, never credentials or complete upstream payloads."""
    from app.database.connection import connect

    path = collector.backend / "reports/source_sync.json"
    try:
        report = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        report = {}
    with connect() as db:
        with db.cursor() as c:
            c.execute(
                "SELECT MAX(latest_observed_at_utc) latest, MAX(completed_at_utc) completed FROM source_poll_attempts WHERE source_code IN ('openaq','openaq_hours','openaq_recent','openaq_hours_recent') AND status='stored'"
            )
            row = c.fetchone()
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    latest = row["latest"]
    return {
        "primary_source": "openaq",
        "collector": collector.status(),
        "phase": report.get("phase"),
        "last_completed_at_utc": report.get("completed_at_utc")
        or report.get("last_completed_at_utc"),
        "latest_observed_at_utc": latest,
        "upstream_lag_minutes": (now - latest).total_seconds() / 60 if latest else None,
        "cpcb_status": report.get("cpcb", {}).get("status"),
        "pipeline": [
            "raw observations",
            "unit and quality checks",
            "source reconciliation",
            "pollutant windows",
            "calculated AQI",
        ],
    }
