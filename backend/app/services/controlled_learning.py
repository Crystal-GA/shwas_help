"""Challengers run privately; production changes require matched forward evidence."""

import hashlib
import json
import math
import os
import pickle
from collections import defaultdict
from datetime import timedelta
from pathlib import Path
from app.database.connection import connect
from app.expanded import clean, utcnow
from app.services.spatial_evidence import audit

MIN_CASES = 100


def promotion_gate(rows, required, min_cases=MIN_CASES, expected=None):
    """Local acceptance policy, not a statistical confidence guarantee."""
    groups = defaultdict(list)
    for r in rows:
        groups[(r["pollutant"], r["horizon"])].append(r)
    details = []
    for p, h in sorted(required):
        cases = groups[(p, h)]
        valid = [
            r
            for r in cases
            if all(
                isinstance(r.get(k), (int, float)) and math.isfinite(r[k])
                for k in (
                    "actual",
                    "incumbent",
                    "candidate",
                    "inc_lower",
                    "inc_upper",
                    "new_lower",
                    "new_upper",
                )
            )
            and r["inc_lower"] <= r["incumbent"] <= r["inc_upper"]
            and r["new_lower"] <= r["candidate"] <= r["new_upper"]
        ]
        record = {"pollutant": p, "horizon": h, "n": len(valid), "accepted": False}
        comparable = (expected or {}).get((p, h), len(cases))
        record["matched_fraction"] = len(valid) / comparable if comparable else 0
        if len(valid) < min_cases:
            record["reason"] = "insufficient_matched_forward_cases"
            details.append(record)
            continue
        mean = lambda v: sum(v) / len(v)
        mae = lambda key: mean([abs(r[key] - r["actual"]) for r in valid])
        rmse = lambda key: math.sqrt(mean([(r[key] - r["actual"]) ** 2 for r in valid]))
        old, new = mae("incumbent"), mae("candidate")
        coverage = mean(
            [r["new_lower"] <= r["actual"] <= r["new_upper"] for r in valid]
        )
        oldwidth = mean([r["inc_upper"] - r["inc_lower"] for r in valid])
        newwidth = mean([r["new_upper"] - r["new_lower"] for r in valid])
        dates = {str(r["target_time"])[:10] for r in valid}
        stations = {r["station_id"] for r in valid}
        record.update(
            incumbent_mae=old,
            candidate_mae=new,
            incumbent_rmse=rmse("incumbent"),
            candidate_rmse=rmse("candidate"),
            candidate_coverage90=coverage,
            incumbent_mean_width=oldwidth,
            candidate_mean_width=newwidth,
            days=len(dates),
            stations=len(stations),
        )
        station_regressions = []
        for sid in stations:
            local = [r for r in valid if r["station_id"] == sid]
            if len(local) < 15:
                continue
            a = mean([abs(r["incumbent"] - r["actual"]) for r in local])
            b = mean([abs(r["candidate"] - r["actual"]) for r in local])
            if b > 1.1 * a:
                station_regressions.append(sid)
        record["station_regressions"] = sorted(station_regressions)
        record["accepted"] = (
            len(dates) >= 7
            and record["matched_fraction"] >= 0.9
            and not station_regressions
            and len(stations) >= 3
            and new < 0.98 * old
            and record["candidate_rmse"] <= record["incumbent_rmse"]
            and coverage >= 0.85
            and newwidth <= 1.1 * oldwidth
        )
        record["reason"] = (
            "passed" if record["accepted"] else "matched_forward_quality_gate_failed"
        )
        details.append(record)
    return {
        "accepted": bool(required) and all(r["accepted"] for r in details),
        "routes": details,
        "policy": "Every changed temporal route: >=100 matched measured cases over >=7 UTC dates and >=3 stations, >=90% matching availability; >2% MAE improvement, no RMSE increase, no >10% station MAE regression where n>=15; >=85% empirical coverage for nominal 90% intervals, <=10% interval-width increase. Fixed development gate, not a coverage guarantee. Spatial components require separate geographic validation.",
    }


def stage_candidate(backend, saved, candidate, incumbent_sha, components):
    """Keep one pending challenger. Never change current serving weights here."""
    backend = Path(backend)
    path = backend / "models/challenger.pkl"
    if path.exists():
        return {"status": "challenger_already_pending", "models_promoted": 0}
    # Station forward forecasts cannot validate a new unmonitored spatial model.
    candidate["compared"]["spatial"] = pickle.loads(
        pickle.dumps(saved["compared"]["spatial"])
    )
    candidate["bundle"]["spatial_intervals"] = copy_value(
        saved["bundle"]["spatial_intervals"]
    )
    temporal = [c for c in components if not c.startswith("gnn_")]
    if not temporal:
        return {
            "status": "no_temporal_challenger",
            "models_promoted": 0,
            "spatial_promotion": "requires_independent_geographic_acceptance",
        }
    required = set()
    from app.expanded import POLS

    for component in temporal:
        if component.startswith("tree_core:"):
            required.update((component.split(":", 1)[1], h) for h in range(1, 25))
        elif component == "bigru_and_blend_components":
            required.update(
                (p, h)
                for p in POLS
                for h in range(1, 25)
                if any(
                    m in ("bigru", "tree_bigru_blend")
                    for m in candidate["rankings"].get((p, h), [])
                )
            )
    candidate["shadow_trial"] = {
        "created_at_utc": utcnow().isoformat() + "Z",
        "incumbent_sha256": incumbent_sha,
        "components": temporal,
        "required_routes": sorted(required),
    }
    body = pickle.dumps(candidate, protocol=pickle.HIGHEST_PROTOCOL)
    sha = hashlib.sha256(body).hexdigest()
    stage = path.with_suffix(".next")
    stage.write_bytes(body)
    path.with_suffix(".sha256").write_text(sha)
    os.replace(stage, path)
    return {
        "status": "shadow_challenger_staged",
        "challenger_sha256": sha,
        "models_promoted": 0,
        "components": temporal,
        "required_forward_routes": sorted(required),
    }


def copy_value(value):
    return pickle.loads(pickle.dumps(value))


def paired_cases(incumbent_sha, candidate_sha, created):
    with connect() as db:
        with db.cursor() as c:
            c.execute(
                "SELECT ranked.* FROM (SELECT p.station_id,p.parameter_name,p.horizon_hours,p.target_time_utc,p.issued_at_utc,p.point_estimate,p.lower90,p.upper90,e.input_receipt_sha256,e.model_sha256,o.actual_value,o.truth_sha256,ROW_NUMBER() OVER(PARTITION BY p.id ORDER BY o.evaluated_at_utc DESC,o.id DESC) rn FROM serving_forecast_predictions p JOIN expanded_outputs e ON e.sha256=p.output_sha256 JOIN serving_forecast_outcomes o ON o.prediction_id=p.id WHERE e.model_sha256 IN (%s,%s) AND p.registered_at_utc>=%s) ranked WHERE rn=1 ORDER BY target_time_utc,issued_at_utc",
                (incumbent_sha, candidate_sha, created),
            )
            records = c.fetchall()
    return match_cases(records, incumbent_sha, candidate_sha)


def match_cases(records, incumbent_sha, candidate_sha):
    from app.expanded import FINAL_GEO

    groups = defaultdict(lambda: defaultdict(list))
    expected_cases = defaultdict(set)
    for r in records:
        if r["station_id"] in FINAL_GEO:
            continue
        if r["model_sha256"] == incumbent_sha:
            expected_cases[(r["parameter_name"], r["horizon_hours"])].add(
                (r["station_id"], r["target_time_utc"])
            )
        key = (
            r["station_id"],
            r["parameter_name"],
            r["horizon_hours"],
            r["target_time_utc"],
            r["input_receipt_sha256"],
        )
        groups[key][r["model_sha256"]].append(r)
    result = []
    seen = set()
    for key, models in groups.items():
        case = key[:4]
        if case in seen:
            continue
        pairs = [
            (abs((a["issued_at_utc"] - b["issued_at_utc"]).total_seconds()), a, b)
            for a in models[incumbent_sha]
            for b in models[candidate_sha]
            if a["truth_sha256"] == b["truth_sha256"]
        ]
        if not pairs:
            continue
        delta, a, b = min(pairs, key=lambda x: x[0])
        if delta > 15 * 60:
            continue
        seen.add(case)
        result.append(
            {
                "station_id": key[0],
                "pollutant": key[1],
                "horizon": key[2],
                "target_time": key[3],
                "actual": a["actual_value"],
                "incumbent": a["point_estimate"],
                "candidate": b["point_estimate"],
                "inc_lower": a["lower90"],
                "inc_upper": a["upper90"],
                "new_lower": b["lower90"],
                "new_upper": b["upper90"],
            }
        )
    return result, {key: len(cases) for key, cases in expected_cases.items()}


def shadow_cycle(incumbent):
    """Only invoked after the public forecast/scoring cycle, never from a UI GET."""
    path = incumbent.backend / "models/challenger.pkl"
    if not path.exists():
        return {"status": "no_pending_challenger"}
    original = path.read_bytes()
    sha = hashlib.sha256(original).hexdigest()
    if path.with_suffix(".sha256").read_text().strip() != sha:
        raise RuntimeError("Challenger checksum mismatch")
    saved = pickle.loads(original)
    trial = saved["shadow_trial"]
    if incumbent.model_sha != trial["incumbent_sha256"]:
        report = {"status": "incumbent_changed", "models_promoted": 0}
        audit("controlled_learning", report)
        return report
    from app.deployment import SelectedService

    challenger = SelectedService(incumbent.backend)
    challenger.model_path = path
    challenger.data = incumbent.refresh()
    challenger.loaded_at = incumbent.loaded_at
    from app.expanded import FINAL_GEO

    attempted = 0
    for sid in sorted(challenger.data.stations):
        if sid in FINAL_GEO:
            continue
        try:
            challenger.station(sid)
            attempted += 1
        except (ValueError, KeyError):
            continue
    rows, expected = paired_cases(
        incumbent.model_sha, sha, trial["created_at_utc"].replace("Z", "")
    )
    report = promotion_gate(
        rows, {tuple(r) for r in trial["required_routes"]}, expected=expected
    )
    report.update(
        status="waiting_for_forward_evidence" if not report["accepted"] else "accepted",
        challenger_sha256=sha,
        incumbent_sha256=incumbent.model_sha,
        station_forecasts_attempted=attempted,
        models_promoted=0,
    )
    if report["accepted"]:
        with connect() as lease:
            with lease.cursor() as c:
                c.execute("SELECT GET_LOCK('shwas_v2_model_maintenance',0) acquired")
                acquired = c.fetchone()["acquired"] == 1
                if acquired:
                    try:
                        production = incumbent.backend / "models/production.pkl"
                        previous = incumbent.backend / "models/previous_production.pkl"
                        old = production.read_bytes()
                        if hashlib.sha256(old).hexdigest() != trial["incumbent_sha256"]:
                            raise RuntimeError("Incumbent changed before promotion")
                        if hashlib.sha256(path.read_bytes()).hexdigest() != sha:
                            raise RuntimeError("Challenger changed before promotion")
                        previous.write_bytes(old)
                        previous.with_suffix(".sha256").write_text(
                            trial["incumbent_sha256"]
                        )
                        stage = production.with_suffix(".next")
                        stage.write_bytes(original)
                        hashstage = production.with_suffix(".sha256.next")
                        hashstage.write_text(sha)
                        os.replace(hashstage, production.with_suffix(".sha256"))
                        os.replace(stage, production)
                        report.update(
                            status="promoted", models_promoted=len(trial["components"])
                        )
                        audit("controlled_learning", report)
                        path.unlink()
                        path.with_suffix(".sha256").unlink()
                        return clean(report)
                    finally:
                        c.execute("SELECT RELEASE_LOCK('shwas_v2_model_maintenance')")
                else:
                    report["status"] = "promotion_lock_busy"
    audit("controlled_learning", report)
    return clean(report)


def status(backend):
    backend = Path(backend)
    with connect() as db:
        with db.cursor() as c:
            c.execute(
                "SELECT kind,completed_at_utc,report FROM (SELECT a.*,ROW_NUMBER() OVER(PARTITION BY kind ORDER BY id DESC) rn FROM spatial_evidence_audits a WHERE kind IN ('controlled_learning','model_retraining')) latest WHERE rn=1"
            )
            rows = c.fetchall()
    return clean(
        {
            "active_model_sha256": (backend / "models/production.sha256")
            .read_text()
            .strip(),
            "challenger_pending": (backend / "models/challenger.pkl").exists(),
            "latest_checks": [
                {
                    **r,
                    "report": (
                        json.loads(r["report"])
                        if isinstance(r["report"], str)
                        else r["report"]
                    ),
                }
                for r in rows
            ],
            "policy": promotion_gate([], set())["policy"],
            "spatial_promotion": "Requires independent geographic acceptance; temporal shadow scores cannot authorize a spatial-model change.",
            "automatic_operation": "Collection, scoring and shadow evaluation run while the backend is open; no computer-restart task installed.",
        }
    )
