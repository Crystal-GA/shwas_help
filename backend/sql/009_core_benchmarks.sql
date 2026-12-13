USE `shwas_v2`;
CREATE TABLE IF NOT EXISTS core_benchmark_runs (
 id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
 run_sha256 CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL UNIQUE,
 protocol_sha256 CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 input_sha256 CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 code_sha256 CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 stage VARCHAR(40) NOT NULL,
 status VARCHAR(40) NOT NULL,
 definition JSON NOT NULL,
 results JSON NULL,
 started_at_utc DATETIME(3) NOT NULL,
 completed_at_utc DATETIME(3) NULL
) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS core_benchmark_predictions (
 run_id BIGINT UNSIGNED NOT NULL,
 task VARCHAR(40) NOT NULL,
 model VARCHAR(40) NOT NULL,
 station_id BIGINT UNSIGNED NOT NULL,
 parameter_name VARCHAR(40) NOT NULL,
 issue_time_utc DATETIME(3) NOT NULL,
 horizon_hours TINYINT UNSIGNED NOT NULL,
 target_time_utc DATETIME(3) NOT NULL,
 actual_value DOUBLE NOT NULL,
 predicted_value DOUBLE NOT NULL,
 evidence JSON NOT NULL,
 PRIMARY KEY(run_id,task,model,station_id,parameter_name,issue_time_utc,horizon_hours),
 FOREIGN KEY(run_id) REFERENCES core_benchmark_runs(id),
 FOREIGN KEY(station_id) REFERENCES stations(id)
) ENGINE=InnoDB;
