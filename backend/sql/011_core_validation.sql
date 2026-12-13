USE `shwas_v2`;
CREATE TABLE IF NOT EXISTS forward_evaluation_protocols (
 protocol_sha256 CHAR(64) PRIMARY KEY,
 frozen_at_utc DATETIME(3) NOT NULL,
 origin_start_utc DATETIME(3) NOT NULL,
 origin_end_exclusive_utc DATETIME(3) NOT NULL,
 definition_text LONGTEXT NOT NULL,
 CHECK(JSON_VALID(definition_text))
) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS prospective_spatial_estimates (
 id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
 cycle_id BIGINT UNSIGNED NOT NULL,
 snapshot_id BIGINT UNSIGNED NOT NULL,
 protocol_sha256 CHAR(64) NOT NULL,
 code_sha256 CHAR(64) NOT NULL,
 model_sha256 CHAR(64) NOT NULL,
 station_id BIGINT UNSIGNED NOT NULL,
 track VARCHAR(40) NOT NULL,
 evaluation_mode VARCHAR(40) NOT NULL,
 model VARCHAR(40) NOT NULL,
 issued_at_utc DATETIME(3) NOT NULL,
 target_time_utc DATETIME(3) NOT NULL,
 outage_hours TINYINT UNSIGNED NOT NULL,
 drop_fraction DOUBLE NOT NULL,
 parameter_name VARCHAR(20) NOT NULL,
 point_estimate DOUBLE NOT NULL,
 intervals JSON NOT NULL,
 evidence JSON NOT NULL,
 UNIQUE KEY uq_live_spatial(protocol_sha256,code_sha256,station_id,track,evaluation_mode,model,target_time_utc,outage_hours,drop_fraction,parameter_name),
 FOREIGN KEY(snapshot_id) REFERENCES prospective_snapshots(id),
 CHECK(point_estimate>=0)
) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS prospective_spatial_outcomes (
 estimate_id BIGINT UNSIGNED NOT NULL,
 recorded_at_utc DATETIME(3) NOT NULL,
 source_record_sha256 CHAR(64) NOT NULL,
 actual_value DOUBLE NOT NULL,
 evidence JSON NOT NULL,
 PRIMARY KEY(estimate_id,source_record_sha256),
 FOREIGN KEY(estimate_id) REFERENCES prospective_spatial_estimates(id)
) ENGINE=InnoDB;
