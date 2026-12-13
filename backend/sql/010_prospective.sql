USE `shwas_v2`;
CREATE TABLE IF NOT EXISTS prospective_cycles (
 id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
 started_at_utc DATETIME(3) NOT NULL,
 completed_at_utc DATETIME(3) NULL,
 status VARCHAR(40) NOT NULL,
 details JSON NOT NULL
) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS prospective_snapshots (
 id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
 captured_at_utc DATETIME(3) NOT NULL,
 feature_origin_utc DATETIME(3) NOT NULL,
 input_sha256 CHAR(64) NOT NULL,
 payload JSON NOT NULL,
 payload_text LONGTEXT NULL,
 UNIQUE KEY uq_prospective_snapshot(input_sha256)
) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS prospective_predictions (
 id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
 cycle_id BIGINT UNSIGNED NOT NULL,
 snapshot_id BIGINT UNSIGNED NOT NULL,
 station_id BIGINT UNSIGNED NOT NULL,
 track VARCHAR(40) NOT NULL,
 model VARCHAR(40) NOT NULL,
 model_sha256 CHAR(64) NOT NULL,
 code_sha256 CHAR(64) NOT NULL,
 issued_at_utc DATETIME(3) NOT NULL,
 feature_origin_utc DATETIME(3) NOT NULL,
 horizon_hours TINYINT UNSIGNED NOT NULL,
 target_time_utc DATETIME(3) NOT NULL,
 parameter_name VARCHAR(20) NOT NULL,
 point_estimate DOUBLE NOT NULL,
 intervals JSON NOT NULL,
 evidence JSON NOT NULL,
 UNIQUE KEY uq_prospective_issue(station_id,track,model,model_sha256,code_sha256,feature_origin_utc,horizon_hours,parameter_name),
 FOREIGN KEY(cycle_id) REFERENCES prospective_cycles(id),
 FOREIGN KEY(snapshot_id) REFERENCES prospective_snapshots(id),
 CHECK(target_time_utc>issued_at_utc),
 CHECK(point_estimate>=0)
) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS prospective_outcomes (
 prediction_id BIGINT UNSIGNED NOT NULL,
 recorded_at_utc DATETIME(3) NOT NULL,
 source_record_sha256 CHAR(64) NOT NULL,
 actual_value DOUBLE NOT NULL,
 evidence JSON NOT NULL,
 PRIMARY KEY(prediction_id,source_record_sha256),
 FOREIGN KEY(prediction_id) REFERENCES prospective_predictions(id)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS prospective_policies (
 policy_sha256 CHAR(64) PRIMARY KEY,
 created_at_utc DATETIME(3) NOT NULL DEFAULT (UTC_TIMESTAMP(3)),
 definition JSON NOT NULL
) ENGINE=InnoDB;
