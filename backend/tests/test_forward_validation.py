import sys
import unittest
from pathlib import Path
from datetime import datetime, timedelta

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.services.forward_validation import registrations, score, summarize_scores, input_readiness
from app.expanded import Data, WEATHER_NAMES


class ForwardValidationTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 11, 30, 10)

    def test_pooled_metrics_use_case_counts_and_separate_interval_denominator(self):
        values = [dict(error=2.,covered=True,width=10.),dict(error=-4.,covered=False,width=20.),dict(error=0.,covered=None,width=None)]
        result = summarize_scores(values)
        self.assertEqual(result['n'],3)
        self.assertEqual(result['mae'],2.)
        self.assertAlmostEqual(result['rmse'],(20/3)**0.5)
        self.assertEqual(result['interval_n'],2)
        self.assertEqual(result['empirical_coverage90'],0.5)
        self.assertEqual(result['mean_interval_width90'],15.)

    def test_readiness_preserves_missing_history_and_counts_complete_weather(self):
        station = dict(station_id=1,name='Test station',latitude=19.,longitude=72.9)
        data = Data([station],[],[])
        data.captured_at = self.now
        data.origin = self.now-timedelta(minutes=30)
        data.weather_vector = lambda *a,**k: [1.]*len(WEATHER_NAMES)
        result = input_readiness(data)
        self.assertEqual(result['stations_with_complete_24h_weather'],1)
        row = result['stations'][0]
        self.assertIsNone(row['pollutants']['pm25']['latest_usable_at_utc'])
        self.assertEqual(row['pollutants']['pm25']['missing_usable_hours_last72'],72)
        data.weather_vector = lambda *a,**k: [float('nan')]+[1.]*(len(WEATHER_NAMES)-1)
        result = input_readiness(data)
        self.assertEqual(result['stations_with_complete_24h_weather'],0)
        self.assertEqual(result['stations'][0]['weather']['complete_target_hours'],0)

    def response(self):
        return {'station_id':1, 'issued_at_utc':self.now-timedelta(minutes=1),
                'input_captured_at_utc':self.now-timedelta(minutes=2),
                'chart':[{'horizon_hours':1, 'target_time_utc':self.now+timedelta(hours=1),
                          'pollutants':{'pm25':{'value':40.,'unit':'ug/m3','model':'tree_core','interval90':{'lower':20.,'upper':60.}}}}]}

    def test_only_future_registered_targets(self):
        response = self.response()
        self.assertEqual(len(registrations(response, self.now)), 1)
        self.assertEqual(registrations(response, self.now+timedelta(hours=1)), [])

    def test_future_input_and_wrong_units_are_rejected(self):
        response = self.response()
        response['input_captured_at_utc'] = self.now
        self.assertEqual(registrations(response, self.now), [])
        response = self.response()
        response['chart'][0]['pollutants']['pm25']['unit'] = 'ppm'
        self.assertEqual(registrations(response, self.now), [])

    def test_point_can_be_registered_without_inventing_an_interval(self):
        response = self.response()
        response['chart'][0]['pollutants']['pm25']['interval90'] = None
        row = registrations(response, self.now)[0]
        self.assertEqual(row[-2:], (None, None))

    def test_scoring_requires_exact_hour_station_pollutant_and_unit(self):
        prediction = dict(station_id=1,parameter_name='pm25',unit='ug/m3',target_time_utc=self.now,point_estimate=40.,lower90=20.,upper90=60.)
        truth = dict(station_id=1,parameter_name='pm25',selected_unit='ug/m3',interval_end_utc=self.now,selected_value=45.)
        result = score(prediction, truth)
        self.assertEqual(result['error'], -5.)
        self.assertTrue(result['covered'])
        self.assertEqual(result['width'], 40.)
        for key, bad in [('station_id',2),('parameter_name','pm10'),('selected_unit','ppm'),('interval_end_utc',self.now-timedelta(hours=1)),('selected_value',None)]:
            with self.subTest(key=key):
                self.assertIsNone(score(prediction, {**truth, key:bad}))

    def test_missing_truth_and_interval_are_not_zero(self):
        prediction = dict(station_id=1,parameter_name='pm25',unit='ug/m3',target_time_utc=self.now,point_estimate=0.,lower90=None,upper90=None)
        truth = dict(station_id=1,parameter_name='pm25',selected_unit='ug/m3',interval_end_utc=self.now,selected_value=0.)
        self.assertIsNone(score(prediction, None))
        self.assertIsNone(score(prediction, truth)['covered'])
        self.assertEqual(score(prediction, truth)['error'], 0.)
