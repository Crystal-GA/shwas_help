"""Fast station snapshots and API-calculated Mumbai ward AQI colours."""

import copy
import csv
import json
import hashlib
import logging
import threading
import time
from pathlib import Path
from app.expanded import HOUR, POLS, UNITS, clean, utcnow, km
from app.services.inference import load
from app.services.geography import in_ring


def boundary_features(backend):
    path = Path(backend).parent / 'frontend/public/data/BMC_Wards.geojson'
    features = json.loads(path.read_text(encoding='utf-8'))['features']
    population_path = path.parent / 'bmc_population_2011.csv'
    # Geometry and census are independent evidence; missing counts stay missing.
    population = {}
    if population_path.exists():
        with population_path.open(encoding='utf-8', newline='') as f:
            population = {r['Ward_Alphabet']: r for r in csv.DictReader(f)}
    for feature in features:
        props = feature['properties']
        row = population.get(props['name'])
        props.update(population=int(row['TOT_P']) if row else None,
                     slum_population=int(row['SLUM_P']) if row else None,
                     population_year=2011, population_source='BMC Census 2011 FAQ, page 6')
    return features


def contains(feature, lon, lat):
    geometry = feature['geometry']
    polygons = [geometry['coordinates']] if geometry['type'] == 'Polygon' else geometry['coordinates']
    return any(in_ring(lon,lat,r[0]) and not any(in_ring(lon,lat,h) for h in r[1:]) for r in polygons)


def representative(feature):
    g = feature['geometry']
    polygons = [g['coordinates']] if g['type'] == 'Polygon' else g['coordinates']
    # Prefer an interior point of the largest polygon; never place a query in water/holes.
    def area(ring):
        return abs(sum(a[0]*b[1]-b[0]*a[1] for a,b in zip(ring,ring[1:])))
    rings = max(polygons,key=lambda p:area(p[0]))
    ring = rings[0]
    xs,ys = zip(*ring)
    for fraction in (0.5,0.4,0.6,0.3,0.7,0.2,0.8):
        for fy in (0.5,0.4,0.6,0.3,0.7,0.2,0.8):
            lon=min(xs)+(max(xs)-min(xs))*fraction
            lat=min(ys)+(max(ys)-min(ys))*fy
            if contains(feature,lon,lat): return lat,lon
    return ring[0][1],ring[0][0]


def station_reference(stations, lat, lon):
    candidates=[]
    for station in stations:
        value=station['aqi'].get('aqi')
        if not station.get('coordinates_verified') or value is None:
            continue
        distance=km((lat,lon),(station['latitude'],station['longitude']))
        if distance<=10:
            candidates.append((station['aqi'].get('status')=='last_available',distance,station))
    if not candidates:
        return None
    historical,distance,station=min(candidates,key=lambda row:(row[0],row[1]))
    return {'aqi':station['aqi']['aqi'],
            'basis':'historical_station_reference' if historical else 'nearby_station_reference',
            'recorded_at_utc':station['aqi']['issue_time_utc'],
            'reference_station':{'id':station['id'],'name':station['name'],'distance_km':round(distance,2)},
            'station_ids':[],
            'reference_note':'Nearest available station reference; not a measurement or model estimate at the ward representative point.'}


class MapData:
    def __init__(self,service):
        self.service=service
        self.lock=threading.RLock()
        self.snapshot=None
        self.loaded_at=0
        self.ward_result=None
        self.ward_key=None
        self.ward_worker=None
        self.record_lock=threading.RLock()
        self.record_snapshot=None
        self.record_loaded_at=0

    def recorded_stations(self):
        """Read qualified stored bulletins without waiting for forecast inference."""
        from app.database.connection import connect
        from app.services.latest_available import fill_latest
        from app.services.reading_provenance import sampling_details
        from app.services.provider_latest import readings
        from app.services.bulletin import display_record, area_references
        with self.record_lock:
            if self.record_snapshot is not None and time.monotonic()-self.record_loaded_at<30:
                return self.record_snapshot
            with connect() as db:
                with db.cursor() as c:
                    c.execute('SELECT UTC_TIMESTAMP(3) clock')
                    now=c.fetchone()['clock']
                    c.execute('SELECT s.station_id,s.name,s.latitude,s.longitude,r.coordinate_status FROM mumbai_station_catalog s LEFT JOIN station_data_reviews r ON r.station_id=s.station_id ORDER BY s.station_id')
                    catalog=c.fetchall()
            rows=[{'id':r['station_id'],'name':r['name'],'latitude':r['latitude'],'longitude':r['longitude'],
                   'coordinates_verified':r['latitude'] is not None and r['longitude'] is not None and r['coordinate_status']=='verified_existing_metadata',
                   'current_pollutants':{p:{'value':None,'unit':UNITS[p],'observed_at_utc':None,'age_hours':None} for p in POLS},
                   'aqi':{'aqi':None,'status':'insufficient_data'}} for r in catalog]
            fill_latest(rows,now)
            sampling_details(rows)
            snapshots=readings(now)
            for station in rows:
                aqi=station['aqi']
                if aqi.get('source')=='calculated_last_available' and aqi.get('issue_time_utc') and 0<=(now-aqi['issue_time_utc'])/HOUR<=3:
                    aqi['status']='calculated'
                station['provider_readings']=snapshots.get(station['id'],{})
                station['display_aqi'],station['display_pollutants']=display_record(station,now)
            area_references(rows)
            times=[s['aqi']['issue_time_utc'] for s in rows if s['aqi'].get('aqi') is not None and s['aqi'].get('issue_time_utc')]
            identity=[(s['id'],s['aqi'].get('aqi'),s['aqi'].get('issue_time_utc'),s['aqi'].get('run_id'),s['aqi'].get('status'),
                       [(p,v.get('value'),v.get('observed_at_utc'),v.get('source_record_id')) for p,v in s['current_pollutants'].items()]) for s in rows]
            self.record_snapshot=clean({'stations':rows,'input_captured_at_utc':now,
                'feature_origin_utc':max(times) if times else None,'pollutant_units':UNITS,
                'input_sha256':hashlib.sha256(json.dumps(clean(identity),sort_keys=True).encode()).hexdigest(),
                'basis':'Qualified stored station bulletins; model inference runs separately.'})
            self.record_loaded_at=time.monotonic()
            return self.record_snapshot

    def stations(self):
        with self.lock:
            if self.snapshot is not None and time.monotonic()-self.loaded_at<60:
                return self.snapshot
            self.service.artifact()
            d=load(history_start=utcnow()-72*HOUR,include_weather=False)
            rows=[]
            from app.services.reading_provenance import hour_record, sampling_details
            sources={(r['station_id'],r['parameter_name'],r['interval_end_utc']):r for r in d.source_rows}
            for sid,r in d.stations.items():
                current={}
                for p in POLS:
                    value,age=d.latest(sid,p,d.origin,72)
                    observed=d.origin-age*HOUR if age==age else None
                    current[p]={'value':value,'unit':UNITS[p], 'observed_at_utc':observed, 'age_hours':age+(d.captured_at-d.origin)/HOUR,
                                **hour_record(sources.get((sid,p,observed),{}))}
                rows.append({'id':sid,'name':r['name'],'latitude':r['latitude'],'longitude':r['longitude'],'coordinates_verified':sid in d.coords,'training_supported':any(s==sid for s,p in self.service.bundle['eligible']),'current_pollutants':current,'aqi':self.service.observed_aqi(d,sid,d.origin)})
                for part in rows[-1]['aqi'].get('pollutants',[]):
                    used=[r for r in d.source_rows if r['station_id']==sid and r['parameter_name']==part['parameter'] and part['window_start_utc']<r['interval_end_utc']<=part['window_end_utc']]
                    part['input_sources']=sorted({r['selected_source'] for r in used if r.get('selected_source')})
            from app.services.latest_available import fill_latest
            rows=fill_latest(rows,d.captured_at)
            sampling_details(rows)
            from app.services.provider_latest import readings
            snapshots=readings(d.captured_at)
            for station in rows:
                station['provider_readings']=snapshots.get(station['id'],{})
                station['provider_readings_status']='stored' if station['provider_readings'] else 'no_verified_live_feed_linked'
                station['provider_readings_policy']='As-reported source snapshots; native units and timestamps retained. Separate from verified hourly AQI and forecast inputs.'
                from app.services.bulletin import display_record
                station['display_aqi'], station['display_pollutants'] = display_record(station, d.captured_at)
            from app.services.bulletin import area_references
            area_references(rows)
            self.snapshot=clean({'input_captured_at_utc':d.captured_at,'feature_origin_utc':d.origin,'input_sha256':d.sha,'stations':rows,'pollutant_units':UNITS})
            self.loaded_at=time.monotonic()
            return self.snapshot

    def wards(self):
        snapshot=self.recorded_stations()
        key=(snapshot['input_sha256'],snapshot['feature_origin_utc'])
        with self.lock:
            if self.ward_key==key and self.ward_result is not None:
                if self.ward_result['estimates_loading'] and (self.ward_worker is None or not self.ward_worker.is_alive()):
                    self.ward_worker=threading.Thread(target=self._estimate,args=(key,copy.deepcopy(self.ward_result['features'])),daemon=True,name='shwas-ward-aqi')
                    self.ward_worker.start()
                return copy.deepcopy(self.ward_result)
            features=boundary_features(self.service.backend)
            for f in features:
                p=f['properties']
                stations=[s for s in snapshot['stations'] if s['coordinates_verified'] and s['aqi'].get('status')!='last_available' and s['aqi']['aqi'] is not None and any(v['value'] is not None and v['age_hours'] is not None and v['age_hours']<=3 for v in s['current_pollutants'].values()) and contains(f,s['longitude'],s['latitude'])]
                # A city-wide latest timestamp must not make an older ward's
                # observations look newer. Retain the local contributing span.
                times=sorted(s['aqi']['issue_time_utc'] for s in stations if s['aqi'].get('issue_time_utc'))
                p.update(ward_code=p['name'],aqi=round(sum(s['aqi']['aqi'] for s in stations)/len(stations)) if stations else None,basis='reporting_station_average' if stations else 'pending_estimate',station_ids=[s['id'] for s in stations],recorded_at_utc=times[0] if times else snapshot['feature_origin_utc'],observed_through_utc=times[-1] if times else None)
                if not stations:
                    lat,lon=representative(f)
                    reference=station_reference(snapshot['stations'],lat,lon)
                    if reference:p.update(reference,estimate_pending=True)
            self.ward_key=key
            self.ward_result={'type':'FeatureCollection','features':features,'feature_origin_utc':snapshot['feature_origin_utc'],'estimates_loading':True}
            if self.ward_worker is None or not self.ward_worker.is_alive():
                self.ward_worker=threading.Thread(target=self._estimate,args=(key,copy.deepcopy(features)),daemon=True,name='shwas-ward-aqi')
                self.ward_worker.start()
            return copy.deepcopy(self.ward_result)

    def _estimate(self,key,features):
        with self.lock:
            if self.ward_key!=key:return
            references=copy.deepcopy((self.record_snapshot or self.snapshot)['stations'])
        # Spatial background work uses the same models and calculation rules,
        # with its own lock so it cannot queue interactive station forecasts.
        estimator=copy.copy(self.service)
        estimator.lock=threading.RLock()
        estimator.pred_cache={}
        estimator._data_cache={}
        for f in features:
            if f['properties']['basis']!='pending_estimate' and not f['properties'].get('estimate_pending'):continue
            lat,lon=representative(f)
            try:
                result=estimator.point(lat,lon,include_forecast=False,persist=False)
                aqi=result['current_aqi']['aqi']
                props={'aqi':aqi,'basis':'representative_point_estimate' if aqi is not None else 'unavailable','query_latitude':lat,'query_longitude':lon,'recorded_at_utc':result.get('feature_origin_utc')}
            except Exception:
                logging.exception('Ward AQI estimation unavailable')
                props={'aqi':None,'basis':'unavailable'}
            if props['aqi'] is None:
                props=station_reference(references,lat,lon) or props
            with self.lock:
                if self.ward_key!=key:return
                for existing in self.ward_result['features']:
                    if existing['properties']['name']==f['properties']['name']:existing['properties'].update(props)
        with self.lock:
            if self.ward_key==key:self.ward_result['estimates_loading']=False
