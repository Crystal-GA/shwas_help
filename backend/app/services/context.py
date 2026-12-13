"""Evidence for the original frontend; unavailable external feeds stay explicit."""

import math
import numpy as np
from app.expanded import clean, km, utcnow


def context(service, latitude, longitude, station_id=None):
    data = service.refresh()
    nearest = min(data.coords, key=lambda s: km((latitude,longitude),data.coords[s]))
    sid = station_id if station_id in data.stations else nearest
    if station_id is not None:
        try:
            explanation = service.explain(sid,'pm25',6)['summary']
        except (KeyError,ValueError):
            explanation = 'Latest source readings are displayed. Fresh inputs are insufficient for a validated forward prediction at this station.'
    else:
        point = service.point(latitude,longitude,include_forecast=False,persist=False)
        explanation = point.get('evidence',{}).get('pm25') or {}
        explanation = explanation.get('explanation') or 'This location has no monitor. Estimates use available nearby stations; the readings do not identify a causal pollution source.'
    vector = data.weather_vector(nearest,data.captured_at,data.origin,live=True)
    u,v = vector[2:4]
    wind = None
    if np.isfinite(u) and np.isfinite(v):
        direction = math.degrees(math.atan2(-u,-v))%360
        compass = ['N','NNE','NE','ENE','E','ESE','SE','SSE','S','SSW','SW','WSW','W','WNW','NW','NNW'][round(direction/22.5)%16]
        wind = {'speed_mps':math.hypot(u,v),'direction_deg':round(direction),'compass':compass,'source':'publication_checked_forecast_weather','timestamp':data.origin}
    return clean({'explanation':explanation,'wind':wind,'fires':[],'fires_status':'unavailable','news':[],'air_mass':None,'fetched_at':utcnow()})
