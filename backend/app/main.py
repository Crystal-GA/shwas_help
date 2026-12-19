"""Run: python -m uvicorn app.main:app --host 127.0.0.1 --port 8001"""

import json, logging, os, asyncio
from contextlib import asynccontextmanager
from pathlib import Path
from fastapi import FastAPI, HTTPException, Query, Response
from fastapi.middleware.cors import CORSMiddleware
from app.expanded import clean, POLS, UNITS, HOUR
from app.deployment import SelectedService

BACKEND = Path(__file__).resolve().parents[1]
from app.services.collection import LiveCollector, source_status

collector = LiveCollector(BACKEND)


@asynccontextmanager
async def lifespan(app):
    from app.services.forward_validation import run_cycle
    from app.services.spatial_evidence import initialize
    initialize()
    from app.services.latest_available import initialize_indexes
    initialize_indexes()
    from app.services.provider_latest import initialize as init_latest
    init_latest()
    situation.start()
    if os.environ.get("SHWAS_ALERTS_WORKER", "1") == "1":
        alert_worker.start()
    def learning_cycle():
        run_cycle(service)
        from app.services.controlled_learning import shadow_cycle
        shadow_cycle(service)
    collector.on_success = learning_cycle
    if os.environ.get("SHWAS_AUTO_COLLECT", "1") == "1":
        collector.start()
        # Record a forward batch on each launch as well as after successful syncs.
        # This does not install an OS startup task or invent forecasts while offline.
        import threading
        def initial_validation():
            try:
                learning_cycle()
            except Exception:
                logging.exception('Initial forward-validation cycle unavailable')
        threading.Thread(target=initial_validation, daemon=True, name='shwas-forward-validation').start()
    try:
        yield
    finally:
        alert_worker.stop()
        situation.stop()
        collector.stop()


app = FastAPI(title="Shwas air quality backend", version="0.1.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[*filter(None, os.environ.get("SHWAS_CORS_ORIGINS", "").split(",")),
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:5174",
        "http://127.0.0.1:5174",
    ],
    allow_methods=["GET", "POST", "PUT", "PATCH"],
    allow_headers=["*"],
)
service = SelectedService(BACKEND)
from app.services.situation import SituationMonitor
situation = SituationMonitor(service)
from app.operations_api import router as operations_router
app.include_router(operations_router)
from app import community
app.include_router(community.router)
from app.stream import build_router as build_live_router
app.include_router(build_live_router(BACKEND, collector))
from app.services.map_data import MapData
map_data = MapData(service)


# Additive features: alerts, best time, trends, data catalogue, ward directory.
from app import alerts, best_time, trends, data_catalog
from app.wards import WardDirectory, build_router as build_ward_router
ward_directory = WardDirectory(BACKEND)


def stored_stations():
    return map_data.recorded_stations()['stations']


alerts.configure(ward_directory.display_name)
alert_worker = alerts.AlertWorker(lambda: map_data.wards())
app.include_router(alerts.router)
app.include_router(build_ward_router(ward_directory, stored_stations))
app.include_router(best_time.build_router(service, ward_directory.point))
app.include_router(trends.build_router(ward_directory, stored_stations))
app.include_router(data_catalog.build_router(ward_directory, stored_stations))


def invoke(fn, *args):
    try:
        return fn(*args)
    except KeyError as e:
        raise HTTPException(404, str(e)) from None
    except ValueError as e:
        raise HTTPException(422, str(e)) from None
    except RuntimeError as e:
        raise HTTPException(503, str(e)) from None
    except Exception:
        logging.exception("Backend request failed")
        raise HTTPException(
            503, "Data service unavailable; inspect the local backend logs"
        ) from None


def display_result(fn, filename):
    result=invoke(fn)
    path=BACKEND.parent/'frontend'/'public'/'data'/filename
    try:
        temporary=path.with_suffix('.json.tmp')
        temporary.write_text(json.dumps(clean(result),ensure_ascii=False),encoding='utf8')
        temporary.replace(path)
    except OSError:
        logging.warning('Could not update the retained display snapshot',exc_info=True)
    return result


@app.get("/api/v2/health")
async def health():
    return {
        "status": "ok",
        "model_ready": all(
            (BACKEND / p).exists()
            for p in ("models/production.pkl", "models/production.sha256")
        ),
        "automatic_startup": False,
        "scope": "selected core prototype",
    }


@app.get("/api/v2/stations")
def stations():
    return invoke(map_data.stations)


@app.get('/api/v2/stations/latest-records')
async def station_bulletins():
    return await asyncio.to_thread(display_result,map_data.recorded_stations,'station-bulletins.json')


@app.get("/api/v2/ready")
def ready(response: Response):
    from app.services.runtime import readiness
    result = readiness(BACKEND)
    if not result["ready"]:
        response.status_code = 503
    return result


@app.get('/api/v2/validation')
def validation():
    from app.services.forward_validation import latest_report
    return invoke(latest_report)


@app.get('/api/v2/situation')
def city_situation():
    return invoke(situation.latest)


@app.get('/api/v2/learning')
def learning_status():
    from app.services.controlled_learning import status
    return invoke(status, BACKEND)


@app.get('/api/v2/wards')
async def wards():
    return await asyncio.to_thread(invoke,map_data.wards)


@app.get('/api/v2/hotspots')
def hotspots():
    from app.services.hotspot_screening import current
    return invoke(current,service)


@app.get("/api/v2/sources")
def sources():
    return clean(invoke(source_status, collector))


@app.get('/api/v2/sources/recent-coverage')
def recent_source_coverage():
    from app.services.source_coverage import recent_coverage
    return invoke(recent_coverage)


@app.get("/api/v2/forecast/{station_id}")
def forecast(station_id: int):
    return invoke(service.station, station_id)


@app.get('/api/v2/history/{station_id}')
def station_history(station_id: int, limit: int = Query(default=48, ge=1, le=168)):
    from app.services.bulletin import history
    return invoke(history, station_id, limit)


@app.get("/api/v2/point")
def point(
    latitude: float = Query(ge=18.85, le=19.35),
    longitude: float = Query(ge=72.75, le=73.05),
    include_forecast: bool = True,
):
    result=invoke(service.point, latitude, longitude, include_forecast)
    if result.get('current_aqi',{}).get('aqi') is None:
        from app.services.map_data import station_reference
        result['display_reference']=station_reference(map_data.stations()['stations'],latitude,longitude)
    return result


@app.get('/api/v2/context')
def location_context(latitude: float, longitude: float, station_id: int | None = None):
    from app.services.context import context
    return invoke(context, service, latitude, longitude, station_id)


@app.get("/api/v2/explanations/{station_id}")
def explain(
    station_id: int,
    pollutant: str = "pm25",
    horizon: int = Query(default=6, ge=1, le=24),
):
    return invoke(service.explain, station_id, pollutant, horizon)


@app.get("/api/v2/models")
def models():
    invoke(service.artifact)
    return clean(service.summary)


@app.get("/api/v2/outage/{station_id}")
def outage(station_id: int):
    return invoke(service.outage, station_id)


@app.get('/api/v2/geography')
def geography_status():
    from app.services.spatial_evidence import geography
    return clean(invoke(geography.status))


@app.get('/api/v2/geography/point')
def geographic_point(latitude: float, longitude: float):
    from app.services.spatial_evidence import geography
    return clean(invoke(geography.point,latitude,longitude))


@app.get('/api/v2/geography/layers/{layer}')
def geographic_layer(layer: str):
    from app.services.spatial_evidence import geography, TO_WGS84, transform
    from shapely.geometry import mapping
    geography.refresh()
    if layer not in geography.layers:
        raise HTTPException(404,'Unknown geographic layer')
    if not any(s['layer_name']==layer for s in geography.snapshots):
        raise HTTPException(503,'No verified geometry snapshot available for this layer')
    return dict(type='FeatureCollection',features=[dict(type='Feature',geometry=mapping(transform(TO_WGS84,g)),properties=p) for g,p in geography.layers[layer]],attribution='OpenStreetMap contributors; ODbL-1.0; screening data, not field verification')


@app.get('/api/v2/monitor-registry')
def monitor_registry():
    from app.services.spatial_evidence import geography
    return clean(invoke(geography.registry))


@app.get('/api/v2/spatial-evidence/{kind}')
def spatial_evidence_report(kind: str):
    from app.database.connection import connect
    allowed={'geographic_collection','geographic_acceptance','satellite_coverage','thermal_collection','spatial_development','planning','sensor_replay','uncertainty_calibration','provider_latest','live_hotspots','model_retraining'}
    if kind not in allowed:
        raise HTTPException(404,'Unknown evidence report')
    with connect() as db:
        with db.cursor() as c:
            c.execute('SELECT id,completed_at_utc,report FROM spatial_evidence_audits WHERE kind=%s ORDER BY id DESC LIMIT 1',(kind,))
            row=c.fetchone()
    if row is None:
        raise HTTPException(503,'This evidence workflow has not completed')
    return clean(dict(id=row['id'],completed_at_utc=row['completed_at_utc'],report=json.loads(row['report'])))


@app.get('/api/v2/sensor-survey-candidates')
async def sensor_survey_candidates():
    from app.services.map_layers import sensor_candidates
    return await asyncio.to_thread(display_result,sensor_candidates,'sensor-survey-candidates.json')


@app.get('/api/v2/waste-burning-checks')
async def waste_burning_checks():
    from app.services.map_layers import waste_checks
    return await asyncio.to_thread(display_result,waste_checks,'waste-burning-checks.json')


@app.get('/api/v2/thermal-observations')
def thermal_observations():
    from app.database.connection import connect
    from app.services.spatial_evidence import geography, transform, TO_METRES
    from shapely.geometry import Point
    geography.refresh()
    with connect() as db:
        with db.cursor() as c:
            c.execute('SELECT * FROM thermal_observations WHERE acquired_at_utc>=DATE_SUB(UTC_TIMESTAMP(),INTERVAL 5 DAY) ORDER BY acquired_at_utc DESC LIMIT 500')
            rows=c.fetchall()
    for row in rows:
        point=transform(TO_METRES,Point(row['longitude'],row['latitude']))
        context=[dict(name=p.get('name',p.get('osm_key')),distance_m=point.distance(g)) for g,p in geography.layers['emissions'] if (p.get('industrial')=='refinery' or p.get('man_made')=='flare' or p.get('landuse') in ('industrial','landfill')) and point.distance(g)<=750]
        row.update(properties=json.loads(row.pop('properties_json')),kind='satellite_thermal_observation',confirmed_incident=False,nearby_mapped_emission_sites=context,in_mumbai_boundary=geography.admin.covers(point),industrial_context_does_not_exclude_real_fire=True)
    return clean(dict(observations=rows,policy='Acquisition times in UTC. Nearby industry or landfill is context, not proof of a cause. Observations are retained; no detection does not establish no fire.'))
