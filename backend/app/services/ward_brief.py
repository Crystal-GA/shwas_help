"""Evidence-led ward summaries. Associations never become source attribution."""
import math
import threading
import time
from datetime import datetime, timedelta, timezone
from fastapi import APIRouter, HTTPException
from app.expanded import clean
from app import trends

POLICY_URL = 'https://portal.mcgm.gov.in/irj/go/km/docs/documents/MCGM%20Department%20List/IT%20Department/Docs/Mumbai%20dust%20mitigation%20plan.pdf'


def number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value >= 0


def utc(value):
    if not value:
        return None
    try:
        value = datetime.fromisoformat(value.replace('Z', '+00:00')) if isinstance(value, str) else value
        return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)
    except (TypeError, ValueError, AttributeError):
        return None


def recent(value, now, hours=3):
    stamp = utc(value)
    return stamp is not None and -timedelta(minutes=5) <= now-stamp <= timedelta(hours=hours)


def recorded_trend(hourly, days):
    """Compare the same monitors in two non-overlapping completed three-day blocks."""
    daily = {sid: trends.station_daily({t:v for t,v in rows.items() if number(v)}, days) for sid, rows in hourly.items()}
    pairs = []
    for sid, values in daily.items():
        before = [values[d]['aqi'] for d in days[:3] if d in values]
        after = [values[d]['aqi'] for d in days[3:] if d in values]
        if len(before) >= 2 and len(after) >= 2:
            pairs.append((sid, sum(before)/len(before), sum(after)/len(after)))
    if not pairs:
        return {'status':'building', 'label':'History is building', 'change':None, 'station_ids':[],
                'sentence':'A recent trend needs more complete reporting days.'}
    before, after = (sum(p[i] for p in pairs)/len(pairs) for i in (1, 2))
    change = round(after-before, 1)
    label = 'Rising' if change >= 10 else 'Improving' if change <= -10 else 'Steady'
    return {'status':'available', 'label':label, 'change':change, 'previous_mean':round(before),
            'recent_mean':round(after), 'station_ids':[p[0] for p in pairs],
            'sentence':f"The recent three-day average is {abs(change):g} AQI points {'higher' if change > 0 else 'lower' if change < 0 else 'unchanged'} compared with the earlier three-day period.",
            'method':'Same reporting monitors in both periods; at least two qualified days per three-day block. Each station day needs 12 recorded hours. A 10-point change is a screening rule.',
            'period_start':days[0].isoformat(), 'period_end':days[-1].isoformat()}


def current_record(properties, now):
    value = properties.get('aqi')
    basis = properties.get('basis')
    stamp = properties.get('recorded_at_utc')
    kind = ('recorded' if basis == 'reporting_station_average' else 'estimated'
            if basis == 'representative_point_estimate' else 'reference')
    fresh = number(value) and recent(stamp, now) and 'historical' not in (basis or '')
    return {'aqi':value if number(value) else None, 'kind':kind, 'fresh':fresh,
            'observed_at_utc':stamp, 'basis':basis, 'station_ids':properties.get('station_ids', []),
            'observed_through_utc':properties.get('observed_through_utc'),
            'reference_station':properties.get('reference_station'),
            'label':('Station-based ward AQI' if kind == 'recorded' else 'Area estimate' if kind == 'estimated' else 'Nearby station reference') if fresh else 'Latest available record'}


def priority(current, trend):
    value = current['aqi']
    if not current['fresh'] or current['kind'] == 'reference':
        return {'level':'verify', 'label':'Check coverage', 'reason':'Confirm a current local reading before deciding on treatment.'}
    if value > 200:
        return {'level':'act', 'label':'Inspect first', 'reason':'Current AQI is above 200; review local reports and verified sources.'}
    if value > 100 or trend.get('label') == 'Rising':
        return {'level':'watch', 'label':'Keep watch', 'reason':'Review the recent trend and inspect any reported dust or smoke.'}
    return {'level':'routine', 'label':'Routine checks', 'reason':'Continue monitoring and respond to new local reports.'}


def wind_relationship(latitude, longitude, source, wind, now):
    """Directional screening only; neither a plume model nor a confirmed influence."""
    if not wind or not recent(wind.get('timestamp'), now) or not recent(source.get('observed_at_utc'), now):
        return 'unassessed'
    speed, direction = wind.get('speed_mps'), wind.get('direction_deg')
    if not number(speed) or speed < 0.5 or not number(direction) or direction >= 360:
        return 'unassessed'
    a, b = math.radians(latitude), math.radians(source['lat'])
    delta = math.radians(source['lon']-longitude)
    bearing = math.degrees(math.atan2(math.sin(delta)*math.cos(b), math.cos(a)*math.sin(b)-math.sin(a)*math.cos(b)*math.cos(delta))) % 360
    angle = abs((bearing-direction+180) % 360-180)
    return 'upwind_screen_only' if angle <= 30 else 'not_aligned'


def actions_for(current, trend, drivers, evidence):
    actions = []
    needs_attention = current['fresh'] and (number(current.get('aqi')) and current['aqi']>100 or trend.get('label')=='Rising')
    if not current['fresh'] or current['kind'] != 'recorded':
        actions.append({'kind':'monitoring', 'title':'Verify the ward’s air reading',
                        'reason':'The available figure is dated, estimated or comes from a nearby reference monitor.',
                        'next':'Check the nearest reporting monitor and arrange a field measurement where coverage is missing.'})
    for site in evidence:
        if site['kind'] == 'thermal_observation':
            actions.append({'kind':'inspection', 'title':'Check the satellite observation on site',
                            'reason':f"A dated satellite heat observation is recorded in this ward ({site['observed_at_utc']}). Burning material is unconfirmed.",
                            'next':'Verify the location, record smoke or burning material if present, and pass confirmed burning to the responsible ward team.', 'location':site})
            break
    if 'pm10' in drivers and needs_attention:
        actions.append({'kind':'dust', 'title':'Inspect road and construction dust',
                        'reason':'PM10 contributes to the available station AQI; its source still needs a field check.',
                        'next':'Inspect named road stretches before selecting treatment. For confirmed dust, check material covers, sweeping and appropriate water application.', 'policy_url':POLICY_URL})
    if 'pm25' in drivers and needs_attention:
        actions.append({'kind':'smoke', 'title':'Follow up smoke and burning reports',
                        'reason':'Fine particles contribute to the available station AQI; they do not identify the source.',
                        'next':'Check recent local complaints and inspect the reported location. Confirm the cause before selecting an intervention.'})
    if any(p in drivers for p in ('no2','so2')) and needs_attention:
        actions.append({'kind':'emissions', 'title':'Review emission inspection records',
                        'reason':'A gaseous pollutant contributes to station AQI.',
                        'next':'Review traffic or industrial inspection evidence with the responsible authority; a monitor reading alone cannot identify an emitter.'})
    if trend.get('label') == 'Rising':
        actions.append({'kind':'follow_up', 'title':'Repeat the ward check after the next update',
                        'reason':trend['sentence'], 'next':'Compare the same reporting stations and record any completed inspections.'})
    if not actions:
        actions.append({'kind':'routine', 'title':'Keep routine inspections on schedule',
                        'reason':'No additional source-specific action is supported by this ward’s current evidence.',
                        'next':'Check new local reports and monitor the next reading.'})
    return actions[:4]


class WardBrief:
    def __init__(self, directory, stations_source, wards_source, service, loader=trends.load_station_hourly):
        self.directory, self.stations_source, self.wards_source, self.service = directory, stations_source, wards_source, service
        self.loader, self.lock, self.cache = loader, threading.Lock(), None
        self.loaded_at = 0

    def summaries(self):
        with self.lock:
            if self.cache is not None and time.monotonic()-self.loaded_at < 60:
                return self.cache
            now = datetime.now(timezone.utc)
            stations = self.stations_source()
            membership = self.directory.membership(stations)
            days = trends.period_days(trends.ist_day(now)-timedelta(days=1), 6)
            start, end = trends.utc_bounds(days)
            ids = sorted({sid for group in membership.values() for sid in group})
            history_error = False
            try:
                hourly = self.loader(ids, start, end)
            except Exception:
                import logging
                logging.exception('Ward history temporarily unavailable')
                hourly, history_error = {}, True
            rows = []
            for feature in self.wards_source()['features']:
                p = feature['properties']
                code = p.get('ward_code') or p['name']
                members = membership.get(code, [])
                current = current_record(p, now)
                trend = recorded_trend({s:hourly.get(s,{}) for s in members}, days)
                if history_error:
                    trend.update(status='unavailable', label='History is refreshing', sentence='The history service did not answer. The current record is shown separately.')
                drivers = sorted({pol for s in stations if s['id'] in current['station_ids'] for pol in (s.get('aqi',{}).get('dominant_pollutants') or [])})
                rows.append({'ward':code, 'name':self.directory.display_name(code), 'current':current,
                             'trend':trend, 'priority':priority(current,trend), 'drivers':drivers,
                             'monitor_count':len(members), 'population':p.get('population'), 'population_year':2011})
            self.cache = clean({'generated_at_utc':now, 'wards':rows})
            self.loaded_at = time.monotonic()
            return self.cache

    def detail(self, code):
        import copy
        row = next((r for r in self.summaries()['wards'] if r['ward']==code), None)
        if row is None:
            raise HTTPException(404, 'Unknown Mumbai ward.')
        row = copy.deepcopy(row)
        # Read source observations directly; a map layer fetch is not a live fire sensor.
        from app.database.connection import connect
        evidence = []
        evidence_available = True
        try:
            with connect() as db:
                with db.cursor() as c:
                    c.execute('SELECT satellite,acquired_at_utc,latitude,longitude,frp_mw,confidence FROM thermal_observations WHERE acquired_at_utc<=UTC_TIMESTAMP() AND acquired_at_utc>=DATE_SUB(UTC_TIMESTAMP(),INTERVAL 5 DAY) ORDER BY acquired_at_utc DESC LIMIT 500')
                    thermal = c.fetchall()
            for observation in thermal:
                if self.directory.ward_of(observation['latitude'], observation['longitude']) == code:
                    evidence.append({'kind':'thermal_observation', 'name':'Satellite heat observation',
                                     'lat':observation['latitude'], 'lon':observation['longitude'],
                                     'observed_at_utc':observation['acquired_at_utc'], 'source':f"NASA FIRMS / {observation['satellite']}",
                                     'confirmed_incident':False, 'confidence':observation['confidence']})
        except Exception:
            import logging
            logging.exception('Ward inspection evidence unavailable')
            evidence_available = False
        row.update(evidence=clean(evidence), evidence_available=evidence_available,
                   actions=actions_for(row['current'], row['trend'], row['drivers'], clean(evidence)),
                   source_explanation='No confirmed pollution cause is inferred from a station reading or satellite heat observation.',
                   target={'aqi':100, 'label':'Track progress towards AQI 100 or below',
                           'note':'A monitoring objective, not a promised effect of an individual intervention.'})
        return clean(row)

    def outlook(self, code):
        found = self.directory.point(code)
        if not found:
            raise HTTPException(404, 'Unknown Mumbai ward.')
        from app.best_time import nearby_stations, _cached, _slim, build
        lat, lon, _ = found
        for station, distance in nearby_stations(self.stations_source(),lat,lon,code,self.directory.ward_of):
            try:
                data = _cached(('station', station['id']), lambda:_slim(self.service.station(station['id']), 'station'))
                result = build(data['chart'])
                values = result['timeline']
                if values:
                    first = values[0]['aqi']
                    end = values[min(5,len(values)-1)]['aqi']
                    wind = None
                    try:
                        inputs = self.service.refresh(station_id=station['id'])
                        vector = inputs.weather_vector(station['id'],inputs.captured_at,inputs.origin,live=True)
                        u,v = vector[2:4]
                        if math.isfinite(u) and math.isfinite(v):
                            wind = {'speed_mps':math.hypot(u,v),'direction_deg':math.degrees(math.atan2(-u,-v))%360,'timestamp':inputs.origin}
                    except (KeyError, ValueError):
                        pass
                    evidence = self.detail(code)['evidence']
                    now = datetime.now(timezone.utc)
                    for item in evidence:
                        item['wind_relationship'] = wind_relationship(lat,lon,item,wind,now)
                    return clean({'status':'available', 'label':'Expected to rise' if end-first>=10 else 'Expected to ease' if end-first<=-10 else 'Little change expected',
                            'first_aqi':first, 'later_aqi':end, 'through_utc':values[min(5,len(values)-1)]['time_utc'],
                            'reference_station':{'id':station['id'],'name':station['name'],'distance_km':distance},
                            'basis':'Nearby station forecast; not a measurement across the ward.',
                            'wind':wind, 'source_screening':evidence,
                            'source_screening_note':'Time-matched wind alignment is an inspection screen only. It does not confirm smoke, transport or a causal influence.'})
            except (KeyError,ValueError):
                continue
        return {'status':'unavailable','label':'Outlook is refreshing','reference_station':None}


def build_router(brief):
    router = APIRouter(prefix='/api/v2/ward-brief', tags=['ward summaries'])
    @router.get('')
    def summaries():
        return brief.summaries()
    @router.get('/{ward:path}/outlook')
    def outlook(ward: str):
        return brief.outlook(ward)
    @router.get('/{ward:path}')
    def detail(ward: str):
        return brief.detail(ward)
    return router
