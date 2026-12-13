"""Conditional-variance survey priorities and modelled elevated-area screening."""

import math
import numpy as np
from shapely.geometry import Point
from app.expanded import km, clean
from app.services.spatial_evidence import geography, TO_METRES, TO_WGS84


def conditional_gain(grid, observed, candidates, params):
    """One-site integrated GP variance reduction; model assumptions, not measured gain."""
    nugget, sill, scale = map(float, params)
    if min(nugget, sill) < 0 or sill <= 0 or scale <= 0:
        raise ValueError('Invalid covariance parameters')

    def cov(a, b):
        aa=np.radians(np.asarray(a,dtype=float).reshape(-1,2))
        bb=np.radians(np.asarray(b,dtype=float).reshape(-1,2))
        delta=aa[:,None,:]-bb[None,:,:]
        h=np.sin(delta[:,:,0]/2)**2+np.cos(aa[:,None,0])*np.cos(bb[None,:,0])*np.sin(delta[:,:,1]/2)**2
        distance=2*6371*np.arcsin(np.sqrt(np.clip(h,0,1)))
        return sill*np.exp(-distance/scale)
    k = cov(observed, observed) + np.eye(len(observed)) * (nugget + max(sill * 1e-8, 1e-8))
    gc = cov(grid, candidates)
    cc = np.full(len(candidates), sill + nugget)
    if observed:
        oc = cov(observed, candidates)
        solved = np.linalg.solve(k, oc)
        gc = gc - cov(grid, observed) @ solved
        cc -= np.sum(oc * solved, axis=0)
    return np.mean(gc**2 / np.maximum(cc, 1e-8), axis=0)


def grid_points(spacing_m=1000):
    geography.refresh()
    minx, miny, maxx, maxy = geography.admin.bounds
    result = []
    for x in np.arange(minx + spacing_m / 2, maxx, spacing_m):
        for y in np.arange(miny + spacing_m / 2, maxy, spacing_m):
            p = Point(x, y)
            if geography.admin.covers(p) and geography.land is not None and geography.land.covers(p) and not geography.nearby('water', p, 0):
                lon, lat = TO_WGS84(x, y)
                result.append((lat, lon))
    return result


def build_plan(service):
    geography.refresh()
    status = geography.status()
    if geography.land is None or any(not geography.layers[k] for k in ('water', 'restricted', 'public_sites', 'receptors', 'emissions')):
        return dict(status='blocked_missing_geographic_evidence', geography=status, sensor_candidates=[], elevated_areas=[], reason='Full coastline partition and required snapshots must pass before generating location recommendations.')
    grid = grid_points()
    if not grid:
        return dict(status='blocked_empty_land_grid', sensor_candidates=[], elevated_areas=[])
    service.artifact()
    data = service.refresh()
    params = service.bundle['spatial']['variograms'].get('pm25')
    candidates = []
    for geometry, props in geography.layers['public_sites']:
        point = geometry.representative_point()
        lon, lat = TO_WGS84(point.x, point.y)
        screen = geography.point(lat, lon)
        if screen['installation_status'] == 'excluded':
            continue
        nearest = screen['nearest_existing'][0] if screen['nearest_existing'] else None
        if nearest and nearest['distance_m'] < 750:
            continue
        candidates.append(dict(latitude=lat, longitude=lon, name=props.get(
            'name', props['osm_key']), osm_key=props['osm_key'], screening=screen))
    # Collocated public-site polygons are not multiple independent opportunities.
    unique = []
    for item in sorted(candidates, key=lambda r: r['osm_key']):
        if not any(km((item['latitude'], item['longitude']), (r['latitude'], r['longitude'])) < 0.15 for r in unique):
            unique.append(item)
    observed = [data.coords[s]
                for s in data.spatial if np.isfinite(data.latest(s, 'pm25', data.origin)[0])]
    if params is not None and len(observed) >= 3 and unique:
        gains = conditional_gain(
            grid, observed, [(r['latitude'], r['longitude']) for r in unique], params)
        for row, gain in zip(unique, gains):
            screen=row['screening']
            nearest=screen['nearest_existing'][0] if screen['nearest_existing'] else None
            distance=nearest['distance_m']/1000 if nearest else None
            reason=(f"The nearest mapped existing monitor is {distance:.2f} km away. " if distance is not None else 'No existing monitor location could be established. ')
            reason+=f"There are {screen['receptors_1km']} mapped sensitive-receptor features within 1 km; points and polygons can overlap, so this is not a unique facility count. The location is ranked by expected reduction in spatial uncertainty, not by a promised accuracy percentage. Planned-site checks, ownership and an airflow survey are still required."
            row.update(expected_mean_variance_reduction=float(gain), variance_unit='(ug/m3)^2', action='survey_candidate',reason=reason,physical_gain_verified=False,active_pm25_donors=len(observed),ranking_validated=False)
    else:
        for row in unique:
            row.update(expected_mean_variance_reduction=None, action='survey_candidate',
                       reason='Insufficient fresh monitors or covariance model; no numerical accuracy gain asserted.', physical_gain_verified=False)
    # Greedy selection conditions each later gain on earlier selections, avoiding
    # 25 independently ranked but redundant nearby sites. This improves spatial
    # diversity under the covariance assumption; it does not validate accuracy.
    selected=[]
    remaining=list(unique)
    if params is not None and len(observed)>=3:
        for _ in range(min(25,len(remaining))):
            gains=conditional_gain(grid,observed+[(r['latitude'],r['longitude']) for r in selected],
                                   [(r['latitude'],r['longitude']) for r in remaining],params)
            index=int(np.argmax(gains))
            item=remaining.pop(index)
            item['conditional_gain_after_previous_selections']=float(gains[index])
            item['survey_order']=len(selected)+1
            item['ranking_method']='sequential_conditional_variance_screening'
            selected.append(item)
    else:
        selected=unique[:25]
    unique=selected
    separation=[min(km((r['latitude'],r['longitude']),(other['latitude'],other['longitude']))
                    for j,other in enumerate(unique) if i!=j) for i,r in enumerate(unique)] if len(unique)>1 else []
    diversity=dict(minimum_candidate_separation_km=min(separation) if separation else None,
                   mean_nearest_candidate_km=float(np.mean(separation)) if separation else None,
                   interpretation='Geometric spread only; this does not measure accuracy gain.')
    elevated = []
    valid = 0
    for index, (lat, lon) in enumerate(grid):
        if index % 50 == 0:
            print('Screening model grid ' + str(index) + '/' + str(len(grid)), flush=True)
        try:
            result = service.point(lat, lon, include_forecast=False, persist=False)
            current = result['current_aqi']
            aqi = current.get('aqi')
            if aqi is None:
                continue
            valid += 1
            if aqi > 200:
                elevated.append(dict(latitude=lat, longitude=lon, aqi=aqi, category=current.get('category'), kind='modelled_elevated_area_screening', confirmed_hotspot=False, satellite_corroborated=False,
                                reason='Calculated rolling AQI from estimated concentration histories exceeds 200. This is a spatial screening estimate requiring measurements; it does not identify a causal source.'))
        except (KeyError, ValueError):
            continue
    return clean(dict(status='screening_only', feature_origin_utc=data.origin, grid_spacing_m=1000, land_grid_points=len(grid), points_with_usable_aqi=valid, sensor_candidates=unique[:25],candidate_diversity=diversity, elevated_areas=sorted(elevated, key=lambda r: r['aqi'], reverse=True)[:100], registry_review_required=True, ranking_validated=False, ranking_method='sequential_conditional_variance_screening', existing_site_priority=[dict(station_id=r['station_id'], action='verify_existing_site', reason=r['coordinate_status']) for r in geography.monitors if r['latitude'] is None or r['longitude'] is None], policy='Sequential covariance-based survey screening, not proven optimal placement or legal installation approval. Later gains condition on earlier selections to reduce redundant placements. 750m separation and 150m deduplication are planning heuristics, not CPCB rules. No new site is approved before planned/offline registry and field checks.'))
