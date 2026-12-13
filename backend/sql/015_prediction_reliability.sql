USE shwas_v2;
CREATE TABLE IF NOT EXISTS forecast_range_candidates (
 prediction_id BIGINT UNSIGNED NOT NULL,
 method VARCHAR(80) NOT NULL,
 lower_bound DOUBLE NOT NULL,
 upper_bound DOUBLE NOT NULL,
 calibration_n INT UNSIGNED NOT NULL,
 calibration_cutoff_utc DATETIME(3) NOT NULL,
 calibration_last_available_utc DATETIME(3) NULL,
 PRIMARY KEY(prediction_id,method),
 FOREIGN KEY(prediction_id) REFERENCES serving_forecast_predictions(id),
 CHECK(lower_bound>=0 AND upper_bound>=lower_bound)
) ENGINE=InnoDB;
