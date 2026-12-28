"""Collector lifecycle: reuse the verified pipeline without duplicate workers."""

import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.services.collection import LiveCollector
THERMAL_REFRESH = LiveCollector.refresh_thermal_if_due


class CollectionTests(unittest.TestCase):
    def setUp(self):
        environment = patch.dict('os.environ')
        environment.start()
        import os
        os.environ.pop('SHWAS_INITIAL_RECENT_HOURS', None)
        self.addCleanup(environment.stop)
        optional = patch.object(LiveCollector, 'refresh_thermal_if_due')
        optional.start()
        self.addCleanup(optional.stop)
        maintenance=patch.object(LiveCollector,'retrain_if_due')
        maintenance.start()
        self.addCleanup(maintenance.stop)

    def test_optional_cold_start_uses_existing_recent_window_flag(self):
        import os
        os.environ['SHWAS_INITIAL_RECENT_HOURS'] = '72'
        started = threading.Event()

        class Process:
            def __init__(self, *args, **kwargs): started.set()
            def poll(self): return 0
            def wait(self, timeout=None): return 0

        with tempfile.TemporaryDirectory() as folder:
            worker = LiveCollector(folder)
            with patch('app.services.collection.subprocess.Popen', side_effect=Process) as launch:
                worker.start()
                self.assertTrue(started.wait(2))
                worker.stop()
                self.assertEqual(launch.call_args.args[0][-2:], ['--recent-hours', '72'])

    def test_recent_thermal_snapshot_does_not_trigger_network_collection(self):
        with patch('app.database.connection.connect') as connect, patch('app.services.collection.subprocess.run') as run:
            cursor=connect.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
            cursor.fetchone.return_value={'last_attempt':datetime.now(timezone.utc).replace(tzinfo=None)-timedelta(hours=1)}
            THERMAL_REFRESH(LiveCollector())
            run.assert_not_called()

    def test_due_thermal_snapshot_uses_bounded_optional_worker(self):
        with tempfile.TemporaryDirectory() as folder, patch('app.database.connection.connect') as connect, patch('app.services.collection.subprocess.run') as run:
            (Path(folder)/'reports').mkdir()
            cursor=connect.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
            cursor.fetchone.return_value={'last_attempt':datetime.now(timezone.utc).replace(tzinfo=None)-timedelta(hours=5)}
            THERMAL_REFRESH(LiveCollector(folder))
            self.assertEqual(run.call_args.args[0][-2:],['scripts/collect_spatial_evidence.py','thermal'])
            self.assertEqual(run.call_args.kwargs['timeout'],150)

    def test_pipeline_runs_once_and_worker_stops_without_waiting_four_hours(self):
        started = threading.Event()

        class Process:
            def __init__(self, *args, **kwargs):
                self.args = args[0]
                started.set()

            def poll(self):
                return 0

            def wait(self, timeout=None):
                return 0

        with tempfile.TemporaryDirectory() as folder:
            worker = LiveCollector(folder)
            with patch(
                "app.services.collection.subprocess.Popen", side_effect=Process
            ) as launch:
                worker.start()
                self.assertTrue(started.wait(2))
                thread = worker.thread
                worker.start()
                self.assertIs(worker.thread, thread)
                self.assertTrue(worker.status()["running"])
                begin = time.monotonic()
                worker.stop()
                self.assertLess(time.monotonic() - begin, 3)
                self.assertFalse(worker.status()["running"])
                self.assertEqual(launch.call_count, 1)
                args = launch.call_args.args[0]
                self.assertEqual(
                    args[-4:], ["scripts/sync_sources.py", "--wait-for-lock", "--recent-hours", "72"]
                )

    def test_successful_sync_triggers_prediction_recording(self):
        completed = threading.Event()

        class Process:
            def __init__(self, *args, **kwargs):
                pass

            def poll(self):
                return 0

            def wait(self, timeout=None):
                return 0

        with tempfile.TemporaryDirectory() as folder:
            worker = LiveCollector(folder)
            worker.on_success = completed.set
            with patch('app.services.collection.subprocess.Popen', side_effect=Process):
                worker.start()
                self.assertTrue(completed.wait(2))
                worker.stop()

    def test_shutdown_terminates_an_active_collection(self):
        started = threading.Event()

        class Process:
            exited = False

            def __init__(self, *args, **kwargs):
                started.set()

            def poll(self):
                return 0 if self.exited else None

            def terminate(self):
                self.exited = True

            def wait(self, timeout=None):
                return 0

        with tempfile.TemporaryDirectory() as folder:
            worker = LiveCollector(folder)
            with patch("app.services.collection.subprocess.Popen", side_effect=Process):
                worker.start()
                self.assertTrue(started.wait(2))
                worker.stop()
                self.assertFalse(worker.status()["running"])


if __name__ == "__main__":
    unittest.main()
