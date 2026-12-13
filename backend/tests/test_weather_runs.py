"""Test exact archived weather runs and issue-time availability guards."""

import sys, unittest
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from weather_forecasts import validate_response, can_use_strict, VARIABLES


class WeatherRunTests(unittest.TestCase):
    def sample(self):
        initialization = datetime(2026, 9, 1, 18)
        stations = [{"station_id": 1, "latitude": 19.0, "longitude": 72.9}]
        payload = {
            "latitude": 19.0,
            "longitude": 72.9,
            "utc_offset_seconds": 0,
            "hourly_units": dict(VARIABLES),
            "hourly": {
                "time": [
                    (initialization + timedelta(hours=i)).strftime("%Y-%m-%dT%H:%M")
                    for i in range(36)
                ],
                **{v: [1.0] * 36 for v in VARIABLES},
            },
        }
        return payload, stations, initialization

    def test_exact_requested_run(self):
        p, s, t = self.sample()
        self.assertEqual(len(validate_response(p, s, t)), 1)

    def test_explicit_older_cycle_horizon(self):
        p, s, t = self.sample()
        p["hourly"]["time"] = [
            (t + timedelta(hours=i)).strftime("%Y-%m-%dT%H:%M") for i in range(42)
        ]
        for v in VARIABLES:
            p["hourly"][v] = [1.0] * 42
        self.assertEqual(len(validate_response(p, s, t, hours=42)), 1)

    def test_observed_available_run_is_usable(self):
        t = datetime(2026, 9, 2)
        self.assertTrue(
            can_use_strict(
                {
                    "availability_status": "observed_available",
                    "provider_available_at_utc": t - timedelta(hours=1),
                    "model_initialization_time_utc": t - timedelta(hours=8),
                },
                t,
            )
        )

    def test_wrong_run_rejected(self):
        p, s, t = self.sample()
        with self.assertRaises(ValueError):
            validate_response(p, s, t + timedelta(hours=6))

    def test_wrong_unit_rejected(self):
        p, s, t = self.sample()
        p["hourly_units"]["wind_speed_10m"] = "km/h"
        with self.assertRaises(ValueError):
            validate_response(p, s, t)

    def test_non_utc_rejected(self):
        p, s, t = self.sample()
        p["utc_offset_seconds"] = 19800
        with self.assertRaises(ValueError):
            validate_response(p, s, t)

    def test_remote_grid_rejected(self):
        p, s, t = self.sample()
        p["latitude"] = 25
        with self.assertRaises(ValueError):
            validate_response(p, s, t)

    def test_missing_values_preserved(self):
        p, s, t = self.sample()
        p["hourly"]["precipitation"][0] = None
        self.assertIsNone(
            validate_response(p, s, t)[0][1]["hourly"]["precipitation"][0]
        )

    def test_nan_rejected(self):
        p, s, t = self.sample()
        p["hourly"]["temperature_2m"][0] = float("nan")
        with self.assertRaises(ValueError):
            validate_response(p, s, t)

    def test_wrong_location_count_rejected(self):
        p, s, t = self.sample()
        with self.assertRaises(ValueError):
            validate_response([p, p], s, t)

    def test_unverified_availability_not_usable(self):
        t = datetime(2026, 9, 2)
        self.assertFalse(
            can_use_strict(
                {
                    "availability_status": "verified_publication",
                    "provider_available_at_utc": None,
                    "model_initialization_time_utc": t - timedelta(hours=8),
                },
                t,
            )
        )

    def test_future_publication_not_usable(self):
        t = datetime(2026, 9, 2)
        self.assertFalse(
            can_use_strict(
                {
                    "availability_status": "verified_publication",
                    "provider_available_at_utc": t + timedelta(hours=1),
                    "model_initialization_time_utc": t - timedelta(hours=8),
                },
                t,
            )
        )

    def test_past_publication_is_usable(self):
        t = datetime(2026, 9, 2)
        self.assertTrue(
            can_use_strict(
                {
                    "availability_status": "verified_publication",
                    "provider_available_at_utc": t - timedelta(hours=1),
                    "model_initialization_time_utc": t - timedelta(hours=8),
                },
                t,
            )
        )

    def test_assumed_publication_not_usable_even_with_timestamp(self):
        t = datetime(2026, 9, 2)
        self.assertFalse(
            can_use_strict(
                {
                    "availability_status": "historical_publication_unverified",
                    "provider_available_at_utc": t - timedelta(hours=1),
                    "model_initialization_time_utc": t - timedelta(hours=8),
                },
                t,
            )
        )

    def test_future_initialization_rejected(self):
        t = datetime(2026, 9, 2)
        self.assertFalse(
            can_use_strict(
                {
                    "availability_status": "verified_publication",
                    "provider_available_at_utc": t,
                    "model_initialization_time_utc": t + timedelta(hours=1),
                },
                t,
            )
        )


if __name__ == "__main__":
    unittest.main()
