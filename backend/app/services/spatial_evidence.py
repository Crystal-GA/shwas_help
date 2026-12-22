"""Local, source-labelled geography. Screening is never field siting approval."""

import json
import math
import threading
import time
from pathlib import Path

import numpy as np
from shapely import make_valid, transform as shapely_transform, STRtree, prepare
from shapely.geometry import Point, LineString, Polygon, box, mapping, shape
from shapely.ops import polygonize, unary_union

from app.database.connection import connect

BACKEND = Path(__file__).resolve().parents[2]
BBOX = (72.75, 18.85, 73.02, 19.32)
RADIUS = 6371008.8
REFERENCE_LATITUDE = math.radians(19.1)


def TO_METRES(lon, lat):
    # Local equirectangular screening projection. Distances are checked against
    # haversine over BBOX in tests; this is not cadastral/survey geometry.
    return (RADIUS * np.radians(lon - 72.9) * math.cos(REFERENCE_LATITUDE), RADIUS * np.radians(lat - 19.1))


def TO_WGS84(x, y):
    return (72.9 + np.degrees(x / (RADIUS * math.cos(REFERENCE_LATITUDE))), 19.1 + np.degrees(y / RADIUS))


def transform(function, geometry):
    return shapely_transform(geometry, function, interleaved=False)


LAYERS = ('water', 'coastline', 'restricted', 'receptors', 'public_sites', 'emissions', 'roads', 'waste_sites')
FEATURE_NAMES = ('nearest_water_km', 'nearest_industry_km', 'nearest_landfill_km', 'nearest_major_road_km',
                 'major_road_km_per_km2', 'schools_1km', 'health_facilities_1km', 'transit_hubs_1km')


def initialize():
    with connect() as db:
        with db.cursor() as cursor:
            for statement in (BACKEND / 'sql/014_spatial_evidence.sql').read_text().split(';'):
                if statement.strip():
                    cursor.execute(statement)
            cursor.execute("SHOW COLUMNS FROM geo_snapshots LIKE 'interpretation_version'")
            if not cursor.fetchone():
                cursor.execute(
                    "ALTER TABLE geo_snapshots ADD COLUMN interpretation_version VARCHAR(40) NOT NULL DEFAULT 'osm_geometry_v1'")
                cursor.execute(
                    'ALTER TABLE geo_snapshots DROP INDEX uq_geo_snapshot, ADD UNIQUE KEY uq_geo_snapshot(layer_name,source_document_id,interpretation_version)')
        db.commit()


def audit(kind, report):
    from app.expanded import clean
    with connect() as db:
        with db.cursor() as c:
            c.execute('INSERT INTO spatial_evidence_audits(kind,completed_at_utc,report) VALUES(%s,UTC_TIMESTAMP(3),%s)',
                      (kind, json.dumps(clean(report), allow_nan=False)))
        db.commit()


def coordinates(items):
    result = [(p['lon'], p['lat']) for p in items]
    if any(not math.isfinite(x) or not math.isfinite(y) or not -180 <= x <= 180 or not -90 <= y <= 90 for x, y in result):
        raise ValueError('Invalid geographic coordinate')
    return result


def osm_geometry(element):
    """Assemble complete ways/multipolygons; never use relation centres as masks."""
    if element['type'] == 'node':
        return Point(coordinates([element])[0])
    if element['type'] == 'way':
        points = coordinates(element.get('geometry', []))
        if len(points) < 2:
            raise ValueError('Missing way geometry')
        tags = element.get('tags', {})
        linear = tags.get('natural') == 'coastline' or (any(k in tags for k in (
            'highway', 'railway', 'aeroway')) and tags.get('area') != 'yes' and not tags.get('landuse'))
        return Polygon(points) if len(points) >= 4 and points[0] == points[-1] and not linear else LineString(points)
    if element.get('tags', {}).get('type') not in ('multipolygon', 'boundary'):
        raise ValueError('Unsupported relation geometry')
    outer, inner = [], []
    for member in element.get('members', []):
        if member.get('type') != 'way' or member.get('role', '') not in ('', 'outer', 'inner'):
            continue
        points = coordinates(member.get('geometry', []))
        if len(points) < 2:
            raise ValueError('Incomplete multipolygon member')
        (inner if member.get('role') == 'inner' else outer).append(LineString(points))

    def rings(lines):
        if not lines:
            return Polygon()
        union = unary_union(lines)
        polygons = list(polygonize(union))
        if not polygons or union.difference(unary_union([p.boundary for p in polygons])).length > 1e-8:
            raise ValueError('Unclosed multipolygon')
        return unary_union(polygons)
    return rings(outer).difference(rings(inner))


def coast_land(lines):
    """OSM coastline direction: land left. Reject gaps rather than joining guesses."""
    extent = transform(TO_METRES, box(*BBOX))
    segments = []
    for line in lines:
        clipped = line.intersection(extent)
        parts = [clipped] if clipped.geom_type == 'LineString' else getattr(clipped, 'geoms', [])
        segments.extend(p for p in parts if p.geom_type == 'LineString' and p.length > 1)
    if not segments:
        return None
    network = unary_union([extent.boundary, *segments])
    pieces = list(polygonize(network))
    # Any loose segment means the coastline partition is incomplete.
    boundaries = unary_union([p.boundary for p in pieces])
    if any(s.difference(boundaries).length > 1 for s in segments):
        return None
    side_points = []
    for s in segments:
        left = s.offset_curve(2)
        right = s.offset_curve(-2)
        side_points.append((left.interpolate(0.5, normalized=True) if not left.is_empty else None,
                           right.interpolate(0.5, normalized=True) if not right.is_empty else None))
    land = []
    for polygon in pieces:
        left = right = False
        for lp, rp in side_points:
            if lp is not None and polygon.contains(lp):
                left = True
            if rp is not None and polygon.contains(rp):
                right = True
        if left and right:
            return None
        if left:
            land.append(polygon)
    return unary_union(land) if land else None


class Geography:
    def __init__(self):
        self.lock = threading.RLock()
        self.loaded_at = 0

    def refresh(self):
        with self.lock:
            if time.monotonic() - self.loaded_at < 60:
                return self
            path = BACKEND.parent / 'frontend/public/data/BMC_Wards.geojson'
            with connect() as db:
                with db.cursor() as c:
                    c.execute('SELECT s.*,d.retrieved_at_utc source_retrieved_at_utc FROM geo_snapshots s JOIN (SELECT layer_name,MAX(id) id FROM geo_snapshots GROUP BY layer_name) x ON x.id=s.id JOIN source_documents d ON d.id=s.source_document_id')
                    snapshots = c.fetchall()
                    c.execute('SELECT s.*,r.source_status,r.coordinate_status,r.training_truth_eligible,r.spatial_truth_eligible FROM mumbai_station_catalog s LEFT JOIN station_data_reviews r ON r.station_id=s.station_id')
                    monitors = c.fetchall()
                    c.execute('SELECT * FROM monitor_plans ORDER BY plan_key')
                    plans = c.fetchall()
            version = (path.stat().st_mtime_ns, tuple(sorted((s['layer_name'], s['id']) for s in snapshots)))
            if getattr(self, '_geometry_version', None) == version:
                self.snapshots, self.monitors, self.plans = snapshots, monitors, plans
                self.loaded_at = time.monotonic()
                return self
            self.wards = [(f['properties']['name'], transform(TO_METRES, make_valid(
                shape(f['geometry'])))) for f in json.loads(path.read_text())['features']]
            self.admin = unary_union([g for _, g in self.wards])
            self.layers = {k: [] for k in LAYERS}
            with connect() as db:
                with db.cursor() as c:
                    self.snapshots = snapshots
                    for snapshot in self.snapshots:
                        c.execute('SELECT * FROM geo_features WHERE snapshot_id=%s',
                                  (snapshot['id'],))
                        for row in c.fetchall():
                            self.layers[snapshot['layer_name']].append(
                                (transform(TO_METRES, shape(json.loads(row['geometry_json']))), json.loads(row['properties_json'])))
                    self.monitors = monitors
                    self.plans = plans
            self.land = coast_land([g for g, _ in self.layers['coastline']])
            self.indexes = {name: STRtree([g for g, _ in items])
                            for name, items in self.layers.items()}
            prepare(self.admin)
            if self.land is not None:
                prepare(self.land)
            self.loaded_at = time.monotonic()
            self._geometry_version = version
            return self

    def nearby(self, layer, point, distance):
        items = self.layers[layer]
        tree = getattr(self, 'indexes', {}).get(layer)
        if tree is None or len(tree.geometries) != len(items):
            tree = STRtree([g for g, _ in items])
        return [items[int(i)] for i in tree.query(point, predicate='dwithin', distance=distance)]

    def nearest_distance(self, layer, point):
        items = self.layers[layer]
        if not items:
            return None
        tree = getattr(self, 'indexes', {}).get(layer)
        if tree is None or len(tree.geometries) != len(items):
            tree = STRtree([g for g, _ in items])
        return point.distance(items[int(tree.nearest(point))][0])

    def status(self):
        self.refresh()
        return dict(layers=[dict(layer=s['layer_name'], snapshot_id=s['id'], source_document_id=s['source_document_id'], feature_count=s['feature_count'], source_retrieved_at_utc=str(s['source_retrieved_at_utc']), interpreted_at_utc=str(s['retrieved_at_utc']), interpretation_version=s['interpretation_version'], source_time_utc=str(s['source_time_utc']) if s['source_time_utc'] else None, review=json.loads(s['review'])) for s in self.snapshots], coastline_partition_available=self.land is not None, policy='OSM screening geometry, not legal boundaries or field siting approval. No cloud-service dependency on map clicks.')

    def registry(self):
        self.refresh()
        plans = [{**p, 'evidence': json.loads(p['evidence'])} for p in self.plans]
        return dict(existing=self.monitors, planned=plans, policy='Source identity, coordinate verification and current operation are separate. Planned locations with NULL coordinates do not create artificial exclusion circles.')

    def point(self, latitude, longitude):
        self.refresh()
        if not math.isfinite(latitude) or not math.isfinite(longitude) or not -90 <= latitude <= 90 or not -180 <= longitude <= 180:
            raise ValueError('Invalid coordinates')
        point = transform(TO_METRES, Point(longitude, latitude))
        ward = next((w for w, g in self.wards if g.covers(point)), None)
        water = [p.get('name', p.get('osm_key', 'water'))
                 for g, p in self.nearby('water', point, 0) if g.covers(point)]
        sea = self.land is not None and not self.land.covers(point)
        restrictions = []
        proposed_restrictions = []
        for g, p in self.nearby('restricted', point, 500):
            mask = g
            if p.get('aeroway') in ('runway', 'taxiway') and g.geom_type.endswith('LineString'):
                try:
                    width = float(p.get('width', 45 if p['aeroway'] == 'runway' else 15))
                except (TypeError, ValueError):
                    width = 45
                mask = g.buffer(max(1, width / 2))
            if mask.covers(point):
                name = p.get('name', p.get('aeroway', p.get('landuse', 'mapped_restriction')))
                if 'proposed' in name.lower() or p.get('proposed'):
                    proposed_restrictions.append(name)
                else:
                    restrictions.append(name)
        missing = [name for name in ('water', 'coastline', 'restricted', 'receptors', 'public_sites', 'emissions') if not any(
            s['layer_name'] == name for s in self.snapshots)]
        incomplete = [s['layer_name'] for s in self.snapshots if not json.loads(
            s['review']).get('polygon_completeness_verified', False)]
        blocked = not ward or bool(water) or sea or bool(restrictions)
        candidate_status = 'excluded' if blocked else 'review_required' if missing or incomplete or proposed_restrictions or self.land is None else 'screening_passed_field_verification_required'
        distances = {}
        for name in ('water', 'emissions'):
            distances[name + '_distance_m'] = self.nearest_distance(name, point)
        near_existing = [dict(station_id=m['station_id'], name=m['name'], distance_m=point.distance(transform(TO_METRES, Point(
            m['longitude'], m['latitude'])))) for m in self.monitors if m['latitude'] is not None and m['longitude'] is not None]
        result = dict(latitude=latitude, longitude=longitude, ward=ward, water=water, sea=sea if self.land is not None else None, restrictions=restrictions, proposed_restrictions=proposed_restrictions, analysis_allowed=bool(ward) and not water and not sea, installation_status=candidate_status, missing_layers=missing, incomplete_layers=incomplete, coastline_partition_available=self.land is not None, receptors_1km=len(self.nearby('receptors', point, 1000)), nearest_existing=sorted(near_existing, key=lambda m: m['distance_m'])[:3], unlocated_existing_station_ids=[m['station_id'] for m in self.monitors if m['latitude'] is None or m['longitude'] is None], planned_location_review_required=any(p['latitude'] is None or p['longitude'] is None for p in self.plans), distances=distances, siting_checks_remaining=['ownership_permission', 'inlet_height', 'airflow_obstructions', 'road_setback', 'power_security_maintenance'], note='Forest/industrial restrictions affect installation screening, not whether pollution may be analysed there.')


        result['sources'] = [{k:s[k] for k in ('layer','snapshot_id','source_document_id','source_retrieved_at_utc','source_time_utc','interpretation_version')} for s in self.status()['layers']]
        result['explanation'] = (
            ('This point is in ward '+ward+'. ') if ward else 'This point is outside the mapped Mumbai ward boundary. '
        ) + (('Mapped water: '+', '.join(water)+'. ') if water else 'This point lies on the sea side of the mapped coast. ' if sea else '') + (
            str(result['receptors_1km'])+' mapped school, healthcare or transit features are within 1 km; overlapping features may represent the same facility. Nearby roads or industrial land indicate context, not proof of an emission source. '
        ) + ('Existing or planned monitor locations remain unresolved; verify these before proposing a new installation.' if result['unlocated_existing_station_ids'] or result['planned_location_review_required'] else 'Any installation still requires a field survey.')
        return result

    def features(self, latitude, longitude):
        self.refresh()
        point = transform(TO_METRES, Point(longitude, latitude))
        nearby = point.buffer(1000)
        industry = [g for g, p in self.layers['emissions'] if p.get('landuse') in (
            'industrial', 'port') or p.get('industrial') == 'refinery' or p.get('harbour') == 'yes']
        landfill = [g for g, p in self.layers['emissions'] if p.get('landuse') == 'landfill']
        roads = [g for g, p in self.layers['emissions'] if p.get(
            'highway') and g.geom_type in ('LineString', 'MultiLineString')]

        def nearest(items): return min(
            (point.distance(g) / 1000 for g in items), default=float('nan'))
        receptors = self.layers['receptors']
        return [nearest([g for g, _ in self.layers['water']]), nearest(industry), nearest(landfill), nearest(roads), sum(g.intersection(nearby).length / 1000 for g in roads if g.intersects(nearby)) / (nearby.area / 1e6), sum(g.distance(point) <= 1000 and p.get('amenity') in ('school', 'college', 'kindergarten') for g, p in receptors), sum(g.distance(point) <= 1000 and (p.get('amenity') in ('hospital', 'clinic') or p.get('healthcare') in ('hospital', 'clinic', 'centre')) for g, p in receptors), sum(g.distance(point) <= 1000 and (p.get('railway') == 'station' or p.get('amenity') == 'bus_station') for g, p in receptors)]


geography = Geography()
