"""Ensure independent validation scopes cannot mix their source files or reports."""

import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND / "scripts"))
from reconcile_cpcb import scope_config, scope_exports, scope_report, EXPANSION_STATIONS
from compare_official_aqi import read_official, partial_hour_result
from validate_partial_hours import score
from app.input_quality import eligible, prepare_history, annotate_window
from audit_data_coverage import (
    longest_false_run,
    forecast_origins,
    finite_nonnegative,
    low_coverage_runs,
)


class ValidationScopeTests(unittest.TestCase):
    def test_baseline_files_stay_separate(self):
        exports = scope_exports("baseline")
        self.assertEqual({e["location_id"] for _, e in exports}, {3409482, 6945})
        self.assertTrue(
            all(e["metadata"]["From"] == "2026-09-01 00:00:00" for _, e in exports)
        )

    def test_kurla_files(self):
        exports = scope_exports("kurla")
        self.assertEqual(len(exports), 1)
        self.assertEqual(exports[0][1]["location_id"], 6945)
        self.assertEqual(exports[0][1]["metadata"]["From"], "2026-09-09 00:00:00")

    def test_primary_dates_fixed(self):
        c = scope_config("kurla")
        self.assertEqual(c["evaluation_start_ist"], "2026-09-10")
        self.assertEqual(c["evaluation_stop_ist"], "2026-09-16")
        self.assertEqual(c["start_utc"], datetime(2026, 9, 8, 18, 30))
        self.assertEqual(c["hours"], 192)

    def test_reports_do_not_overwrite_baseline(self):
        for f in (
            "cpcb_reconciliation.json",
            "cpcb_hourly.json",
            "aqi_validation.json",
            "official_aqi_comparison.json",
        ):
            self.assertNotEqual(scope_report("baseline", f), scope_report("kurla", f))

    def test_kurla_official_export(self):
        file = next(
            (
                BACKEND.parent / "data/download/cpcb/Mumbai/Kurla, Mumbai - MPCB/aqi"
            ).glob("AQI_Data_Station_Level_Site_5104*_September_2026_Hourly.xlsx")
        )
        values = read_official(file)
        self.assertEqual(len(values), 720)


class PartialHourValidationTests(unittest.TestCase):
    def histories(self, flags='["missing_quarters"]'):
        issue = datetime(2026, 9, 18)
        histories = {}
        for p in ("pm25", "pm10", "no2"):
            histories[p] = [
                {
                    "id": i + 1,
                    "interval_start_utc": issue - timedelta(hours=24 - i),
                    "interval_end_utc": issue - timedelta(hours=23 - i),
                    "reconstructed_value": 20.0,
                    "reconstructed_unit": "ug/m3",
                    "quarter_count": 2,
                    "eligible_quality_strict": False,
                    "qc_flags": flags,
                }
                for i in range(24)
            ]
        return issue, histories

    def test_partial_candidate_keeps_original_rows(self):
        issue, h = self.histories()
        self.assertIsNotNone(
            partial_hour_result(h, issue, "include_partial_hour_means")["aqi"]
        )
        self.assertFalse(h["pm25"][0]["eligible_quality_strict"])

    def test_partial_candidate_does_not_relax_provider_flags(self):
        issue, h = self.histories('["missing_quarters","provider_flagged"]')
        self.assertIsNone(
            partial_hour_result(h, issue, "include_partial_hour_means")["aqi"]
        )

    def test_partial_candidate_still_requires_sixteen_hours(self):
        issue, h = self.histories()
        h = {p: rows[:15] for p, rows in h.items()}
        self.assertIsNone(
            partial_hour_result(h, issue, "include_partial_hour_means")["aqi"]
        )

    def test_missing_predictions_are_reported(self):
        result = score(
            [
                {"official_aqi": 50, "calculated_aqi": None},
                {"official_aqi": 50, "calculated_aqi": 51},
            ]
        )
        self.assertEqual(result["scheduled_hours"], 2)
        self.assertEqual(result["pairs"], 1)
        self.assertEqual(result["official_only"], 1)
        self.assertEqual(result["mae"], 1)

    def test_in_memory_and_database_flags_agree(self):
        issue, h = self.histories()
        before = partial_hour_result(h, issue, "include_partial_hour_means")
        for rows in h.values():
            for row in rows:
                row["qc_flags"] = ["missing_quarters"]
        self.assertEqual(
            before, partial_hour_result(h, issue, "include_partial_hour_means")
        )

    def test_unknown_candidate_rejected(self):
        issue, h = self.histories()
        with self.assertRaises(ValueError):
            partial_hour_result(h, issue, "tuned_after_results")


class AdoptedQualityTests(unittest.TestCase):
    def row(self, **updates):
        return {
            "id": 17,
            "eligible_quality_strict": False,
            "quarter_count": 2,
            "reconstructed_value": 20.0,
            "qc_flags": ["missing_quarters"],
            **updates,
        }

    def test_strict_policy_still_excludes_partial(self):
        self.assertFalse(eligible(self.row(), "strict"))
        self.assertTrue(eligible(self.row(), "partial_hour_means_v1"))

    def test_missing_and_invalid_values_are_not_zero_filled(self):
        for value in (None, -1, float("nan"), float("inf"), True):
            self.assertFalse(
                eligible(self.row(reconstructed_value=value), "partial_hour_means_v1")
            )
        self.assertTrue(
            eligible(self.row(reconstructed_value=0.0), "partial_hour_means_v1")
        )

    def test_other_quality_flags_remain_blocking(self):
        for flag in (
            "provider_flagged",
            "provider_flags_unknown",
            "incomplete_quarter",
            "suspect_flatline_12h",
            "pm_size_inconsistency",
            "missing_value",
        ):
            self.assertFalse(
                eligible(
                    self.row(qc_flags=["missing_quarters", flag]),
                    "partial_hour_means_v1",
                )
            )

    def test_empty_hours_remain_excluded(self):
        self.assertFalse(eligible(self.row(quarter_count=0), "partial_hour_means_v1"))

    def test_preparation_preserves_original_qc(self):
        row = self.row()
        prepared = prepare_history([row], "partial_hour_means_v1")
        self.assertTrue(prepared[0]["eligible_quality_strict"])
        self.assertFalse(row["eligible_quality_strict"])

    def test_partial_input_lineage_is_explicit(self):
        result = annotate_window(
            {"input_hourly_ids": [17], "window_hours": 24, "flags": []},
            [self.row()],
            "partial_hour_means_v1",
        )
        self.assertEqual(result["partial_input_hour_ids"], [17])
        self.assertEqual(result["observed_source_quarters"], 2)
        self.assertEqual(result["expected_source_quarters"], 96)
        self.assertIn("includes_partial_source_hours", result["flags"])


class DataCoverageTests(unittest.TestCase):
    def test_longest_gap_includes_window_boundaries(self):
        self.assertEqual(
            longest_false_run([False, False, True, False, False, False]), 3
        )
        self.assertEqual(longest_false_run([]), 0)

    def test_horizon_target_stays_inside_window(self):
        self.assertEqual(forecast_origins([True] * 6, 2, lags=(0, 1)), [1, 2, 3])

    def test_missing_lag_blocks_forecast_origin(self):
        self.assertNotIn(
            3, forecast_origins([True, False, True, True, True, True], 1, lags=(0, 2))
        )

    def test_missing_target_blocks_forecast_origin(self):
        self.assertNotIn(
            2, forecast_origins([True, True, True, False, True], 1, lags=(0, 1))
        )

    def test_intermediate_future_is_not_used_as_input(self):
        self.assertIn(
            2, forecast_origins([True, True, True, False, True], 2, lags=(0, 1))
        )

    def test_zero_is_valid_and_invalid_values_are_rejected(self):
        self.assertTrue(finite_nonnegative(0))
        for value in (None, True, -1, float("nan"), float("inf")):
            self.assertFalse(finite_nonnegative(value))

    def test_network_gaps_include_first_and_final_hours(self):
        runs = low_coverage_runs([0, 0, 4, 2])
        self.assertEqual([r["hours"] for r in runs], [2, 1])
        self.assertEqual(runs[0]["start_ist"], "2026-09-01T00:00:00+05:30")
        self.assertEqual(runs[0]["end_exclusive_ist"], "2026-09-01T02:00:00+05:30")

    def test_unknown_future_lag_rejected(self):
        with self.assertRaises(ValueError):
            forecast_origins([True] * 8, 1, lags=(0, -1))


class ExpansionValidationTests(unittest.TestCase):
    def test_six_exact_export_identities_and_dates(self):
        for name, location, site, station, prefix in EXPANSION_STATIONS:
            exports = scope_exports(name)
            self.assertEqual(len(exports), 1)
            export = exports[0][1]
            self.assertEqual(export["station"], station)
            self.assertEqual(export["location_id"], location)
            self.assertEqual(export["metadata"]["From"], "2026-09-16 00:00:00")
            self.assertEqual(export["metadata"]["To"], "2026-09-23 23:59:00")
            self.assertEqual(scope_config(name)["evaluation_start_ist"], "2026-09-17")
            self.assertEqual(scope_config(name)["hours"], 192)

    def test_each_official_workbook_has_calendar_and_exact_identity(self):
        for name, location, site, station, prefix in EXPANSION_STATIONS:
            folder = BACKEND.parent / "data/download/cpcb/Mumbai" / station / "aqi"
            file = next(
                folder.glob(
                    f"AQI_Data_Station_Level_Site_{site}_*_September_2026_Hourly.xlsx"
                )
            )
            self.assertEqual(len(read_official(file)), 720)

    def test_wrong_agency_is_rejected(self):
        fake = Path(
            "AQI_Data_Station_Level_Site_5400_Borivali_East_Mumbai_MPCB_September_2026_Hourly.xlsx"
        )
        with self.assertRaises(ValueError):
            read_official(fake)

    def test_borivali_absent_so2_not_replaced_with_zero(self):
        self.assertNotIn("so2", scope_config("borivali")["parameters"])
        export = scope_exports("borivali")[0][1]
        self.assertTrue(all(r["values"]["SO2"] is None for r in export["rows"]))


if __name__ == "__main__":
    unittest.main()
