"""Current land-grid elevated-zone screening, refreshed in a bounded worker."""
import copy
import json
import math
import threading
from datetime import datetime
import numpy as np
from app.database.connection import connect
from app.expanded import clean, km
from app.services.monitoring_plan import grid_points
from app.services.spatial_evidence import audit

_lock=threading.Lock()
_worker=None
_last_error=None
ALGORITHM_VERSION='relative_pm_aqi_v3'


def elevated_zones(points):
    """Robust relative threshold; connected cells, never a claim of causation."""
    usable=[p for p in points if p.get('aqi') is not None and math.isfinite(p['aqi'])]
    if len(usable)<10:return [],None
    values=np.array([p['aqi'] for p in usable])
    median=float(np.median(values));mad=float(np.median(abs(values-median)))
    threshold=max(100.,median+max(10.,1.5*mad))
    remaining=[p for p in usable if p['aqi']>threshold]
    groups=[]
    while remaining:
        group=[remaining.pop()];index=0
        while index<len(group):
            nearby=[p for p in remaining if km((p['latitude'],p['longitude']),(group[index]['latitude'],group[index]['longitude']))<=2.9]
            group.extend(nearby)
            for p in nearby:remaining.remove(p)
            index+=1
        if len(group)>=2 or group[0]['aqi']>200:
            peak=max(group,key=lambda p:p['aqi'])
            groups.append(dict(**peak,cluster_size=len(group),threshold=threshold,confirmed_hotspot=False,
                method='current_modelled_relative_screening',reason=f"{len(group)} connected land-grid cells exceed the screening threshold {threshold:.0f}. The peak estimated rolling AQI is {peak['aqi']:.0f}. This is a modelled elevated zone, not a confirmed incident or identified pollution source."))
    return sorted(groups,key=lambda p:p['aqi'],reverse=True),dict(median_aqi=median,mad_aqi=mad,threshold=threshold)


def pollutant_zones(points):
    zones=[];thresholds={}
    for p,floor,margin in [('pm25',60.,5.),('pm10',100.,10.)]:
        valid=[r for r in points if r.get(p) is not None and np.isfinite(r[p])]
        if len(valid)<10:continue
        values=np.array([r[p] for r in valid]);median=float(np.median(values));mad=float(np.median(abs(values-median)))
        threshold=max(floor,median+max(margin,1.5*mad));thresholds[p]=dict(median=median,mad=mad,threshold=threshold)
        remaining=[r for r in valid if r[p]>threshold]
        while remaining:
            group=[remaining.pop()];i=0
            while i<len(group):
                nearby=[r for r in remaining if km((r['latitude'],r['longitude']),(group[i]['latitude'],group[i]['longitude']))<=2.9]
                group.extend(nearby)
                for r in nearby:remaining.remove(r)
                i+=1
            if len(group)<2:continue
            peak=max(group,key=lambda r:r[p])
            zones.append(dict(**peak,screening_parameter=p,concentration=peak[p],unit='ug/m3',
                cluster_size=len(group),threshold=threshold,confirmed_hotspot=False,method='current_pollutant_screening',
                reason=f"{len(group)} connected cells have elevated estimated {p.upper()} relative to this grid. Peak {peak[p]:.1f} ug/m3; screening threshold {threshold:.1f}. These are same-time concentration estimates, not a complete-window AQI or proof of a pollution source."))
    return zones,thresholds


def _compute(service):
    global _last_error
    try:
        clone=copy.copy(service)
        clone.lock=threading.RLock()
        clone.pred_cache={}
        method=clone.spatial_predictions
        clone.spatial_predictions=lambda *a,**k:method(*a,**k,explain=False)
        data=clone.refresh(current_only=True)
        # Every cell in one scan uses the same input snapshot and checkpoint.
        # A concurrent collection or model promotion starts a later scan.
        clone.refresh=lambda *args, **kwargs:data
        clone.artifact=lambda:clone.bundle
        # A current complete rolling window can remain valid while its latest
        # individual concentration is several hours old. Screen those indices
        # separately instead of pretending stale instantaneous values are fresh.
        index_donors=[]
        for sid in data.spatial:
            reading=clone.observed_aqi(data,sid,data.origin)
            if reading.get('aqi') is not None:
                index_donors.append((sid,reading['aqi']))
        hull=None
        if len(index_donors)>=3:
            from scipy.spatial import Delaunay,QhullError
            try:hull=Delaunay(np.asarray([data.coords[s] for s,v in index_donors]))
            except QhullError:pass
        points=[]
        for lat,lon in grid_points(2000):
            result=clone.point(lat,lon,include_forecast=False,persist=False)
            row=dict(latitude=lat,longitude=lon,aqi=result['current_aqi'].get('aqi'))
            if row['aqi'] is None and hull is not None and hull.find_simplex([[lat,lon]])[0]>=0:
                near=sorted((km((lat,lon),data.coords[s]),s,v) for s,v in index_donors)[:8]
                if near[0][0]<=10:
                    weights=np.array([1/max(d,.1)**2 for d,s,v in near]);weights/=weights.sum()
                    row.update(aqi=float(weights@np.array([v for d,s,v in near])),
                        aqi_kind='interpolated_station_rolling_index',index_station_ids=[s for d,s,v in near])
            for p in ('pm25','pm10'):
                reading=result['current_pollutants'].get(p,{})
                if reading.get('reliability')=='limited_support':row[p]=reading.get('value')
            if row['aqi'] is not None or any(row.get(p) is not None for p in ('pm25','pm10')):points.append(row)
        areas,threshold=elevated_zones(points)
        for area in areas:
            if area.get('aqi_kind')=='interpolated_station_rolling_index':
                area['reason']+=' This cell uses a distance-weighted surface of currently complete station AQI windows, not reconstructed pollutant history; it is not an official AQI reading.'
        particles,particle_thresholds=pollutant_zones(points)
        areas.extend(particles)
        audit('live_hotspots',dict(status='completed',algorithm_version=ALGORITHM_VERSION,feature_origin_utc=data.origin,model_sha256=clone.model_sha,
            input_sha256=data.sha,grid_spacing_m=2000,usable_grid_points=len(points),threshold=threshold,index_donor_station_ids=[s for s,v in index_donors],
            elevated_areas=areas,pollutant_thresholds=particle_thresholds,policy='Relative modelled screening over Mumbai land; not verified hotspot discovery. Fresh input checks apply; no satellite confirmation. PM concentration screening remains separate from complete rolling AQI.'))
        _last_error=None
    except Exception as error:
        import logging
        logging.exception('Current hotspot screening failed')
        _last_error=type(error).__name__


def current(service):
    global _worker
    with connect() as db:
        with db.cursor() as c:
            c.execute("SELECT completed_at_utc,report FROM spatial_evidence_audits WHERE kind='live_hotspots' ORDER BY id DESC LIMIT 1")
            row=c.fetchone()
    report=json.loads(row['report']) if row else None
    origin=datetime.fromisoformat(report['feature_origin_utc'].replace('Z','')) if report else None
    data=service.refresh(current_only=True)
    inputs_changed=report is not None and (origin!=data.origin or report.get('input_sha256')!=data.sha or report.get('model_sha256')!=service.model_sha or report.get('algorithm_version')!=ALGORITHM_VERSION)
    fresh=origin is not None and 0<=(datetime.utcnow()-origin).total_seconds()<3*3600 and not inputs_changed and report.get('usable_grid_points',0)>=10
    due=not row or inputs_changed or (datetime.utcnow()-row['completed_at_utc']).total_seconds()>3600
    with _lock:
        if due and (_worker is None or not _worker.is_alive()):
            _worker=threading.Thread(target=_compute,args=(service,),daemon=True,name='shwas-hotspot-screening')
            _worker.start()
    return clean(dict(status='ready' if fresh else 'updating' if _worker and _worker.is_alive() else 'unavailable',
        refreshing=bool(_worker and _worker.is_alive()),elevated_areas=report['elevated_areas'] if fresh else [],
        feature_origin_utc=origin,threshold=report.get('threshold') if fresh else None,
        error=_last_error,grid_spacing_m=2000))
