"""Audited shift events and officer-controlled replacement schedules.

Started/possibly departed trips are pinned. Water reservations are conservative:
water applied is not a receipt for water withdrawn from the filling point.
"""

import copy
import json
import uuid
from datetime import datetime, timedelta, timezone
from app.database.connection import connect
from app.services import operations_store as store
from app.services.operations_planner import date, schedule, weather_allows
from app.services.operations_evidence import collect
from app.services.operations_routing import RoadNetwork


def utcnow():
    return datetime.now(timezone.utc)


def state(plan, now=None):
    now = now or utcnow()
    events = plan.get("events", [])
    done = {
        e["payload"]["job_id"]
        for e in events
        if e["event_key"].startswith("completion:")
    }
    started, returned, incidents, at_depot = set(), set(), {}, {}
    for e in events:
        if not e["event_key"].startswith("shift:"):
            continue
        p = e["payload"]
        job = p["job_id"]
        if p["action"] == "underway":
            started.add(job)
        if p["action"] == "returned":
            returned.add(job)
        if p["action"] == "blocked":
            incidents[job] = p
        if p["action"] == "cleared":
            incidents.pop(job, None)
        if p["action"] == "not_departed":
            at_depot[job] = date(p["recorded_at_utc"])
    active_ids = {t["job_id"] for t in plan["trips"]}
    trips = plan["trips"] + plan.get("shift_deferred_trips", [])
    for t in trips:
        incident = incidents.get(t["job_id"])
        if incident and "resource_id" not in incident:
            incident = {
                **incident,
                "resource_id": t.get(
                    {"vehicle": "vehicle_id", "water": "source_id"}.get(
                        incident["cause"], "job_id"
                    )
                ),
            }
            incidents[t["job_id"]] = incident
    blocked_vehicles = {
        p["resource_id"] for p in incidents.values() if p.get("cause") == "vehicle"
    }
    blocked_sources = {
        p["resource_id"] for p in incidents.values() if p.get("cause") == "water"
    }
    jobs = []
    for t in trips:
        job = t["job_id"]
        confirmed_waiting = job in at_depot and timedelta(0) <= now - at_depot[
            job
        ] <= timedelta(minutes=5)
        blocked = (
            incidents.get(job, {}).get("cause") == "road"
            or t["vehicle_id"] in blocked_vehicles
            or t["source_id"] in blocked_sources
        )
        jobs.append(
            {
                "job_id": job,
                "name": t["job_name"],
                "status": (
                    "completed"
                    if job in done
                    else (
                        "blocked"
                        if blocked
                        else "underway" if job in started else "planned"
                    )
                ),
                "pinned": job in done
                or job in started
                or (
                    job in active_ids
                    and date(t["depart_utc"]) <= now
                    and not confirmed_waiting
                ),
                "started": job in started,
                "assigned": job in active_ids,
                "returned": job in returned,
                "incident": incidents.get(job),
                "needs_departure_confirmation": job in active_ids
                and job not in started | done
                and date(t["depart_utc"]) <= now
                and not confirmed_waiting,
            }
        )
    latest_weather = next(
        (
            e["payload"]
            for e in reversed(events)
            if e["event_key"].startswith("weather:")
        ),
        None,
    )
    return {
        "revision": len(events),
        "jobs": jobs,
        "blocked_vehicles": sorted(blocked_vehicles),
        "blocked_sources": sorted(blocked_sources),
        "weather": latest_weather,
        "checked_at_utc": now.isoformat(),
    }


def load_locked(c, identifier):
    c.execute("SELECT * FROM operations_plans WHERE id=%s FOR UPDATE", (identifier,))
    row = c.fetchone()
    if not row:
        raise ValueError("Plan not found.")
    c.execute(
        "SELECT event_key,payload FROM operations_events WHERE plan_id=%s ORDER BY id FOR UPDATE",
        (identifier,),
    )
    return {
        **store.unpack(row["payload"]),
        "id": identifier,
        "status": row["status"],
        "events": [{**e, "payload": store.unpack(e["payload"])} for e in c.fetchall()],
    }


def append(c, identifier, prefix, body):
    key = prefix + ":" + str(uuid.uuid4())
    c.execute(
        "INSERT INTO operations_events(plan_id,event_key,recorded_at_utc,payload) VALUES(%s,%s,UTC_TIMESTAMP(3),%s)",
        (identifier, key, json.dumps(body, allow_nan=False)),
    )
    return key.split(":", 1)[1]


def check_revision(plan, revision):
    if len(plan.get("events", [])) != revision:
        raise ValueError("Shift changed. Refresh before submitting this update.")


def validate_update(plan, update, now=None):
    now = now or utcnow()
    if plan["status"] not in ("approved", "completed"):
        raise ValueError("Approve the plan before recording shift activity.")
    check_revision(plan, update.revision)
    current = state(plan, now)
    job = next((j for j in current["jobs"] if j["job_id"] == update.job_id), None)
    if not job:
        raise ValueError("Job is not assigned in this plan.")
    if update.action == "returned":
        if job["status"] != "completed" or job["returned"]:
            raise ValueError("Confirm depot return once, after a completion receipt.")
        return
    if update.action == "cleared":
        if not job["incident"]:
            raise ValueError("No direct disruption is recorded for this job.")
        # Resolving a fleet/water incident must not reopen a completion receipt.
        return
    if plan["status"] != "approved" or job["status"] == "completed":
        raise ValueError("Completed work cannot change shift state.")
    if update.action == "not_departed" and (job["started"] or not job["assigned"]):
        raise ValueError(
            "Only an unstarted assigned trip can be confirmed waiting at depot."
        )
    if update.action == "underway":
        if not job["assigned"]:
            raise ValueError("Replan and approve this deferred job before starting it.")
        if job["status"] != "planned":
            raise ValueError("Only a planned, unblocked job can start.")
        weather = current.get("weather")
        if weather and any(
            j["job_id"] == update.job_id and j["status"] == "hold"
            for j in weather["jobs"]
        ):
            raise ValueError(
                "Weather check raised a hold. Refresh weather and resolve the hold before departure."
            )
        if (
            not date(plan["request"]["window_start"])
            <= now
            < date(plan["request"]["window_end"])
        ):
            raise ValueError("Start trips only inside the approved shift.")
        vehicle = next(
            t["vehicle_id"] for t in plan["trips"] if t["job_id"] == update.job_id
        )
        if any(
            t["vehicle_id"] == vehicle
            and j["job_id"] != update.job_id
            and j["pinned"]
            and not j["returned"]
            for t in plan["trips"]
            for j in current["jobs"]
            if j["job_id"] == t["job_id"]
        ):
            raise ValueError(
                "Confirm the previous trip returned to depot before starting this vehicle again."
            )


def update(identifier, request):
    store.initialize()
    with connect() as db:
        with db.cursor() as c:
            plan = load_locked(c, identifier)
            validate_update(plan, request)
            trip = next(
                t
                for t in plan["trips"] + plan.get("shift_deferred_trips", [])
                if t["job_id"] == request.job_id
            )
            append(
                c,
                identifier,
                "shift",
                {
                    **request.model_dump(mode="json"),
                    "resource_id": trip[
                        {
                            "vehicle": "vehicle_id",
                            "water": "source_id",
                            "road": "job_id",
                        }[request.cause]
                    ],
                    "recorded_at_utc": utcnow().isoformat(),
                },
            )
        db.commit()
    return state(store.plan(identifier))


def weather_report(plan, evidence, now=None):
    now = now or utcnow()
    statuses = {j["job_id"]: j for j in state(plan, now)["jobs"]}
    result = []
    for t in plan["trips"]:
        if statuses[t["job_id"]]["status"] == "completed":
            continue
        start = max(now, date(t["service_start_utc"]))
        finish = date(t["service_end_utc"])
        e = evidence.get(t["job_id"], {})
        if finish <= start:
            status = "review"
            reason = "Scheduled treatment time has passed. Confirm activity or replan."
        elif not weather_allows(start, finish, e):
            status = "hold"
            reason = "Forecast crosses the prototype rain/wind review threshold. Officer review required."
        else:
            rows = sorted(
                (
                    date(r["valid_time_utc"])
                    for r in e.get("weather", [])
                    if date(r["valid_time_utc"]) < finish
                    and date(r["valid_time_utc"]) + timedelta(hours=1) > start
                )
            )
            covered = start
            for hour in rows:
                if hour > covered:
                    break
                covered = max(covered, hour + timedelta(hours=1))
            status = "review" if covered < finish else "checked"
            reason = (
                "Weather coverage is incomplete; check local conditions."
                if status == "review"
                else "Available forecast passes prototype screens; confirm local conditions."
            )
        result.append(
            {
                "job_id": t["job_id"],
                "name": t["job_name"],
                "status": status,
                "reason": reason,
            }
        )
    return {"checked_at_utc": now.isoformat(), "jobs": result, "evidence": evidence}


def refresh_weather(identifier):
    plan = store.plan(identifier)
    if plan["status"] != "approved":
        raise ValueError("Refresh an approved active shift.")
    evidence = collect(plan["resource_snapshot"]["jobs"], plan["request"])
    report = weather_report(plan, evidence)
    with connect() as db:
        with db.cursor() as c:
            current = load_locked(c, identifier)
            check_revision(current, len(plan["events"]))
            if current["status"] != "approved":
                raise ValueError("Shift is no longer active.")
            append(c, identifier, "weather", report)
        db.commit()
    return state(store.plan(identifier))


def remaining_inputs(plan, resources, now=None):
    now = now or utcnow()
    current = state(plan, now)
    frozen = {j["job_id"] for j in current["jobs"] if j["pinned"]}
    pinned = [copy.deepcopy(t) for t in plan["trips"] if t["job_id"] in frozen]
    completed = {j["job_id"] for j in current["jobs"] if j["status"] == "completed"}
    returned = {j["job_id"] for j in current["jobs"] if j["returned"]}
    # Fleet/supply disruptions can be repaired by assigning another resource.
    # Only inaccessible roads themselves must be omitted from the candidate jobs.
    blocked = {
        j["job_id"]
        for j in current["jobs"]
        if (j.get("incident") or {}).get("cause") == "road"
    }
    # Snapshot baseline persists through replacements, so a repeated replan cannot reset water.
    limits = plan.get("shift_source_limits") or {
        s["id"]: s["available_l"] for s in plan["resource_snapshot"]["water"]
    }
    limits = dict(limits)
    committed = {}
    for t in pinned:
        committed[t["source_id"]] = committed.get(t["source_id"], 0) + t["water_l"]
    busy = {t["vehicle_id"] for t in pinned if t["job_id"] not in returned}
    original_ids = {
        t["job_id"] for t in plan["trips"] + plan.get("shift_deferred_trips", [])
    } | {j["job_id"] for j in plan.get("unserved", [])}
    result = copy.deepcopy(resources)
    result["jobs"] = [
        r
        for r in result["jobs"]
        if r["id"] in original_ids - frozen - blocked
        and r["ward"] == plan["ward"]
        and r.get("active", True)
    ]
    result["vehicles"] = [
        r
        for r in result["vehicles"]
        if r["ward"] == plan["ward"]
        and r["id"] not in busy | set(current["blocked_vehicles"])
    ]
    water = []
    for s in result["water"]:
        limits.setdefault(s["id"], s["available_l"])
        s["available_l"] = max(
            0, min(s["available_l"], limits[s["id"]]) - committed.get(s["id"], 0)
        )
        if s["available_l"] > 0 and s["id"] not in current["blocked_sources"]:
            water.append(s)
    result["water"] = water
    return (
        result,
        pinned,
        limits,
        {
            "protected_jobs": sorted(frozen),
            "blocked_jobs": sorted(blocked - completed),
            "water_reserved_l": committed,
            "policy": "Started or possibly departed trips stay fixed. Vehicles require a recorded depot return. Filling-point withdrawals remain reserved at planned litres; applied-water receipts do not restore supply.",
        },
    )


def propose(identifier, request):
    plan = store.plan(identifier)
    check_revision(plan, request.revision)
    if plan["status"] != "approved":
        raise ValueError("Replan an approved shift.")
    now = utcnow()
    start = max(now + timedelta(minutes=5), date(plan["request"]["window_start"]))
    if start >= date(plan["request"]["window_end"]):
        raise ValueError("No shift time remains.")
    raw = store.resources()
    records, pinned, limits, protection = remaining_inputs(plan, raw, now)
    if not records["jobs"]:
        raise ValueError(
            "No unstarted, unblocked jobs remain. Reconcile departures or clear disruptions first."
        )
    req = {**plan["request"], "window_start": start.isoformat()}
    evidence = collect(records["jobs"], req)
    locations = [
        r[k]
        for rows in records.values()
        for r in rows
        for k in ("start", "end", "depot", "location")
        if k in r
    ]
    network = RoadNetwork(locations) if all(records.values()) else None
    previous_order = {t["job_id"]: i for i, t in enumerate(plan["trips"])}
    order = [
        r["id"]
        for r in sorted(
            records["jobs"],
            key=lambda r: (previous_order.get(r["id"], 100000), r["id"]),
        )
    ]
    result = schedule(records, req, network, evidence, now=now, job_order=order)
    if network:
        for t in result["trips"]:
            t["geometry"] = network.geometry(t["locations"])
        result["routing_receipts"] = network.receipts
    body = {
        "base_revision": request.revision,
        "created_at_utc": utcnow().isoformat(),
        "officer": request.officer,
        "reason": request.reason,
        "candidate": result,
        "pinned": pinned,
        "source_limits": limits,
        "protection": protection,
        "resource_revisions": {
            r["id"]: r["revision"] for rows in raw.values() for r in rows
        },
    }
    with connect() as db:
        with db.cursor() as c:
            current = load_locked(c, identifier)
            check_revision(current, request.revision)
            if current["status"] != "approved":
                raise ValueError("Shift is no longer active.")
            proposal_id = append(c, identifier, "proposal", body)
        db.commit()
    return {"proposal_id": proposal_id, "revision": request.revision + 1, **body}


def apply_candidate(plan, proposal):
    candidate = proposal["candidate"]
    pinned = proposal["pinned"]
    result = copy.deepcopy(plan)
    result.pop("events", None)
    result.pop("status", None)
    result.pop("id", None)
    result["trips"] = pinned + candidate["trips"]
    assigned = {t["job_id"] for t in result["trips"]}
    result["shift_deferred_trips"] = [
        t
        for t in plan["trips"] + plan.get("shift_deferred_trips", [])
        if t["job_id"] not in assigned
    ]
    retained = {
        j["job_id"]: j for j in plan.get("unserved", []) if j["job_id"] not in assigned
    }
    for t in plan["trips"]:
        if t["job_id"] not in assigned:
            retained[t["job_id"]] = {
                "job_id": t["job_id"],
                "name": t["job_name"],
                "reason": "Not reassigned; disruption or remaining resource constraints.",
            }
    for j in candidate["unserved"]:
        retained[j["job_id"]] = j
    result["unserved"] = list(retained.values())
    result["shift_source_limits"] = proposal["source_limits"]
    result["summary"] = {
        **result["summary"],
        "assigned_jobs": len(assigned),
        "unserved_jobs": len(retained),
        "planned_water_l": sum(t["water_l"] for t in result["trips"]),
        "planned_distance_km": round(
            sum(t["total_distance_km"] for t in result["trips"]), 2
        ),
        "priority_points_served": sum(
            t.get("priority_points", 0) for t in result["trips"]
        ),
    }
    # Keep original facts for frozen jobs; add current facts for newly assigned resources.
    for kind, rows in candidate["resource_snapshot"].items():
        original = {r["id"]: r for r in result["resource_snapshot"][kind]}
        protected_ids = {
            t[k] for t in pinned for k in ("job_id", "vehicle_id", "source_id")
        }
        for r in rows:
            if r["id"] not in protected_ids:
                original[r["id"]] = r
        result["resource_snapshot"][kind] = list(original.values())
    return result


def approve_replan(identifier, approval):
    if not all(
        (
            approval.route_and_access_checked,
            approval.weather_checked,
            approval.water_and_fleet_confirmed,
        )
    ):
        raise ValueError(
            "Confirm route, weather, water and fleet before replacing the schedule."
        )
    with connect() as db:
        with db.cursor() as c:
            c.execute(
                "SELECT id,revision FROM operations_resources ORDER BY id FOR UPDATE"
            )
            revisions = {r["id"]: r["revision"] for r in c.fetchall()}
            plan = load_locked(c, identifier)
            check_revision(plan, approval.revision)
            if plan["status"] != "approved":
                raise ValueError("Shift is no longer active.")
            proposal = next(
                (
                    e["payload"]
                    for e in plan["events"]
                    if e["event_key"] == "proposal:" + approval.proposal_id
                ),
                None,
            )
            if not proposal or proposal["base_revision"] + 1 != approval.revision:
                raise ValueError("Proposal is stale. Generate a new replacement draft.")
            now = utcnow()
            if now - date(proposal["created_at_utc"]) > timedelta(minutes=15):
                raise ValueError("Proposal expired. Refresh and replan.")
            if revisions != proposal["resource_revisions"]:
                raise ValueError("Operating records changed. Generate a new draft.")
            candidate = proposal["candidate"]
            if not candidate["trips"]:
                raise ValueError(
                    "No feasible replacement trips. Keep the current schedule and resolve blockers."
                )
            if any(date(t["depart_utc"]) <= now for t in candidate["trips"]):
                raise ValueError("Replacement departure time passed. Replan again.")
            # A previously unstarted trip may have reached departure while the officer reviewed.
            pinned_ids = {t["job_id"] for t in proposal["pinned"]}
            if any(
                j["pinned"] and j["job_id"] not in pinned_ids
                for j in state(plan, now)["jobs"]
            ):
                raise ValueError(
                    "A trip reached its departure time. Reconcile it and generate a fresh proposal."
                )
            c.execute(
                "SELECT id,payload FROM operations_plans WHERE id<>%s AND status IN ('approved','completed') AND window_start_utc<%s AND window_end_utc>%s FOR UPDATE",
                (
                    identifier,
                    date(plan["request"]["window_end"]).replace(tzinfo=None),
                    date(plan["request"]["window_start"]).replace(tzinfo=None),
                ),
            )
            used = {
                t[k]
                for t in candidate["trips"]
                for k in ("job_id", "vehicle_id", "source_id")
            }
            for other in c.fetchall():
                p = store.unpack(other["payload"])
                if used & {
                    t[k]
                    for t in p["trips"]
                    for k in ("job_id", "vehicle_id", "source_id")
                }:
                    raise ValueError(
                        "Replacement resources are reserved in another approved plan."
                    )
            replacement = apply_candidate(plan, proposal)
            append(
                c,
                identifier,
                "replacement",
                {
                    **approval.model_dump(mode="json"),
                    "previous_payload": {
                        k: v for k, v in plan.items() if k != "events"
                    },
                    "approved_at_utc": now.isoformat(),
                },
            )
            c.execute(
                "UPDATE operations_plans SET payload=%s WHERE id=%s",
                (json.dumps(replacement, allow_nan=False), identifier),
            )
        db.commit()
    return store.plan(identifier)
