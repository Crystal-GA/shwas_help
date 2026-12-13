"""Geometry, missing-source and planning-math safety checks."""

from shapely.geometry import LineString, Point, box
import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.expanded import km
from app.services.spatial_evidence import osm_geometry, coast_land, TO_METRES, TO_WGS84, Geography, BBOX, transform


class SpatialEvidenceTests(unittest.TestCase):
    def test_variance_gain_declines_near_existing_monitor(self):
        from app.services.monitoring_plan import conditional_gain
        grid = [(19.1, 72.9)]
        candidates = [(19.1, 72.9), (19.1, 72.95)]
        gains = conditional_gain(grid, [], candidates, (1, 100, 3))
        self.assertGreater(gains[0], gains[1])
        anchored = conditional_gain(grid, [(19.1, 72.9)], candidates, (1, 100, 3))
        self.assertLess(anchored[0], gains[0])
        self.assertTrue(all(v >= 0 for v in anchored))

    def test_projection_roundtrip_and_screening_distance(self):
        for a, b in [((19., 72.8), (19.2, 72.95)), ((18.87, 72.76), (19.3, 73.0)), ((19.1, 72.89), (19.1, 72.90))]:
            x, y = TO_METRES(a[1], a[0])
            lon, lat = TO_WGS84(x, y)
            self.assertAlmostEqual(lat, a[0], places=10)
            self.assertAlmostEqual(lon, a[1], places=10)
            distance = Point(x, y).distance(Point(*TO_METRES(b[1], b[0]))) / 1000
            self.assertLess(abs(distance / km(a, b) - 1), 0.002)

    def test_multipolygon_hole_is_preserved(self):
        def member(role, points):
            return dict(type='way', role=role, geometry=[dict(lon=x, lat=y) for x, y in points])
        obj = dict(type='relation', tags={'type': 'multipolygon'}, members=[member('outer', [
                   (0, 0), (4, 0), (4, 4), (0, 4), (0, 0)]), member('inner', [(1, 1), (2, 1), (2, 2), (1, 2), (1, 1)])])
        result = osm_geometry(obj)
        self.assertEqual(result.area, 15)
        self.assertFalse(result.covers(Point(1.5, 1.5)))
        obj['members'][0]['geometry'].pop()
        with self.assertRaises(ValueError):
            osm_geometry(obj)

    def test_node_is_not_replaced_with_invented_polygon(self):
        self.assertEqual(osm_geometry(dict(type='node', lon=72.9, lat=19.1)).geom_type, 'Point')
        with self.assertRaises(ValueError):
            osm_geometry(dict(type='way', geometry=[]))
        road = dict(type='way', tags={'highway': 'primary'}, geometry=[
                    dict(lon=x, lat=y) for x, y in [(0, 0), (1, 0), (1, 1), (0, 0)]])
        self.assertEqual(osm_geometry(road).geom_type, 'LineString')

    def test_coastline_direction_and_gap_guard(self):
        # South-to-north line: west is land, east is water.
        line = transform(TO_METRES, LineString([(72.9, 18.8), (72.9, 19.4)]))
        land = coast_land([line])
        self.assertTrue(land.covers(transform(TO_METRES, Point(72.85, 19.1))))
        self.assertFalse(land.covers(transform(TO_METRES, Point(72.95, 19.1))))
        broken = transform(TO_METRES, LineString([(72.9, 18.9), (72.9, 19.2)]))
        self.assertIsNone(coast_land([broken]))

    def test_missing_masks_fail_closed_for_installation(self):
        geo = Geography()
        geo.refresh = lambda: geo
        area = transform(TO_METRES, box(*BBOX))
        geo.wards = [('X', area)]
        geo.admin = area
        geo.land = None
        geo.layers = {k: [] for k in ('water', 'restricted', 'receptors', 'emissions')}
        geo.snapshots = []
        geo.monitors = []
        geo.plans = []
        result = geo.point(19.1, 72.9)
        self.assertEqual(result['installation_status'], 'review_required')
        self.assertIsNone(result['sea'])
        self.assertTrue(result['analysis_allowed'])
        geo.layers['restricted'] = [(area, {'name': 'protected forest'})]
        result = geo.point(19.1, 72.9)
        self.assertEqual(result['installation_status'], 'excluded')
        self.assertTrue(result['analysis_allowed'])


if __name__ == '__main__':
    unittest.main()
