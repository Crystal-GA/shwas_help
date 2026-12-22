from datetime import datetime,timedelta,timezone
import unittest
from unittest.mock import patch
from fastapi import FastAPI
from fastapi.testclient import TestClient
from app.services.ward_brief import current_record,recorded_trend,priority,actions_for,wind_relationship,build_router

NOW=datetime(2026,12,20,6,tzinfo=timezone.utc)

class WardBriefTests(unittest.TestCase):
    def test_ward_time_comes_from_its_contributing_monitors_not_a_newer_city_record(self):
        from app.services.map_data import MapData
        from types import SimpleNamespace
        from unittest.mock import Mock
        data=MapData(SimpleNamespace(backend='.'))
        times=['2026-12-20T04:30:00Z','2026-12-20T05:30:00Z']
        rows=[{'id':i+1,'coordinates_verified':True,'longitude':72.9,'latitude':19.1,'aqi':{'status':'calculated','aqi':100+i,'issue_time_utc':t},'current_pollutants':{'pm25':{'value':25,'age_hours':1}}} for i,t in enumerate(times)]
        data.recorded_stations=Mock(return_value={'stations':rows,'input_sha256':'input','feature_origin_utc':'2026-12-20T06:30:00Z'})
        with patch('app.services.map_data.boundary_features',return_value=[{'properties':{'name':'L'}}]),patch('app.services.map_data.contains',return_value=True),patch('app.services.map_data.threading.Thread'):
            props=data.wards()['features'][0]['properties']
        self.assertEqual(props['recorded_at_utc'],times[0])
        self.assertEqual(props['observed_through_utc'],times[1])

    def test_reference_zero_is_retained_but_does_not_become_a_ward_measurement(self):
        current=current_record({'aqi':0,'basis':'nearby_station_reference','recorded_at_utc':NOW.isoformat()},NOW)
        self.assertEqual(current['aqi'],0)
        self.assertEqual(current['kind'],'reference')
        self.assertEqual(priority(current,{'label':'Steady'})['level'],'verify')

    def test_old_or_future_values_cannot_trigger_a_current_ward_intervention(self):
        for stamp in (NOW-timedelta(hours=4),NOW+timedelta(hours=1),None):
            current=current_record({'aqi':300,'basis':'reporting_station_average','recorded_at_utc':stamp},NOW)
            self.assertFalse(current['fresh'])
            self.assertEqual(priority(current,{})['level'],'verify')

    def test_trends_compare_the_same_monitors_and_ignore_incomplete_days(self):
        days=[(NOW-timedelta(days=i)).date() for i in range(6,0,-1)]
        rows={}
        for index,day in enumerate(days):
            origin=datetime.combine(day,datetime.min.time())-timedelta(hours=5,minutes=30)
            rows.update({origin+timedelta(hours=h):50 if index<3 else 80 for h in range(12)})
        result=recorded_trend({1:rows,2:{list(rows)[0]:500}},days)
        self.assertEqual(result['label'],'Rising')
        self.assertEqual(result['change'],30)
        self.assertEqual(result['station_ids'],[1])
        self.assertEqual(recorded_trend({1:{}},days)['status'],'building')

    def test_actions_request_inspection_instead_of_claiming_a_pollution_cause(self):
        actions=actions_for({'aqi':150,'fresh':True,'kind':'recorded'},{'label':'Steady'},['pm10'],[])
        self.assertEqual(actions[0]['kind'],'dust')
        self.assertIn('source still needs',actions[0]['reason'])
        actions=actions_for({'fresh':False,'kind':'reference'},{},[],[])
        self.assertEqual(actions[0]['kind'],'monitoring')
        routine=actions_for({'aqi':40,'fresh':True,'kind':'recorded'},{'label':'Steady'},['pm25'],[])
        self.assertEqual(routine[0]['kind'],'routine')

    def test_wind_screen_requires_time_matched_weather_and_heat_and_is_not_causal(self):
        source={'lat':19.11,'lon':72.9,'observed_at_utc':NOW}
        wind={'speed_mps':2,'direction_deg':0,'timestamp':NOW}
        self.assertEqual(wind_relationship(19.1,72.9,source,wind,NOW),'upwind_screen_only')
        self.assertEqual(wind_relationship(19.1,72.9,{**source,'observed_at_utc':NOW-timedelta(hours=4)},wind,NOW),'unassessed')
        self.assertEqual(wind_relationship(19.1,72.9,source,{**wind,'speed_mps':0},NOW),'unassessed')
        self.assertEqual(wind_relationship(19.1,72.9,source,{**wind,'direction_deg':180},NOW),'not_aligned')

    def test_ward_codes_containing_slashes_reach_the_correct_detail_and_outlook(self):
        class Brief:
            def detail(self,code):return {'ward':code}
            def outlook(self,code):return {'ward':code,'status':'available'}
        app=FastAPI();app.include_router(build_router(Brief()))
        client=TestClient(app)
        self.assertEqual(client.get('/api/v2/ward-brief/P%2FN').json()['ward'],'P/N')
        self.assertEqual(client.get('/api/v2/ward-brief/P%2FN/outlook').json()['ward'],'P/N')

    def test_operational_records_and_approval_require_the_desk_password(self):
        from app.operations_api import app
        client=TestClient(app)
        with patch.dict('os.environ',{'SHWAS_ADMIN_TOKEN':'unit-test-desk'}):
            self.assertEqual(client.get('/api/v2/operations/catalog').status_code,403)
            self.assertEqual(client.post('/api/v2/operations/plans/example/approve',json={}).status_code,403)
            with patch('app.operations_api.store.wards',return_value={}),patch('app.operations_api.store.resources',return_value={}),patch('app.operations_api.store.list_plans',return_value=[]):
                self.assertEqual(client.get('/api/v2/operations/catalog',headers={'X-Admin-Token':'unit-test-desk'}).status_code,200)

    def test_map_outlook_uses_a_labelled_station_reference_without_forecasting_all_donors(self):
        from app import main
        from unittest.mock import Mock
        now=datetime.now(timezone.utc)
        station={'id':1,'name':'Reporting monitor'}
        chart=[{'target_time_utc':(now+timedelta(hours=h)).isoformat(),'aqi':{'aqi':100+h},'pollutants':{}} for h in range(1,25)]
        fake=Mock()
        fake.point.return_value={'current_aqi':{'aqi':90},'forecast':[]}
        fake.station.return_value={'station':station['name'],'chart':chart}
        main.point_cache.clear()
        with patch.object(main,'service',fake),patch.object(main,'stored_stations',return_value=[station]),patch.object(main.ward_directory,'ward_of',return_value='L'),patch.object(main.best_time,'nearby_stations',return_value=[(station,1.2)]),patch.object(main.best_time,'_cached',side_effect=lambda key,fn:fn()):
            response=TestClient(main.app).get('/api/v2/point?latitude=19.1&longitude=72.9&include_forecast=true')
            self.assertEqual(response.status_code,200)
            body=response.json()
            self.assertEqual(body['current_aqi']['aqi'],90)
            self.assertEqual(body['forecast_reference']['id'],1)
            self.assertEqual(body['forecast_basis'],'station_reference')
            fake.point.assert_called_once_with(19.1,72.9,False)
            fake.station.assert_called_once_with(1)
        main.point_cache.clear()
