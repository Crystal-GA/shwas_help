import copy
import unittest
from datetime import datetime, timedelta
from unittest.mock import MagicMock, patch
from app.services.bulletin import display_record
from app.services.latest_available import fill_latest
from app.services.map_data import station_reference


class BulletinTests(unittest.TestCase):
    def test_location_reference_does_not_replace_the_missing_model_measurement(self):
        from app.main import point
        now=datetime(2026,12,8,12)
        station={'id':18,'name':'Deonar','coordinates_verified':True,'latitude':19.07,'longitude':72.88,'aqi':{'aqi':123,'status':'last_available','issue_time_utc':now}}
        response={'current_aqi':{'aqi':None,'status':'insufficient_data'},'forecast':[]}
        with patch('app.main.service.point',return_value=response) as model,patch('app.main.stored_stations',return_value=[station]),patch('app.main.point_cache',{}):
            result=point(19.07,72.88,False)
        self.assertIsNone(result['current_aqi']['aqi'])
        self.assertEqual(result['display_reference']['aqi'],123)
        self.assertEqual(result['display_reference']['basis'],'historical_station_reference')
        model.assert_called_once_with(19.07,72.88,False)

    def test_ward_reference_prefers_current_then_dated_history_with_distance_limit(self):
        now=datetime(2026,12,8,12)
        def station(sid,status,latitude,value):
            return {'id':sid,'name':str(sid),'coordinates_verified':True,'latitude':latitude,'longitude':72.88,'aqi':{'aqi':value,'status':status,'issue_time_utc':now}}
        old=station(1,'last_available',19.071,123)
        live=station(2,'calculated',19.08,0)
        result=station_reference([old,live],19.07,72.88)
        self.assertEqual(result['aqi'],0)
        self.assertEqual(result['basis'],'nearby_station_reference')
        result=station_reference([old],19.07,72.88)
        self.assertEqual(result['basis'],'historical_station_reference')
        self.assertEqual(result['recorded_at_utc'],now)
        self.assertIsNone(station_reference([old],19.35,72.88))

    def test_new_provider_reading_precedes_older_mass_history_without_conversion(self):
        now=datetime(2026,12,8,12)
        station={'aqi':{'aqi':123,'status':'last_available','issue_time_utc':now-timedelta(days=10)},
                 'current_pollutants':{'no2':{'value':25,'unit':'ug/m3','observed_at_utc':now-timedelta(days=10)}},
                 'provider_readings':{'no2':{'value':14,'unit':'ppb','observed_at_utc':now-timedelta(hours=1)}}}
        original=copy.deepcopy(station)
        record,readings=display_record(station,now)
        self.assertEqual(record['kind'],'historical')
        self.assertEqual(readings['no2']['value'],14)
        self.assertEqual(readings['no2']['unit'],'ppb')
        self.assertEqual(readings['no2']['basis'],'provider_snapshot')
        self.assertEqual(station,original)

    def test_future_provider_values_are_excluded_and_real_zero_is_retained(self):
        now=datetime(2026,12,8,12)
        station={'aqi':{'aqi':0,'status':'calculated','issue_time_utc':now},'current_pollutants':{'pm25':{'value':0,'unit':'ug/m3','observed_at_utc':now-timedelta(hours=1)}},'provider_readings':{'pm25':{'value':500,'unit':'ug/m3','observed_at_utc':now+timedelta(hours=1)}}}
        record,readings=display_record(station,now)
        self.assertEqual(record['value'],0)
        self.assertEqual(readings['pm25']['value'],0)
        self.assertEqual(readings['nh3']['status'],'not_reported')

    def test_latest_historical_aqi_is_chosen_by_date_across_sources(self):
        now=datetime(2026,12,8,12)
        station={'id':18,'aqi':{'aqi':None},'current_pollutants':{p:{'value':1,'observed_at_utc':now,'unit':'ug/m3','age_hours':0} for p in ['pm25','pm10','no2','so2','co','o3','nh3']}}
        db=MagicMock();cursor=db.__enter__.return_value.cursor.return_value.__enter__.return_value
        cursor.fetchone.side_effect=[{'aqi':90,'issue_time_utc':now-timedelta(days=5)},{'aqi':120,'issue_time_utc':now-timedelta(days=1)}]
        with patch('app.services.latest_available.connect',return_value=db):fill_latest([station],now)
        self.assertEqual(station['aqi']['aqi'],120)
        self.assertEqual(station['aqi']['source'],'official_export_last_available')
        self.assertEqual(station['aqi']['category'],'Moderate')
        self.assertTrue(all(call.args[0].startswith('SELECT') for call in cursor.execute.call_args_list))
