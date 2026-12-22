"""Regression coverage for catalogue contracts, alert delivery and concurrent IO."""
import csv
import io
import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import alerts, data_catalog
from app.expanded import clean
from app.services.display_snapshot import publish
from app.services.inference import read_concentrations
from app.expanded_service import ExpandedService


class PrototypeFixTests(unittest.TestCase):
    def setUp(self):
        source = patch.object(alerts, 'ward_source', lambda: {'features': []})
        source.start()
        self.addCleanup(source.stop)

    def test_plain_context_uses_chart_forecast_without_running_gradient_attribution(self):
        from app.services.context import context
        from types import SimpleNamespace
        now=datetime(2026,12,20,6,30)
        data=SimpleNamespace(coords={1:(19.1,72.9)},stations={1:{'name':'Kurla'}},origin=now,captured_at=now,
                             weather_vector=lambda *args,**kwargs:[float('nan')]*10)
        service=Mock()
        service.refresh.return_value=data
        service.station.return_value={'station':'Kurla','chart':[{'horizon_hours':6,
            'pollutants':{'pm25':{'value':50.,'unit':'ug/m3','model':'bigru'}}}]}
        result=context(service,19.1,72.9,1)
        self.assertIn('50.00 ug/m3',result['explanation'])
        self.assertIn('bigru',result['explanation'])
        service.explain.assert_not_called()
        service.station.assert_called_once_with(1)

    def test_idle_hotspot_poll_does_not_start_a_grid_scan(self):
        from app import main
        with patch('app.services.hotspot_screening.current', return_value={'status':'ready','elevated_areas':[]}) as scan:
            client = TestClient(main.app)
            self.assertEqual(client.get('/api/v2/hotspots').json()['status'],'idle')
            scan.assert_not_called()
            self.assertEqual(client.get('/api/v2/hotspots?refresh=true').status_code,200)
            scan.assert_called_once_with(main.service)

    def test_background_spatial_estimates_do_not_hold_foreground_model_lock(self):
        import threading
        from app.services.map_data import MapData
        entered, finish = threading.Event(), threading.Event()
        class Service:
            def __init__(self): self.lock=threading.RLock()
            def point(self,*args,**kwargs):
                with self.lock:
                    entered.set()
                    finish.wait(2)
                    return {'current_aqi':{'aqi':100},'feature_origin_utc':'2026-12-20T06:30:00Z'}
        service=Service()
        model=MapData(service)
        feature={'properties':{'name':'L','basis':'pending_estimate'}}
        model.ward_key=('test',)
        model.record_snapshot={'stations':[]}
        model.ward_result={'features':[feature],'estimates_loading':True}
        with patch('app.services.map_data.representative',return_value=(19.1,72.9)):
            thread=threading.Thread(target=model._estimate,args=(('test',),[feature]))
            thread.start()
            try:
                self.assertTrue(entered.wait(2))
                acquired=service.lock.acquire(timeout=0.1)
                self.assertTrue(acquired,'Background estimation blocked interactive inference')
                if acquired: service.lock.release()
            finally:
                finish.set()
                thread.join(timeout=3)
        self.assertEqual(model.ward_result['features'][0]['properties']['aqi'],100)
        self.assertEqual(model.ward_result['features'][0]['properties']['basis'],'representative_point_estimate')

    def test_pilot_whatsapp_update_uses_actual_area_aqi_without_otp(self):
        app = FastAPI()
        app.include_router(alerts.router)
        provider = Mock(live=False, name='preview')
        source = {'features': [{'properties': {'ward_code': 'L', 'name': 'Kurla', 'aqi': 136,
                  'basis': 'reporting_station_average', 'recorded_at_utc': datetime.now(timezone.utc).isoformat()}}]}
        with tempfile.TemporaryDirectory() as folder, patch.object(alerts, 'DATA_DIR', Path(folder)), patch.object(alerts, 'DB_PATH', Path(folder)/'alerts.db'), patch.object(alerts, 'provider', provider), patch.object(alerts, 'ward_source', lambda: source), patch.object(alerts, 'ward_lookup', lambda code: 'Kurla, ward L'), patch.dict('os.environ', {'SHWAS_ALERTS_PROTOTYPE': '1'}), patch.object(alerts, '_send_otp') as otp:
            response = TestClient(app).post('/api/v2/alerts/subscriptions', json=dict(phone='9876543210', ward='L', threshold=201))
            self.assertEqual(response.status_code, 201)
            welcome = response.json()['welcome']
            self.assertEqual(welcome['status'], 'manual')
            self.assertIn('Latest AQI 136', welcome['text'])
            self.assertIn('Kurla', welcome['text'])
            self.assertIn('alert level is AQI 201', welcome['text'])
            self.assertTrue(welcome['whatsapp_url'].startswith('https://wa.me/919876543210?text='))
            otp.assert_not_called()
            provider.send.assert_not_called()

    def test_reports_desk_accepts_configured_file_password(self):
        from app import community
        app = FastAPI()
        app.include_router(community.router)
        with patch.dict('os.environ', {'SHWAS_ADMIN_TOKEN': ''}), patch('app.community.dotenv_values', return_value={'SHWAS_ADMIN_TOKEN': 'pilot-test-only'}):
            client = TestClient(app)
            self.assertEqual(client.get('/api/v2/community/admin/check', headers={'x-admin-token': 'pilot-test-only'}).status_code, 200)
            self.assertEqual(client.get('/api/v2/community/admin/check', headers={'x-admin-token': 'wrong'}).status_code, 403)

    def test_best_time_selects_lowest_complete_future_hour_and_earlier_tie(self):
        from app.best_time import build
        now = datetime(2026, 12, 20, 5, 45, tzinfo=timezone.utc)
        chart = [{'target_time_utc': datetime(2026, 12, 20, hour, 30, tzinfo=timezone.utc), 'aqi': {'aqi': value}}
                 for hour, value in [(6, 1), (7, 80), (8, 45), (9, 45)]]
        result = build(chart, now)
        for activity in result['activities'].values():
            self.assertEqual(activity['best']['aqi'], 45)
            self.assertEqual(activity['best']['end_utc'], '2026-12-20T08:30:00Z')
            self.assertGreaterEqual(datetime.fromisoformat(activity['best']['start_utc'].replace('Z', '+00:00')), now)

    def test_best_time_rejects_non_finite_forecast_rows(self):
        from app.best_time import normalise
        rows = [{'target_time_utc': '2026-12-20T08:30:00Z', 'aqi': {'aqi': value}} for value in [float('inf'), float('nan'), True, -1, 0]]
        result = normalise(rows)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]['aqi'], 0)

    def test_best_time_uses_a_named_station_reference_without_city_wide_point_forecast(self):
        from app import best_time
        now = datetime.now(timezone.utc)
        target = now.replace(minute=0,second=0,microsecond=0) + timedelta(hours=2)
        service = Mock()
        service.station.return_value = {'station': 'Pilot reporting station', 'chart': [
            {'target_time_utc': target+timedelta(hours=i), 'aqi': {'aqi': 80+i}} for i in range(24)]}
        station = {'id':501, 'name':'Pilot reporting station', 'latitude':19.08,'longitude':72.88,
                   'coordinates_verified':True,'display_aqi':{'kind':'current','as_of_utc':now.isoformat()}}
        app = FastAPI()
        app.include_router(best_time.build_router(service, lambda code:(19.08,72.88,'Kurla'), lambda:[station], lambda lat,lon:'L'))
        with patch.object(best_time,'_cache',{}):
            response = TestClient(app).get('/api/v2/best-time',params={'ward':'L'})
        self.assertEqual(response.status_code,200,response.text)
        self.assertEqual(response.json()['place']['reference_station']['id'],501)
        self.assertIn('Pilot reporting station',response.json()['method'])
        service.station.assert_called_once_with(501)
        service.point.assert_not_called()

    def test_best_time_does_not_select_stale_or_unverified_reference_stations(self):
        from app.best_time import nearby_stations
        now = datetime.now(timezone.utc)
        station = {'id':1, 'name':'Station', 'latitude':19.08,'longitude':72.88,
                   'coordinates_verified':True,'display_aqi':{'kind':'current','as_of_utc':now.isoformat()}}
        rows = [station, {**station,'id':2,'coordinates_verified':False},
                {**station,'id':3,'display_aqi':{'kind':'current','as_of_utc':(now-timedelta(hours=4)).isoformat()}}]
        self.assertEqual([s['id'] for s,d in nearby_stations(rows,19.08,72.88,now=now)],[1])

    def test_hotspot_scan_retains_snapshot_with_keyword_refresh_calls(self):
        from app.services import hotspot_screening
        class Service:
            model_sha = 'test-model'
            bundle = {}
            def refresh(self, current_only=False):
                return Mock(spatial=[], origin=datetime(2026,12,20), sha='snapshot')
            def spatial_predictions(self, *args, **kwargs):
                return None
            def point(self, *args, **kwargs):
                self.refresh(current_only=True)
                return {'current_aqi': {'aqi': 100}, 'current_pollutants': {}}
        with patch.object(hotspot_screening, 'grid_points', return_value=[(19.1,72.9)]), patch.object(hotspot_screening, 'audit') as audit:
            hotspot_screening._compute(Service())
            audit.assert_called_once()
            self.assertIsNone(hotspot_screening._last_error)

    def test_station_without_recent_inputs_has_a_clear_availability_error(self):
        service = ExpandedService('.')
        data = Mock(origin=datetime(2026, 12, 20))
        with patch('app.expanded_service.make_dataset', return_value={'meta': []}):
            with self.assertRaisesRegex(ValueError, 'last 24 hours'):
                service.forecast_array(1, data, data.origin)

    def test_busy_forecasts_return_retryable_503_without_blocking_health(self):
        from app import main
        slots = main.model_requests
        slots.acquire()
        slots.acquire()
        try:
            client = TestClient(main.app)
            response = client.get('/api/v2/forecast/1', headers={'Origin': 'http://127.0.0.1:5174'})
            self.assertEqual(response.status_code, 503)
            self.assertEqual(response.headers['retry-after'], '3')
            self.assertEqual(response.headers['access-control-allow-origin'], 'http://127.0.0.1:5174')
            self.assertEqual(client.get('/api/v2/health').status_code, 200)
        finally:
            slots.release()
            slots.release()

    def test_station_loader_preserves_selected_full_history_and_bounds_neighbours(self):
        cursor = Mock()
        cursor.fetchall.return_value = []
        start, end = datetime(2026, 11, 7), datetime(2026, 12, 20)
        read_concentrations(cursor, start, end, [1, 2], full_history_ids={1})
        params = [call.args[1] for call in cursor.execute.call_args_list]
        self.assertEqual(params[0], (1, start, end, 1))
        self.assertEqual(params[1], (2, end-timedelta(hours=73), end, 2))

    def test_current_scope_reuses_station_data_but_full_forecast_upgrades_it(self):
        service = ExpandedService('.')
        service.bundle = {'loaded': True}
        with patch('app.services.inference.load') as loader:
            service.refresh(station_id=1)
            self.assertEqual(loader.call_args.kwargs['station_history_ids'], {1})
            service.refresh(current_only=True)
            self.assertEqual(loader.call_count, 1)
            service.refresh()
            self.assertIsNone(loader.call_args.kwargs['station_history_ids'])
            self.assertEqual(loader.call_count, 2)
            service.refresh(station_id=2)
            self.assertEqual(loader.call_count, 2)

    def test_ui_feedback_read_does_not_wait_for_a_running_sql_audit(self):
        from app.services import reliability
        import time
        with patch.object(reliability, '_cache', (0, [{'retained': True}])):
            with reliability._lock:
                start = time.monotonic()
                self.assertEqual(reliability.feedback(wait=False), [{'retained': True}])
                self.assertLess(time.monotonic()-start, 0.1)

    def test_station_scope_cache_reuses_inputs_and_collection_invalidates_them(self):
        service = ExpandedService('.')
        service.bundle = {'loaded': True}
        with patch('app.services.inference.load', side_effect=[object(), object(), object()]) as loader:
            first = service.refresh(station_id=1)
            service.refresh(station_id=2)
            self.assertIs(service.refresh(station_id=1), first)
            self.assertEqual(loader.call_count, 2)
            service.loaded_at = 0  # Collector's invalidation contract.
            self.assertIsNot(service.refresh(station_id=1), first)
            self.assertEqual(loader.call_count, 3)

    def test_chart_feedback_does_not_launch_optional_sql_audits(self):
        from app.services import reliability
        with patch.dict('os.environ', {'SHWAS_BACKGROUND_VALIDATION': '0'}), patch.object(reliability, '_cache', (0, [])), patch.object(reliability.threading, 'Thread') as thread:
            self.assertEqual(reliability.feedback(wait=False), [])
            thread.assert_not_called()

    def test_unchanged_geography_reuses_geometry_but_refreshes_monitor_metadata(self):
        from app.services import spatial_evidence as spatial
        with tempfile.TemporaryDirectory() as root:
            ward_path = Path(root) / 'frontend/public/data/BMC_Wards.geojson'
            ward_path.parent.mkdir(parents=True)
            ward_path.write_text('{}')
            geo = spatial.Geography()
            geo._geometry_version = (ward_path.stat().st_mtime_ns, (('public_sites', 7),))
            cursor = Mock()
            cursor.fetchall.side_effect = [[{'layer_name':'public_sites','id':7}], [{'station_id':1}], []]
            connection = Mock()
            connection.__enter__ = Mock(return_value=connection)
            connection.__exit__ = Mock(return_value=False)
            connection.cursor.return_value.__enter__ = Mock(return_value=cursor)
            connection.cursor.return_value.__exit__ = Mock(return_value=False)
            with patch.object(spatial, 'BACKEND', Path(root)/'backend'), patch.object(spatial, 'connect', return_value=connection), patch.object(spatial, 'transform', side_effect=AssertionError('geometry rebuilt')):
                self.assertIs(geo.refresh(), geo)
                self.assertEqual(geo.monitors, [{'station_id':1}])
                self.assertEqual(cursor.execute.call_count, 3)

    def test_http_server_stays_available_when_initial_database_setup_fails(self):
        from app import main
        import threading
        attempted = threading.Event()
        def unavailable():
            attempted.set()
            raise OSError('database is temporarily stopped')
        with patch('app.services.spatial_evidence.initialize', side_effect=unavailable), patch.object(main.situation, 'stop'), patch.object(main.collector, 'stop'), patch.object(main.alert_worker, 'stop'), patch('app.services.runtime.readiness', return_value={'ready': True, 'status': 'ready'}):
            with TestClient(main.app) as client:
                self.assertTrue(attempted.wait(2))
                self.assertEqual(client.get('/api/v2/health').status_code, 200)
                self.assertEqual(client.get('/api/v2/ready').status_code, 503)

    def test_catalogue_and_csv_match_and_keep_missing_and_zero(self):
        root = Path(__file__).resolve().parents[1]
        directory = Mock(backend=root)
        directory.ward_of.return_value = 'L'
        rows = [dict(id=1, name='Kurla - MPCB', latitude=19.1, longitude=72.9,
                     coordinates_verified=True, display_aqi=dict(value=0, kind='current',
                     as_of_utc=datetime.now(timezone.utc).isoformat()), current_pollutants={}),
                dict(id=2, name='Unknown operator', coordinates_verified=False,
                     display_aqi=dict(value=None), display_reference=dict(value=175))]
        app = FastAPI()
        app.include_router(data_catalog.build_router(directory, lambda: rows))
        client = TestClient(app)
        response = client.get('/api/v2/data/stations')
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data['summary']['with_current_reading'], 1)
        self.assertEqual(data['summary']['by_tier'], dict(official=1, low_cost=0, unconfirmed=1))
        self.assertEqual(data['stations'][0]['last_reading']['aqi'], 0)
        self.assertIsNone(data['stations'][1]['last_reading']['aqi'])
        response = client.get('/api/v2/data/stations.csv')
        self.assertEqual(response.status_code, 200)
        table = list(csv.DictReader(io.StringIO(response.content.decode('utf-8-sig'))))
        self.assertEqual(len(table), 2)
        self.assertEqual(table[0]['aqi'], '0')
        self.assertEqual(table[1]['aqi'], '')

    def test_snapshot_parallel_writes_always_leave_complete_json(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'display.json'
            with ThreadPoolExecutor(max_workers=6) as pool:
                list(pool.map(lambda i: publish(path, dict(i=i, values=list(range(100)))), range(24)))
            result = json.loads(path.read_text(encoding='utf-8'))
            self.assertEqual(result['values'], list(range(100)))
            self.assertEqual(list(Path(folder).glob('*.tmp')), [])

    def test_aware_dates_have_a_single_utc_suffix(self):
        value = datetime(2026, 12, 20, 10, 30, tzinfo=timezone(timedelta(hours=5, minutes=30)))
        self.assertEqual(clean(value), '2026-12-20T05:00:00Z')

    def test_prototype_signup_sends_ward_welcome_without_otp(self):
        app = FastAPI()
        app.include_router(alerts.router)
        provider = Mock(live=True, name='test')
        provider.send.return_value = (True, 'fake-provider-reference', None)
        with tempfile.TemporaryDirectory() as folder, patch.object(alerts, 'DATA_DIR', Path(folder)), patch.object(alerts, 'DB_PATH', Path(folder)/'alerts.db'), patch.object(alerts, 'provider', provider), patch.object(alerts, 'ward_lookup', lambda code: 'Kurla, ward L' if code == 'L' else None), patch.dict('os.environ', {'SHWAS_ALERTS_PROTOTYPE': '1'}), patch.object(alerts, '_send_otp') as otp:
            client = TestClient(app)
            response = client.post('/api/v2/alerts/subscriptions', json=dict(phone='9876543210', ward='L', threshold=201))
            self.assertEqual(response.status_code, 201, response.text)
            sub = response.json()
            self.assertTrue(sub['verified'])
            self.assertEqual(sub['welcome']['status'], 'sent')
            self.assertNotIn('phone', sub)
            otp.assert_not_called()
            self.assertEqual(provider.send.call_count, 1)
            self.assertIn('Kurla', provider.send.call_args.args[2])
            stopped = client.post(f"/api/v2/alerts/subscriptions/{sub['id']}/unsubscribe", json={'token': sub['token']})
            self.assertEqual(stopped.status_code, 200)
            self.assertEqual(client.get(f"/api/v2/alerts/subscriptions/{sub['id']}", params={'token': sub['token']}).status_code, 404)

    def test_no_credentials_reports_preview_and_otp_can_be_restored(self):
        app = FastAPI()
        app.include_router(alerts.router)
        with tempfile.TemporaryDirectory() as folder, patch.object(alerts, 'DATA_DIR', Path(folder)), patch.object(alerts, 'DB_PATH', Path(folder)/'alerts.db'), patch.object(alerts, 'provider', alerts.PreviewProvider()), patch.object(alerts, 'ward_lookup', lambda code: 'Kurla'), patch.dict('os.environ', {'SHWAS_ALERTS_PROTOTYPE': '1'}):
            client = TestClient(app)
            body = dict(phone='9876543210', ward='L', threshold=201)
            sub = client.post('/api/v2/alerts/subscriptions', json=body).json()
            self.assertEqual(sub['welcome']['status'], 'manual')
            self.assertFalse(sub['delivery_ready'])
            report = alerts.run_once({'L': {'aqi': 250, 'basis': 'measured', 'name': 'Kurla'}}, now=datetime(2026, 12, 20, 6, tzinfo=timezone.utc))
            self.assertEqual(report['sent'], 0)
            self.assertEqual(report['preview'], 1)
            with alerts._db() as db:
                stored = db.execute('SELECT * FROM subscriptions WHERE id=?', (sub['id'],)).fetchone()
                self.assertTrue(stored['armed'])
                self.assertIsNone(stored['last_test_utc'])
                self.assertIsNone(stored['last_sent_utc'])
            with patch.dict('os.environ', {'SHWAS_ALERTS_PROTOTYPE': '0'}):
                response = client.post('/api/v2/alerts/subscriptions', json={**body, 'phone': '9876543211'})
                self.assertFalse(response.json()['verified'])
                self.assertEqual(response.json()['status'], 'pending_verification')

    def test_alerts_reject_undated_and_nearby_reference_values(self):
        now = datetime.now(timezone.utc)
        feature = lambda basis, stamp: {'properties': {'ward_code': 'L', 'aqi': 230, 'basis': basis, 'recorded_at_utc': stamp}}
        for basis, stamp in [('reporting_station_average', None), ('nearby_station_reference', now.isoformat()), ('representative_point_estimate', (now-timedelta(hours=7)).isoformat())]:
            self.assertEqual(alerts.ward_readings({'features': [feature(basis, stamp)]}, now), {})

