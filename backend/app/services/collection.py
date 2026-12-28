"""Run the existing verified ingestion pipeline while this backend is running."""

import logging
import math
import os
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from app.time_utils import utc_datetime
from app.services.collection_health import read_report, retry_seconds, feed_health

BACKEND = Path(__file__).resolve().parents[2]


class LiveCollector:
    def __init__(self, backend=BACKEND, interval_seconds=15 * 60):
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
        self.next_poll_at_utc = None
        self.last_error_type = None
        self.consecutive_failures = 0
        self.restart_count = 0
        self.state_lock = threading.RLock()
    def start(self):
        with self.state_lock:
            if self.thread and self.thread.is_alive():
                return
            self.stop_event.clear()
            self.thread = threading.Thread(
                target=self._supervise, name="shwas-live-collector", daemon=True
            )
            self.thread.start()

    def _supervise(self):
        while not self.stop_event.is_set():
            try:
                self._run()
                if not self.stop_event.is_set():
                    raise RuntimeError('Collector exited unexpectedly')
            except Exception as error:
                self.last_exit_code = -1
                self.last_error_type = type(error).__name__
                self.consecutive_failures += 1
                self.restart_count += 1
                logging.exception('Collection worker interrupted; retrying automatically')
                self._finish_process()
                if self._sleep(retry_seconds({}, self.consecutive_failures)):
                    break

    def _finish_process(self):
        process = self.process
        if process is None:
            return
        try:
            if process.poll() is None:
                process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
        finally:
            self.process = None

    def _startup_delay(self, report):
        completed = report.get('completed_at_utc') or report.get('last_completed_at_utc')
        native = report.get('native_hourly_collection') or {}
        if report.get('phase') not in ('completed', 'waiting') or native.get('failures') or report.get('collection_result', {}).get('status') in ('failed', 'partial'):
            return 0
        if native.get('requested_feeds') and native.get('fresh_feeds') == 0:
            return 0
        try:
            elapsed = (datetime.now(timezone.utc)-utc_datetime(completed)).total_seconds()
            # A future receipt or an interrupted/failed attempt never delays recovery.
            return max(0, self.interval_seconds-elapsed) if elapsed >= 0 else 0
        except (ValueError, TypeError):
            return 0

    def _sleep(self, seconds):
        """Wait for the next cycle. Returns True if the collector must stop.
        A call to sync_now() ends the wait early so a person can force a refresh."""
        end = time.monotonic() + max(0, seconds)
        self.next_poll_at_utc = (datetime.now(timezone.utc)+timedelta(seconds=max(0, seconds))).isoformat().replace('+00:00', 'Z')
        while True:
            if self.stop_event.is_set():
                return True
            if self.wake_event.is_set():
                self.wake_event.clear()
                return False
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
        with self.state_lock:
            if self.process is not None and self.process.poll() is None:
                return False, "A sync is already running."
            now = time.monotonic()
            if self.last_requested_utc is not None and now - self.last_requested_utc < cooldown_seconds:
                wait = int(cooldown_seconds - (now - self.last_requested_utc))
                return False, f"A refresh was just requested. Try again in {wait} s."
            self.last_requested_utc = now
            self.wake_event.set()
            if not (self.thread and self.thread.is_alive()):
                self.start()
        return True, "Refresh started."

    def _run(self):
        reports = self.backend / "reports"
        reports.mkdir(exist_ok=True)
        # An optional cold-start override uses the pipeline's existing bounded
        # window. Later cycles prioritize recent data rather than a history backlog.
        initial_recent = os.environ.get("SHWAS_INITIAL_RECENT_HOURS")
        if initial_recent is not None and (not initial_recent.isdigit() or not 1 <= int(initial_recent) <= 72):
            logging.error('SHWAS_INITIAL_RECENT_HOURS must be between 1 and 72')
            raise ValueError('Invalid recent collection window')
        limit = float(os.environ.get("SHWAS_SYNC_TIMEOUT_MINUTES", "120")) * 60
        if not math.isfinite(limit) or not 0 < limit <= 4*3600:
            raise ValueError('Collection timeout must be between zero and 240 minutes')
        # A manual sync may just have finished. Reuse its schedule rather than
        # downloading the same records immediately when the API starts.
        if self._sleep(self._startup_delay(read_report(self.backend))):
            return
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
                    # Automated live cycles always prioritize the last 72 hours.
                    # Manual history/catch-up commands retain their original behavior.
                    command += ['--recent-hours', initial_recent or '72']
                    self.next_poll_at_utc = None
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
                    self.last_exit_code = self.process.wait(timeout=5)
                    if timed_out and self.last_exit_code == 0:
                        self.last_exit_code = -9
                    self.last_finished_utc = datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z')
                    if self.last_exit_code == 0:
                        initial_recent = None
                        result = read_report(self.backend).get('collection_result', {})
                        if result.get('status') in ('failed', 'partial'):
                            self.last_exit_code = 1
                        # Partially completed feeds are already committed and
                        # must invalidate display caches before the retry.
                        if self.on_success and not self.stop_event.is_set():
                            try:
                                self.on_success()
                            except Exception:
                                logging.exception('Post-sync cache refresh failed')
                except OSError as exc:
                    log.write(f"Collector could not start: {type(exc).__name__}\n")
                    self.last_exit_code = -1
                finally:
                    self._finish_process()
            if self.last_exit_code == 0:
                self.consecutive_failures = 0
                self.last_error_type = None
            else:
                self.consecutive_failures += 1
                self.last_error_type = 'CollectionIncomplete'
            if self.last_exit_code == 0 and not self.stop_event.is_set():
                try:
                    self.refresh_thermal_if_due()
                except Exception:
                    logging.exception('Optional thermal collection failed; air-quality sync remains complete')
                try:
                    if os.environ.get('SHWAS_AUTO_RETRAIN', '0') == '1':
                        self.retrain_if_due()
                except Exception:
                    logging.exception('Model maintenance failed; incumbent models retained')
            delay = self.interval_seconds if self.last_exit_code == 0 else retry_seconds(read_report(self.backend), self.consecutive_failures)
            if self._sleep(delay):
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
            "next_poll_at_utc": self.next_poll_at_utc,
            "last_error_type": self.last_error_type,
            "consecutive_failures": self.consecutive_failures,
            "automatic_restarts": self.restart_count,
            "runs_only_while_backend_running": True,
        }


def source_status(collector):
    """Expose operational metadata, never credentials or complete upstream payloads."""
    from app.database.connection import connect

    report = read_report(collector.backend)
    with connect() as db:
        with db.cursor() as c:
            c.execute(
                "SELECT MAX(latest_observed_at_utc) latest, MAX(completed_at_utc) completed FROM source_poll_attempts WHERE source_code IN ('openaq','openaq_hours','openaq_recent','openaq_hours_recent') AND status='stored'"
            )
            row = c.fetchone()
            coverage = feed_health(c)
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
        "collection_result": report.get('collection_result'),
        "station_pollutant_health": coverage,
        "pipeline": [
            "raw observations",
            "unit and quality checks",
            "source reconciliation",
            "pollutant windows",
            "calculated AQI",
        ],
    }
