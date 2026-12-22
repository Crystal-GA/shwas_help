"""Source-backed map overlays, independent of saved model planning runs."""

import json
from pathlib import Path
from collections import Counter
from datetime import datetime, timezone
from shapely.geometry import Point
from shapely.geometry import shape
from shapely import make_valid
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
                          ward=next((code for code, boundary in geography.wards if boundary.covers(point)), None),
                          name=props.get('name') or {'park':'Public park','school':'Public school','townhall':'Town hall'}.get(props.get('leisure') or props.get('amenity'),'Public site'),
                          osm_key=props.get('osm_key'),
                          nearest_monitor_m=nearest, ranking_validated=False,
                          reason='Mapped public site in a monitoring coverage gap. Verify permission, access and airflow during the field survey.'))
    selected, counts = [], Counter()
    pending = sorted(sites, key=lambda s: (-(s['nearest_monitor_m'] or 0), s['name']))
    while pending and len(selected) < 25:
        # Round-robin wards before adding more sites in an already represented
        # ward. Keep the real source locations and the 500 m separation rule.
        index = min(range(len(pending)), key=lambda i: (counts[pending[i]['ward']], i))
        site = pending.pop(index)
        point = transform(TO_METRES, Point(site['longitude'], site['latitude']))
        if any(point.distance(p) < 500 for _, p in selected):
            continue
        screen = geography.point(site['latitude'], site['longitude'])
        if not screen['ward'] or screen['installation_status'] == 'excluded':
            continue
        site['screening'] = screen
        selected.append((site, point))
        counts[site['ward']] += 1
    snapshot = next((s for s in geography.snapshots if s['layer_name'] == 'public_sites'), None)
    return clean(dict(sites=[dict(s, survey_order=i+1) for i, (s, _) in enumerate(selected)],
                      source='OpenStreetMap contributors', source_time_utc=snapshot['source_retrieved_at_utc'] if snapshot else None,
                      method='Mapped public sites selected across available wards, then by monitor coverage gap; 500 m candidate separation. Missing source coverage is not filled with invented sites.',
                      represented_wards=sorted({s['screening']['ward'] for s, _ in selected}),
                      status='ready', installation_approved=False))


def waste_geometry():
    """Read only the needed waste features, not every road/coast/receptor layer."""
    from app.services.map_data import boundary_features
    boundaries=[make_valid(shape(f['geometry'])) for f in boundary_features(Path(__file__).resolve().parents[2])]
    sites = []
    with connect() as db:
        with db.cursor() as c:
            c.execute("SELECT s.id,s.layer_name,s.feature_count,d.retrieved_at_utc source_retrieved_at_utc FROM geo_snapshots s JOIN (SELECT layer_name,MAX(id) id FROM geo_snapshots WHERE layer_name IN ('waste_sites','emissions') GROUP BY layer_name) x ON x.id=s.id JOIN source_documents d ON d.id=s.source_document_id")
            snapshots=c.fetchall()
            snapshot=next((s for s in snapshots if s['layer_name']=='waste_sites' and s['feature_count']>0),next((s for s in snapshots if s['layer_name']=='emissions'),None))
            rows=[]
            if snapshot:
                c.execute("SELECT feature_key,geometry_json,properties_json FROM geo_features WHERE snapshot_id=%s AND JSON_UNQUOTE(JSON_EXTRACT(properties_json,'$.landuse'))='landfill'",(snapshot['id'],))
                rows=c.fetchall()
    for row in rows:
        props=json.loads(row['properties_json']) if isinstance(row['properties_json'],str) else row['properties_json']
        geometry=shape(json.loads(row['geometry_json']) if isinstance(row['geometry_json'],str) else row['geometry_json'])
        point=make_valid(geometry).representative_point()
        if not any(boundary.covers(point) for boundary in boundaries):continue
        lon,lat=point.x,point.y
        sites.append(dict(id=props.get('osm_key') or row['feature_key'], name=props.get('name') or 'Mapped waste site',
                          lat=float(lat), lon=float(lon), kind='mapped_waste_site',
                          source='OpenStreetMap contributors', observed_at_utc=snapshot['source_retrieved_at_utc'] if snapshot else None,
                          confirmed_incident=False, description='Waste-site inspection location. A mapped waste site does not establish burning.'))
    return sites,boundaries


def waste_checks():
    sites,boundaries=waste_geometry()
    with connect() as db:
        with db.cursor() as c:
            c.execute('SELECT satellite,acquired_at_utc,latitude,longitude,frp_mw,confidence,source_document_id FROM thermal_observations WHERE acquired_at_utc<=UTC_TIMESTAMP() AND acquired_at_utc>=DATE_SUB(UTC_TIMESTAMP(),INTERVAL 5 DAY) ORDER BY acquired_at_utc DESC LIMIT 500')
            rows = c.fetchall()
            c.execute("SELECT completed_at_utc,report FROM spatial_evidence_audits WHERE kind='thermal_collection' ORDER BY id DESC LIMIT 1")
            audit = c.fetchone()
    for row in rows:
        point = Point(row['longitude'], row['latitude'])
        if not any(boundary.covers(point) for boundary in boundaries):
            continue
        sites.append(dict(id=f"{row['satellite']}:{row['acquired_at_utc']}:{row['latitude']}:{row['longitude']}",
                          name='Satellite heat detection', lat=row['latitude'], lon=row['longitude'],
                          kind='thermal_observation', source=f"NASA FIRMS / {row['satellite']}",
                          observed_at_utc=row['acquired_at_utc'], frp_mw=row['frp_mw'], confidence=row['confidence'],
                          confirmed_incident=False, description='Satellite heat detection for inspection. Burning material and cause require field confirmation.'))
    audit = audit if isinstance(audit, dict) else None
    report = json.loads(audit['report']) if audit and isinstance(audit['report'], str) else (audit or {}).get('report', {})
    feeds = report.get('feeds', []) if isinstance(report, dict) else []
    return clean(dict(sites=sites, status='ready', checked_at_utc=datetime.now(timezone.utc),
                      thermal_collection={'last_attempt_utc': audit['completed_at_utc'] if audit else None,
                                          'feeds': feeds, 'status': 'available' if feeds and all(f.get('status') == 'stored' for f in feeds) else 'unavailable_or_partial'},
                      policy='Mapped waste locations and satellite heat detections are inspection evidence, not confirmed burning. No detection does not establish no fire.'))
