import sys,unittest
from pathlib import Path
import numpy as np
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from retrain_models import improves
from app.services.hotspot_screening import elevated_zones,pollutant_zones

class MaintenanceTests(unittest.TestCase):
    def test_unavailable_sarimax_dependency_keeps_other_models_usable(self):
        from app.deployment import SelectedService
        original=__import__
        def unavailable(name,*a,**k):
            if name.startswith('statsmodels'):raise ImportError('blocked dependency')
            return original(name,*a,**k)
        with patch('builtins.__import__',side_effect=unavailable):
            result=SelectedService('.').sarimax_one(1,'pm25',None,None)
        self.assertTrue(np.isnan(result).all())

    def test_missing_cases_and_regressions_do_not_promote(self):
        y=np.zeros(120);old=np.ones(120);new=np.zeros(120)
        self.assertTrue(improves(y,old,new)['accepted'])
        self.assertFalse(improves(y,new,old)['accepted'])
        self.assertFalse(improves(y[:20],old[:20],new[:20])['accepted'])
        spiked=np.zeros(120);spiked[0]=20
        self.assertFalse(improves(y,old,spiked)['accepted'])

    def test_flat_or_missing_city_does_not_invent_hotspots(self):
        points=[dict(latitude=19+i*.01,longitude=72.9,aqi=120) for i in range(12)]
        self.assertEqual(elevated_zones(points)[0],[])
        self.assertEqual(elevated_zones([]),([],None))

    def test_connected_relative_anomaly_can_be_screened_below_aqi200(self):
        points=[dict(latitude=19+i*.01,longitude=72.9,aqi=110) for i in range(12)]
        points[0]['aqi']=160;points[1]['aqi']=170
        zones,threshold=elevated_zones(points)
        self.assertEqual(len(zones),1)
        self.assertEqual(zones[0]['cluster_size'],2)
        self.assertFalse(zones[0]['confirmed_hotspot'])

    def test_particle_screening_does_not_require_or_invent_aqi(self):
        points=[dict(latitude=19+i*.01,longitude=72.9,aqi=None,pm25=30.) for i in range(12)]
        points[0]['pm25']=90.;points[1]['pm25']=100.
        zones,_=pollutant_zones(points)
        self.assertEqual(len(zones),1)
        self.assertIsNone(zones[0]['aqi'])
        self.assertEqual(zones[0]['screening_parameter'],'pm25')

if __name__=='__main__':unittest.main()
