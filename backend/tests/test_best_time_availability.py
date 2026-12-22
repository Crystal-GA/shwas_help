"""Activity forecasts recover from sparse nearby monitors without inventing data."""
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import best_time


class BestTimeAvailabilityTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime.now(timezone.utc)
        self.target = self.now.replace(minute=0, second=0, microsecond=0) + timedelta(hours=2)
        self.chart = [{'target_time_utc': self.target + timedelta(hours=h), 'aqi': {'aqi': 80+h}}
                      for h in range(24)]
        self.station = dict(id=1, name='Reporting station', latitude=19.08, longitude=72.88,
                            coordinates_verified=True,
                            display_aqi={'kind':'current', 'as_of_utc':self.now.isoformat()})
        cache = patch.object(best_time, '_cache', {})
        cache.start()
        self.addCleanup(cache.stop)

    def client(self, service, stations, ward_of=None):
        app = FastAPI()
        app.include_router(best_time.build_router(
            service, lambda code:(19.08,72.88,'Test area'), lambda:stations,
            ward_of or (lambda lat,lon:'L')))
        return TestClient(app)

    def test_fourth_monitor_can_supply_forecast_when_first_three_have_no_qualified_hours(self):
        rows = [{**self.station,'id':i,'latitude':19.08+i/1000} for i in range(1,5)]
        service = Mock()
        service.station.side_effect = lambda sid:{'chart':self.chart if sid==4 else []}
        response = self.client(service,rows).get('/api/v2/best-time?ward=L')
        self.assertEqual(response.status_code,200,response.text)
        data = response.json()
        self.assertEqual(data['status'],'available')
        self.assertEqual(data['place']['reference_station']['id'],4)
        self.assertGreater(data['hours_covered'],0)
        self.assertEqual([c.args[0] for c in service.station.call_args_list],[1,2,3,4])
        service.point.assert_not_called()

    def test_current_rolling_aqi_does_not_qualify_stale_raw_forecast_inputs(self):
        readings = {p:{'value':20,'observed_at_utc':self.now.isoformat()} for p in ('pm25','no2','o3')}
        fresh = {**self.station,'current_pollutants':readings}
        old = {p:{**r,'observed_at_utc':(self.now-timedelta(hours=4)).isoformat(),'age_hours':0}
               for p,r in readings.items()}
        rows = [fresh,{**fresh,'id':2,'current_pollutants':old},
                {**fresh,'id':3,'current_pollutants':{'no2':readings['no2'],'o3':readings['o3']}},
                {**fresh,'id':4,'current_pollutants':{p:{**r,'value':float('nan')} for p,r in readings.items()}},
                {**fresh,'id':5,'latitude':19.3}]
        candidates = best_time.nearby_stations(rows,19.08,72.88,now=self.now)
        self.assertEqual([s['id'] for s,d in candidates],[1])

    def test_local_qualified_monitor_is_preferred_over_a_closer_adjacent_ward(self):
        rows = [self.station,{**self.station,'id':2,'latitude':19.09}]
        candidates = best_time.nearby_stations(rows,19.08,72.88,'L',
                        lambda lat,lon:'L' if lat>19.08 else 'M/W',now=self.now)
        self.assertEqual([s['id'] for s,d in candidates],[2,1])

    def test_missing_forecasts_are_a_truthful_recoverable_state_not_server_failure(self):
        service = Mock()
        service.station.return_value = {'chart':[]}
        client = self.client(service,[self.station])
        response = client.get('/api/v2/best-time?ward=L')
        self.assertEqual(response.status_code,200,response.text)
        data = response.json()
        self.assertEqual(data['status'],'unavailable')
        self.assertEqual(data['timeline'],[])
        self.assertTrue(all(a['best'] is None for a in data['activities'].values()))
        # Source recovery must not wait ten minutes for a cached empty chart.
        service.station.return_value = {'chart':self.chart}
        recovered = client.get('/api/v2/best-time?ward=L').json()
        self.assertEqual(recovered['status'],'available')
        self.assertEqual(service.station.call_count,2)

    def test_cached_success_is_reused_but_missing_components_are_retried(self):
        producer = Mock(side_effect=[{'chart':[{'aqi':None}]},{'chart':self.chart}])
        best_time._cached('station',producer)
        success = best_time._cached('station',producer)
        self.assertIs(best_time._cached('station',producer),success)
        self.assertEqual(producer.call_count,2)

    def test_outside_mumbai_coordinates_remain_rejected_without_running_inference(self):
        service = Mock()
        response = self.client(service,[self.station]).get(
            '/api/v2/best-time?latitude=19.9719&longitude=73.8028')
        self.assertEqual(response.status_code,422)
        service.station.assert_not_called()
        service.point.assert_not_called()

    def test_real_infrastructure_failure_remains_retryable_server_error(self):
        service = Mock()
        service.station.side_effect = RuntimeError('database unavailable')
        response = self.client(service,[self.station]).get('/api/v2/best-time?ward=L')
        self.assertEqual(response.status_code,503)


if __name__ == '__main__':
    unittest.main()
