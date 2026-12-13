import sys
import unittest
from pathlib import Path
from datetime import datetime, timedelta

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.services.reliability import candidates, quantile90


class ReliabilityTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 5)
        self.rows = [
            dict(
                parameter_name="pm25",
                horizon_hours=6,
                model="bigru",
                model_sha256="abc",
                target_time_utc=self.now - timedelta(hours=i + 2),
                available_at=self.now - timedelta(hours=i + 1),
                error=float(i + 1),
                point_estimate=50.0,
            )
            for i in range(72)
        ]

    def run_candidate(self, rows):
        return candidates(
            rows,
            pollutant="pm25",
            horizon=6,
            model="bigru",
            model_sha="abc",
            issued=self.now,
            value=50.0,
            base_radius=10.0,
        )

    def test_future_feedback_model_and_horizon_are_excluded(self):
        a, _ = self.run_candidate(self.rows)
        contaminants = [
            dict(self.rows[0], error=10000.0, **changes)
            for changes in [
                dict(available_at=self.now),
                dict(horizon_hours=12),
                dict(model="tree_core"),
                dict(model_sha256="different"),
                dict(target_time_utc=self.now + timedelta(hours=1)),
            ]
        ]
        b, _ = self.run_candidate(self.rows + contaminants)
        self.assertEqual(a, b)
        self.assertEqual(a[0]["calibration_n"], 72)

    def test_many_stations_in_one_day_are_not_three_independent_days(self):
        rows = [
            dict(
                r,
                target_time_utc=self.now - timedelta(hours=2),
                available_at=self.now - timedelta(hours=1),
            )
            for r in self.rows
        ]
        result, status = self.run_candidate(rows)
        self.assertEqual(result, [])
        self.assertEqual(status["status"], "insufficient_matured_feedback")

    def test_rank_and_conservative_width(self):
        self.assertEqual(quantile90(list(range(10))), 9)
        self.assertIsNone(quantile90([1]))
        intervals, status = self.run_candidate(self.rows)
        self.assertEqual(len(intervals), 4)
        self.assertEqual(status["status"], "experimental_rolling_ready")
        conservative = next(
            i for i in intervals if i["method"] == "rolling_conservative_v1"
        )
        self.assertGreaterEqual(conservative["upper"] - 50, 10.0)
        self.assertLess(conservative["calibration_last_available_utc"], self.now)


if __name__ == "__main__":
    unittest.main()


def test_adaptation_uses_own_registered_misses_and_batches_delayed_uploads():
    from app.services.reliability import adaptive_alpha

    when = datetime(2026, 12, 3, 10)
    missing = dict(
        point_estimate=50, error=-50, available_at=when, aci_lower=40, aci_upper=60
    )
    alpha, n = adaptive_alpha([missing] * 200)
    assert n == 1 and abs(alpha - 0.091) < 1e-9
    assert adaptive_alpha([{**missing, "aci_lower": None}]) == (0.1, 0)
    covered = {**missing, "error": 0}
    assert adaptive_alpha([covered])[0] > 0.1


def test_station_conditioned_challenger_preserves_minimum_days_and_base_floor():
    case = ReliabilityTests()
    case.setUp()
    rows = [{**r, "station_id": 1} for r in case.rows]
    choices, _ = candidates(
        rows,
        pollutant="pm25",
        horizon=6,
        model="bigru",
        model_sha="abc",
        issued=case.now,
        value=50.0,
        base_radius=100.0,
        station_id=1,
    )
    local = next(c for c in choices if c["method"] == "rolling_station_conservative_v1")
    assert local["calibration_scope"] == "station" and local["calibration_n"] == 72
    assert local["upper"] - 50 >= 100
    choices, _ = candidates(
        rows,
        pollutant="pm25",
        horizon=6,
        model="bigru",
        model_sha="abc",
        issued=case.now,
        value=50.0,
        base_radius=10.0,
        station_id=2,
    )
    assert all(c["method"] != "rolling_station_conservative_v1" for c in choices)


def test_adaptive_rank_never_invents_an_unrepresented_tail_quantile():
    from app.services.reliability import finite_radius

    assert finite_radius([1, 2, 3], 0.02) is None
    assert finite_radius(list(range(100)), 0.1) == 90


def test_source_coverage_distinguishes_provider_delay_quality_and_unmapped_feed():
    from app.services.source_coverage import coverage_reason

    now = datetime(2026, 12, 3, 12)
    good = dict(
        interval_end_utc=now - timedelta(hours=1),
        reported_value=20.0,
        has_flags=False,
        percent_complete=100.0,
    )
    assert (
        coverage_reason(good, now - timedelta(hours=1), now) == "current_selected_hour"
    )
    assert coverage_reason(None, None, now) == "no_recent_provider_hours"
    assert coverage_reason(good, None, now, mapped=False) == "no_verified_feed"
    assert (
        coverage_reason(
            {**good, "interval_end_utc": now - timedelta(hours=5)}, None, now
        )
        == "upstream_delay"
    )
    assert (
        coverage_reason({**good, "percent_complete": 50.0}, None, now)
        == "incoming_partial_or_flagged"
    )
    assert (
        coverage_reason({**good, "has_flags": None}, None, now)
        == "incoming_partial_or_flagged"
    )
    assert coverage_reason(good, None, now) == "reconciliation_or_unit_review"
