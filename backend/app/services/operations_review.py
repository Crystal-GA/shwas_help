"""Actual operating records and descriptive pilot readings, never causal benefit."""

from collections import defaultdict
from statistics import mean
from app.services.operations_planner import date
from app.services import operations_store as store
from app.services.operations_evidence import distance
from app.database.connection import connect


def observe(identifier, observation):
    store.initialize()
    with connect() as db:
        with db.cursor() as c:
            c.execute(
                "SELECT status,payload FROM operations_plans WHERE id=%s FOR UPDATE",
                (identifier,),
            )
            row = c.fetchone()
            if not row or row["status"] not in ("approved", "completed"):
                raise ValueError(
                    "Record field observations against an approved or completed work plan."
                )
            p = store.unpack(row["payload"])
            trip = next(
                (t for t in p["trips"] if t["job_id"] == observation.job_id), None
            )
            if not trip:
                raise ValueError("Observation job is not assigned in this plan.")
            body = observation.model_dump(mode="json")
            store.validate_locations(
                "water", {"ward": p["ward"], "location": body["location"]}
            )
            road = next(
                j
                for j in p["resource_snapshot"]["jobs"]
                if j["id"] == observation.job_id
            )
            centre = (
                (road["start"]["latitude"] + road["end"]["latitude"]) / 2,
                (road["start"]["longitude"] + road["end"]["longitude"]) / 2,
            )
            if (
                observation.area == "treated"
                and distance(
                    centre,
                    (observation.location.latitude, observation.location.longitude),
                )
                > 0.5
            ):
                raise ValueError(
                    "Treated sampling point is over 500 m from the road midpoint; verify/split the trial stretch."
                )
            c.execute(
                "SELECT payload FROM operations_events WHERE plan_id=%s AND event_key=%s",
                (identifier, "completion:" + observation.job_id),
            )
            completed = c.fetchone()
            if observation.phase == "after" and not completed:
                raise ValueError(
                    "Record completed work before adding after-treatment observations."
                )
            boundary = (
                date(
                    store.unpack(completed["payload"])[
                        "actual_end" if observation.phase == "after" else "actual_start"
                    ]
                )
                if completed
                else date(trip["service_start_utc"])
            )
            if (
                observation.phase == "before" and observation.observed_at >= boundary
            ) or (observation.phase == "after" and observation.observed_at < boundary):
                raise ValueError(
                    "Observation time does not match its before/after label."
                )
            key = "sample:" + observation.sample_id
            c.execute(
                "SELECT id FROM operations_events WHERE plan_id=%s AND event_key=%s",
                (identifier, key),
            )
            if c.fetchone():
                raise ValueError("Sample ID already exists; the receipt is immutable.")
            c.execute(
                "INSERT INTO operations_events(plan_id,event_key,recorded_at_utc,payload) VALUES(%s,%s,UTC_TIMESTAMP(3),%s)",
                (identifier, key, observation.model_dump_json()),
            )
        db.commit()
    return review(store.plan(identifier))


def review(plan):
    completions = {
        e["payload"]["job_id"]: e["payload"]
        for e in plan.get("events", [])
        if e["event_key"].startswith("completion:")
    }
    actual, samples, flags = [], defaultdict(list), []
    for trip in plan["trips"]:
        receipt = completions.get(trip["job_id"])
        if receipt:
            planned_minutes = (date(trip["service_end_utc"]) - date(trip["service_start_utc"])).total_seconds() / 60
            actual_minutes = (date(receipt["actual_end"]) - date(receipt["actual_start"])).total_seconds() / 60
            actual.append(
                {
                    "job_id": trip["job_id"],
                    "name": trip["job_name"],
                    "planned_water_l": trip["water_l"],
                    "actual_water_l": receipt["actual_water_l"],
                    "water_difference_l": receipt["actual_water_l"] - trip["water_l"],
                    "planned_distance_km": trip["total_distance_km"],
                    "actual_distance_km": receipt["distance_km"],
                    "distance_difference_km": receipt["distance_km"] - trip["total_distance_km"],
                    "planned_treatment_minutes": planned_minutes,
                    "actual_treatment_minutes": actual_minutes,
                    "treatment_difference_minutes": actual_minutes - planned_minutes,
                    "service_start_difference_minutes": (
                        date(receipt["actual_start"]) - date(trip["service_start_utc"])
                    ).total_seconds()
                    / 60,
                    "evidence_reference": receipt["evidence_reference"],
                    "officer": receipt.get("officer"),
                }
            )
    for event in plan.get("events", []):
        if not event["event_key"].startswith("sample:"):
            continue
        s = event["payload"]
        receipt = completions.get(s["job_id"])
        if (
            receipt
            and s["phase"] == "before"
            and date(s["observed_at"]) >= date(receipt["actual_start"])
        ):
            flags.append(
                {
                    "sample_id": s["sample_id"],
                    "reason": "Before-labelled observation is not before the recorded actual work start; excluded.",
                }
            )
            continue
        for pollutant in ("pm25", "pm10"):
            if s.get(pollutant) is not None:
                key = (
                    s["job_id"],
                    s["instrument_id"],
                    s["calibration_reference"],
                    s["area"],
                    s["phase"],
                    pollutant,
                )
                samples[key].append(s[pollutant])
    totals = {
        key: sum(row[key] for row in actual) if actual else None
        for key in (
            "planned_water_l", "actual_water_l", "water_difference_l",
            "planned_distance_km", "actual_distance_km", "distance_difference_km",
            "planned_treatment_minutes", "actual_treatment_minutes", "treatment_difference_minutes",
        )
    }
    # Compare exactly the same completed jobs. Missing receipts are never zero use.
    for prefix, planned, recorded in (
        ("water", "planned_water_l", "actual_water_l"),
        ("distance", "planned_distance_km", "actual_distance_km"),
        ("treatment", "planned_treatment_minutes", "actual_treatment_minutes"),
    ):
        totals[prefix + "_difference_percent"] = (
            100 * (totals[recorded] - totals[planned]) / totals[planned]
            if totals[planned] is not None and totals[planned] > 0 else None
        )
    approval = next((e["payload"] for e in plan.get("events", []) if e["event_key"] == "approval"), None)
    return {
        "plan_id": plan.get("id"),
        "ward": plan.get("ward"),
        "approval": approval,
        "comparison_scope": "Completed jobs only. Distance includes depot, refill, treatment and return. Time is on-road treatment duration, not full-trip elapsed time. Differences are actual minus planned, not proven savings.",
        "totals": totals,
        "pending_jobs": [{"job_id": t["job_id"], "name": t["job_name"]} for t in plan["trips"] if t["job_id"] not in completions],
        "completed_jobs": len(actual),
        "assigned_jobs": len(plan["trips"]),
        "actuals": actual,
        "descriptive_samples": [
            {
                "job_id": k[0],
                "instrument_id": k[1],
                "calibration_reference": k[2],
                "area": k[3],
                "phase": k[4],
                "pollutant": k[5],
                "n": len(values),
                "mean_ug_m3": mean(values),
            }
            for k, values in samples.items()
        ],
        "excluded_samples": flags,
        "policy": "Actuals are operator-reported receipts. Before/after means are descriptive, not weather-adjusted or causal effects. No freshwater savings or AQI reduction is inferred.",
    }
