-- Additive quarter-hour provenance and separately reconstructed CPCB-compatible hours.
USE `shwas_v2`;
CREATE TABLE IF NOT EXISTS quarter_hour_observations (
    id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    source_id SMALLINT UNSIGNED NOT NULL,
    sensor_id BIGINT UNSIGNED NOT NULL,
    batch_id BIGINT UNSIGNED NOT NULL,
    interval_start_utc DATETIME(3) NOT NULL,
    interval_end_utc DATETIME(3) NOT NULL,
    reported_value DOUBLE NULL,
    reported_unit VARCHAR(80) NOT NULL,
    percent_complete DOUBLE NULL,
    has_flags BOOLEAN NULL,
    raw_payload JSON NOT NULL,
    raw_payload_text LONGTEXT NULL COMMENT 'Exact canonical source payload. MySQL JSON can normalize floating-point representations',
    revision INT UNSIGNED NOT NULL,
    record_sha256 CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    retrieved_at_utc DATETIME(3) NOT NULL,
    UNIQUE KEY uq_quarter_revision (sensor_id, interval_start_utc, interval_end_utc, revision),
    UNIQUE KEY uq_quarter_content (sensor_id, interval_start_utc, interval_end_utc, record_sha256),
    CONSTRAINT fk_quarter_sensor FOREIGN KEY (sensor_id, source_id) REFERENCES sensors(id, source_id),
    CONSTRAINT fk_quarter_batch FOREIGN KEY (batch_id, source_id) REFERENCES ingestion_batches(id, source_id),
    CONSTRAINT ck_quarter_duration CHECK (TIMESTAMPDIFF(SECOND, interval_start_utc, interval_end_utc)=900),
    CONSTRAINT ck_quarter_revision CHECK (revision>0)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS cpcb_compatible_hourly (
    id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    policy_id BIGINT UNSIGNED NOT NULL,
    sensor_id BIGINT UNSIGNED NOT NULL,
    interval_start_utc DATETIME(3) NOT NULL,
    interval_end_utc DATETIME(3) NOT NULL,
    reconstructed_value DOUBLE NULL,
    reconstructed_unit VARCHAR(40) NOT NULL,
    quarter_count TINYINT UNSIGNED NOT NULL,
    reference_status VARCHAR(30) NOT NULL,
    reference_value DOUBLE NULL,
    comparison_status VARCHAR(30) NOT NULL,
    eligible_quality_strict BOOLEAN NOT NULL,
    qc_flags JSON NOT NULL,
    content_sha256 CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    UNIQUE KEY uq_compatible_hour (policy_id, sensor_id, interval_start_utc),
    UNIQUE KEY uq_compatible_sensor (id, sensor_id),
    CONSTRAINT fk_compatible_policy FOREIGN KEY (policy_id) REFERENCES normalization_policies(id),
    CONSTRAINT fk_compatible_sensor FOREIGN KEY (sensor_id) REFERENCES sensors(id),
    CONSTRAINT ck_compatible_hour CHECK (TIMESTAMPDIFF(SECOND, interval_start_utc, interval_end_utc)=3600),
    CONSTRAINT ck_compatible_quarters CHECK (quarter_count<=4),
    CONSTRAINT ck_compatible_missing CHECK (quarter_count>0 OR (reconstructed_value IS NULL AND eligible_quality_strict=0))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS cpcb_hourly_inputs (
    hourly_id BIGINT UNSIGNED NOT NULL,
    quarter_id BIGINT UNSIGNED NOT NULL,
    PRIMARY KEY (hourly_id, quarter_id),
    CONSTRAINT fk_hourly_input_hour FOREIGN KEY (hourly_id) REFERENCES cpcb_compatible_hourly(id),
    CONSTRAINT fk_hourly_input_quarter FOREIGN KEY (quarter_id) REFERENCES quarter_hour_observations(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
