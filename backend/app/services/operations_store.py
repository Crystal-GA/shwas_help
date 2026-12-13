"""Versioned MySQL operating records and immutable plan/completion receipts."""

import json
import threading
import uuid
from pathlib import Path
from datetime import datetime, timezone
from shapely.geometry import Point, shape
from app.database.connection import connect
from app.services.operations_planner import date, POLICY_SOURCES

BACKEND = Path(__file__).resolve().parents[2]
_lock = threading.Lock()
_ready = False


def initialize():
    global _ready
    with _lock:
        if _ready:
            return
        with connect() as db:
            with db.cursor() as c:
                for statement in (
                    (BACKEND / "sql/017_ward_operations.sql").read_text().split(";")
                ):
                    if statement.strip():
                        c.execute(statement)
            db.commit()
        _ready = True


def unpack(value):
    return json.loads(value) if isinstance(value, str) else value


def wards():
    features = json.loads(
        (BACKEND.parent / "frontend/public/data/BMC_Wards.geojson").read_text(
            encoding="utf8"
        )
    )["features"]
    return {f["properties"]["name"]: f for f in features}


def validate_locations(kind, body):
    boundaries = wards()
    if body["ward"] not in boundaries:
        raise ValueError("Choose an existing Mumbai ward code.")
    locations = [body[k] for k in ("start", "end", "depot", "location") if k in body]
    if any(
        not any(
            shape(f["geometry"]).covers(Point(p["longitude"], p["latitude"]))
            for f in boundaries.values()
        )
        for p in locations
    ):
        raise ValueError("Locations must be inside the Mumbai ward boundary coverage.")
    if kind == "jobs":
        ward_shape = shape(boundaries[body["ward"]]["geometry"])
        if any(
            not ward_shape.covers(Point(p["longitude"], p["latitude"]))
            for p in locations
        ):
            raise ValueError(
                "Both road endpoints must be inside the selected ward. Split cross-ward jobs."
            )


def road_candidates(ward):
    """Reuse saved public OSM geometry; geometry does not establish a dust problem."""
    boundaries = wards()
    if ward not in boundaries:
        raise ValueError("Choose an existing Mumbai ward.")
    boundary = shape(boundaries[ward]["geometry"])
    with connect() as db:
        with db.cursor() as c:
            c.execute(
                "SELECT f.feature_key,f.geometry_json,f.properties_json,s.retrieved_at_utc,s.source_document_id FROM geo_features f JOIN geo_snapshots s ON s.id=f.snapshot_id WHERE s.id=COALESCE((SELECT MAX(id) FROM geo_snapshots WHERE layer_name='roads'),(SELECT MAX(id) FROM geo_snapshots WHERE layer_name='emissions'))"
            )
            rows = c.fetchall()
    candidates = []
    for row in rows:
        props = unpack(row["properties_json"])
        if not props.get("highway") or not props.get("name"):
            continue
        geometry = shape(unpack(row["geometry_json"]))
        if geometry.geom_type not in (
            "LineString",
            "MultiLineString",
        ) or not geometry.intersects(boundary):
            continue
        clipped = geometry.intersection(boundary)
        pieces = (
            [clipped]
            if clipped.geom_type == "LineString"
            else [
                g for g in getattr(clipped, "geoms", []) if g.geom_type == "LineString"
            ]
        )
        for index, piece in enumerate(pieces):
            if len(piece.coords) < 2 or piece.length < 0.0005:
                continue
            first, last = piece.coords[0], piece.coords[-1]
            if first == last:
                continue
            candidates.append(
                {
                    "key": f"{row['feature_key']}:{index}",
                    "name": props["name"],
                    "start": {"longitude": first[0], "latitude": first[1]},
                    "end": {"longitude": last[0], "latitude": last[1]},
                    "geometry": {
                        "type": "LineString",
                        "coordinates": list(piece.coords),
                    },
                    "evidence_reference": f"OSM {row['feature_key']}; source document {row['source_document_id']}; field inspection still required",
                    "retrieved_at_utc": date(row["retrieved_at_utc"]).isoformat(),
                    "dust_confirmed": False,
                    "truck_access_confirmed": False,
                }
            )
    return {
        "ward": ward,
        "roads": sorted(candidates, key=lambda r: (r["name"], r["key"]))[:150],
        "policy": "Public OSM road candidates, clipped to ward; not verified dusty roads or tanker access. © OpenStreetMap contributors, ODbL.",
    }


def resources(cursor=None):
    initialize()
    if cursor is None:
        with connect() as db:
            with db.cursor() as c:
                return resources(c)
    cursor.execute(
        "SELECT id,kind,revision,payload FROM operations_resources ORDER BY kind,id"
    )
    result = {k: [] for k in ("jobs", "vehicles", "water")}
    for row in cursor.fetchall():
        result[row["kind"]].append(
            {**unpack(row["payload"]), "id": row["id"], "revision": row["revision"]}
        )
    return result


def save_resource(kind, model):
    initialize()
    body = model.model_dump(mode="json")
    validate_locations(kind, body)
    identifier = str(uuid.uuid4())
    with connect() as db:
        with db.cursor() as c:
            c.execute(
                "INSERT INTO operations_resources VALUES(%s,%s,%s,1,%s,UTC_TIMESTAMP(3))",
                (identifier, kind, body["ward"], json.dumps(body)),
            )
            c.execute(
                "INSERT INTO operations_resource_history VALUES(%s,1,%s,UTC_TIMESTAMP(3))",
                (identifier, json.dumps(body)),
            )
        db.commit()
    return {"id": identifier, "revision": 1, **body}


def update_resource(kind, identifier, revision, model):
    initialize()
    body = model.model_dump(mode="json")
    validate_locations(kind, body)
    with connect() as db:
        with db.cursor() as c:
            c.execute(
                "UPDATE operations_resources SET ward=%s,revision=revision+1,payload=%s,updated_at_utc=UTC_TIMESTAMP(3) WHERE id=%s AND kind=%s AND revision=%s",
                (body["ward"], json.dumps(body), identifier, kind, revision),
            )
            if c.rowcount != 1:
                raise ValueError(
                    "Record changed or does not exist. Reload before editing."
                )
            c.execute(
                "INSERT INTO operations_resource_history VALUES(%s,%s,%s,UTC_TIMESTAMP(3))",
                (identifier, revision + 1, json.dumps(body)),
            )
        db.commit()
    return {"id": identifier, "revision": revision + 1, **body}


def save_plan(body):
    initialize()
    identifier = str(uuid.uuid4())
    with connect() as db:
        with db.cursor() as c:
            c.execute(
                "INSERT INTO operations_plans(id,ward,status,window_start_utc,window_end_utc,created_at_utc,payload) VALUES(%s,%s,'draft',%s,%s,UTC_TIMESTAMP(3),%s)",
                (
                    identifier,
                    body["ward"],
                    date(body["request"]["window_start"]).replace(tzinfo=None),
                    date(body["request"]["window_end"]).replace(tzinfo=None),
                    json.dumps(body, allow_nan=False),
                ),
            )
        db.commit()
    return plan(identifier)


def plan(identifier):
    initialize()
    with connect() as db:
        with db.cursor() as c:
            c.execute("SELECT * FROM operations_plans WHERE id=%s", (identifier,))
            row = c.fetchone()
            if not row:
                raise ValueError("Plan not found.")
            c.execute(
                "SELECT event_key,recorded_at_utc,payload FROM operations_events WHERE plan_id=%s ORDER BY id",
                (identifier,),
            )
            events = [{**e, "payload": unpack(e["payload"])} for e in c.fetchall()]
    return {
        **unpack(row["payload"]),
        "id": row["id"],
        "status": row["status"],
        "events": events,
    }


def list_plans():
    initialize()
    with connect() as db:
        with db.cursor() as c:
            c.execute(
                "SELECT id,ward,status,window_start_utc,window_end_utc,created_at_utc,JSON_EXTRACT(payload,'$.summary') summary FROM operations_plans ORDER BY created_at_utc DESC LIMIT 50"
            )
            return [{**r, "summary": unpack(r["summary"])} for r in c.fetchall()]


def approve(identifier, approval):
    if not all(
        (
            approval.route_and_access_checked,
            approval.weather_checked,
            approval.water_and_fleet_confirmed,
        )
    ):
        raise ValueError(
            "Confirm route/access, current weather, water and fleet first."
        )
    initialize()
    with connect() as db:
        with db.cursor() as c:
            # Lock resources in one deterministic order to serialize all reservations.
            c.execute(
                "SELECT id,revision FROM operations_resources ORDER BY id FOR UPDATE"
            )
            revisions = {r["id"]: r["revision"] for r in c.fetchall()}
            c.execute(
                "SELECT * FROM operations_plans WHERE id=%s FOR UPDATE", (identifier,)
            )
            row = c.fetchone()
            if not row or row["status"] != "draft":
                raise ValueError("Only a draft plan can be approved.")
            p = unpack(row["payload"])
            if not p["trips"] or row["window_start_utc"].replace(
                tzinfo=timezone.utc
            ) < datetime.now(timezone.utc):
                raise ValueError(
                    "Approve a non-empty plan before its operating window starts."
                )
            if (
                datetime.now(timezone.utc) - date(p["generated_at_utc"])
            ).total_seconds() > 3600:
                raise ValueError(
                    "Plan is over one hour old. Regenerate with current resource/evidence records."
                )
            used = {t["vehicle_id"] for t in p["trips"]} | {
                t["source_id"] for t in p["trips"]
            }
            relevant = used | {t["job_id"] for t in p["trips"]}
            for rows in p["resource_snapshot"].values():
                for resource in rows:
                    if (
                        resource["id"] in relevant
                        and revisions.get(resource["id"]) != resource["revision"]
                    ):
                        raise ValueError(
                            "A planned resource changed. Regenerate this plan."
                        )
            c.execute(
                "SELECT payload FROM operations_plans WHERE status IN ('approved','completed') AND window_start_utc<%s AND window_end_utc>%s FOR UPDATE",
                (row["window_end_utc"], row["window_start_utc"]),
            )
            for existing in c.fetchall():
                other = unpack(existing["payload"])
                reserved = (
                    {t["vehicle_id"] for t in other["trips"]}
                    | {t["source_id"] for t in other["trips"]}
                    | {t["job_id"] for t in other["trips"]}
                )
                if relevant & reserved:
                    raise ValueError(
                        "A vehicle, road job or water supply is already reserved in an overlapping approved plan."
                    )
            c.execute(
                "UPDATE operations_plans SET status='approved',approved_at_utc=UTC_TIMESTAMP(3) WHERE id=%s",
                (identifier,),
            )
            c.execute(
                "INSERT INTO operations_events(plan_id,event_key,recorded_at_utc,payload) VALUES(%s,'approval',UTC_TIMESTAMP(3),%s)",
                (identifier, approval.model_dump_json()),
            )
        db.commit()
    return plan(identifier)


def complete(identifier, completion):
    initialize()
    with connect() as db:
        with db.cursor() as c:
            c.execute(
                "SELECT status,payload FROM operations_plans WHERE id=%s FOR UPDATE",
                (identifier,),
            )
            row = c.fetchone()
            if not row or row["status"] != "approved":
                raise ValueError("Completion requires an approved plan.")
            p = unpack(row["payload"])
            trip = next(
                (t for t in p["trips"] if t["job_id"] == completion.job_id), None
            )
            if not trip:
                raise ValueError("Job does not belong to this plan.")
            vehicles = {r["id"]: r for r in p["resource_snapshot"]["vehicles"]}
            if completion.actual_water_l > vehicles[trip["vehicle_id"]]["capacity_l"]:
                raise ValueError(
                    "Actual water exceeds the assigned tanker capacity. Record/resolve the operational deviation separately."
                )
            if completion.actual_start < date(
                p["request"]["window_start"]
            ) or completion.actual_end > date(p["request"]["window_end"]):
                raise ValueError(
                    "Actual work falls outside the approved operating window."
                )
            c.execute(
                "SELECT event_key FROM operations_events WHERE plan_id=%s",
                (identifier,),
            )
            keys = {e["event_key"] for e in c.fetchall()}
            key = f"completion:{completion.job_id}"
            if key in keys:
                raise ValueError(
                    "This job already has an immutable completion receipt."
                )
            c.execute(
                "INSERT INTO operations_events(plan_id,event_key,recorded_at_utc,payload) VALUES(%s,%s,UTC_TIMESTAMP(3),%s)",
                (identifier, key, completion.model_dump_json()),
            )
            if len([k for k in keys if k.startswith("completion:")]) + 1 == len(
                p["trips"]
            ):
                c.execute(
                    "UPDATE operations_plans SET status='completed' WHERE id=%s",
                    (identifier,),
                )
        db.commit()
    return plan(identifier)


def cancel(identifier, cancellation):
    initialize()
    with connect() as db:
        with db.cursor() as c:
            c.execute(
                "SELECT status,window_start_utc FROM operations_plans WHERE id=%s FOR UPDATE",
                (identifier,),
            )
            row = c.fetchone()
            if not row or row["status"] not in ("draft", "approved"):
                raise ValueError("Only a draft or approved plan can be cancelled.")
            if row["status"] == "approved" and date(
                row["window_start_utc"]
            ) <= datetime.now(timezone.utc):
                raise ValueError(
                    "The approved operating window has started. Reconcile field activity before releasing resources."
                )
            c.execute(
                "SELECT COUNT(*) n FROM operations_events WHERE plan_id=%s AND event_key LIKE 'completion:%%'",
                (identifier,),
            )
            if c.fetchone()["n"]:
                raise ValueError(
                    "Work is already recorded. Reconcile used water and remaining jobs before replanning."
                )
            c.execute(
                "UPDATE operations_plans SET status='cancelled' WHERE id=%s",
                (identifier,),
            )
            c.execute(
                "INSERT INTO operations_events(plan_id,event_key,recorded_at_utc,payload) VALUES(%s,'cancellation',UTC_TIMESTAMP(3),%s)",
                (identifier, cancellation.model_dump_json()),
            )
        db.commit()
    return plan(identifier)
