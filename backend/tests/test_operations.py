"""Feasibility and provenance tests independent of neural libraries or live APIs."""

import copy
import sys
import unittest
from pathlib import Path
from datetime import datetime, timedelta, timezone
from pydantic import ValidationError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.services.operations_models import (
    Job,
    WaterSource,
    PlanRequest,
    Completion,
    TrialObservation,
)
from app.services.operations_planner import schedule, weather_allows, compare_schedules, priority
from app.services.operations_review import review
from app.services.operations_evidence import nearest_fresh_pm10
from app.services.operations_routing import RoadNetwork
from app.services.operations_store import validate_locations, wards

NOW = datetime(2026, 12, 3, 10, tzinfo=timezone.utc)


class Roads:
    def leg(self, a, b):
        return {"minutes": 5, "km": 1}


def fixture():
    p = {"latitude": 19.05, "longitude": 72.88}
    window = {
        "window_start": (NOW + timedelta(hours=1)).isoformat(),
        "window_end": (NOW + timedelta(hours=5)).isoformat(),
    }
    base = {
        "name": "Inspected road",
        "id": "job1",
        "revision": 1,
        "ward": "L",
        "verified_at": NOW.isoformat(),
        "active": True,
        **window,
    }
    job = {
        **base,
        "start": p,
        "end": {**p, "latitude": 19.06},
        "width_m": 4,
        "application_l_m2": 0.5,
        "passes": 1,
        "service_speed_kph": 5,
        "dust_confirmed": True,
        "truck_access_confirmed": True,
        "swept_at": NOW.isoformat(),
        "priority": 3,
    }
    vehicle = {
        **base,
        "id": "truck1",
        "depot": p,
        "capacity_l": 5000,
        "delivery_l_min": 200,
        "available": True,
    }
    water = {
        **base,
        "id": "water1",
        "location": p,
        "available_l": 10000,
        "filling_l_min": 100,
        "suitable_for_road_washing": True,
        "water_type": "treated",
    }
    return {"jobs": [job], "vehicles": [vehicle], "water": [water]}, {
        "ward": "L",
        **window,
    }


class OperationsTests(unittest.TestCase):
    def test_unvalidated_forecast_does_not_raise_dispatch_priority(self):
        records, request=fixture()
        job=records['jobs'][0]
        base=priority(job,{})
        self.assertEqual(priority(job,{'job1':{'window_peak_pm10':500}}),base)
        self.assertEqual(priority(job,{'job1':{'current_pm10':150}}),base+5)

    def test_verified_delivery_flow_limits_treatment_time(self):
        records, request = fixture()
        records["vehicles"][0]["delivery_l_min"] = 20
        trip = self.plan(records, request)["trips"][0]
        duration = (
            datetime.fromisoformat(trip["service_end_utc"])
            - datetime.fromisoformat(trip["service_start_utc"])
        ).total_seconds() / 60
        self.assertEqual(duration, 100)
        del records["vehicles"][0]["delivery_l_min"]
        self.assertFalse(self.plan(records, request)["trips"])

    def test_road_context_uses_named_fresh_neighbour_when_nearest_is_stale(self):
        old = {
            "id": 1,
            "coordinates_verified": True,
            "latitude": 19.05,
            "longitude": 72.88,
            "current_pollutants": {
                "pm10": {
                    "value": 100,
                    "unit": "ug/m3",
                    "age_hours": 100,
                    "status": "last_available",
                }
            },
        }
        fresh = {
            **old,
            "id": 2,
            "latitude": 19.06,
            "current_pollutants": {
                "pm10": {"value": 0, "unit": "ug/m3", "age_hours": 1}
            },
        }
        self.assertEqual(nearest_fresh_pm10([old, fresh], (19.05, 72.88))["id"], 2)
        fresh["current_pollutants"]["pm10"]["unit"] = "ppb"
        self.assertIsNone(nearest_fresh_pm10([old, fresh], (19.05, 72.88)))

    def plan(self, records, request, evidence=None, roads=None):
        return schedule(records, request, roads or Roads(), evidence, NOW)

    def test_water_area_capacity_and_return_times(self):
        records, request = fixture()
        result = self.plan(records, request)
        trip = result["trips"][0]
        self.assertEqual(trip["water_l"], 2000)
        self.assertEqual(result["water_remaining_l"]["water1"], 8000)
        self.assertEqual(trip["total_distance_km"], 4)
        self.assertLess(trip["service_end_utc"], trip["return_utc"])

    def test_capacity_failure_leaves_job_unserved(self):
        records, request = fixture()
        records["vehicles"][0]["capacity_l"] = 1000
        self.assertEqual(self.plan(records, request)["summary"]["assigned_jobs"], 0)

    def test_water_is_not_reused_or_invented(self):
        records, request = fixture()
        records["jobs"].append({**records["jobs"][0], "id": "job2"})
        records["water"][0]["available_l"] = 3000
        result = self.plan(records, request)
        self.assertEqual(len(result["trips"]), 1)
        self.assertEqual(len(result["unserved"]), 1)

    def test_refill_queue_does_not_double_book_pump(self):
        records, request = fixture()
        records["jobs"].append({**records["jobs"][0], "id": "job2"})
        records["vehicles"].append({**records["vehicles"][0], "id": "truck2"})
        trips = self.plan(records, request)["trips"]
        self.assertEqual(len(trips), 2)
        self.assertLessEqual(trips[0]["refill_end_utc"], trips[1]["refill_start_utc"])

    def test_shift_includes_return_to_depot(self):
        records, request = fixture()
        records["vehicles"][0]["window_end"] = (
            NOW + timedelta(hours=1, minutes=43)
        ).isoformat()
        self.assertFalse(self.plan(records, request)["trips"])

    def test_inspection_access_and_sweeping_are_required(self):
        for key, value in [
            ("dust_confirmed", False),
            ("truck_access_confirmed", False),
            ("swept_at", None),
            ("verified_at", (NOW - timedelta(days=8)).isoformat()),
        ]:
            records, request = fixture()
            records["jobs"][0][key] = value
            with self.subTest(key=key):
                self.assertFalse(self.plan(records, request)["trips"])

    def test_sweeping_must_still_be_recent_at_service_time(self):
        records, request = fixture()
        records["jobs"][0]["swept_at"] = (
            NOW - timedelta(hours=23, minutes=30)
        ).isoformat()
        self.assertFalse(self.plan(records, request)["trips"])

    def test_unverified_water_and_missing_fleet_block_assignment(self):
        records, request = fixture()
        records["water"][0]["suitable_for_road_washing"] = False
        self.assertFalse(self.plan(records, request)["trips"])
        records, request = fixture()
        records["vehicles"] = []
        self.assertFalse(self.plan(records, request)["trips"])

    def test_unreachable_route_is_not_replaced_with_distance(self):
        records, request = fixture()

        class NoRoad:
            def leg(self, *args):
                return None

        self.assertFalse(self.plan(records, request, roads=NoRoad())["trips"])

    def test_rain_moves_job_outside_screened_hour(self):
        records, request = fixture()
        rain = {
            "job1": {
                "weather": [
                    {
                        "valid_time_utc": (NOW + timedelta(hours=1)).isoformat(),
                        "rain_mm": 2,
                        "wind_mps": 1,
                    }
                ]
            }
        }
        trip = self.plan(records, request, rain)["trips"][0]
        self.assertGreaterEqual(
            trip["service_start_utc"], (NOW + timedelta(hours=2)).isoformat()
        )

    def test_windy_entire_window_cannot_schedule(self):
        records, request = fixture()
        weather = {
            "job1": {
                "weather": [
                    {
                        "valid_time_utc": (NOW + timedelta(hours=h)).isoformat(),
                        "rain_mm": 0,
                        "wind_mps": 9,
                    }
                    for h in range(1, 6)
                ]
            }
        }
        self.assertFalse(self.plan(records, request, weather)["trips"])

    def test_missing_weather_is_preserved_for_officer_review(self):
        records, request = fixture()
        result = self.plan(
            records, request, {"job1": {"weather": [], "weather_status": "unavailable"}}
        )
        self.assertEqual(
            result["trips"][0]["model_and_weather_evidence"]["weather_status"],
            "unavailable",
        )

    def test_past_plan_rejected(self):
        records, request = fixture()
        request["window_start"] = (NOW - timedelta(hours=1)).isoformat()
        with self.assertRaises(ValueError):
            self.plan(records, request)

    def test_empty_inventory_is_valid_and_does_not_create_resources(self):
        _, request = fixture()
        result = self.plan({"jobs": [], "vehicles": [], "water": []}, request)
        self.assertEqual(result["summary"]["planned_water_l"], 0)

    def test_schema_rejects_potable_water_and_naive_times(self):
        with self.assertRaises(ValidationError):
            PlanRequest(
                ward="L",
                window_start="2026-12-04T00:00:00",
                window_end="2026-12-04T08:00:00",
            )
        records, _ = fixture()
        water = records["water"][0]
        for k in ("id", "revision"):
            water.pop(k)
        water.update(evidence_reference="Operator record 123", water_type="potable")
        with self.assertRaises(ValidationError):
            WaterSource(**water)

    def test_coordinates_use_real_mumbai_wards(self):
        self.assertEqual(len(wards()), 24)
        records, _ = fixture()
        with self.assertRaises(ValueError):
            validate_locations("jobs", {**records["jobs"][0], "ward": "Imaginary"})

    def test_comparison_preserves_inputs_and_reports_tradeoffs(self):
        records, request = fixture()
        records["jobs"][0]["priority"] = 1
        records["jobs"].append({**records["jobs"][0], "id": "job2", "priority": 5})
        records["water"][0]["available_l"] = 2000
        original = copy.deepcopy(records)
        chosen = self.plan(records, request)
        comparison = compare_schedules(records, request, Roads(), {}, chosen, NOW)
        self.assertEqual(records, original)
        self.assertEqual(comparison["comparable_jobs"], 2)
        candidate, reference = comparison["rows"][:2]
        self.assertEqual(candidate["assigned_jobs"], reference["assigned_jobs"])
        self.assertGreater(
            candidate["priority_points_served"], reference["priority_points_served"]
        )
        self.assertEqual(candidate["planned_water_l"], reference["planned_water_l"])

    def test_reference_cannot_drop_or_duplicate_a_difficult_job(self):
        records, request = fixture()
        with self.assertRaises(ValueError):
            schedule(records, request, Roads(), now=NOW, job_order=[])

    def test_trial_schema_rejects_missing_and_future_readings(self):
        sample = dict(
            sample_id="test-001",
            job_id="job1",
            location={"latitude": 19.05, "longitude": 72.88},
            area="treated",
            phase="before",
            observed_at=datetime.now(timezone.utc),
            instrument_id="monitor-1",
            calibration_reference="calibration log",
            evidence_reference="measurement log",
            conditions="Dry road, low traffic",
        )
        with self.assertRaises(ValidationError):
            TrialObservation(**sample)
        with self.assertRaises(ValidationError):
            TrialObservation(
                **{
                    **sample,
                    "pm10": 100,
                    "observed_at": datetime.now(timezone.utc) + timedelta(days=1),
                }
            )
        self.assertEqual(TrialObservation(**{**sample, "pm10": 0}).pm10, 0)

    def test_descriptive_readings_preserve_zero_and_instrument_groups(self):
        records, request = fixture()
        plan = self.plan(records, request)
        sample = {
            "sample_id": "s1",
            "job_id": "job1",
            "area": "treated",
            "phase": "before",
            "observed_at": NOW.isoformat(),
            "instrument_id": "A",
            "calibration_reference": "cal1",
            "pm10": 0,
        }
        plan["events"] = [
            {"event_key": "sample:s1", "payload": sample},
            {
                "event_key": "sample:s2",
                "payload": {
                    **sample,
                    "sample_id": "s2",
                    "instrument_id": "B",
                    "pm10": 100,
                },
            },
        ]
        report = review(plan)
        self.assertEqual(len(report["descriptive_samples"]), 2)
        self.assertEqual(report["descriptive_samples"][0]["mean_ug_m3"], 0)
        self.assertIn("not weather-adjusted or causal", report["policy"])

    def test_trial_comparison_matches_only_completed_jobs(self):
        records, request = fixture()
        plan = self.plan(records, request)
        trip = plan["trips"][0]
        plan["trips"].append({**trip, "job_id": "pending", "job_name": "Pending road", "water_l": 9999})
        empty = review(plan)
        self.assertIsNone(empty["totals"]["actual_water_l"])
        self.assertEqual(len(empty["pending_jobs"]), 2)
        actual_start = datetime.fromisoformat(trip["service_start_utc"]) + timedelta(minutes=5)
        plan["events"] = [{"event_key": "completion:job1", "payload": {
            "job_id": "job1", "actual_start": actual_start.isoformat(),
            "actual_end": (actual_start + timedelta(minutes=20)).isoformat(),
            "actual_water_l": 0, "distance_km": 4, "evidence_reference": "crew log 12", "officer": "Officer A",
        }}]
        result = review(plan)
        self.assertEqual(result["completed_jobs"], 1)
        self.assertEqual(result["totals"]["planned_water_l"], trip["water_l"])
        self.assertEqual(result["totals"]["actual_water_l"], 0)
        self.assertEqual(result["totals"]["water_difference_percent"], -100)
        self.assertEqual(result["totals"]["actual_treatment_minutes"], 20)
        self.assertEqual(result["actuals"][0]["service_start_difference_minutes"], 5)
        self.assertEqual(result["pending_jobs"][0]["job_id"], "pending")
        self.assertEqual(result["actuals"][0]["officer"], "Officer A")

    def test_before_samples_rechecked_against_actual_work_time(self):
        records, request = fixture()
        plan = self.plan(records, request)
        trip = plan["trips"][0]
        actual_start = NOW + timedelta(minutes=40)
        plan["events"] = [
            {
                "event_key": "completion:job1",
                "payload": {
                    "job_id": "job1",
                    "actual_start": actual_start.isoformat(),
                    "actual_end": (actual_start + timedelta(minutes=15)).isoformat(),
                    "actual_water_l": 2000,
                    "distance_km": 4,
                    "evidence_reference": "work log",
                },
            },
            {
                "event_key": "sample:s1",
                "payload": {
                    "sample_id": "s1",
                    "job_id": "job1",
                    "area": "treated",
                    "phase": "before",
                    "observed_at": (actual_start + timedelta(minutes=1)).isoformat(),
                    "instrument_id": "A",
                    "calibration_reference": "cal1",
                    "pm10": 100,
                },
            },
        ]
        report = review(plan)
        self.assertEqual(len(report["excluded_samples"]), 1)
        self.assertFalse(report["descriptive_samples"])


if __name__ == "__main__":
    unittest.main()
