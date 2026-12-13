import sys
import unittest
from pathlib import Path
from datetime import datetime

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.expanded import POLS, HOUR, rolling_aqi
from app.services.prediction_ranges import attach_aqi_ranges


class PredictionRangeTests(unittest.TestCase):
    def fixture(self):
        origin = datetime(2026, 11, 30, 0, 30)
        history = {p: {origin - i * HOUR: 20 if p != 'co' else .5 for i in range(24)} for p in POLS}
        path = [{p: 30 if p != 'co' else .8 for p in POLS} for _ in range(24)]
        aqis = rolling_aqi(history, path, origin)
        chart = [{'aqi': aqi, 'pollutants': {p: {'value': v, 'interval90': {'lower': v * .8, 'upper': v * 1.2}} for p, v in row.items()}} for row, aqi in zip(path, aqis)]
        return chart, history, origin

    def test_envelope_brackets_point_without_claiming_joint_coverage(self):
        chart, history, origin = self.fixture()
        attach_aqi_ranges(chart, history, origin)
        for row in chart:
            interval = row['aqi_range']
            self.assertIsNotNone(interval)
            self.assertLessEqual(interval['lower'], row['aqi']['aqi'])
            self.assertGreaterEqual(interval['upper'], row['aqi']['aqi'])
            self.assertIsNone(interval['nominal_coverage'])
            self.assertFalse(interval['coverage_guaranteed'])

    def test_unavailable_pollutant_range_suppresses_later_envelopes(self):
        chart, history, origin = self.fixture()
        chart[2]['pollutants']['pm25']['interval90'] = None
        attach_aqi_ranges(chart, history, origin)
        self.assertIsNotNone(chart[1]['aqi_range'])
        self.assertTrue(all(r['aqi_range'] is None for r in chart[2:]))

    def test_missing_aqi_or_reversed_bounds_never_get_a_range(self):
        chart, history, origin = self.fixture()
        chart[0]['aqi']['aqi'] = None
        chart[1]['pollutants']['co']['interval90'] = {'lower': 2, 'upper': 1}
        attach_aqi_ranges(chart, history, origin)
        self.assertTrue(all(r['aqi_range'] is None for r in chart))

    def test_point_style_forecast_without_joint_intervals_stays_unavailable(self):
        chart, history, origin = self.fixture()
        for row in chart:
            for r in row['pollutants'].values():
                r['interval90'] = None
        attach_aqi_ranges(chart, history, origin)
        self.assertTrue(all(r['aqi_range'] is None for r in chart))
