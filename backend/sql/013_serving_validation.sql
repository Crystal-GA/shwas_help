USE shwas_v2;
CREATE TABLE IF NOT EXISTS serving_forecast_predictions (
 id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
 output_sha256 CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 station_id BIGINT UNSIGNED NOT NULL,
 horizon_hours TINYINT UNSIGNED NOT NULL,
 parameter_name VARCHAR(20) NOT NULL,
 unit VARCHAR(20) NOT NULL,
 model VARCHAR(80) NOT NULL,
 issued_at_utc DATETIME(3) NOT NULL,
 registered_at_utc DATETIME(3) NOT NULL,
 target_time_utc DATETIME(3) NOT NULL,
 point_estimate DOUBLE NOT NULL,
 lower90 DOUBLE NULL,
 upper90 DOUBLE NULL,
 UNIQUE KEY uq_serving_prediction(output_sha256,horizon_hours,parameter_name),
 KEY ix_serving_target(target_time_utc,station_id),
 FOREIGN KEY(output_sha256) REFERENCES expanded_outputs(sha256),
 CHECK(target_time_utc>registered_at_utc),
 CHECK(registered_at_utc>=issued_at_utc),
 CHECK(point_estimate>=0)
) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS serving_forecast_outcomes (
 id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
 prediction_id BIGINT UNSIGNED NOT NULL,
 truth_record_id BIGINT UNSIGNED NOT NULL,
 truth_sha256 CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 actual_value DOUBLE NOT NULL,
 error DOUBLE NOT NULL,
 covered90 BOOLEAN NULL,
 evaluated_at_utc DATETIME(3) NOT NULL,
 UNIQUE KEY uq_serving_truth(prediction_id,truth_sha256),
 FOREIGN KEY(prediction_id) REFERENCES serving_forecast_predictions(id)
) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS serving_validation_cycles (
 id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
 completed_at_utc DATETIME(3) NOT NULL,
 report JSON NOT NULL
) ENGINE=InnoDB;
