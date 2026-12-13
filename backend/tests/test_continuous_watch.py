"""Continuous-watch screens and promotion gates, independent of APIs/training."""

from datetime import datetime, timedelta
from types import SimpleNamespace
import copy
import pickle
import hashlib
import pytest
from app.services.situation import measured_change, extent, outlook
from app.services.controlled_learning import promotion_gate, stage_candidate
from app.expanded import HOUR

NOW = datetime(2026, 12, 3, 10, 30)


def test_rise_requires_three_measured_consecutive_hours():
    history = {NOW - 2 * HOUR: 20.0, NOW - HOUR: 25.0, NOW: 35.0}
    assert measured_change(history, NOW, "pm25")["status"] == "rising"
    assert (
        measured_change({**history, NOW - HOUR: None}, NOW, "pm25")["status"]
        == "insufficient_history"
    )
    assert measured_change({**history, NOW: 24}, NOW, "pm25")["status"] == "not_rising"
    assert (
        measured_change({**history, NOW - 2 * HOUR: 0}, NOW, "pm25")[
            "relative_change_percent"
        ]
        is None
    )
    assert (
        measured_change({**history, NOW - HOUR: float("nan")}, NOW, "pm25")["status"]
        == "insufficient_history"
    )


def test_extent_requires_network_coverage_and_geographic_spread():
    rows = [{"status": "rising", "ward": str(i % 3)} for i in range(6)] + [
        {"status": "not_rising", "ward": "x"}
    ] * 4
    assert extent(rows, 20)["classification"] == "widespread_signal"
    assert extent(rows, 26)["classification"] == "extent_uncertain"
    assert extent(rows[:2], 20)["classification"] == "extent_uncertain"
    assert (
        extent([{**r, "ward": "L"} for r in rows], 20)["classification"]
        == "extent_uncertain"
    )
    assert (
        extent([{"status": "insufficient_history"}] * 20, 20)["classification"]
        == "insufficient_coverage"
    )
    assert (
        extent([{"status": "not_rising"}] * 20, 20)["classification"]
        == "no_sustained_rise_detected"
    )


def forecast(values):
    return {
        "issued_at_utc": NOW.isoformat() + "Z",
        "chart": [
            {"target_time_utc": (NOW + h * HOUR).isoformat() + "Z", "aqi": {"aqi": v}}
            for h, v in enumerate(values)
        ],
    }


def test_outlook_never_uses_elapsed_or_missing_future_hours():
    response = forecast([500, 130, 110, None, 100, 95, 90])
    result = outlook(response, NOW, 120)
    assert result["peak"]["aqi"] == 130
    assert result["available_hours"] == 5
    assert result["improvement"]["target_time_utc"] == NOW + 4 * HOUR
    assert result["status"] == "partial"
    assert outlook(response, NOW + 4 * HOUR, 120)["status"] == "unavailable"
    assert outlook(forecast([100, 90, None, 85]), NOW, 120)["improvement"] is None


def cases(n=120):
    return [
        {
            "pollutant": "pm25",
            "horizon": 1,
            "station_id": i % 3,
            "target_time": NOW + timedelta(days=i % 8),
            "actual": 100.0,
            "incumbent": 110.0,
            "candidate": 104.0,
            "inc_lower": 90.0,
            "inc_upper": 130.0,
            "new_lower": 90.0,
            "new_upper": 120.0,
        }
        for i in range(n)
    ]


def test_challenger_needs_enough_forward_evidence_for_every_changed_route():
    assert promotion_gate(cases(), {("pm25", 1)})["accepted"]
    assert not promotion_gate(cases(20), {("pm25", 1)})["accepted"]
    assert not promotion_gate(cases(), {("pm25", 1), ("pm25", 24)})["accepted"]
    assert not promotion_gate(
        [{**r, "target_time": NOW} for r in cases()], {("pm25", 1)}
    )["accepted"]
    assert not promotion_gate([{**r, "station_id": 1} for r in cases()], {("pm25", 1)})[
        "accepted"
    ]


@pytest.mark.parametrize(
    "patch",
    [
        {"candidate": 111.0},
        {"new_lower": 103.0},
        {"new_lower": 0.0, "new_upper": 200.0},
        {"candidate": float("nan")},
    ],
)
def test_gate_rejects_worse_errors_bad_coverage_wide_or_invalid_intervals(patch):
    assert not promotion_gate([{**r, **patch} for r in cases()], {("pm25", 1)})[
        "accepted"
    ]


def test_staging_does_not_modify_serving_weights_and_never_stages_spatial_change(
    tmp_path,
):
    (tmp_path / "models").mkdir()
    prod = tmp_path / "models/production.pkl"
    prod.write_bytes(b"original-serving-artifact")
    saved = {
        "compared": {"spatial": {"distance": "incumbent"}},
        "bundle": {"spatial_intervals": {"pm25": 1}},
        "rankings": {("pm25", 1): ["tree_core"]},
    }
    candidate = copy.deepcopy(saved)
    candidate["compared"]["spatial"]["distance"] = "unvalidated-new-graph"
    report = stage_candidate(
        tmp_path,
        saved,
        candidate,
        "oldhash",
        ["tree_core:pm25", "gnn_distance:pm25_pm10"],
    )
    assert report["models_promoted"] == 0
    assert prod.read_bytes() == b"original-serving-artifact"
    staged = pickle.loads((tmp_path / "models/challenger.pkl").read_bytes())
    assert staged["compared"]["spatial"] == saved["compared"]["spatial"]
    assert staged["shadow_trial"]["components"] == ["tree_core:pm25"]
    assert (
        stage_candidate(tmp_path, saved, candidate, "oldhash", ["tree_core:pm25"])[
            "status"
        ]
        == "challenger_already_pending"
    )


def test_matching_rejects_different_inputs_truths_or_issue_windows_and_deduplicates():
    from app.services.controlled_learning import match_cases

    base = dict(
        station_id=1,
        parameter_name="pm25",
        horizon_hours=6,
        target_time_utc=NOW + 6 * HOUR,
        issued_at_utc=NOW,
        input_receipt_sha256="same-input",
        model_sha256="old",
        actual_value=100.0,
        truth_sha256="truth",
        point_estimate=110.0,
        lower90=90.0,
        upper90=130.0,
    )
    other = {**base, "model_sha256": "new", "point_estimate": 104.0}
    matched, expected = match_cases([base, base, other, other], "old", "new")
    assert len(matched) == 1 and expected[("pm25", 6)] == 1
    for patch in [
        {"input_receipt_sha256": "different"},
        {"truth_sha256": "revised"},
        {"issued_at_utc": NOW + HOUR},
    ]:
        assert match_cases([base, {**other, **patch}], "old", "new")[0] == []
    assert (
        match_cases(
            [{**base, "station_id": 3}, {**other, "station_id": 3}], "old", "new"
        )[0]
        == []
    )


def test_promotion_rejects_cherry_picked_availability_and_station_regression():
    assert not promotion_gate(cases(), {("pm25", 1)}, expected={("pm25", 1): 200})[
        "accepted"
    ]
    mixed = [
        {**r, "candidate": 115.0 if r["station_id"] == 1 else 100.0} for r in cases()
    ]
    assert not promotion_gate(mixed, {("pm25", 1)})["accepted"]


def test_anchor_uses_shared_recent_coverage_and_keeps_real_time():
    from app.services.situation import analysis_anchor

    d = SimpleNamespace(origin=NOW, captured_at=NOW + timedelta(minutes=10), hist={})
    for sid in (1, 2, 3):
        d.hist[(sid, "pm25")] = {NOW - i * HOUR: 10 for i in (1, 2, 3)}
    assert analysis_anchor(d, [1, 2, 3]) == NOW - HOUR
    d.hist[(1, "pm25")][NOW] = 10
    assert analysis_anchor(d, [1, 2, 3]) == NOW - HOUR
