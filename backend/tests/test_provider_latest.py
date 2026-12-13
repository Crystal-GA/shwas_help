import sys,unittest
from pathlib import Path
from datetime import datetime
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.services.provider_latest import validate_reading

class ProviderLatestTests(unittest.TestCase):
    def test_native_units_are_preserved_and_future_or_foreign_readings_rejected(self):
        sensors={10:dict(parameter=dict(name='co',units='ppb'))}
        raw=dict(sensorsId=10,locationsId=20,value=0.,datetime={'utc':'2026-12-01T10:00:00Z'})
        now=datetime(2026,12,1,11)
        self.assertEqual(validate_reading(raw,sensors,20,now)[:3],('co',0.,'ppb'))
        for changes in (dict(locationsId=21),dict(sensorsId=11),dict(value=-1.),dict(value=True),dict(datetime={'utc':'2026-12-02T00:00:00Z'})):
            with self.assertRaises(ValueError):validate_reading({**raw,**changes},sensors,20,now)

if __name__=='__main__':unittest.main()
