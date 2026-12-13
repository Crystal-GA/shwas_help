USE `shwas_v2`;
CREATE TABLE IF NOT EXISTS weather_forecast_runs (
 id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
 model VARCHAR(80) NOT NULL,
 model_initialization_time_utc DATETIME(3) NOT NULL,
 forecast_issue_time_utc DATETIME(3) NOT NULL COMMENT 'Declared application issue time, not provider publication time',
 provider_available_at_utc DATETIME(3) NULL,
 availability_status VARCHAR(80) NOT NULL,
 availability_assumption_hours DOUBLE NULL,
 source_document_id BIGINT UNSIGNED NOT NULL,
 retrieved_at_utc DATETIME(3) NOT NULL,
 request_sha256 CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 UNIQUE KEY uq_weather_request (request_sha256),
 FOREIGN KEY (source_document_id) REFERENCES source_documents(id),
 CHECK (forecast_issue_time_utc >= model_initialization_time_utc)
) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS weather_forecast_hours (
 run_id BIGINT UNSIGNED NOT NULL,
 station_id BIGINT UNSIGNED NOT NULL,
 valid_time_utc DATETIME(3) NOT NULL,
 requested_latitude DOUBLE NOT NULL,
 requested_longitude DOUBLE NOT NULL,
 model_grid_latitude DOUBLE NOT NULL,
 model_grid_longitude DOUBLE NOT NULL,
 values_json JSON NOT NULL,
 units_json JSON NOT NULL,
 content_sha256 CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 PRIMARY KEY (run_id,station_id,valid_time_utc),
 KEY ix_weather_station_time (station_id,valid_time_utc,run_id),
 FOREIGN KEY (run_id) REFERENCES weather_forecast_runs(id),
 FOREIGN KEY (station_id) REFERENCES stations(id)
) ENGINE=InnoDB;
CREATE OR REPLACE VIEW weather_verified_as_issued AS
SELECT r.model,r.model_initialization_time_utc,r.forecast_issue_time_utc,r.provider_available_at_utc,h.*
FROM weather_forecast_runs r JOIN weather_forecast_hours h ON h.run_id=r.id
WHERE r.availability_status IN ('verified_publication','observed_available') AND r.provider_available_at_utc IS NOT NULL AND r.provider_available_at_utc<=r.forecast_issue_time_utc
 AND r.model_initialization_time_utc<=r.forecast_issue_time_utc AND h.valid_time_utc>r.forecast_issue_time_utc;
CREATE OR REPLACE VIEW mumbai_source_latency AS
SELECT h.*,
 CASE WHEN h.source_code='openaq_hours' THEN (
 SELECT TIMESTAMPDIFF(MICROSECOND,r.interval_end_utc,r.retrieved_at_utc)/60000000.0 FROM raw_observations r
 JOIN sensors se ON se.id=r.sensor_id WHERE se.upstream_sensor_id=h.upstream_sensor_id AND r.interval_end_utc=h.latest_observed_at_utc
 ORDER BY r.interval_start_utc DESC,r.interval_end_utc DESC,r.revision DESC LIMIT 1)
 WHEN h.source_code='openaq' THEN (
 SELECT TIMESTAMPDIFF(MICROSECOND,q.interval_end_utc,q.retrieved_at_utc)/60000000.0 FROM quarter_hour_observations q
 JOIN sensors se ON se.id=q.sensor_id WHERE se.upstream_sensor_id=h.upstream_sensor_id AND q.interval_end_utc=h.latest_observed_at_utc
 ORDER BY q.interval_start_utc DESC,q.interval_end_utc DESC,q.revision DESC LIMIT 1) ELSE NULL END ingestion_lag_minutes,
 TIMESTAMPDIFF(MICROSECOND,h.latest_observed_at_utc,UTC_TIMESTAMP(3))/60000000.0 reading_age_minutes
FROM source_current_health h
WHERE h.upstream_sensor_id IS NULL OR EXISTS (
 SELECT 1 FROM sensors se JOIN station_source_identifiers m ON m.station_id=se.station_id AND m.source_code='cpcb_export' WHERE se.upstream_sensor_id=h.upstream_sensor_id);
CREATE OR REPLACE VIEW mumbai_source_health AS SELECT * FROM mumbai_source_latency;
CREATE TABLE IF NOT EXISTS station_data_reviews (
 station_id BIGINT UNSIGNED NOT NULL,
 period_start_utc DATETIME(3) NOT NULL,
 period_end_exclusive_utc DATETIME(3) NOT NULL,
 source_status VARCHAR(80) NOT NULL,
 coordinate_status VARCHAR(80) NOT NULL,
 training_truth_eligible BOOLEAN NOT NULL,
 spatial_truth_eligible BOOLEAN NOT NULL,
 evidence_json JSON NOT NULL,
 reviewed_at_utc DATETIME(3) NOT NULL,
 PRIMARY KEY (station_id,period_start_utc,period_end_exclusive_utc),
 FOREIGN KEY (station_id) REFERENCES stations(id)
) ENGINE=InnoDB;
CREATE OR REPLACE VIEW mumbai_station_truth_status AS
SELECT s.name station,r.* FROM station_data_reviews r
JOIN stations s ON s.id=r.station_id
JOIN station_source_identifiers m ON m.station_id=s.id AND m.source_code='cpcb_export';
