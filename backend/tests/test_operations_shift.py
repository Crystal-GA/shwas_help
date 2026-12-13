"""Shift safety tests: no live routing or fabricated operational records."""

import copy
from datetime import timedelta
import pytest
from pydantic import ValidationError
from test_operations import fixture, NOW, Roads
from app.services.operations_planner import schedule, date
from app.services.operations_models import ShiftUpdate, ShiftApproval
from app.services.operations_shift import (
    state,
    validate_update,
    check_revision,
    remaining_inputs,
    apply_candidate,
    weather_report,
)


def plan_fixture():
    resources, request = fixture()
    resources["jobs"].append(
        {**resources["jobs"][0], "id": "job2", "name": "Second road"}
    )
    p = schedule(resources, request, Roads(), now=NOW)
    return {**p, "id": "test", "status": "approved", "events": []}, resources


def event(plan, action, job="job1", cause="road"):
    plan["events"].append(
        {
            "event_key": "shift:" + str(len(plan["events"])),
            "payload": {
                "action": action,
                "job_id": job,
                "cause": cause,
                "reference": "test record",
            },
        }
    )


def request(plan, action, job="job1"):
    return ShiftUpdate(
        revision=len(plan["events"]),
        job_id=job,
        action=action,
        officer="Officer",
        reference="Operator log",
    )


def test_status_and_incident_propagation():
    p, _ = plan_fixture()
    assert {j["status"] for j in state(p, NOW)["jobs"]} == {"planned"}
    event(p, "blocked", cause="vehicle")
    assert {j["status"] for j in state(p, NOW)["jobs"]} == {"blocked"}
    event(p, "cleared")
    event(p, "underway")
    assert state(p, NOW)["jobs"][0]["status"] == "underway"
    event(p, "blocked")
    assert state(p, NOW)["jobs"][0]["status"] == "blocked"
    assert state(p, NOW)["jobs"][0]["pinned"]


def test_completed_work_cannot_be_reopened_and_return_once():
    p, _ = plan_fixture()
    p["events"] = [{"event_key": "completion:job1", "payload": {"job_id": "job1"}}]
    assert state(p, NOW)["jobs"][0]["status"] == "completed"
    with pytest.raises(ValueError, match="Completed work"):
        validate_update(p, request(p, "blocked"), NOW)
    validate_update(p, request(p, "returned"), NOW)
    event(p, "returned")
    with pytest.raises(ValueError, match="once"):
        validate_update(p, request(p, "returned"), NOW)


def test_cannot_start_before_shift_or_while_blocked():
    p, _ = plan_fixture()
    with pytest.raises(ValueError, match="inside"):
        validate_update(p, request(p, "underway"), NOW)
    event(p, "blocked")
    with pytest.raises(ValueError, match="unblocked"):
        validate_update(p, request(p, "underway"), NOW + timedelta(hours=1))


def test_weather_hold_prevents_departure():
    p, _ = plan_fixture()
    p["events"].append(
        {
            "event_key": "weather:1",
            "payload": {"jobs": [{"job_id": "job1", "status": "hold"}]},
        }
    )
    with pytest.raises(ValueError, match="hold"):
        validate_update(p, request(p, "underway"), NOW + timedelta(hours=1))


def test_stale_revision_and_incomplete_approval_rejected():
    p, _ = plan_fixture()
    event(p, "underway")
    with pytest.raises(ValueError, match="changed"):
        check_revision(p, 0)
    with pytest.raises(ValidationError):
        ShiftApproval(proposal_id="test", revision=0, officer="Officer")


def test_possible_departure_protected_even_without_operator_event():
    p, r = plan_fixture()
    t = p["trips"][0]
    records, pinned, _, _ = remaining_inputs(
        p, r, date(t["depart_utc"]) + timedelta(seconds=1)
    )
    assert pinned[0] == t
    assert "job1" not in {j["id"] for j in records["jobs"]}
    assert not records["vehicles"]


def test_waiting_at_depot_confirmation_is_temporary_and_cannot_erase_started_work():
    p, _ = plan_fixture()
    now = date(p["trips"][0]["depart_utc"]) + timedelta(seconds=1)
    validate_update(p, request(p, "not_departed"), now)
    p["events"].append(
        {
            "event_key": "shift:waiting",
            "payload": {
                "job_id": "job1",
                "action": "not_departed",
                "recorded_at_utc": now.isoformat(),
            },
        }
    )
    assert not state(p, now)["jobs"][0]["pinned"]
    assert state(p, now + timedelta(minutes=6))["jobs"][0]["pinned"]
    event(p, "underway")
    assert state(p, now)["jobs"][0]["pinned"]
    with pytest.raises(ValueError, match="unstarted"):
        validate_update(p, request(p, "not_departed"), now)


def test_resolving_shared_incident_does_not_reopen_completed_job():
    p, _ = plan_fixture()
    event(p, "blocked", cause="water")
    p["events"].append({"event_key": "completion:job1", "payload": {"job_id": "job1"}})
    validate_update(p, request(p, "cleared"), NOW)
    event(p, "cleared")
    assert state(p, NOW)["jobs"][0]["status"] == "completed"
    assert not state(p, NOW)["blocked_sources"]


def test_repeated_replan_does_not_restore_committed_water_or_reuse_truck():
    p, r = plan_fixture()
    original = copy.deepcopy(r)
    event(p, "underway")
    records, pinned, limits, protection = remaining_inputs(p, r, NOW)
    expected = 10000 - pinned[0]["water_l"]
    assert records["water"][0]["available_l"] == expected
    assert not records["vehicles"]
    candidate = schedule(records, p["request"], None, now=NOW)
    proposal = {"candidate": candidate, "pinned": pinned, "source_limits": limits}
    replaced = apply_candidate(p, proposal)
    replaced.update(id="test", status="approved", events=p["events"])
    again, _, _, _ = remaining_inputs(replaced, r, NOW)
    assert again["water"][0]["available_l"] == expected
    assert protection["water_reserved_l"]["water1"] == pinned[0]["water_l"]
    assert r == original


def test_recorded_application_does_not_restore_source_withdrawal():
    p, r = plan_fixture()
    p["events"] = [
        {
            "event_key": "completion:job1",
            "payload": {"job_id": "job1", "actual_water_l": 0},
        }
    ]
    records, pinned, _, _ = remaining_inputs(p, r, NOW)
    assert records["water"][0]["available_l"] == 10000 - pinned[0]["water_l"]
    assert not records["vehicles"]
    event(p, "returned")
    records, _, _, _ = remaining_inputs(p, r, NOW)
    assert records["vehicles"]


def test_blocked_resources_excluded_and_deferred_job_stays_visible():
    p, r = plan_fixture()
    event(p, "blocked", cause="water")
    records, pinned, limits, _ = remaining_inputs(p, r, NOW)
    assert not records["water"]
    candidate = schedule(records, p["request"], None, now=NOW)
    replaced = apply_candidate(
        p, {"candidate": candidate, "pinned": pinned, "source_limits": limits}
    )
    replaced.update(id="test", status="approved", events=p["events"])
    assert state(replaced, NOW)["jobs"][0]["status"] == "blocked"
    with pytest.raises(ValueError, match="deferred"):
        validate_update(replaced, request(replaced, "underway"), NOW)


def test_weather_coverage_gaps_not_passed_as_checked():
    p, _ = plan_fixture()
    t = p["trips"][0]
    start = date(t["service_start_utc"])
    end = date(t["service_end_utc"])
    assert weather_report(p, {}, NOW)["jobs"][0]["status"] == "review"
    hour = start.replace(minute=0, second=0, microsecond=0)
    evidence = {
        "job1": {
            "weather": [
                {"valid_time_utc": hour.isoformat(), "rain_mm": 2, "wind_mps": 0}
            ]
        }
    }
    assert weather_report(p, evidence, NOW)["jobs"][0]["status"] == "hold"
    evidence["job1"]["weather"][0]["rain_mm"] = 0
    if end <= hour + timedelta(hours=1):
        assert weather_report(p, evidence, NOW)["jobs"][0]["status"] == "checked"
    assert (
        weather_report(p, evidence, end + timedelta(hours=1))["jobs"][0]["status"]
        == "review"
    )


@pytest.mark.parametrize(
    "cause,kind,resource_id",
    [("water", "water", "water1"), ("vehicle", "vehicles", "truck1")],
)
def test_resource_disruption_can_use_a_verified_alternative(cause, kind, resource_id):
    p, r = plan_fixture()
    event(p, "blocked", cause=cause)
    p["events"][-1]["payload"]["resource_id"] = resource_id
    alternative = {**r[kind][0], "id": "alternative"}
    r[kind].append(alternative)
    records, pinned, limits, _ = remaining_inputs(p, r, NOW)
    assert len(records["jobs"]) == 2
    assert {x["id"] for x in records[kind]} == {"alternative"}
    candidate = schedule(records, p["request"], Roads(), now=NOW)
    replaced = apply_candidate(
        p, {"candidate": candidate, "pinned": pinned, "source_limits": limits}
    )
    replaced.update(id="test", status="approved", events=p["events"])
    assert {j["status"] for j in state(replaced, NOW)["jobs"]} == {"planned"}
    assert (
        resource_id
        in state(replaced, NOW)[
            "blocked_sources" if cause == "water" else "blocked_vehicles"
        ]
    )
