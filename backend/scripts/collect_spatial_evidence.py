"""Collect reusable spatial evidence in MySQL; never treat catalogue hits as valid pixels."""

import argparse
import csv
import io
import json
import math
import sys
import time
from collections import Counter
from datetime import datetime, timezone, timedelta
from pathlib import Path
from urllib.parse import urlparse

import httpx
from dotenv import dotenv_values
from shapely import make_valid
from shapely.geometry import box, mapping

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from reconcile_sources import document
from app.database.connection import connect
from app.services.spatial_evidence import BBOX, BACKEND, initialize, audit, osm_geometry

UA = 'Shwas/0.1 (+https://github.com/Gauresh-Karwa/Shwas; Mumbai environmental research)'
ENDPOINTS = ('https://maps.vk.com/osm/tools/overpass/api/interpreter',
             'https://overpass.private.coffee/api/interpreter', 'https://overpass-api.de/api/interpreter')
SELECTORS = {
    'water': ['nwr["natural"="water"]', 'nwr["waterway"="riverbank"]', 'nwr["landuse"="reservoir"]'],
    'coastline': ['way["natural"="coastline"]'],
    'restricted': ['nwr["boundary"="protected_area"]', 'nwr["leisure"="nature_reserve"]', 'nwr["landuse"="salt_pond"]', 'way["aeroway"~"^(runway|taxiway)$"]', 'nwr["access"="military"]', 'nwr["landuse"="military"]'],
    'receptors': ['nwr["amenity"~"^(school|hospital|clinic|college|kindergarten|bus_station)$"]', 'nwr["railway"="station"]', 'nwr["healthcare"~"^(hospital|clinic|centre)$"]'],
    'public_sites': ['nwr["office"="government"]', 'nwr["amenity"="townhall"]', 'nwr["leisure"="park"]', 'nwr["amenity"="school"]["operator:type"="government"]'],
    'emissions': ['way["highway"~"^(motorway|trunk|primary|secondary)(_link)?$"]', 'nwr["landuse"~"^(industrial|landfill|railway|port)$"]', 'nwr["industrial"="refinery"]', 'nwr["man_made"="flare"]', 'nwr["harbour"="yes"]'],
    'roads': ['way["highway"~"^(motorway|trunk|primary|secondary)(_link)?$"]'],
    'waste_sites': ['nwr["landuse"="landfill"]'],
}


def receipt(source, body, metadata):
    with connect() as db:
        with db.cursor() as c:
            result = document(c, source, None, body, metadata)
        db.commit()
    return result


def collect_geo(refresh=False, requested_layers=None):
    reports = []
    bounds = ','.join(map(str, (BBOX[1], BBOX[0], BBOX[3], BBOX[2])))
    for layer, selectors in SELECTORS.items():
        if requested_layers and layer not in requested_layers:
            continue
        with connect() as db:
            with db.cursor() as c:
                c.execute(
                    "SELECT id,feature_count FROM geo_snapshots WHERE layer_name=%s AND interpretation_version='osm_geometry_v2' ORDER BY id DESC LIMIT 1", (layer,))
                old = c.fetchone()
        if old and not refresh:
            reports.append(dict(layer=layer, status='cached', **old))
            continue
        query = '[out:json][timeout:90];(' + ''.join(s + '(' + bounds +
                                                     ');' for s in selectors) + ');out meta geom;'
        if layer == 'coastline':
            query = '[out:json][timeout:30];way[natural=coastline](' + bounds + ');out geom;'
        errors = []
        for endpoint in ENDPOINTS:
            print('Collecting OSM ' + layer + ' from ' + urlparse(endpoint).hostname, flush=True)
            try:
                # Reinterpret existing immutable payloads without another network call.
                cached = None
                if not refresh:
                    with connect() as db:
                        with db.cursor() as c:
                            c.execute(
                                'SELECT d.payload,d.metadata FROM geo_snapshots s JOIN source_documents d ON d.id=s.source_document_id WHERE s.layer_name=%s ORDER BY s.id DESC LIMIT 1', (layer,))
                            cached = c.fetchone()
                if cached:
                    response = httpx.Response(200, content=bytes(cached['payload']))
                    endpoint = json.loads(cached['metadata'])['endpoint']
                else:
                    with httpx.Client(timeout=httpx.Timeout(110, connect=15), headers={'User-Agent': UA}, follow_redirects=True) as client:
                        response = client.get(endpoint, params={'data': query})
                if response.status_code != 200:
                    errors.append(dict(endpoint=endpoint, http_status=response.status_code))
                    continue
                payload = response.json()
                if payload.get('remark') or not isinstance(payload.get('elements'), list):
                    errors.append(dict(endpoint=endpoint, error='incomplete_or_invalid_response'))
                    continue
                features = []
                rejected = []
                for item in payload['elements']:
                    try:
                        g = osm_geometry(item)
                        if not g.is_valid:
                            raise ValueError('Invalid source geometry')
                        if g.is_empty or not g.intersects(box(*BBOX)):
                            continue
                        if layer in ('water', 'restricted') and g.geom_type not in ('Polygon', 'MultiPolygon') and item.get('tags', {}).get('aeroway') not in ('runway', 'taxiway'):
                            # A point is context, not a defensible exclusion boundary.
                            raise ValueError('No polygon for exclusion')
                        key = item['type'] + '/' + str(item['id'])
                        props = {**item.get('tags', {}), 'osm_key': key, 'osm_version': item.get('version'), 'osm_timestamp': item.get(
                            'timestamp'), 'source': 'OpenStreetMap', 'license': 'ODbL-1.0', 'field_verified': False}
                        features.append((key, json.dumps(mapping(g)), json.dumps(props)))
                    except (ValueError, KeyError, TypeError) as e:
                        rejected.append(dict(key=str(item.get('id')), reason=str(e)))
                doc = receipt('osm_geography', response.content, dict(
                    endpoint=endpoint, query=query, layer=layer, bbox=BBOX, license='ODbL-1.0'))
                if not features:
                    errors.append(
                        dict(endpoint=endpoint, error='no_usable_geometries', document_id=doc))
                    continue
                review = dict(status='geometry_checked_not_field_verified', returned_elements=len(payload['elements']), rejected_count=len(
                    rejected), rejected=rejected, scope='Mumbai bounding box; municipal boundary enforced during planning', license='ODbL-1.0', attribution='OpenStreetMap contributors', polygon_completeness_verified=not rejected)
                stamp = payload.get('osm3s', {}).get('timestamp_osm_base')
                stamp = datetime.fromisoformat(stamp.replace(
                    'Z', '+00:00')).replace(tzinfo=None) if stamp else None
                with connect() as db:
                    with db.cursor() as c:
                        c.execute("INSERT IGNORE INTO geo_snapshots(layer_name,source_document_id,source_time_utc,retrieved_at_utc,feature_count,review,interpretation_version) VALUES(%s,%s,%s,UTC_TIMESTAMP(3),%s,%s,'osm_geometry_v2')", (
                            layer, doc, stamp, len(features), json.dumps(review)))
                        c.execute(
                            "SELECT id FROM geo_snapshots WHERE layer_name=%s AND source_document_id=%s AND interpretation_version='osm_geometry_v2'", (layer, doc))
                        sid = c.fetchone()['id']
                        c.executemany('INSERT IGNORE INTO geo_features VALUES(%s,%s,%s,%s)', [
                                      (sid, *row) for row in features])
                    db.commit()
                reports.append(dict(layer=layer, status='stored', snapshot_id=sid,
                               features=len(features), rejected=len(rejected)))
                break
            except (httpx.HTTPError, ValueError) as e:
                errors.append(dict(endpoint=endpoint, error=type(e).__name__))
            finally:
                time.sleep(2)
        else:
            reports.append(dict(layer=layer, status='unavailable', attempts=errors))
    audit('geographic_collection', dict(layers=reports))
    return reports


def planned_registry():
    # Official programme count is verified. The named places below are user-provided
    # candidates; conflicting public reports are not silently promoted to exact sites.
    url = 'https://portal.mcgm.gov.in/irj/go/km/docs/documents/Tenders/ETH/ETH_8000102751_Corri_8000101713_120126.pdf'
    doc = None
    from pypdf import PdfReader
    def valid_tender(body):
        text=' '.join((page.extract_text() or '') for page in PdfReader(io.BytesIO(body)).pages)
        return '2025_MCGM_1243216_1' in text and 'CAAQMS' in text and '05' in text
    with connect() as db:
        with db.cursor() as c:
            c.execute("SELECT id,payload FROM source_documents WHERE source_code='bmc_planned_monitor_tender' ORDER BY id DESC LIMIT 1")
            cached=c.fetchone()
    if cached and valid_tender(bytes(cached['payload'])):doc=cached['id']
    try:
        if doc is None:
            r = httpx.get(url, headers={'User-Agent': UA}, timeout=40, follow_redirects=True)
            if r.status_code == 200 and r.content.startswith(b'%PDF') and valid_tender(r.content):
                doc = receipt('bmc_planned_monitor_tender', r.content, dict(url=url, bid='2025_MCGM_1243216_1',
                              verified_scope='five-unit tender only; exact sites and commissioning not established'))
    except httpx.HTTPError:
        pass
    with connect() as db:
        with db.cursor() as c:
            for name in ('Mulund East', 'Worli', 'Goregaon East', 'Dahisar East', 'Khar West'):
                evidence = dict(programme_bid='2025_MCGM_1243216_1', programme_units=5, programme_count_verified=doc is not None, location_source='user_proposed_list', location_verified=False,
                                commissioning_verified=False, reason='Published location lists differ; require current BMC approved site schedule. No guessed coordinates or artificial buffers.')
                c.execute('INSERT INTO monitor_plans VALUES(%s,%s,%s,NULL,NULL,%s,%s,UTC_TIMESTAMP(3)) ON DUPLICATE KEY UPDATE status=VALUES(status),source_document_id=VALUES(source_document_id),evidence=VALUES(evidence),reviewed_at_utc=VALUES(reviewed_at_utc)',
                          ('bmc_proposal_' + name.lower().replace(' ', '_'), name + ' — proposed BMC monitor', 'location_and_commissioning_unverified', doc, json.dumps(evidence)))
        db.commit()
    return dict(proposals=5, programme_document_id=doc, exact_locations_verified=0)


def nasa_catalog(start, end):
    params = dict(short_name='MCD19A2', version='061', bounding_box=','.join(
        map(str, BBOX)), temporal=f'{start}T00:00:00Z,{end}T23:59:59Z', page_size=2000, page_num=1)
    endpoint = 'https://cmr.earthdata.nasa.gov/search/granules.json'
    r = httpx.get(endpoint, params=params, headers={'User-Agent': UA}, timeout=45)
    r.raise_for_status()
    d = r.json()
    entries = d['feed']['entry']
    doc = receipt('nasa_maiac_catalog', r.content, dict(endpoint=endpoint, parameters=params))
    hits = int(r.headers.get('CMR-Hits', len(entries)))
    return dict(source='MAIAC_MCD19A2_061', start=start, end=end, catalogue_hits=hits, returned=len(entries), pagination_complete=hits == len(entries), days_with_intersecting_granule=len({x['time_start'][:10] for x in entries}), document_id=doc, pixel_quality_verified=False, usable_mumbai_pixel_fraction=None, reason='Tile/granule footprint overlap is not valid city-pixel coverage. Earthdata-authorized science files and AOD_QA must be decoded before model use.')


def sentinel_catalog(start, end, parameter):
    west, south, east, north = BBOX
    polygon = f'{west} {south},{east} {south},{east} {north},{west} {north},{west} {south}'
    expression = f"Collection/Name eq 'SENTINEL-5P' and contains(Name,'L2__{parameter}') and contains(Name,'_OFFL_') and ContentDate/Start ge {start}T00:00:00Z and ContentDate/Start lt {end}T00:00:00Z and OData.CSC.Intersects(area=geography'SRID=4326;POLYGON (({polygon}))')"
    endpoint = 'https://catalogue.dataspace.copernicus.eu/odata/v1/Products'
    r = httpx.get(endpoint, params={'$filter': expression, '$top': 1000,
                  '$count': 'true'}, headers={'User-Agent': UA}, timeout=50)
    r.raise_for_status()
    d = r.json()
    items = d['value']
    doc = receipt('sentinel5p_catalog', r.content, dict(
        endpoint=endpoint, filter=expression, parameter=parameter))
    return dict(source='Sentinel5P_' + parameter, start=start, end_exclusive=end, catalogue_hits=d.get('@odata.count'), returned=len(items), pagination_complete='@odata.nextLink' not in d, days_with_intersecting_granule=len({x['ContentDate']['Start'][:10] for x in items}), document_id=doc, pixel_quality_verified=False, usable_mumbai_pixel_fraction=None, units='mol/m2 column; not surface ug/m3', reason='Science-product QA and pixel footprints not decoded; excluded from prediction features.')


def mosdac_catalog():
    endpoint = 'https://mosdac.gov.in/apios/datasets.json'
    params = dict(datasetId='E06OCM_L2C_AD', startTime='2026-09-01', endTime=datetime.now(timezone.utc).date().isoformat(), boundingBox=','.join(map(str, BBOX)), count=100)
    try:
        response = httpx.get(endpoint, params=params, headers={'User-Agent': UA}, timeout=35)
        doc = receipt('mosdac_catalog', response.content, dict(endpoint=endpoint, parameters=params))
        return dict(source='EOS6_OCM3_AOD', status='catalogue_received' if response.status_code == 200 else 'catalogue_query_unavailable', http_status=response.status_code, document_id=doc, pixel_quality_verified=False, download_requires_account=True, reason='Public search only. A failed query does not prove product absence; pixel quality and 1km resolution remain unverified.', documentation='https://www.mosdac.gov.in/downloadapi-manual')
    except httpx.HTTPError as error:
        return dict(source='EOS6_OCM3_AOD', status='catalogue_query_unavailable', error=type(error).__name__, pixel_quality_verified=False, download_requires_account=True)


def satellite_audit(current_only=False):
    reports = []
    today = datetime.now(timezone.utc).date()
    windows = [] if current_only else [('2026-09-01', '2026-09-30', '2026-10-01'),
                                       ('2026-10-01', '2026-10-31', '2026-11-01'), ('2026-11-01', '2026-11-30', '2026-12-01')]
    if today.isoformat() >= '2026-12-01':
        windows.append(('2026-12-01', today.isoformat(), (today + timedelta(days=1)).isoformat()))
    if current_only:
        with connect() as db:
            with db.cursor() as c:
                c.execute(
                    "SELECT report FROM spatial_evidence_audits WHERE kind='satellite_coverage' ORDER BY id DESC LIMIT 1")
                previous = c.fetchone()
        if previous:
            reports = [r for r in json.loads(previous['report']).get(
                'months', []) if r.get('start') and r['start'] < '2026-12-01']
    for start, end, next_month in windows:
        jobs = [('MAIAC', lambda: nasa_catalog(start, end))] + \
            [(p, lambda p=p: sentinel_catalog(start, next_month, p)) for p in ('NO2', 'CO', 'SO2')]
        for name, call in jobs:
            try:
                result = call()
            except (httpx.HTTPError, ValueError, KeyError) as e:
                result = dict(source=name, start=start,
                              status='unavailable', error=type(e).__name__)
            result['window_complete'] = end < today.isoformat()
            reports.append(result)
            print(json.dumps(result), flush=True)
    reports.append(mosdac_catalog())
    report = dict(months=reports, model_features_promoted=0,
                  policy='Catalogue discovery only. No AOD/column-to-surface conversion or clear-sky coverage claims.')
    audit('satellite_coverage', report)
    return report


def thermal_audit():
    env = dotenv_values(BACKEND / '.env')
    key = env.get('FIRMS_MAP_KEY')
    reports = []
    for source in ('VIIRS_NOAA20_NRT', 'VIIRS_NOAA21_NRT'):
        if not key:
            reports.append(dict(source=source, status='missing_credentials'))
            continue
        endpoint = 'https://firms.modaps.eosdis.nasa.gov/api/area/csv'
        url = f'{endpoint}/{key}/{source}/{",".join(map(str, BBOX))}/5'
        try:
            r = httpx.get(url, headers={'User-Agent': UA}, timeout=50)
            if r.status_code != 200 or key.encode() in r.content:
                raise ValueError('invalid_response_http_' + str(r.status_code))
            reader = csv.DictReader(io.StringIO(r.text))
            if not {'latitude', 'longitude', 'acq_date', 'acq_time', 'confidence'}.issubset(reader.fieldnames or []):
                raise ValueError('invalid_csv_schema')
            rows = []
            for item in reader:
                lat, lon = float(item['latitude']), float(item['longitude'])
                if not (BBOX[0] <= lon <= BBOX[2] and BBOX[1] <= lat <= BBOX[3]):
                    raise ValueError('out_of_scope_detection')
                timestamp = datetime.strptime(
                    item['acq_date'] + ' ' + item['acq_time'].zfill(4), '%Y-%m-%d %H%M')
                if timestamp > datetime.now(timezone.utc).replace(tzinfo=None):
                    raise ValueError('future_acquisition')
                rows.append((source, timestamp, lat, lon, float(item['frp']) if item.get(
                    'frp') else None, item['confidence'], json.dumps(item)))
            doc = receipt('firms_thermal', r.content, dict(endpoint=endpoint,
                          source=source, bbox=BBOX, days=5, key_redacted=True))
            with connect() as db:
                with db.cursor() as c:
                    if rows:
                        c.executemany('INSERT IGNORE INTO thermal_observations VALUES(%s,%s,%s,%s,%s,%s,%s,%s)', [
                                      (doc, *row) for row in rows])
                db.commit()
            reports.append(dict(source=source, status='stored', observations=len(
                rows), document_id=doc, confirmed_incidents=0))
        except (httpx.HTTPError, ValueError, KeyError) as e:
            reports.append(dict(source=source, status='unavailable', error=type(e).__name__))
    report = dict(feeds=reports, policy='Thermal observations, not confirmed fires or waste burning. Known industrial sources are context, never blanket-deleted. No detection does not establish no fire.')
    audit('thermal_collection', report)
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('task', choices=['geography', 'satellites', 'thermal', 'all'])
    parser.add_argument('--refresh', action='store_true')
    parser.add_argument('--layers', help='Optional comma-separated geography layers')
    parser.add_argument('--current-only', action='store_true',
                        help='Append current-month catalogue checks to existing historical audit')
    args = parser.parse_args()
    initialize()
    if args.task in ('geography', 'all'):
        print(json.dumps(planned_registry()), flush=True)
        requested = args.layers.split(',') if args.layers else None
        if requested and any(k not in SELECTORS for k in requested):
            raise ValueError('Unknown geographic layer')
        print(json.dumps(collect_geo(args.refresh, requested)), flush=True)
    if args.task in ('satellites', 'all'):
        satellite_audit(args.current_only)
    if args.task in ('thermal', 'all'):
        print(json.dumps(thermal_audit()), flush=True)
