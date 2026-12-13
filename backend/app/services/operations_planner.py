"""Deterministic priority-first ward scheduling with water, shift and queue constraints.

Each job is a refill/service/return trip. This is a feasible heuristic, not a claim
of globally optimal routing or a prediction of pollution reduction.
"""

import math
from datetime import datetime, timedelta, timezone

VERSION = "ward_dust_trip_v1"
POLICY_SOURCES = [
    {
        "title": "BMC 2026 tanker tender, scope of work pp. 52–58",
        "url": "https://www.mcgm.gov.in/irj/go/km/docs/documents/Tenders/ETH/ETH_8000105266_040326.pdf",
        "use": "Non-potable water and vehicle tracking requirements; not a current fleet roster.",
    },
    {
        "title": "BMC Environment Status Report 2024–25",
        "url": "https://www.mcgm.gov.in/irj/go/km/docs/documents/MCGM%20Department%20List/Environment/Docs/Environment%20Status%20Report%20%202024-25%20%28English%29.pdf",
        "use": "Dust identification, sweeping and subsequent water application.",
    },
]


def date(value):
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return (
        value.replace(tzinfo=timezone.utc)
        if value.tzinfo is None
        else value.astimezone(timezone.utc)
    )


def fresh(resource, now):
    return resource.get("active", True) and timedelta(0) <= now - date(
        resource["verified_at"]
    ) <= timedelta(days=7)


def priority(job, evidence):
    # Inspectable priority points, never a causal source or health benefit score.
    score = job["priority"] * 10 + (10 if job.get("sensitive_receptor") else 0)
    context = evidence.get(job["id"], {})
    # Recent ward checks do not yet support forecast-driven dispatch priorities.
    # Keep future values as review context; only current measured PM10 adds points.
    readings = [context.get("current_pm10")]
    if any(
        isinstance(pm, (int, float)) and math.isfinite(pm) and pm > 100
        for pm in readings
    ):
        score += 5
    return score


def weather_allows(start, finish, evidence):
    """Conservative prototype review screens, not regulatory operating limits."""
    rows = evidence.get("weather", [])
    for row in rows:
        hour = date(row["valid_time_utc"])
        if hour < finish and hour + timedelta(hours=1) > start:
            if row.get("rain_mm", 0) >= 1 or row.get("wind_mps", 0) >= 8:
                return False
    return True


def schedule(resources, request, network, evidence=None, now=None, job_order=None):
    now = now or datetime.now(timezone.utc)
    evidence = evidence or {}
    start, end = date(request["window_start"]), date(request["window_end"])
    if start < now - timedelta(minutes=5):
        raise ValueError("Generate a plan for a current or future operating window.")
    jobs = [
        r
        for r in resources["jobs"]
        if r["ward"] == request["ward"] and r.get("active", True)
    ]
    vehicles = [
        r
        for r in resources["vehicles"]
        if r["ward"] == request["ward"] and fresh(r, now) and r["available"]
    ]
    sources = [
        r
        for r in resources["water"]
        if fresh(r, now) and r["suitable_for_road_washing"]
    ]
    free = {v["id"]: max(start, date(v["window_start"])) for v in vehicles}
    water = {s["id"]: s["available_l"] for s in sources}
    pumps = {s["id"]: max(start, date(s["window_start"])) for s in sources}
    assigned, unserved = [], []
    if job_order is not None:
        if len(job_order) != len(jobs) or set(job_order) != {j["id"] for j in jobs}:
            raise ValueError(
                "Reference order must contain every eligible road job exactly once."
            )
        order = {identifier: index for index, identifier in enumerate(job_order)}
        jobs = sorted(jobs, key=lambda j: order[j["id"]])
    else:
        jobs = sorted(
            jobs, key=lambda j: (-priority(j, evidence), j["window_end"], j["id"])
        )
    for job in jobs:
        reason = None
        if not fresh(job, now):
            reason = "Dust inspection is older than seven days; inspect again."
        elif not job["dust_confirmed"]:
            reason = (
                "Dust is not confirmed; inspection required, not automatic spraying."
            )
        elif not job["truck_access_confirmed"]:
            reason = "Tanker access must be checked for this road stretch."
        elif not job.get("swept_at") or not timedelta(0) <= now - date(
            job["swept_at"]
        ) <= timedelta(days=1):
            reason = "Record completed sweeping within the last 24 hours before planning water application."
        elif not vehicles:
            reason = "No available vehicle with recent verification is recorded for this ward."
        elif not sources:
            reason = (
                "No recently verified, suitable non-potable water supply is recorded."
            )
        road = network.leg(job["start"], job["end"]) if network and not reason else None
        if not reason and (not road or not 0 < road["km"] <= 10):
            reason = "Service road route is unavailable, zero length or over 10 km; split/check the stretch."
        demand = (
            math.ceil(
                road["km"]
                * 1000
                * job["width_m"]
                * job["application_l_m2"]
                * job["passes"]
            )
            if road
            else None
        )
        options = []
        if not reason:
            for vehicle in vehicles:
                if demand > vehicle["capacity_l"]:
                    continue
                if not vehicle.get("delivery_l_min"):
                    continue
                for source in sources:
                    if water[source["id"]] < demand:
                        continue
                    legs = [
                        network.leg(vehicle["depot"], source["location"]),
                        network.leg(source["location"], job["start"]),
                        network.leg(job["end"], vehicle["depot"]),
                    ]
                    if any(leg is None for leg in legs):
                        continue
                    outbound, to_job, home = legs
                    # Wait at depot if the pump is busy; the pump cannot fill two tankers simultaneously.
                    depart = max(
                        free[vehicle["id"]],
                        pumps[source["id"]] - timedelta(minutes=outbound["minutes"]),
                    )
                    refill = depart + timedelta(minutes=outbound["minutes"])
                    filled = refill + timedelta(
                        minutes=demand / source["filling_l_min"]
                    )
                    service_start = max(
                        filled + timedelta(minutes=to_job["minutes"]),
                        date(job["window_start"]),
                    )
                    service_min = (
                        road["km"] / job["service_speed_kph"] * 60 * job["passes"]
                    )
                    service_min = max(service_min, demand / vehicle["delivery_l_min"])
                    for _ in range(25):
                        finish = service_start + timedelta(minutes=service_min)
                        if weather_allows(
                            service_start, finish, evidence.get(job["id"], {})
                        ):
                            break
                        service_start += timedelta(hours=1)
                    else:
                        continue
                    if service_start - date(job["swept_at"]) > timedelta(days=1):
                        continue
                    returned = finish + timedelta(minutes=home["minutes"])
                    if (
                        finish > min(end, date(job["window_end"]))
                        or returned > min(end, date(vehicle["window_end"]))
                        or filled > date(source["window_end"])
                    ):
                        continue
                    distance = sum(l["km"] for l in legs) + road["km"] * job["passes"]
                    options.append(
                        (
                            distance,
                            returned,
                            vehicle["id"],
                            source["id"],
                            {
                                "job_id": job["id"],
                                "job_name": job["name"],
                                "vehicle_id": vehicle["id"],
                                "vehicle_name": vehicle["name"],
                                "source_id": source["id"],
                                "source_name": source["name"],
                                "depart_utc": depart.isoformat(),
                                "refill_start_utc": refill.isoformat(),
                                "refill_end_utc": filled.isoformat(),
                                "service_start_utc": service_start.isoformat(),
                                "service_end_utc": finish.isoformat(),
                                "return_utc": returned.isoformat(),
                                "water_l": demand,
                                "treated_area_m2": round(
                                    road["km"] * 1000 * job["width_m"] * job["passes"],
                                    1,
                                ),
                                "service_km": round(road["km"] * job["passes"], 3),
                                "total_distance_km": round(distance, 3),
                                "priority_points": priority(job, evidence),
                                "reason": "Field-confirmed road dust, completed sweeping and checked tanker access."
                                + (
                                    " Nearby sensitive receptor recorded."
                                    if job.get("sensitive_receptor")
                                    else ""
                                ),
                                "model_and_weather_evidence": evidence.get(
                                    job["id"], {}
                                ),
                                "locations": [
                                    vehicle["depot"],
                                    source["location"],
                                    job["start"],
                                    job["end"],
                                    vehicle["depot"],
                                ],
                            },
                        )
                    )
            if not options:
                reason = "Check truck capacity and delivery rate, water availability and shift times; no feasible trip was found."
        if reason:
            unserved.append(
                {
                    "job_id": job["id"],
                    "name": job["name"],
                    "reason": reason,
                    "required_water_l": demand,
                }
            )
            continue
        _, returned, vid, sid, trip = min(options, key=lambda x: x[:4])
        free[vid] = returned
        pumps[sid] = date(trip["refill_end_utc"])
        water[sid] -= demand
        assigned.append(trip)
    return {
        "algorithm_version": VERSION,
        "ward": request["ward"],
        "request": request,
        "generated_at_utc": now.isoformat(),
        "trips": assigned,
        "unserved": unserved,
        "summary": {
            "assigned_jobs": len(assigned),
            "unserved_jobs": len(unserved),
            "planned_water_l": sum(t["water_l"] for t in assigned),
            "priority_points_served": sum(t["priority_points"] for t in assigned),
            "planned_distance_km": round(
                sum(t["total_distance_km"] for t in assigned), 2
            ),
        },
        "resource_snapshot": resources,
        "evidence": evidence,
        "water_remaining_l": water,
        "sources": POLICY_SOURCES,
        "restrictions": [
            "Draft until an officer checks route, weather, water and fleet.",
            "OSRM driving routes are not tanker-access certification or live traffic.",
            "Seven-day verification and 24-hour sweeping rules are prototype review policies.",
            "Rain >=1 mm/hour and wind >=8 m/s are conservative prototype review screens, not BMC rules.",
            "No assumed AQI reduction, water savings or globally optimal route claim.",
        ],
    }


def compare_schedules(resources, request, network, evidence, selected, now):
    """Identical facts/network/windows; ordering heuristics, not real BMC dispatch."""
    jobs = [
        j
        for j in resources["jobs"]
        if j["ward"] == request["ward"] and j.get("active", True)
    ]
    recorded_order = [j["id"] for j in jobs]
    references = [("catalog_order_reference", recorded_order)]
    vehicles = [
        v
        for v in resources["vehicles"]
        if v["ward"] == request["ward"] and fresh(v, now) and v["available"]
    ]
    if network and vehicles:

        def nearest(job):
            legs = [network.leg(v["depot"], job["start"]) for v in vehicles]
            return min((leg["km"] for leg in legs if leg is not None), default=math.inf)

        references.append(
            (
                "nearest_depot_first_reference",
                [j["id"] for j in sorted(jobs, key=lambda j: (nearest(j), j["id"]))],
            )
        )
    rows = [{"strategy": "priority_first_candidate", **selected["summary"]}]
    for name, order in references:
        result = schedule(resources, request, network, evidence, now, job_order=order)
        rows.append({"strategy": name, **result["summary"]})
    return {
        "rows": rows,
        "comparable_jobs": len(jobs),
        "identical_resource_and_weather_snapshot": True,
        "policy": "Planned feasibility comparison only. Catalog order is a simple reference, not an observed municipal schedule. Compare jobs/priority served alongside distance and water; fewer completed jobs is not a saving.",
    }
