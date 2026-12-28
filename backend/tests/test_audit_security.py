"""Isolated security regressions: no live databases, collection or messaging."""

import io
from pathlib import Path
from unittest.mock import Mock, patch

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from PIL import Image

from app import alerts, community
from app.security import RequestLimitsMiddleware
from app.stream import build_router


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    for module, name in [(community, 'community.db'), (alerts, 'alerts.db')]:
        monkeypatch.setattr(module, 'DATA_DIR', tmp_path)
        monkeypatch.setattr(module, 'DB_PATH', tmp_path / name)
    monkeypatch.setattr(community, 'PHOTO_DIR', tmp_path / 'photos')
    monkeypatch.setenv('SHWAS_ADMIN_TOKEN', 'isolated-audit-desk')
    monkeypatch.setenv('SHWAS_ALERTS_PROTOTYPE', '1')
    monkeypatch.setattr(alerts, 'provider', alerts.PreviewProvider())
    monkeypatch.setattr(alerts, 'ward_lookup', lambda code: 'Test ward' if code == 'L' else None)
    monkeypatch.setattr(alerts, 'ward_source', lambda: {'features': []})
    app = FastAPI()
    app.add_middleware(RequestLimitsMiddleware)
    app.include_router(community.router)
    app.include_router(alerts.router)
    return TestClient(app)


def report(client, **kwargs):
    return client.post('/api/v2/community/reports', data={
        'category': 'other', 'description': 'Visible dust at the test location.',
    }, **kwargs)


def photo_bytes():
    out = io.BytesIO()
    Image.new('RGB', (3, 2), color='white').save(out, 'PNG')
    return out.getvalue()


def test_forwarded_headers_do_not_bypass_report_limits_or_duplicate_votes(isolated):
    for i in range(community.REPORTS_PER_HOUR):
        response = report(isolated, headers={'X-Forwarded-For': f'192.0.2.{i}'})
        assert response.status_code == 201
    assert report(isolated, headers={'X-Forwarded-For': '198.51.100.1'}).status_code == 429
    identifier = response.json()['id']
    assert isolated.post(f'/api/v2/community/reports/{identifier}/support', headers={'X-Forwarded-For': '192.0.2.1'}).status_code == 200
    assert isolated.post(f'/api/v2/community/reports/{identifier}/support', headers={'X-Forwarded-For': '192.0.2.2'}).status_code == 409


@pytest.mark.parametrize('hidden', ['flags', 'rejected'])
def test_hidden_reports_cannot_be_recovered_by_voting_or_photo_urls(isolated, hidden):
    response = report(isolated, files={'photos': ('evidence.png', photo_bytes(), 'image/png')})
    assert response.status_code == 201
    row = response.json()
    url = row['photos'][0]
    public = isolated.get(url)
    assert public.status_code == 200
    assert public.headers['cache-control'] == 'no-store'
    with community._db() as db:
        if hidden == 'flags':
            db.execute('UPDATE reports SET flags=? WHERE id=?', (community.HIDE_AFTER_FLAGS, row['id']))
        else:
            db.execute("UPDATE reports SET status='rejected' WHERE id=?", (row['id'],))
    for action in ['support', 'flag']:
        response = isolated.post(f"/api/v2/community/reports/{row['id']}/{action}")
        assert response.status_code == 404
        assert row['description'] not in response.text
    assert isolated.get(url).status_code == 404
    assert isolated.get(url, headers={'X-Admin-Token': 'wrong'}).status_code == 404
    assert isolated.get(url, headers={'X-Admin-Token': 'isolated-audit-desk'}).status_code == 200
    assert isolated.get('/api/v2/community/reports').json()['reports'] == []
    assert isolated.get('/api/v2/community/summary').json()['total_7d'] == 0


def test_duplicate_resolution_preserves_receipt_and_reopening_clears_active_resolution(isolated):
    identifier = report(isolated).json()['id']
    headers = {'X-Admin-Token': 'isolated-audit-desk'}
    url = f'/api/v2/community/reports/{identifier}'
    first = isolated.post(url + '/resolve', headers=headers, data={'note': 'Site checked.'},
                          files={'fixed_photo': ('fixed.png', photo_bytes(), 'image/png')})
    assert first.status_code == 200
    with patch.object(community, '_now', return_value=community._now() + community.timedelta(hours=2)):
        duplicate = isolated.post(url + '/resolve', headers=headers, data={'note': 'Retry.'},
                                  files={'fixed_photo': ('retry.png', photo_bytes(), 'image/png')})
    assert duplicate.json() == first.json()
    assert len(list(community.PHOTO_DIR.glob('*.jpg'))) == 1
    reopened = isolated.patch(url + '/status', headers=headers, data={'status': 'open'}).json()
    assert reopened['resolved_utc'] is None
    assert reopened['fixed_photo'] is None
    assert reopened['resolution_note'] is None
    timeline = isolated.get(url).json()['timeline']
    assert [r['status'] for r in timeline] == ['open', 'resolved', 'open']


def test_photo_pixel_limit_is_enforced_before_decoding():
    raw = photo_bytes()
    with patch.object(Image, 'MAX_IMAGE_PIXELS', 4), pytest.warns(Image.DecompressionBombWarning):
        with pytest.raises(community.HTTPException) as error:
            community._clean_photo(raw)
    assert error.value.status_code == 422


@pytest.mark.parametrize('format', ['JPEG', 'PNG', 'WEBP'])
def test_supported_photo_formats_are_reencoded_without_metadata(format):
    raw = io.BytesIO()
    metadata = Image.Exif()
    metadata[0x010E] = 'Private audit fixture metadata'
    Image.new('RGB', (3, 2), color='white').save(raw, format, exif=metadata)
    cleaned = community._clean_photo(raw.getvalue())
    with Image.open(io.BytesIO(cleaned)) as image:
        assert image.format == 'JPEG'
        assert image.size == (3, 2)
        assert not image.getexif()


@pytest.mark.parametrize('format', ['GIF', 'TIFF'])
def test_unsupported_photo_decoders_are_not_accepted(format):
    raw = io.BytesIO()
    Image.new('RGB', (3, 2)).save(raw, format)
    with pytest.raises(community.HTTPException) as error:
        community._clean_photo(raw.getvalue())
    assert error.value.status_code == 422


def test_failed_resolution_does_not_leave_an_uncommitted_photo(isolated):
    identifier = report(isolated).json()['id']
    with patch.object(community, '_transition', side_effect=RuntimeError('Isolated write failure')):
        with pytest.raises(RuntimeError, match='Isolated write failure'):
            isolated.post(f'/api/v2/community/reports/{identifier}/resolve',
                headers={'X-Admin-Token': 'isolated-audit-desk'},
                files={'fixed_photo': ('fixed.png', photo_bytes(), 'image/png')})
    assert list(community.PHOTO_DIR.glob('*.jpg')) == []
    assert isolated.get(f'/api/v2/community/reports/{identifier}').json()['status'] == 'open'


def test_alert_quota_and_header_ownership_without_url_credentials(isolated):
    for i in range(alerts.SIGNUPS_PER_CLIENT_PER_HOUR):
        response = isolated.post('/api/v2/alerts/subscriptions',
            json={'phone': f'98765432{i:02d}', 'ward': 'L', 'threshold': 201},
            headers={'X-Forwarded-For': f'192.0.2.{i}'})
        assert response.status_code == 201
        assert response.headers['cache-control'] == 'no-store'
    assert isolated.post('/api/v2/alerts/subscriptions', json={
        'phone': '9876543299', 'ward': 'L', 'threshold': 201,
    }, headers={'X-Forwarded-For': '198.51.100.1'}).status_code == 429
    sub = response.json()
    url = f"/api/v2/alerts/subscriptions/{sub['id']}"
    assert isolated.get(url).status_code == 404
    assert isolated.get(url, headers={'X-Subscription-Token': 'wrong'}).status_code == 404
    assert isolated.get(url, params={'token': 'अमान्य'}).status_code == 404
    assert isolated.post(url + '/unsubscribe', json={'token': 'अमान्य'}).status_code == 404
    owned = isolated.get(url, headers={'X-Subscription-Token': sub['token']})
    assert owned.status_code == 200
    assert owned.headers['cache-control'] == 'no-store'
    assert 'phone' not in owned.json()
    assert isolated.get(url, params={'token': sub['token']}).status_code == 200


def test_collector_controls_require_admin_and_public_status_remains_available(isolated):
    collector = Mock()
    collector.status.return_value = {'interval_hours': 1}
    collector.sync_now.return_value = (True, 'Test refresh accepted.')
    app = FastAPI()
    app.include_router(build_router(Path('.'), collector))
    client = TestClient(app)
    with patch('app.stream.diagnose', return_value={'status': 'test'}) as diagnose:
        assert client.get('/api/v2/freshness').status_code == 200
        assert client.get('/api/v2/live-health').status_code == 403
        assert client.get('/api/v2/live-health', headers={'X-Admin-Token': 'isolated-audit-desk'}).status_code == 200
        diagnose.assert_called_once()
        assert client.get('/api/v2/live-health?deep=true').status_code == 403
        assert client.post('/api/v2/sync-now').status_code == 403
        collector.sync_now.assert_not_called()
        assert client.post('/api/v2/sync-now', headers={'X-Admin-Token': 'isolated-audit-desk'}).status_code == 200
        collector.sync_now.assert_called_once()


def test_body_limits_run_before_form_parsing(isolated):
    assert report(isolated, headers={'Content-Length': str(community.MAX_BODY + 1)}).status_code == 413
    assert report(isolated, headers={'Content-Length': 'invalid'}).status_code == 400
    # Benign, small body: verify rejection without exercising a CPU-heavy codec.
    response = isolated.post('/api/v2/community/reports',
        content=b'--boundary--\r\n', headers={'Content-Type': 'multipart/form-data; boundary=boundary; charset=punycode'})
    assert response.status_code == 415


def test_streamed_body_limit_does_not_require_content_length():
    app = FastAPI()
    app.add_middleware(RequestLimitsMiddleware, default_limit=16)

    @app.post('/body')
    async def body(request: Request):
        return {'length': len(await request.body())}

    client = TestClient(app)
    assert client.post('/body', content=iter([b'12345678', b'901234567'])).status_code == 413
    assert client.post('/body', content=b'12345678').json() == {'length': 8}
