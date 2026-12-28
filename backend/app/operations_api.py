"""Ward operations API. Can run independently when neural inference is unavailable.

Run: python -m uvicorn app.operations_api:app --host 127.0.0.1 --port 8002 --no-proxy-headers
"""

import json
import logging
import threading
from fastapi import FastAPI, APIRouter, HTTPException, Query, Depends, Header
from fastapi.middleware.cors import CORSMiddleware
from pydantic import ValidationError
from app.services import operations_store as store
from app.services.operations_models import (
    MODELS,
    PlanRequest,
    Approval,
    Completion,
    Cancellation,
    TrialObservation,
    ShiftUpdate,
    ShiftReplan,
    ShiftApproval,
)
from app.services.operations_planner import (
    schedule,
    compare_schedules,
    date,
    POLICY_SOURCES,
)
from app.services.operations_routing import RoadNetwork
from app.services.operations_evidence import collect
from app.security import RequestLimitsMiddleware

def require_officer(x_admin_token: str | None = Header(default=None)):
    from app.community import _require_admin
    _require_admin(x_admin_token)


router = APIRouter(prefix="/api/v2/operations", tags=["Ward operations"], dependencies=[Depends(require_officer)])
_planning = threading.Lock()


def call(fn, *args):
    try:
        return fn(*args)
    except (ValueError, ValidationError) as exc:
        raise HTTPException(422, str(exc)) from None
    except Exception:
        logging.exception("Ward operations unavailable")
        raise HTTPException(
            503,
            "Operation unavailable. Check MySQL or road-routing access; no record was fabricated.",
        ) from None


@router.get("/catalog")
def catalog():
    return call(
        lambda: {
            "wards": sorted(store.wards()),
            "resources": store.resources(),
            "plans": store.list_plans(),
            "sources": POLICY_SOURCES,
            "policy": "Officer-entered records; no invented fleet, water inventory or pollution-reduction benefit.",
        }
    )


@router.post("/resources/{kind}", status_code=201)
def create_resource(kind: str, payload: dict):
    if kind not in MODELS:
        raise HTTPException(404, "Unknown record type.")
    return call(lambda: store.save_resource(kind, MODELS[kind].model_validate(payload)))


@router.get("/roads")
def roads(ward: str):
    return call(store.road_candidates, ward)


@router.get("/pilot")
def pilot(ward: str = "L"):
    from app.services.operations_pilot import pilot as build_pilot

    return call(build_pilot, ward)


@router.put("/resources/{kind}/{identifier}")
def update_resource(
    kind: str, identifier: str, payload: dict, revision: int = Query(ge=1)
):
    if kind not in MODELS:
        raise HTTPException(404, "Unknown record type.")
    return call(
        lambda: store.update_resource(
            kind, identifier, revision, MODELS[kind].model_validate(payload)
        )
    )


@router.post("/plans", status_code=201)
def generate(request: PlanRequest):
    if not _planning.acquire(blocking=False):
        raise HTTPException(
            409, "A plan is being generated. Please wait before retrying."
        )
    try:
        return call(build, request)
    finally:
        _planning.release()


def build(request):
    if request.ward not in store.wards():
        raise ValueError("Choose an existing Mumbai ward.")
    all_records = store.resources()
    records = {
        kind: [
            r
            for r in rows
            if r.get("active", True) and (kind == "water" or r["ward"] == request.ward)
        ]
        for kind, rows in all_records.items()
    }
    if (
        len(records["jobs"]) > 16
        or len(records["vehicles"]) + len(records["water"]) > 8
    ):
        raise ValueError(
            "Prototype limit: 16 active road jobs and 8 combined vehicle/water records per plan."
        )
    locations = [
        r[key]
        for kind, rows in records.items()
        for r in rows
        for key in ("start", "end", "depot", "location")
        if key in r
    ]
    payload = request.model_dump(mode="json")
    evidence = collect(records["jobs"], payload) if records["jobs"] else {}
    network = (
        RoadNetwork(locations)
        if locations and records["jobs"] and records["vehicles"] and records["water"]
        else None
    )
    result = schedule(records, payload, network, evidence)
    result["comparison"] = compare_schedules(
        records, payload, network, evidence, result, date(result["generated_at_utc"])
    )
    if network:
        for trip in result["trips"]:
            trip["geometry"] = network.geometry(trip["locations"])
        result["routing_receipts"] = network.receipts
    return store.save_plan(result)


@router.get("/plans/{identifier}")
def get_plan(identifier: str):
    return call(store.plan, identifier)


@router.post("/plans/{identifier}/approve")
def approve(identifier: str, approval: Approval):
    return call(store.approve, identifier, approval)


@router.post("/plans/{identifier}/complete")
def complete(identifier: str, completion: Completion):
    return call(store.complete, identifier, completion)


@router.post("/plans/{identifier}/cancel")
def cancel(identifier: str, cancellation: Cancellation):
    return call(store.cancel, identifier, cancellation)


@router.get("/plans/{identifier}/review")
def review(identifier: str):
    from app.services.operations_review import review as summarize

    return call(lambda: summarize(store.plan(identifier)))


@router.get("/plans/{identifier}/shift")
def shift_status(identifier: str):
    from app.services.operations_shift import state

    return call(lambda: state(store.plan(identifier)))


@router.post("/plans/{identifier}/shift/events")
def shift_event(identifier: str, request: ShiftUpdate):
    from app.services.operations_shift import update

    return call(update, identifier, request)


@router.post("/plans/{identifier}/shift/weather")
def shift_weather(identifier: str):
    from app.services.operations_shift import refresh_weather

    return call(refresh_weather, identifier)


@router.post("/plans/{identifier}/shift/replan")
def shift_replan(identifier: str, request: ShiftReplan):
    from app.services.operations_shift import propose

    return call(propose, identifier, request)


@router.post("/plans/{identifier}/shift/replan/approve")
def shift_approve(identifier: str, request: ShiftApproval):
    from app.services.operations_shift import approve_replan

    return call(approve_replan, identifier, request)


@router.post("/plans/{identifier}/observations", status_code=201)
def observe(identifier: str, observation: TrialObservation):
    from app.services.operations_review import observe as save_observation

    return call(save_observation, identifier, observation)


app = FastAPI(title="Shwas ward dust-control operations", version="0.1.0")
app.add_middleware(RequestLimitsMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://127.0.0.1:5174",
        "http://localhost:5174",
        "http://127.0.0.1:5173",
        "http://localhost:5173",
    ],
    allow_methods=["GET", "POST", "PUT"],
    allow_headers=["Content-Type", "X-Admin-Token"],
)
app.include_router(router)
