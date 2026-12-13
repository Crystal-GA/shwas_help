"""Source-backed map overlays, independent of saved model planning runs."""

from datetime import datetime, timezone
from shapely.geometry import Point
from app.database.connection import connect
from app.expanded import clean
from app.services.spatial_evidence import geography, transform, TO_METRES, TO_WGS84


def sensor_candidates():
    geography.refresh()
    sites = []
    monitors = [transform(TO_METRES, Point(m['longitude'], m['latitude']))
                for m in geography.monitors if m.get('longitude') is not None and m.get('latitude') is not None]
    for geometry, props in geography.layers['public_sites']:
        point = geometry.representative_point()
        if not geography.admin.covers(point) or (geography.land is not None and not geography.land.covers(point)):
            continue
        lon, lat = TO_WGS84(point.x, point.y)
        nearest = min((point.distance(m) for m in monitors), default=None)
        if nearest is not None and nearest < 750:
            continue
        sites.append(dict(latitude=float(lat), longitude=float(lon),
                          name=props.get('name') or {'park':'Public park','school':'Public school','townhall':'Town hall'}.get(props.get('leisure') or props.get('amenity'),'Public site'),
                          osm_key=props.get('osm_key'),
                          nearest_monitor_m=nearest, ranking_validated=False,
                          reason='Mapped public site in a monitoring coverage gap. Verify permission, access and airflow during the field survey.'))
    selected = []
    for site in sorted(sites, key=lambda s: (-(s['nearest_monitor_m'] or 0), s['name'])):
        point = transform(TO_METRES, Point(site['longitude'], site['latitude']))
        if any(point.distance(p) < 500 for _, p in selected):
            continue
        screen = geography.point(site['latitude'], site['longitude'])
        if not screen['ward'] or screen['installation_status'] == 'excluded':
            continue
        site['screening'] = screen
        selected.append((site, point))
        if len(selected) == 25:
            break
    snapshot = next((s for s in geography.snapshots if s['layer_name'] == 'public_sites'), None)
    return clean(dict(sites=[dict(s, survey_order=i+1) for i, (s, _) in enumerate(selected)],
                      source='OpenStreetMap contributors', source_time_utc=snapshot['source_retrieved_at_utc'] if snapshot else None,
                      method='Mapped public sites ordered by distance from existing monitors; 500 m candidate separation.',
                      status='ready', installation_approved=False))


def waste_checks():
    geography.refresh()
    sites = []
    layer = 'waste_sites' if geography.layers.get('waste_sites') else 'emissions'
    snapshot = next((s for s in geography.snapshots if s['layer_name'] == layer), None)
    for geometry, props in geography.layers[layer]:
        if props.get('landuse') != 'landfill':
            continue
        point = geometry.representative_point()
        if not geography.admin.covers(point):
            continue
        lon, lat = TO_WGS84(point.x, point.y)
        sites.append(dict(id=props.get('osm_key'), name=props.get('name') or 'Mapped waste site',
                          lat=float(lat), lon=float(lon), kind='mapped_waste_site',
                          source='OpenStreetMap contributors', observed_at_utc=snapshot['source_retrieved_at_utc'] if snapshot else None,
                          confirmed_incident=False, description='Waste-site inspection location. A mapped waste site does not establish burning.'))
    with connect() as db:
        with db.cursor() as c:
            c.execute('SELECT satellite,acquired_at_utc,latitude,longitude,frp_mw,confidence,source_document_id FROM thermal_observations WHERE acquired_at_utc<=UTC_TIMESTAMP() AND acquired_at_utc>=DATE_SUB(UTC_TIMESTAMP(),INTERVAL 5 DAY) ORDER BY acquired_at_utc DESC LIMIT 500')
            rows = c.fetchall()
    for row in rows:
        point = transform(TO_METRES, Point(row['longitude'], row['latitude']))
        if not geography.admin.covers(point):
            continue
        sites.append(dict(id=f"{row['satellite']}:{row['acquired_at_utc']}:{row['latitude']}:{row['longitude']}",
                          name='Satellite heat detection', lat=row['latitude'], lon=row['longitude'],
                          kind='thermal_observation', source=f"NASA FIRMS / {row['satellite']}",
                          observed_at_utc=row['acquired_at_utc'], frp_mw=row['frp_mw'], confidence=row['confidence'],
                          confirmed_incident=False, description='Satellite heat detection for inspection. Burning material and cause require field confirmation.'))
    return clean(dict(sites=sites, status='ready', checked_at_utc=datetime.now(timezone.utc)))
