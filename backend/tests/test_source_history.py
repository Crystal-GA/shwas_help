"""All-station ingestion must preserve source semantics and never invent missing values."""

import copy
import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from source_history import completed_hour, validate_hour
from reconcile_sources import select_hour
from app.aqi import pollutant_result


class HourValidationTests(unittest.TestCase):
    def setUp(self):
        self.sensor = {
            "parameter_id": 2,
            "parameter_name": "pm25",
            "original_unit": "ug/m3",
        }
        self.raw = {
            "parameter": {"id": 2, "name": "pm25", "units": "ug/m3"},
            "value": 0,
            "period": {
                "interval": "01:00:00",
                "datetimeFrom": {"utc": "2026-11-27T18:30:00Z"},
                "datetimeTo": {"utc": "2026-11-27T19:30:00Z"},
            },
        }

    def test_completed_ist_hour_before_half_past(self):
        self.assertEqual(
            completed_hour(datetime(2026, 11, 28, 8, 15)), datetime(2026, 11, 28, 7, 30)
        )

    def test_completed_ist_hour_after_half_past(self):
        self.assertEqual(
            completed_hour(datetime(2026, 11, 28, 8, 45)), datetime(2026, 11, 28, 8, 30)
        )

    def test_zero_and_null_allowed(self):
        for value in (0, None, 1200):
            self.raw["value"] = value
            self.assertEqual(
                validate_hour(self.sensor, self.raw)[0], datetime(2026, 11, 27, 18, 30)
            )

    def test_unit_change_rejected(self):
        self.raw["parameter"]["units"] = "ppb"
        with self.assertRaises(ValueError):
            validate_hour(self.sensor, self.raw)

    def test_parameter_id_change_rejected(self):
        self.raw["parameter"]["id"] = 10
        with self.assertRaises(ValueError):
            validate_hour(self.sensor, self.raw)

    def test_nan_rejected(self):
        self.raw["value"] = float("nan")
        with self.assertRaises(ValueError):
            validate_hour(self.sensor, self.raw)

    def test_partial_interval_not_silently_resampled(self):
        self.raw["period"]["datetimeTo"]["utc"] = "2026-11-27T18:45:00Z"
        with self.assertRaises(ValueError):
            validate_hour(self.sensor, self.raw)

    def test_future_or_other_hour_alignment_rejected(self):
        self.raw["period"]["datetimeFrom"]["utc"] = "2026-11-27T18:00:00Z"
        self.raw["period"]["datetimeTo"]["utc"] = "2026-11-27T19:00:00Z"
        with self.assertRaises(ValueError):
            validate_hour(self.sensor, self.raw)


class NativeSelectionTests(unittest.TestCase):
    def native(self, **updates):
        return {
            "id": 5,
            "raw_observation_id": 4,
            "normalized_value": 30,
            "normalized_unit": "ug/m3",
            "regulatory_mass_value": 30,
            "eligible_mass_strict": True,
            "qc_flags": "[]",
            **updates,
        }

    def test_native_mass_can_be_used_with_unreconciled_label(self):
        r = select_hour([], None, self.native())
        self.assertEqual(r["value"], 30)
        self.assertTrue(r["eligible"])
        self.assertIn("native_hour_not_cpcb_reconciled", r["flags"])
        self.assertEqual(r["native_raw_id"], 4)

    def test_gas_unit_unresolved_preserved_but_ineligible(self):
        r = select_hour(
            [],
            None,
            self.native(
                normalized_unit="ppb",
                regulatory_mass_value=None,
                eligible_mass_strict=False,
            ),
        )
        self.assertEqual(r["value"], 30)
        self.assertEqual(r["unit"], "ppb")
        self.assertFalse(r["eligible"])
        self.assertIn("regulatory_unit_unresolved", r["flags"])

    def test_missing_stays_null(self):
        r = select_hour(
            [],
            None,
            self.native(
                normalized_value=None,
                raw_observation_id=None,
                eligible_mass_strict=False,
                qc_flags='["missing_hour"]',
            ),
        )
        self.assertIsNone(r["value"])
        self.assertFalse(r["eligible"])
        self.assertIn("missing_hour", r["flags"])

    def test_zero_not_missing(self):
        self.assertEqual(
            select_hour([], None, self.native(normalized_value=0))["value"], 0
        )

    def test_invalid_native_not_aqi_eligible(self):
        r = select_hour(
            [],
            None,
            self.native(
                normalized_value=-1,
                eligible_mass_strict=False,
                qc_flags='["negative_reported_value"]',
            ),
        )
        self.assertEqual(r["value"], -1)
        self.assertFalse(r["eligible"])

    def test_verified_archive_still_has_priority(self):
        a = {
            "id": 1,
            "reported_value": 40,
            "interpreted_unit": "ug/m3",
            "semantics_verified": True,
            "value_kind": "concentration",
        }
        self.assertEqual(select_hour([a], None, self.native())["source"], "cpcb_export")

    def test_conflicting_archives_cannot_fall_back_to_native(self):
        a = {
            "id": 1,
            "reported_value": 40,
            "interpreted_unit": "ug/m3",
            "semantics_verified": True,
            "value_kind": "concentration",
        }
        self.assertIsNone(
            select_hour([a, {**a, "id": 2, "reported_value": 41}], None, self.native())[
                "value"
            ]
        )

    def test_bounded_aqi_window_matches_full_history(self):
        issue = datetime(2026, 11, 28, 8, 30)
        rows = [
            {
                "id": i,
                "interval_start_utc": issue - timedelta(hours=100 - i),
                "interval_end_utc": issue - timedelta(hours=99 - i),
                "reconstructed_value": i,
                "reconstructed_unit": "ug/m3",
                "eligible_quality_strict": True,
            }
            for i in range(110)
        ]
        bounded = [
            r
            for r in rows
            if issue - timedelta(hours=24) <= r["interval_start_utc"]
            and r["interval_end_utc"] <= issue
        ]
        self.assertEqual(
            pollutant_result("pm25", rows, issue),
            pollutant_result("pm25", bounded, issue),
        )


class LosslessPayloadTests(unittest.TestCase):
    def test_duplicate_refetch_recovers_exact_payload_without_replacing_measurement(
        self,
    ):
        from unittest.mock import MagicMock
        from source_history import save_hour
        from helpers.serialization import digest

        fixture = HourValidationTests()
        fixture.setUp()
        sensor = {**fixture.sensor, "id": 7}
        raw = {
            **fixture.raw,
            "summary": {"q75": 0.9125000000000001, "sd": 0.38231749458619685},
        }
        cursor = MagicMock()
        cursor.fetchall.return_value = [{"record_sha256": digest(raw), "revision": 1}]
        added = save_hour(
            cursor,
            sensor,
            1,
            raw,
            datetime(2026, 11, 28),
            datetime(2026, 11, 27),
            datetime(2026, 11, 29),
        )
        self.assertFalse(added)
        sql, values = cursor.execute.call_args.args
        self.assertIn("SET raw_payload_text=", sql)
        self.assertNotIn("SET reported_value", sql)
        self.assertIn("0.9125000000000001", values[0])
        self.assertEqual(digest(__import__("json").loads(values[0])), values[-1])


if __name__ == "__main__":
    unittest.main()


def test_completed_request_is_revisited_for_late_arrivals():
    from source_history import native_request_window
    finish=datetime(2026,12,3,12,30)
    begin,end=native_request_window(finish,finish)
    assert begin==finish-timedelta(hours=72) and end==finish


def test_recent_refresh_and_historical_catchup_are_distinct_windows():
    from source_history import native_request_window
    finish=datetime(2026,12,3,12,30)
    old=datetime(2026,10,1,12,30)
    a,b=native_request_window(old,finish,recent_hours=12)
    assert a==finish-timedelta(hours=12) and b==finish
    a,b=native_request_window(old,finish)
    assert b<finish
    try:native_request_window(old,finish,recent_hours=0)
    except ValueError:pass
    else:raise AssertionError('Invalid recent window accepted')
