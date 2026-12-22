"""Display-only fallbacks. Historical exports never become live model inputs."""

import math
from app.services.reading_provenance import decoded, hour_record
from app.database.connection import connect
from app.expanded import POLS, UNITS, HOUR
from app.aqi import category


def initialize_indexes():
    """Keep latest-record lookups bounded as the source archive grows."""
    indexes = [
        ('reconciled_hourly','ix_reconciled_station_time','station_id,interval_start_utc,parameter_name,policy_id'),
        ('cpcb_export_values','ix_export_station_kind_time','station_id,value_kind,interval_start_utc,id,reported_value'),
        ('aqi_pollutant_windows','ix_aqi_window_lookup','station_id,run_id,issue_time_utc,parameter_name'),
        ('cpcb_export_values','ix_export_concentration_record','station_id,parameter_name,value_kind,semantics_verified,interpreted_unit,reported_value,interval_start_utc,id,interval_end_utc'),
    ]
    with connect() as db:
        with db.cursor() as c:
            for table,name,columns in indexes:
                c.execute(f'SHOW INDEX FROM {table} WHERE Key_name=%s',(name,))
                if not c.fetchone():
                    c.execute(f'CREATE INDEX {name} ON {table} ({columns})')
        db.commit()


def fill_latest(stations, cutoff):
    with connect() as db:
        with db.cursor() as c:
            for station in stations:
                sid = station['id']
                for p in POLS:
                    current = station['current_pollutants'][p]
                    if current['value'] is not None and math.isfinite(current['value']):
                        continue
                    c.execute(
                        "SELECT selected_value value,selected_unit unit,interval_end_utc observed_at_utc,interval_start_utc,interval_end_utc,selected_source source,selected_record_id source_record_id,details_text "
                        "FROM reconciled_hourly r WHERE station_id=%s AND parameter_name=%s AND eligible=1 "
                        "AND selected_value IS NOT NULL AND selected_unit=%s AND interval_end_utc<=%s AND policy_id=("
                        "SELECT MAX(n.policy_id) FROM reconciled_hourly n WHERE n.station_id=r.station_id "
                        "AND n.parameter_name=r.parameter_name AND n.interval_start_utc=r.interval_start_utc) "
                        "ORDER BY interval_start_utc DESC LIMIT 1", (sid,p,UNITS[p],cutoff))
                    row = c.fetchone()
                    if not row:
                        c.execute(
                            "SELECT reported_value value,interpreted_unit unit,interval_end_utc observed_at_utc,interval_start_utc,interval_end_utc,id source_record_id,"
                            "'cpcb_export_display_only' source FROM cpcb_export_values WHERE station_id=%s "
                            "AND parameter_name=%s AND value_kind='concentration' AND semantics_verified=1 "
                            "AND interpreted_unit=%s AND reported_value>=0 AND interval_end_utc<=%s "
                            "ORDER BY interval_start_utc DESC,id DESC LIMIT 1",(sid,p,UNITS[p],cutoff))
                        row = c.fetchone()
                    if row and row['unit']==UNITS[p]:
                        current.update(row)
                        current.update(hour_record(row))
                        current.pop('details_text',None)
                        current['age_hours']=(cutoff-row['observed_at_utc'])/HOUR
                        current['status']='last_available'
                aqi=station['aqi']
                if aqi['aqi'] is None:
                    c.execute(
                        "SELECT aqi,issue_time_utc,run_id,details_text FROM calculated_station_aqi a WHERE station_id=%s AND aqi IS NOT NULL "
                        "AND status='calculated' AND issue_time_utc<=%s AND run_id=(SELECT MAX(n.run_id) FROM "
                        "calculated_station_aqi n WHERE n.station_id=a.station_id AND n.issue_time_utc=a.issue_time_utc) "
                        "ORDER BY issue_time_utc DESC LIMIT 1",(sid,cutoff))
                    calculated=c.fetchone()
                    c.execute("SELECT reported_value aqi,interval_start_utc issue_time_utc FROM cpcb_export_values WHERE station_id=%s AND value_kind='official_aqi' AND reported_value>=0 AND interval_start_utc<=%s ORDER BY interval_start_utc DESC,id DESC LIMIT 1",(sid,cutoff))
                    official=c.fetchone()
                    candidates=[(r,source) for r,source in [
                        (calculated if sid != 36 else None,'calculated_last_available'),
                        (official,'official_export_last_available')] if r]
                    if candidates:
                        row,source=max(candidates,key=lambda item:(item[0]['issue_time_utc'],item[1]=='official_export_last_available'))
                        # A historical AQI must not inherit today's dominant pollutants/windows.
                        aqi.pop('pollutants',None)
                        aqi.pop('dominant_pollutants',None)
                        aqi.pop('valid_pollutants',None)
                        aqi.pop('flags',None)
                        saved=decoded(row.get('details_text'))
                        aqi.update({k:saved[k] for k in ('dominant_pollutants','valid_pollutants','flags') if k in saved})
                        aqi.update(row,status='last_available',source=source,category=category(row['aqi']))
                        aqi.pop('details_text',None)
                        if source=='calculated_last_available' and row.get('run_id'):
                            c.execute('SELECT details_text FROM aqi_pollutant_windows WHERE station_id=%s AND run_id=%s AND issue_time_utc=%s ORDER BY parameter_name',(sid,row['run_id'],row['issue_time_utc']))
                            aqi['pollutants']=[decoded(r['details_text']) for r in c.fetchall()]
                times=[v['observed_at_utc'] for v in station['current_pollutants'].values() if v['value'] is not None and v.get('observed_at_utc')]
                station['latest_observed_at_utc']=max(times) if times else None
                station['has_source_readings']=bool(times)
                station['data_status']='recent' if any(v['value'] is not None and v.get('age_hours') is not None and v['age_hours']<=3 for v in station['current_pollutants'].values()) else 'last_available' if times else 'source_empty'
    return stations
