"""Evidence for the original frontend; unavailable external feeds stay explicit."""

import math
import numpy as np
from app.expanded import clean, km, utcnow


def context(service, latitude, longitude, station_id=None):
    data = service.refresh(station_id=station_id, current_only=station_id is None)
    if station_id is not None and station_id not in data.stations:
        raise KeyError('Unknown Mumbai station')
    nearest = min(data.coords, key=lambda s: km((latitude,longitude),data.coords[s]), default=None)
    sid = station_id
    if station_id is not None:
        try:
            # This panel needs a sentence, not a full gradient/ablation audit.
            # Reuse the exact station forecast the chart receives. Detailed
            # attribution remains available through the explanations endpoint.
            forecast = service.station(sid)
            target = next((row for row in forecast.get('chart', []) if row.get('horizon_hours') == 6), {})
            reading = target.get('pollutants', {}).get('pm25', {})
            value = reading.get('value')
            if not isinstance(value, (int, float)) or not math.isfinite(value):
                raise ValueError('No qualified six-hour PM2.5 forecast')
            explanation = (f"At {forecast.get('station') or data.stations[sid]['name']}, PM2.5 is estimated at "
                           f"{value:.2f} {reading.get('unit', 'ug/m3')} for six hours after the observation origin. "
                           f"The forecast uses {reading.get('model') or 'the selected model'}. "
                           "This describes the model outlook, not the cause of pollution.")
        except (KeyError,ValueError):
            explanation = 'Latest source readings are displayed. Fresh inputs are insufficient for a validated forward prediction at this station.'
    else:
        point = service.point(latitude,longitude,include_forecast=False,persist=False)
        explanation = point.get('evidence',{}).get('pm25') or {}
        explanation = explanation.get('explanation') or 'This location has no monitor. Estimates use available nearby stations; the readings do not identify a causal pollution source.'
    vector = data.weather_vector(nearest,data.captured_at,data.origin,live=True) if nearest is not None else [float('nan')] * 10
    u,v = vector[2:4]
    wind = None
    if np.isfinite(u) and np.isfinite(v):
        direction = math.degrees(math.atan2(-u,-v))%360
        compass = ['N','NNE','NE','ENE','E','ESE','SE','SSE','S','SSW','SW','WSW','W','WNW','NW','NNW'][round(direction/22.5)%16]
        wind = {'speed_mps':math.hypot(u,v),'direction_deg':round(direction),'compass':compass,'source':'publication_checked_forecast_weather','timestamp':data.origin}
    return clean({'explanation':explanation,'wind':wind,'fires':[],'fires_status':'unavailable','news':[],'air_mass':None,'fetched_at':utcnow()})
