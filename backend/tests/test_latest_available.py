"""Latest display readings can be historical; they never change model truth."""

import sys
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import MagicMock, patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.expanded import TRAIN_END
from app.services.latest_available import fill_latest


class LatestAvailableTests(unittest.TestCase):
    def test_nan_missing_value_gets_dated_history_and_measured_zero_is_preserved(self):
        station={'id':9,'aqi':{'aqi':123},'current_pollutants':{
            p:{'value':0 if p=='pm10' else float('nan'),'observed_at_utc':TRAIN_END if p=='pm10' else None,'unit':'ug/m3','age_hours':96 if p=='pm10' else None}
            for p in ('pm25','pm10','no2','so2','co','o3','nh3')}}
        db=MagicMock();cursor=db.__enter__.return_value.cursor.return_value.__enter__.return_value
        def record():
            if cursor.execute.call_args.args[1][1]=='pm25':
                return {'value':42.16,'unit':'ug/m3','observed_at_utc':TRAIN_END,'source':'cpcb_export'}
            return None
        cursor.fetchone.side_effect=record
        with patch('app.services.latest_available.connect',return_value=db):
            fill_latest([station],TRAIN_END+timedelta(days=4))
        self.assertEqual(station['current_pollutants']['pm25']['value'],42.16)
        self.assertEqual(station['current_pollutants']['pm25']['status'],'last_available')
        self.assertEqual(station['current_pollutants']['pm25']['age_hours'],96)
        self.assertEqual(station['current_pollutants']['pm10']['value'],0)
        self.assertEqual(station['data_status'],'last_available')
        self.assertTrue(all(c.args[0].startswith('SELECT') for c in cursor.execute.call_args_list))
