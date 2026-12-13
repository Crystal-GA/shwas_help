USE `shwas_v2`;
CREATE TABLE IF NOT EXISTS source_documents (
 id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
 source_code VARCHAR(40) NOT NULL,
 artifact_path VARCHAR(512) NULL,
 sha256 CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 retrieved_at_utc DATETIME(3) NOT NULL,
 payload LONGBLOB NOT NULL,
 metadata JSON NOT NULL,
 UNIQUE KEY uq_source_document (source_code,sha256)
) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS cpcb_export_values (
 id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
 document_id BIGINT UNSIGNED NOT NULL,
 station_id BIGINT UNSIGNED NOT NULL,
 provider_column VARCHAR(80) NOT NULL,
 parameter_name VARCHAR(80) NOT NULL,
 value_kind VARCHAR(40) NOT NULL,
 interval_start_utc DATETIME(3) NOT NULL,
 interval_end_utc DATETIME(3) NOT NULL,
 reported_value DOUBLE NULL,
 reported_unit VARCHAR(40) NULL,
 interpreted_unit VARCHAR(40) NULL,
 semantics_verified BOOLEAN NOT NULL,
 content_sha256 CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 UNIQUE KEY uq_export_value (document_id,station_id,provider_column,interval_start_utc),
 KEY ix_export_lookup (station_id,parameter_name,interval_start_utc),
 FOREIGN KEY (document_id) REFERENCES source_documents(id),
 FOREIGN KEY (station_id) REFERENCES stations(id)
) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS reconciled_hourly (
 id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
 policy_id BIGINT UNSIGNED NOT NULL,
 station_id BIGINT UNSIGNED NOT NULL,
 parameter_name VARCHAR(80) NOT NULL,
 interval_start_utc DATETIME(3) NOT NULL,
 interval_end_utc DATETIME(3) NOT NULL,
 selected_value DOUBLE NULL,
 selected_unit VARCHAR(40) NULL,
 selected_source VARCHAR(40) NULL,
 selected_record_id BIGINT UNSIGNED NULL,
 eligible BOOLEAN NOT NULL,
 details_text LONGTEXT NOT NULL,
 content_sha256 CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 UNIQUE KEY uq_reconciled_hour (policy_id,station_id,parameter_name,interval_start_utc),
 KEY ix_reconciled_current (station_id,parameter_name,interval_start_utc,policy_id),
 FOREIGN KEY (policy_id) REFERENCES normalization_policies(id),
 FOREIGN KEY (station_id) REFERENCES stations(id),
 CHECK (JSON_VALID(details_text))
) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS source_poll_attempts (
 id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
 source_code VARCHAR(40) NOT NULL,
 upstream_sensor_id BIGINT UNSIGNED NULL,
 attempted_at_utc DATETIME(3) NOT NULL,
 completed_at_utc DATETIME(3) NOT NULL,
 status VARCHAR(40) NOT NULL,
 latest_observed_at_utc DATETIME(3) NULL,
 details JSON NOT NULL,
 KEY ix_poll_source (source_code,attempted_at_utc)
) ENGINE=InnoDB;

CREATE OR REPLACE VIEW source_current_health AS
SELECT id,source_code,upstream_sensor_id,attempted_at_utc,completed_at_utc,status,latest_observed_at_utc,
 TIMESTAMPDIFF(SECOND,latest_observed_at_utc,UTC_TIMESTAMP()) / 3600.0 AS reading_age_hours,
 CASE WHEN status='stored' AND latest_observed_at_utc IS NOT NULL
           AND latest_observed_at_utc<=UTC_TIMESTAMP()
           AND TIMESTAMPDIFF(SECOND,latest_observed_at_utc,UTC_TIMESTAMP())<=10800
      THEN 'recent_measurements'
      WHEN status='stored' THEN 'stale_or_missing_measurements'
      WHEN status='stored_semantics_pending' THEN 'semantics_pending'
      ELSE 'feed_unavailable' END AS current_state,
 details
FROM (SELECT p.*,ROW_NUMBER() OVER(PARTITION BY source_code,upstream_sensor_id ORDER BY id DESC) rank_latest
      FROM source_poll_attempts p) ranked WHERE rank_latest=1;

CREATE OR REPLACE VIEW current_reconciled_hourly AS
SELECT h.* FROM reconciled_hourly h WHERE h.policy_id=(
 SELECT latest.policy_id FROM reconciled_hourly latest
 WHERE latest.station_id=h.station_id AND latest.parameter_name=h.parameter_name AND latest.interval_start_utc=h.interval_start_utc
 ORDER BY latest.policy_id DESC LIMIT 1);
CREATE OR REPLACE VIEW current_normalized_hourly AS
SELECT h.* FROM normalized_hourly h WHERE h.policy_id=(
 SELECT latest.policy_id FROM normalized_hourly latest
 WHERE latest.sensor_id=h.sensor_id AND latest.interval_start_utc=h.interval_start_utc
 ORDER BY latest.policy_id DESC LIMIT 1);
CREATE OR REPLACE VIEW current_station_aqi AS
SELECT h.* FROM calculated_station_aqi h WHERE h.run_id=(
 SELECT latest.run_id FROM calculated_station_aqi latest
 WHERE latest.station_id=h.station_id AND latest.issue_time_utc=h.issue_time_utc
 ORDER BY latest.run_id DESC LIMIT 1);
