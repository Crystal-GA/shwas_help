"""Restore a new local database from the supplied, checksummed reference files.

Keeps the station IDs and exclusions used by the supplied model. Reuses the
existing workbook/CSV import and source-selection code; no training or API calls.
"""

import argparse
import csv
import hashlib
import json
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path, PureWindowsPath

BACKEND = Path(__file__).resolve().parents[1]
PROJECT = BACKEND.parent
sys.path.insert(0, str(BACKEND))
sys.path.insert(0, str(BACKEND / 'scripts'))

from app.database.connection import connect
from helpers.serialization import encoded, utc
from helpers.sql import statements
from reconcile_sources import document, initialize
from import_mumbai import read_export, UNIT_REFERENCE


def saved_report(name):
    originals = PROJECT / '.local' / 'reference-reports'
    originals.mkdir(parents=True, exist_ok=True)
    target = originals / name
    if not target.exists():
        shutil.copy2(BACKEND / 'reports' / name, target)
    return json.loads(target.read_text(encoding='utf-8'))


def reference_file(name, checksum):
    matches = list((PROJECT / 'data/download/cpcb').rglob(name))
    for path in matches:
        if hashlib.sha256(path.read_bytes()).hexdigest() == checksum:
            return path
    raise ValueError('Missing or changed reference workbook: ' + name)


def restore_registry():
    completion = saved_report('mumbai_data_completion.json')
    readiness = saved_report('data_readiness.json')
    saved_report('station_downloads.json')
    metadata = json.loads((BACKEND / 'reports/source_audit/openaq_locations.json').read_text(encoding='utf-8'))['results']
    manifests = saved_report('station_downloads.json')
    reviews = {r['station_id']: r for r in readiness['station_truth_status']}
    checked = {}
    for station in completion['stations']:
        for entry in station['files']:
            checked[entry['file']] = reference_file(entry['file'], entry['sha256'])
    print(f'Verified {len(checked)} workbook checksums.', flush=True)
    with connect() as db:
        with db.cursor() as c:
            c.execute("SELECT GET_LOCK('shwas_v2_source_sync',0) acquired")
            if c.fetchone()['acquired'] != 1:
                raise RuntimeError('A source sync is running. Stop Shwas and let it finish before restoring data.')
            print('Applying existing SQL schema.', flush=True)
            for path in sorted((BACKEND / 'sql').glob('*.sql')):
                for statement in statements(path.read_text(encoding='utf-8-sig')):
                    c.execute(statement)
            initialize(c)
            c.execute("INSERT IGNORE INTO sources(code,name,base_url) VALUES('openaq','OpenAQ v3','https://api.openaq.org/v3')")
            c.execute('SELECT id,code FROM sources')
            source_ids = {r['code']: r['id'] for r in c.fetchall()}
            for station in completion['stations']:
                sid, name = station['station_id'], station['station']
                review = reviews[sid]
                verified = review['coordinate_status'] == 'verified_existing_metadata'
                candidates = [m for m in metadata if m['name'] == name and m.get('provider', {}).get('name') == 'CPCB' and m.get('isMonitor')]
                if verified and len(candidates) != 1:
                    raise ValueError('Ambiguous saved station identity: ' + name)
                meta = candidates[0] if verified else None
                source = 'openaq' if meta else 'cpcb_export'
                location = meta['id'] if meta else station['cpcb_site_id']
                coords = meta.get('coordinates') or {} if meta else {}
                c.execute('SELECT id,name,upstream_location_id,source_id FROM stations WHERE id=%s OR name=%s', (sid, name))
                previous = c.fetchall()
                if previous and (len(previous) != 1 or previous[0]['id'] != sid or previous[0]['name'] != name or previous[0]['upstream_location_id'] != location or previous[0]['source_id'] != source_ids[source]):
                    raise ValueError('Existing station identity conflicts with the supplied model: ' + name)
                if not previous:
                    c.execute('INSERT INTO stations(id,source_id,upstream_location_id,name,provider_name,owner_name,latitude,longitude,timezone,is_monitor,is_mobile,metadata,retrieved_at_utc) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,1,0,%s,%s)',
                              (sid, source_ids[source], location, name, 'CPCB', (meta.get('owner') or {}).get('name') if meta else name.rsplit(' - ', 1)[-1], coords.get('latitude'), coords.get('longitude'), 'Asia/Kolkata', encoded(meta or {'identity_namespace':'CPCB site ID','site_id':location,'coordinates_status':'not_supplied_in_export'}), datetime.now(timezone.utc).replace(tzinfo=None)))
                first = station['files'][0]
                path = checked[first['file']]
                export = read_export(path, {name: location})
                evidence = document(c, 'cpcb_export', path.relative_to(PROJECT).as_posix(), path.read_bytes(), {**export['metadata'], 'unit_basis': UNIT_REFERENCE, 'unit_interpretation':'protocol; workbook has no explicit units'})
                c.execute("INSERT IGNORE INTO station_source_identifiers VALUES('cpcb_export',%s,%s,%s,%s)", (str(station['cpcb_site_id']), sid, name, evidence))
                c.execute('SELECT * FROM station_data_reviews WHERE station_id=%s', (sid,))
                if not c.fetchone():
                    c.execute('INSERT INTO station_data_reviews VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)', (sid, review['period_start_utc'], review['period_end_exclusive_utc'], review['status'], review['coordinate_status'], review['training_truth_eligible'], review['spatial_truth_eligible'], encoded({'restored_from':'data_readiness.json','saved_review':review}), datetime.now(timezone.utc).replace(tzinfo=None)))
                if meta:
                    manifest = manifests.get(str(location))
                    if not manifest:
                        raise ValueError('Saved sensor manifest missing: ' + name)
                    sensors = {s['id']: s for s in meta['sensors']}
                    for item in manifest['files']:
                        sensor = sensors[item['sensor_id']]
                        parameter = sensor['parameter']
                        csv_path = PROJECT / 'data/download/openaq' / str(location) / PureWindowsPath(item['csv_path']).name
                        if hashlib.sha256(csv_path.read_bytes()).hexdigest() != item['csv_sha256']:
                            raise ValueError('Saved CSV checksum mismatch')
                        with csv_path.open(encoding='utf-8-sig', newline='') as file:
                            actual = json.loads(next(csv.DictReader(file))['parameter'])
                        # Some old manifest display-unit strings lost Unicode characters.
                        # Require the checksummed CSV and original sensor metadata to agree.
                        if parameter['name'] != item['parameter'] or actual['id'] != parameter['id'] or actual['name'] != parameter['name'] or actual['units'] != parameter['units']:
                            raise ValueError('Saved sensor manifest identity or unit mismatch')
                        c.execute('INSERT IGNORE INTO sensors(source_id,station_id,upstream_sensor_id,parameter_id,parameter_name,original_unit,sensor_name,metadata,retrieved_at_utc) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)', (source_ids['openaq'], sid, sensor['id'], parameter['id'], parameter['name'], parameter['units'], sensor.get('name'), encoded(sensor), utc(item['retrieved_at_utc'])))
            policy = readiness['data_use_policy']
            c.execute('INSERT IGNORE INTO data_use_policies(policy_sha256,policy_version,definition) VALUES(%s,%s,%s)', (policy['policy_sha256'], policy['version'], encoded(policy['definition'])))
        db.commit()
    print('Restored 26 original station IDs, saved reviews, sensor identities and data-use policy.', flush=True)


def restore_openaq():
    import pymysql
    from dotenv import dotenv_values
    from import_samples import load
    from helpers.bulk_restore import ImportCursor
    env = dotenv_values(BACKEND / '.env')
    manifests = saved_report('station_downloads.json')
    with connect() as db:
        with db.cursor() as c:
            c.execute("SELECT station_id,upstream_location_id FROM mumbai_station_catalog WHERE original_identity_source='openaq' ORDER BY station_id")
            locations = [(r['station_id'], r['upstream_location_id']) for r in c.fetchall()]
    with pymysql.connect(host='127.0.0.1', port=3306, user=env['MYSQL_USER'], password=env['MYSQL_PASSWORD'], database='shwas_v2', charset='utf8mb4', read_timeout=90, write_timeout=90) as db:
        with db.cursor() as c:
            c.execute("SELECT GET_LOCK('shwas_v2_source_sync',0)")
            if c.fetchone()[0] != 1:
                raise RuntimeError('A source sync is running. Stop Shwas and let it finish before restoring data.')
        db.commit()
        for index, (station_id, location) in enumerate(locations, 1):
            manifest = manifests[str(location)]
            files = []
            for original in manifest['files']:
                sample = dict(original)
                # Saved receipts retain their original paths. Relocate only this import argument.
                path = PROJECT / 'data/download/openaq' / str(location) / PureWindowsPath(sample['csv_path']).name
                sample['csv_path'] = str(path)
                files.append(sample)
            print(f'Importing saved OpenAQ station {index}/{len(locations)}: {manifest["station_name"]}', flush=True)
            with db.cursor() as c:
                batch = ImportCursor(c, station_id)
                load(batch, files)
                batch.flush()
            db.commit()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--registry-only', action='store_true', help='Prepare schema and exact saved identities only.')
    parser.add_argument('--skip-openaq-history', action='store_true', help='Restore workbooks now; live collection can fill recent OpenAQ history.')
    args = parser.parse_args()
    restore_registry()
    if not args.registry_only:
        import import_mumbai
        import_mumbai.main()
        if not args.skip_openaq_history:
            restore_openaq()
    print('Local data restoration completed. Models and AQI rules were not changed.', flush=True)


if __name__ == '__main__':
    main()
