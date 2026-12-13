-- Calculated AQI is separate from reconstructed concentrations and official source records.
USE `shwas_v2`;
CREATE TABLE IF NOT EXISTS aqi_calculation_runs (
    id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    source_policy_id BIGINT UNSIGNED NOT NULL,
    policy_sha256 CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL UNIQUE,
    definition JSON NOT NULL,
    created_at_utc DATETIME(3) NOT NULL DEFAULT (UTC_TIMESTAMP(3)),
    CONSTRAINT fk_aqi_run_source FOREIGN KEY (source_policy_id) REFERENCES normalization_policies(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS aqi_pollutant_windows (
    id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    run_id BIGINT UNSIGNED NOT NULL,
    station_id BIGINT UNSIGNED NOT NULL,
    parameter_name VARCHAR(20) NOT NULL,
    issue_time_utc DATETIME(3) NOT NULL,
    window_start_utc DATETIME(3) NOT NULL,
    window_hours TINYINT UNSIGNED NOT NULL,
    valid_hours TINYINT UNSIGNED NOT NULL,
    minimum_valid_hours TINYINT UNSIGNED NOT NULL,
    concentration DOUBLE NULL,
    unit VARCHAR(30) NOT NULL,
    uncapped_index DOUBLE NULL,
    display_index SMALLINT UNSIGNED NULL,
    status VARCHAR(80) NOT NULL,
    details_text LONGTEXT NOT NULL COMMENT 'Exact JSON text preserves numeric precision and input-hour IDs',
    content_sha256 CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    UNIQUE KEY uq_aqi_pollutant_issue (run_id, station_id, parameter_name, issue_time_utc),
    CONSTRAINT fk_aqi_window_run FOREIGN KEY (run_id) REFERENCES aqi_calculation_runs(id),
    CONSTRAINT fk_aqi_window_station FOREIGN KEY (station_id) REFERENCES stations(id),
    CONSTRAINT ck_aqi_window_counts CHECK (valid_hours<=window_hours AND minimum_valid_hours<=window_hours),
    CONSTRAINT ck_aqi_display CHECK (display_index IS NULL OR display_index<=500),
    CONSTRAINT ck_aqi_window_json CHECK (JSON_VALID(details_text))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS calculated_station_aqi (
    id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    run_id BIGINT UNSIGNED NOT NULL,
    station_id BIGINT UNSIGNED NOT NULL,
    issue_time_utc DATETIME(3) NOT NULL,
    aqi SMALLINT UNSIGNED NULL,
    category VARCHAR(30) NULL,
    status VARCHAR(80) NOT NULL,
    valid_pollutants TINYINT UNSIGNED NOT NULL,
    details_text LONGTEXT NOT NULL,
    content_sha256 CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    UNIQUE KEY uq_station_aqi_issue (run_id, station_id, issue_time_utc),
    KEY ix_station_aqi_current (station_id, issue_time_utc, run_id),
    CONSTRAINT fk_calculated_aqi_run FOREIGN KEY (run_id) REFERENCES aqi_calculation_runs(id),
    CONSTRAINT fk_calculated_aqi_station FOREIGN KEY (station_id) REFERENCES stations(id),
    CONSTRAINT ck_station_aqi_range CHECK (aqi IS NULL OR aqi<=500),
    CONSTRAINT ck_station_aqi_json CHECK (JSON_VALID(details_text)),
    CONSTRAINT ck_station_aqi_missing CHECK ((status='calculated' AND aqi IS NOT NULL AND valid_pollutants>=3) OR (status<>'calculated' AND aqi IS NULL))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
