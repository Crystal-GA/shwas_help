import copy
import json
import unittest
from datetime import datetime
from unittest.mock import MagicMock, patch
from app.services.reading_provenance import hour_record, provenance, sampling_details
from app.services.latest_available import fill_latest
from app.expanded import POLS


class ReadingProvenanceTests(unittest.TestCase):
    def test_archive_sampling_is_unknown_even_when_hour_is_quality_eligible(self):
        row={'selected_source':'cpcb_export','selected_record_id':9,'details_text':json.dumps({'flags':['archive_sampling_completeness_not_supplied']})}
        before=copy.deepcopy(row)
        reading=hour_record(row)
        result=provenance(reading,'verified_hourly')
        self.assertEqual(result['measurement_kind'],'measured')
        self.assertEqual(result['sampling_completeness']['status'],'unknown')
        self.assertEqual(result['source_label'],'CPCB downloaded concentration')
        self.assertEqual(row,before)

    def test_sampling_comes_from_exact_selected_record_and_zero_is_retained(self):
        rows=[{'source':'openaq_native_hourly','source_record_id':7}, {'source':'openaq_reconstructed','source_record_id':8}, {'source':'cpcb_export','source_record_id':9}]
        db=MagicMock();c=db.__enter__.return_value.cursor.return_value.__enter__.return_value
        c.fetchall.side_effect=[[{'id':7,'percent_complete':0}],[{'id':8,'quarter_count':3}]]
        with patch('app.services.reading_provenance.connect',return_value=db):
            sampling_details([{'current_pollutants':dict(zip(['pm25','pm10','no2'],rows))}])
        self.assertEqual(rows[0]['sampling_completeness']['percent'],0)
        self.assertEqual(rows[1]['sampling_completeness']['valid_samples'],3)
        self.assertNotIn('sampling_completeness',rows[2])
        self.assertTrue(all(call.args[0].startswith('SELECT') for call in c.execute.call_args_list))
        self.assertEqual(c.execute.call_args_list[0].args[1],[7])

    def test_historical_aqi_uses_its_saved_driver_and_windows_not_current_windows(self):
        now=datetime(2026,12,8,12);old=datetime(2026,11,27,12)
        station={'id':18,'aqi':{'aqi':None,'pollutants':[{'parameter':'pm25'}],'dominant_pollutants':['pm25']},'current_pollutants':{'pm25':{'value':0,'observed_at_utc':now,'age_hours':0}}}
        station['current_pollutants']={p:{'value':0,'observed_at_utc':now,'age_hours':0} for p in POLS}
        db=MagicMock();c=db.__enter__.return_value.cursor.return_value.__enter__.return_value
        c.fetchone.side_effect=[{'aqi':123,'issue_time_utc':old,'run_id':1,'details_text':json.dumps({'dominant_pollutants':['co'],'valid_pollutants':3})},None]
        c.fetchall.return_value=[{'details_text':json.dumps({'parameter':'co','display_index':123,'issue_time_utc':old.isoformat()+'Z'})}]
        with patch('app.services.latest_available.connect',return_value=db):fill_latest([station],now)
        self.assertEqual(station['aqi']['dominant_pollutants'],['co'])
        self.assertEqual(station['aqi']['pollutants'][0]['parameter'],'co')
        self.assertEqual(station['current_pollutants']['pm25']['value'],0)
        self.assertTrue(all(call.args[0].startswith('SELECT') for call in c.execute.call_args_list))

    def test_official_historical_aqi_does_not_inherit_a_calculated_driver(self):
        now=datetime(2026,12,8,12)
        station={'id':18,'aqi':{'aqi':None,'pollutants':[{'parameter':'pm25'}],'dominant_pollutants':['pm25']},'current_pollutants':{}}
        station['current_pollutants']={p:{'value':0,'observed_at_utc':now,'age_hours':0} for p in POLS}
        db=MagicMock();c=db.__enter__.return_value.cursor.return_value.__enter__.return_value
        c.fetchone.side_effect=[None,{'aqi':100,'issue_time_utc':now}]
        with patch('app.services.latest_available.connect',return_value=db):fill_latest([station],now)
        self.assertNotIn('dominant_pollutants',station['aqi'])
        self.assertNotIn('pollutants',station['aqi'])
