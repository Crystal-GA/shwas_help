"""Chosen serving routes, SARIMAX state continuation and forecast availability."""

import sys, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import numpy as np
from statsmodels.tsa.statespace.sarimax import SARIMAX
from app.expanded import *
from app.deployment import SelectedService, CANDIDATES
from app.expanded_service import ExpandedService


class DeploymentTests(unittest.TestCase):
    def test_no_aqi_forecast_from_only_past_concentrations(self):
        origin = TRAIN_END
        history = {
            p: {origin - i * HOUR: 20 if p != "co" else 0.4 for i in range(24)}
            for p in POLS
        }
        result = ExpandedService.forecast_aqi(
            history, [{p: None for p in POLS} for h in HORIZONS], origin
        )
        self.assertTrue(all(r["aqi"] is None for r in result))
        self.assertEqual(
            result[0]["status"], "insufficient_target_hour_forecast_components"
        )

    def test_complete_forecast_aqi_remains_available(self):
        history = {
            p: {TRAIN_END - i * HOUR: 20 if p != "co" else 0.4 for i in range(24)}
            for p in POLS
        }
        path = [{p: 20 if p != "co" else 0.4 for p in POLS} for h in HORIZONS]
        result = ExpandedService.forecast_aqi(history, path, TRAIN_END)
        self.assertTrue(all(r["aqi"] is not None for r in result))

    def test_sarimax_frozen_state_matches_chronological_extension(self):
        rng = np.random.default_rng(42)
        values = 20 + rng.normal(size=800)
        pars = np.array([1.2, 0.6, 0.2, 3.0])
        fitted = SARIMAX(
            values[:744],
            order=(1, 0, 0),
            seasonal_order=(1, 0, 0, 24),
            trend="c",
            enforce_stationarity=True,
            enforce_invertibility=True,
        ).filter(pars, cov_type="none")
        end = TRAIN_END + 56 * HOUR
        hist = {
            TRAIN_END + (i + 1) * HOUR: float(v) for i, v in enumerate(values[744:])
        }
        data = type("D", (), {"hist": {(1, "pm25"): hist}})()
        service = SelectedService(".")
        service.compared = {"sarimax": {(1, "pm25"): pars}}
        service.sar_states = {
            "states": {
                (1, "pm25"): {
                    "state": fitted.predicted_state[:, -1],
                    "covariance": fitted.predicted_state_cov[:, :, -1],
                }
            }
        }
        actual = service.sarimax_one(1, "pm25", data, end)
        expected = np.maximum(0, fitted.extend(values[744:]).forecast(24))
        np.testing.assert_allclose(actual, expected, rtol=1e-9, atol=1e-9)

    def test_failed_sarimax_has_no_fabricated_replacement(self):
        service = SelectedService(".")
        service.compared = {"sarimax": {}}
        self.assertTrue(np.isnan(service.sarimax_one(1, "co", None, TRAIN_END)).all())

    def test_outage_recovers_without_overwriting_measurements(self):
        origin = utcnow().replace(minute=30, second=0, microsecond=0)
        if origin > utcnow():
            origin -= HOUR
        stations = [
            dict(station_id=s, name=str(s), latitude=19 + s * 0.001, longitude=72.88)
            for s in (1, 2, 4, 5)
        ]
        rows = []
        for sid in (1, 2, 4, 5):
            for ago in range(6 if sid == 1 else 0, 30):
                rows.append(
                    dict(
                        station_id=sid,
                        parameter_name="pm25",
                        selected_value=100 if sid == 1 else 20,
                        selected_unit=UNITS["pm25"],
                        interval_end_utc=origin - ago * HOUR,
                        content_sha256=f"{sid}:{ago}",
                    )
                )
        data = Data(
            stations,
            rows,
            [dict(station_id=s, spatial_truth_eligible=True) for s in (1, 2, 4, 5)],
        )
        data.origin = origin
        data.captured_at = origin
        data.donors = [2, 4, 5]
        service = SelectedService(".")
        service.refresh = lambda: data
        service.bundle = {"spatial": {"trees": {}, "variograms": {"pm25": [1, 10, 5]}}}
        result = service.outage(1)["pollutants"]["pm25"]
        self.assertEqual(result["model"], "kriging_prebias")
        self.assertAlmostEqual(result["value"], 20 + 80 * np.exp(-6 / 24), places=6)
        self.assertTrue(np.isnan(data.value(1, "pm25", origin)))

    def test_snapshot_receipt_stored_once_for_multiple_outputs(self):
        from unittest.mock import patch

        calls = []

        class DB:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                pass

            def cursor(self):
                return self

            def execute(self, sql, args):
                calls.append(sql)

            def commit(self):
                pass

        data = type(
            "D",
            (),
            {
                "captured_at": TRAIN_END,
                "origin": TRAIN_END,
                "source_rows": [],
                "weather_runs": {},
                "weather": {},
                "sha": "source",
            },
        )()
        service = ExpandedService(".")
        service.model_sha = "model"
        response = {"issued_at_utc": TRAIN_END, "model_sha256": "model"}
        with patch("app.database.connection.connect", lambda: DB()):
            service.persist("station", "1", response, data)
            service.persist("point", "19,73", response, data)
        self.assertEqual(sum("INTO expanded_input_receipts" in sql for sql in calls), 1)
        self.assertEqual(sum("INTO expanded_outputs" in sql for sql in calls), 2)

    def test_artifact_routes_only_approved_candidates(self):
        service = SelectedService(Path(__file__).resolve().parents[1])
        service.artifact()
        self.assertEqual(len(service.bundle["routes"]), 168)
        self.assertTrue(set(service.bundle["routes"].values()) <= set(CANDIDATES))
        self.assertEqual(service.bundle["spatial_routes"]["pm25"], "gnn_distance")
        self.assertEqual(service.bundle["spatial_routes"]["pm10"], "gnn_distance")
        self.assertNotIn("inception_bigru", CANDIDATES)
        for (p, h), m in service.bundle["routes"].items():
            self.assertIn(f"{p}|{h}|{m}", service.model_intervals)


if __name__ == "__main__":
    unittest.main()
