"""Land clipping excludes polygon holes and water before model queries."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.services.geography import on_land


class SurfaceTests(unittest.TestCase):
    def test_polygon_holes_and_multipolygon(self):
        outer = [[0, 0], [4, 0], [4, 4], [0, 4], [0, 0]]
        hole = [[1, 1], [2, 1], [2, 2], [1, 2], [1, 1]]
        features = [
            {"geometry": {"type": "MultiPolygon", "coordinates": [[outer, hole]]}}
        ]
        self.assertTrue(on_land(3, 3, features))
        self.assertFalse(on_land(1.5, 1.5, features))
        self.assertFalse(on_land(5, 5, features))


if __name__ == "__main__":
    unittest.main()
