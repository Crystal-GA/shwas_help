USE `shwas_v2`;
CREATE TABLE IF NOT EXISTS station_source_identifiers (
 source_code VARCHAR(40) NOT NULL,
 provider_station_id VARCHAR(80) NOT NULL,
 station_id BIGINT UNSIGNED NOT NULL,
 provider_station_name VARCHAR(255) NOT NULL,
 evidence_document_id BIGINT UNSIGNED NOT NULL,
 PRIMARY KEY (source_code,provider_station_id),
 UNIQUE KEY uq_station_identity (source_code,station_id),
 FOREIGN KEY (station_id) REFERENCES stations(id),
 FOREIGN KEY (evidence_document_id) REFERENCES source_documents(id)
) ENGINE=InnoDB;
CREATE OR REPLACE VIEW mumbai_cpcb_fields AS
SELECT s.name station,e.* FROM cpcb_export_values e
JOIN stations s ON s.id=e.station_id
JOIN station_source_identifiers m ON m.station_id=s.id AND m.source_code='cpcb_export';
CREATE OR REPLACE VIEW mumbai_current_pollutants AS
SELECT s.name station,r.* FROM current_reconciled_hourly r
JOIN stations s ON s.id=r.station_id
JOIN station_source_identifiers m ON m.station_id=s.id AND m.source_code='cpcb_export';
CREATE OR REPLACE VIEW mumbai_current_aqi AS
SELECT s.name station,a.* FROM current_station_aqi a
JOIN stations s ON s.id=a.station_id
JOIN station_source_identifiers m ON m.station_id=s.id AND m.source_code='cpcb_export';
CREATE OR REPLACE VIEW mumbai_cpcb_weather AS
SELECT station,provider_column,parameter_name,interval_start_utc,interval_end_utc,
 reported_value,reported_unit,interpreted_unit,semantics_verified,document_id,
 CASE WHEN interpreted_unit IS NULL THEN 'unit_unresolved' ELSE 'protocol_interpreted' END unit_status
FROM mumbai_cpcb_fields WHERE value_kind='weather_or_other';
CREATE OR REPLACE VIEW mumbai_station_catalog AS
SELECT m.provider_station_id cpcb_site_id,s.id station_id,s.name,s.provider_name,s.owner_name,
 so.code original_identity_source,s.upstream_location_id,s.latitude,s.longitude,s.timezone,
 CASE WHEN s.latitude IS NULL OR s.longitude IS NULL THEN 'coordinates_missing' ELSE 'coordinates_available' END geographic_status,
 m.evidence_document_id
FROM station_source_identifiers m JOIN stations s ON s.id=m.station_id JOIN sources so ON so.id=s.source_id
WHERE m.source_code='cpcb_export';
CREATE OR REPLACE VIEW mumbai_cpcb_file_coverage AS
SELECT station,document_id,parameter_name,value_kind,interpreted_unit,semantics_verified,
 COUNT(*) returned_slots,SUM(reported_value IS NOT NULL) reported_values,SUM(reported_value IS NULL) missing_values,
 MIN(interval_start_utc) first_interval_utc,MAX(interval_end_utc) last_interval_utc
FROM mumbai_cpcb_fields GROUP BY station,document_id,parameter_name,value_kind,interpreted_unit,semantics_verified;
CREATE OR REPLACE VIEW mumbai_official_aqi AS
SELECT s.name station,e.station_id,e.interval_start_utc issue_time_utc,e.reported_value official_aqi,
 e.document_id,CASE WHEN e.reported_value IS NULL THEN 'unavailable' ELSE 'official_export' END status
FROM cpcb_export_values e JOIN stations s ON s.id=e.station_id
JOIN station_source_identifiers m ON m.station_id=s.id AND m.source_code='cpcb_export'
WHERE e.value_kind='official_aqi' AND e.id=(
 SELECT latest.id FROM cpcb_export_values latest
 WHERE latest.station_id=e.station_id AND latest.parameter_name='aqi' AND latest.interval_start_utc=e.interval_start_utc
 ORDER BY latest.id DESC LIMIT 1);
CREATE OR REPLACE VIEW mumbai_source_health AS
SELECT h.* FROM source_current_health h
WHERE h.upstream_sensor_id IS NULL OR EXISTS (
 SELECT 1 FROM sensors se JOIN station_source_identifiers m ON m.station_id=se.station_id AND m.source_code='cpcb_export'
 WHERE se.upstream_sensor_id=h.upstream_sensor_id);
