import copy
import unittest
from datetime import datetime
from unittest.mock import MagicMock, patch
from shapely.geometry import Point, box

from app.services import map_layers
from app.services.bulletin import area_references
from app.services.spatial_evidence import transform, TO_METRES
from app.services.map_data import MapData


class MapLayerTests(unittest.TestCase):
    def test_waste_locations_do_not_rebuild_unrelated_geography(self):
        import json
        boundary={'geometry':{'type':'Polygon','coordinates':[[[72.8,19],[73,19],[73,19.2],[72.8,19.2],[72.8,19]]]}}
        db=MagicMock();cursor=db.__enter__.return_value.cursor.return_value.__enter__.return_value
        cursor.fetchall.side_effect=[[{'id':7,'layer_name':'waste_sites','feature_count':1,'source_retrieved_at_utc':datetime(2026,12,8)}],[{'feature_key':'osm-1','geometry_json':json.dumps({'type':'Point','coordinates':[72.9,19.05]}),'properties_json':json.dumps({'landuse':'landfill','name':'Mapped site'})}]]
        with patch('app.services.map_data.boundary_features',return_value=[boundary]),patch.object(map_layers,'connect',return_value=db),patch.object(map_layers.geography,'refresh') as refresh:
            sites,boundaries=map_layers.waste_geometry()
        self.assertEqual(len(sites),1)
        self.assertEqual(sites[0]['lat'],19.05)
        self.assertEqual(sites[0]['id'],'osm-1')
        self.assertFalse(sites[0]['confirmed_incident'])
        self.assertTrue(boundaries[0].covers(Point(72.9,19.05)))
        refresh.assert_not_called()

    def test_saved_bulletins_do_not_wait_for_the_model_and_keep_original_dates(self):
        now=datetime(2026,12,8,12)
        db=MagicMock()
        cursor=db.__enter__.return_value.cursor.return_value.__enter__.return_value
        cursor.fetchone.return_value={'clock':now}
        cursor.fetchall.return_value=[{'station_id':30,'name':'Kherwadi_Bandra East, Mumbai - MPCB','latitude':19.06,'longitude':72.84,'coordinate_status':'verified_existing_metadata'}]
        def fill(rows,cutoff):
            rows[0]['aqi']={'aqi':175,'status':'last_available','source':'calculated_last_available','issue_time_utc':datetime(2026,12,8,8)}
        service=MagicMock()
        model=MapData(service)
        with patch('app.database.connection.connect',return_value=db),patch('app.services.latest_available.fill_latest',side_effect=fill),patch('app.services.reading_provenance.sampling_details'),patch('app.services.provider_latest.readings',return_value={}):
            result=model.recorded_stations()
            self.assertIs(result,model.recorded_stations())
        self.assertEqual(result['stations'][0]['display_aqi']['value'],175)
        self.assertEqual(result['stations'][0]['display_aqi']['as_of_utc'],'2026-12-08T08:00:00Z')
        self.assertEqual(result['stations'][0]['display_aqi']['kind'],'historical')
        service.artifact.assert_not_called()

    def test_bandra_reference_never_replaces_station_truth_or_coordinates(self):
        target = {'id':37, 'name':'Bandra, Mumbai - MPCB', 'latitude':None,
                  'aqi':{'aqi':None}, 'display_aqi':{'value':None}}
        donor = {'id':30, 'name':'Kherwadi_Bandra East, Mumbai - MPCB',
                 'display_aqi':{'value':175, 'kind':'historical', 'as_of_utc':datetime(2026,12,8,10,30)}}
        original = copy.deepcopy(donor)
        area_references([target, donor])
        self.assertIsNone(target['aqi']['aqi'])
        self.assertIsNone(target['latitude'])
        self.assertEqual(target['display_reference']['kind'],'reference')
        self.assertEqual(target['display_reference']['reference_station_id'],30)
        self.assertEqual(target['display_reference']['as_of_utc'],donor['display_aqi']['as_of_utc'])
        self.assertEqual(donor,original)
        target['display_aqi']['value']=0
        target.pop('display_reference')
        area_references([target, donor])
        self.assertNotIn('display_reference',target)

    def test_survey_uses_real_sites_and_keeps_excluded_and_collocated_sites_out(self):
        geo=MagicMock()
        geo.monitors=[{'latitude':19.04,'longitude':72.85}]
        geo.admin=transform(TO_METRES,box(72.8,19.0,73,19.2))
        geo.land=geo.admin
        geo.layers={'public_sites':[(transform(TO_METRES,Point(72.87,19.06)),{'name':name,'osm_key':name}) for name in ['Park','Duplicate','Excluded']]}
        geo.snapshots=[{'layer_name':'public_sites','source_retrieved_at_utc':datetime(2026,12,8)}]
        screen={'ward':'L','installation_status':'review_required','nearest_existing':[{'distance_m':2000}]}
        geo.point.side_effect=[{**screen,'installation_status':'excluded'},screen]
        with patch.object(map_layers,'geography',geo):
            result=map_layers.sensor_candidates()
        self.assertEqual(len(result['sites']),1)
        self.assertFalse(result['installation_approved'])
        self.assertEqual(result['source'],'OpenStreetMap contributors')

    def test_waste_checks_keep_real_observation_dates_and_exclude_outside_city(self):
        geo=MagicMock()
        geo.layers={'emissions':[]}
        geo.snapshots=[]
        geo.admin=transform(TO_METRES,box(72.8,19.0,73,19.2))
        db=MagicMock()
        cursor=db.__enter__.return_value.cursor.return_value.__enter__.return_value
        observation={'satellite':'VIIRS','acquired_at_utc':datetime(2026,12,8,8),
                     'latitude':19.05,'longitude':72.9,'frp_mw':0,'confidence':'n','source_document_id':1}
        cursor.fetchall.return_value=[observation,{**observation,'latitude':18.85}]
        with patch.object(map_layers,'waste_geometry',return_value=([],[box(72.8,19.0,73,19.2)])),patch.object(map_layers,'connect',return_value=db):
            result=map_layers.waste_checks()
        self.assertEqual(len(result['sites']),1)
        site=result['sites'][0]
        self.assertEqual(site['observed_at_utc'],'2026-12-08T08:00:00Z')
        self.assertEqual(site['frp_mw'],0)
        self.assertFalse(site['confirmed_incident'])
        self.assertIn('NASA FIRMS',site['source'])

