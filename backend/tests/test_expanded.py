import sys, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from datetime import datetime, timedelta
import numpy as np
from app.expanded import *


class ExpandedTests(unittest.TestCase):
    def setUp(self):
        self.t = datetime(2026, 11, 20, 0, 30)

    def history(self):
        return {
            p: {self.t - i * HOUR: 20.0 if p != "co" else 0.5 for i in range(24)}
            for p in POLS
        }

    def path(self):
        return [{p: 30.0 if p != "co" else 0.8 for p in POLS} for h in HORIZONS]

    def test_all_hours_and_rolling_history(self):
        r = rolling_aqi(self.history(), self.path(), self.t)
        self.assertEqual(len(r), 24)
        self.assertEqual(r[-1]["issue_time_utc"], self.t + 24 * HOUR)
        a = next(p for p in r[0]["pollutants"] if p["parameter"] == "pm25")
        self.assertAlmostEqual(a["concentration"], (23 * 20 + 30) / 24)
        a = next(p for p in r[-1]["pollutants"] if p["parameter"] == "pm25")
        self.assertEqual(a["concentration"], 30)

    def test_missing_does_not_become_zero(self):
        r = rolling_aqi({}, [{p: None for p in POLS} for _ in HORIZONS], self.t)
        self.assertTrue(all(x["aqi"] is None for x in r))
        self.assertTrue(all(x["status"] == "insufficient_data" for x in r))

    def test_pm_only_is_not_overall_aqi(self):
        path = [{"pm25": 40, "pm10": 80} for _ in HORIZONS]
        r = rolling_aqi({}, path, self.t)
        self.assertTrue(all(x["aqi"] is None for x in r))

    def test_future_truth_is_rejected(self):
        h = self.history()
        h["pm25"][self.t + HOUR] = 10
        with self.assertRaises(ValueError):
            rolling_aqi(h, self.path(), self.t)

    def test_eight_hour_gases(self):
        r = rolling_aqi(self.history(), self.path(), self.t)[0]
        co = next(p for p in r["pollutants"] if p["parameter"] == "co")
        self.assertEqual(co["window_hours"], 8)
        self.assertAlmostEqual(co["concentration"], (7 * 0.5 + 0.8) / 8)

    def test_high_ozone_stays_unresolved(self):
        r = rolling_aqi(
            {}, [{"pm25": 40, "pm10": 80, "o3": 300} for _ in HORIZONS], self.t
        )[-1]
        self.assertEqual(r["status"], "method_review_required")
        self.assertIsNone(r["aqi"])

    def test_boundary_decimal(self):
        from app.aqi import subindex

        self.assertLess(subindex("pm25", 30.5, "ug/m3")["display_index"], 55)

    def data(self):
        stations = [
            dict(station_id=i, name=str(i), latitude=19 + i * 0.01, longitude=72.85)
            for i in (1, 2, 3, 4)
        ]
        rows = [
            dict(
                station_id=i,
                parameter_name="pm25",
                selected_unit="ug/m3",
                selected_value=10 * i,
                interval_end_utc=self.t,
                content_sha256=str(i),
            )
            for i in (1, 2, 3, 4)
        ]
        d = Data(
            stations,
            rows,
            [dict(station_id=i, spatial_truth_eligible=True) for i in (1, 2, 3, 4)],
        )
        d.donors = [1, 2, 3, 4]
        return d

    def test_spatial_needs_three_donors(self):
        d = self.data()
        self.assertIsNone(spatial_features(d, (19.1, 72.85), "pm25", self.t, [1, 2]))

    def test_missing_station_pollutant_stays_missing(self):
        d = self.data()
        self.assertTrue(np.isnan(d.value(1, "co", self.t)))

    def test_no_future_neighbor_reading(self):
        d = self.data()
        self.assertIsNone(
            spatial_features(d, (19.1, 72.85), "pm25", self.t - HOUR, [1, 2, 3])
        )

    def test_holdout_can_be_excluded(self):
        d = self.data()
        q = spatial_features(d, (19.03, 72.85), "pm25", self.t, [1, 2, 4])
        self.assertNotIn(3, q["donors"])
        self.assertAlmostEqual(sum(q["weights"]), 1)

    def test_unknown_weather_is_missing(self):
        self.assertTrue(
            np.isnan(self.data().weather_vector(1, self.t, self.t + HOUR)).all()
        )

    def test_run_initialization_is_not_publication(self):
        d = self.data()
        r = {
            "id": 1,
            "model_initialization_time_utc": self.t - 6 * HOUR,
            "forecast_issue_time_utc": self.t - 6 * HOUR,
            "provider_available_at_utc": self.t + HOUR,
            "availability_status": "observed_available",
            "availability_assumption_hours": None,
        }
        d.weather_order = [r]
        d.weather[1, 1, (self.t + HOUR).replace(minute=0)] = {"temperature_2m": 25}
        self.assertTrue(
            np.isnan(d.weather_vector(1, self.t, self.t + HOUR, live=True)).all()
        )

    def test_horizon_feature_is_exact(self):
        d = self.data()
        ds = make_dataset(d, [self.t], [1], self.t + 24 * HOUR)
        x, names = tree_matrix(ds, "core")
        self.assertEqual(x.shape[0], 24)
        np.testing.assert_equal(x[:, -1], np.arange(1, 25))


class ExpandedServingTests(unittest.TestCase):
    def test_ranked_fallback_does_not_fill_measurements(self):
        from unittest.mock import patch
        from app.expanded_service import ExpandedService

        t = datetime(2026, 11, 20, 0, 30)
        stations = [dict(station_id=1, name="Test", latitude=19.0, longitude=72.85)]
        rows = [
            dict(
                station_id=1,
                parameter_name="pm25",
                selected_unit="ug/m3",
                selected_value=40,
                interval_end_utc=t - i * HOUR,
                content_sha256=str(i),
            )
            for i in range(1, 25)
        ]
        d = Data(stations, rows, [dict(station_id=1, spatial_truth_eligible=True)])
        d.origin = t
        d.donors = []
        service = ExpandedService(Path(__file__).resolve().parents[1])
        service.bundle = {
            "eligible": {(1, "pm25")},
            "routes": {("pm25", h): "persistence" for h in HORIZONS},
        }
        service.rankings = {("pm25", h): ["persistence", "tree_core"] for h in HORIZONS}
        n = np.full((1, 24, 7), np.nan)
        p = np.ones((1, 24, 7)) * 42
        with patch(
            "app.services.inference.model_predictions",
            return_value={"persistence": n, "tree_core": p},
        ):
            out, chosen, reasons, ds, preds = service.forecast_array(
                1, d, t + timedelta(minutes=10)
            )
        self.assertTrue(np.isfinite(out[:, 0]).all())
        self.assertEqual(chosen["pm25", 24], "tree_core")
        self.assertTrue(np.isnan(d.value(1, "pm25", t)))
        self.assertTrue(np.isnan(out[:, 1:]).all())

    def test_api_domain_validation_before_database(self):
        from fastapi.testclient import TestClient
        from app.main import app

        c = TestClient(app)
        self.assertEqual(
            c.get("/api/v2/point?latitude=20&longitude=72.8").status_code, 422
        )
        self.assertEqual(
            c.get("/api/v2/explanations/2?pollutant=invalid").status_code, 422
        )

    def test_api_unavailable_does_not_report_success(self):
        from fastapi.testclient import TestClient
        from unittest.mock import patch
        from app.main import app, service

        with patch.object(
            service, "station", side_effect=RuntimeError("Model unavailable")
        ):
            self.assertEqual(TestClient(app).get("/api/v2/forecast/2").status_code, 503)


if __name__ == "__main__":
    unittest.main()
