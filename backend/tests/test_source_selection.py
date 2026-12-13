"""Prevent unsafe source substitution, silent revision conflicts and index/concentration mixing."""

import sys
import unittest
from unittest.mock import patch, MagicMock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from reconcile_sources import select_hour
from sync_sources import RecordingClient, poll_cpcb


class SourceSelectionTests(unittest.TestCase):
    def archive(self, **updates):
        return {
            "id": 12,
            "reported_value": 1.32,
            "interpreted_unit": "mg/m3",
            "semantics_verified": True,
            "value_kind": "concentration",
            **updates,
        }

    def api(self, **updates):
        return {
            "id": 9,
            "reconstructed_value": 1.1,
            "reconstructed_unit": "mg/m3",
            "quarter_count": 4,
            "eligible_quality_strict": True,
            "qc_flags": "[]",
            **updates,
        }

    def test_verified_archive_has_priority_and_conflict_is_visible(self):
        result = select_hour([self.archive()], self.api())
        self.assertEqual(result["source"], "cpcb_export")
        self.assertEqual(result["value"], 1.32)
        self.assertIn("cross_source_difference", result["flags"])
        self.assertIn("archive_sampling_completeness_not_supplied", result["flags"])
        self.assertEqual(result["api_hourly_id"], 9)

    def test_two_archive_revisions_are_quarantined(self):
        result = select_hour(
            [self.archive(), self.archive(id=13, reported_value=1.4)], self.api()
        )
        self.assertIsNone(result["value"])
        self.assertFalse(result["eligible"])
        self.assertIn("conflicting_archive_revisions", result["flags"])

    def test_unknown_units_cannot_override_api(self):
        result = select_hour([self.archive(semantics_verified=False)], self.api())
        self.assertEqual(result["source"], "openaq_reconstructed")

    def test_reported_aqi_never_becomes_concentration(self):
        result = select_hour(
            [
                self.archive(
                    value_kind="official_aqi",
                    reported_value=150,
                    interpreted_unit="index",
                )
            ],
            None,
        )
        self.assertIsNone(result["value"])
        self.assertFalse(result["eligible"])

    def test_missing_archive_uses_api_without_zero_filling(self):
        self.assertEqual(
            select_hour([self.archive(reported_value=None)], self.api())["value"], 1.1
        )
        self.assertIsNone(
            select_hour([self.archive(reported_value=None)], None)["value"]
        )

    def test_flagged_api_is_not_fallback(self):
        result = select_hour(
            [], self.api(eligible_quality_strict=False, qc_flags='["provider_flagged"]')
        )
        self.assertIsNone(result["value"])

    def test_partial_api_is_flagged(self):
        result = select_hour(
            [],
            self.api(
                eligible_quality_strict=False,
                quarter_count=2,
                qc_flags='["missing_quarters"]',
            ),
        )
        self.assertEqual(result["value"], 1.1)
        self.assertIn("includes_partial_source_hours", result["flags"])

    def test_invalid_archive_values_are_excluded(self):
        for value in (-1, float("nan"), float("inf"), True):
            self.assertIsNone(
                select_hour([self.archive(reported_value=value)], None)["value"]
            )

    def test_valid_zero_is_preserved(self):
        self.assertEqual(
            select_hour([self.archive(reported_value=0)], None)["value"], 0
        )

    def test_archive_unit_conflict_is_not_averaged(self):
        self.assertFalse(
            select_hour(
                [self.archive(), self.archive(id=13, interpreted_unit="ug/m3")], None
            )["eligible"]
        )


class CollectorReceiptTests(unittest.TestCase):
    def test_invalid_feed_can_be_quarantined_without_losing_payload(self):
        client = RecordingClient("test-only-not-real-key")
        payload = {
            "results": [
                {"value": 20, "parameter": {"name": "pm25", "units": "unexpected"}}
            ]
        }
        with patch("clients.openaq.Client.get", return_value=(payload, "a" * 64)):
            self.assertEqual(
                client.get("sensors/1/measurements", {"limit": 1000}),
                (payload, "a" * 64),
            )
        self.assertEqual(client.captured[0][2], payload)
        self.assertNotIn("test-only-not-real-key", str(client.captured))


class CPCBSnapshotTests(unittest.TestCase):
    def test_ambiguous_summary_values_are_stored_without_conversion(self):
        connection = MagicMock()
        env = {"CPCB_API_KEY": "test-secret", "CPCB_RESOURCE_ID": "test-resource"}
        raw = b'{"records":[{"pollutant_avg":"50","pollutant_id":"PM2.5"}],"total":1}'
        import json

        with patch(
            "sync_sources.request_json", return_value=(json.loads(raw), raw, None)
        ), patch("sync_sources.document") as save, patch("sync_sources.attempt"):
            result = poll_cpcb(connection, env)
        self.assertEqual(result["status"], "stored_semantics_pending")
        self.assertEqual(save.call_args.args[3], raw)
        self.assertIn("excluded", save.call_args.args[4]["semantics"].lower())
        self.assertNotIn("test-secret", str(save.call_args))

    def test_timeout_is_failure_and_does_not_store_empty_snapshot(self):
        connection = MagicMock()
        env = {"CPCB_API_KEY": "test-secret", "CPCB_RESOURCE_ID": "test-resource"}
        with patch(
            "sync_sources.request_json",
            return_value=(
                None,
                None,
                {"status": "request_failed", "error_type": "TimeoutError"},
            ),
        ), patch("sync_sources.document") as save, patch("sync_sources.attempt"):
            result = poll_cpcb(connection, env)
        self.assertEqual(result["status"], "request_failed")
        save.assert_not_called()

    def test_reflected_credentials_are_not_persisted(self):
        connection = MagicMock()
        env = {"CPCB_API_KEY": "test-secret", "CPCB_RESOURCE_ID": "test-resource"}
        with patch(
            "sync_sources.request_json",
            return_value=({"records": [{"value": 50}]}, b"test-secret", None),
        ), patch("sync_sources.document") as save, patch("sync_sources.attempt"):
            result = poll_cpcb(connection, env)
        self.assertEqual(result["status"], "invalid_response")
        save.assert_not_called()


if __name__ == "__main__":
    unittest.main()
