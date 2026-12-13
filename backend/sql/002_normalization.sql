-- Derived pilot layer only. Original measurements are never updated.
USE `shwas_v2`;
CREATE TABLE IF NOT EXISTS normalization_policies (
    id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    policy_sha256 CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL UNIQUE,
    definition JSON NOT NULL,
    created_at_utc DATETIME(3) NOT NULL DEFAULT (UTC_TIMESTAMP(3))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS normalized_hourly (
    id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    policy_id BIGINT UNSIGNED NOT NULL,
    sensor_id BIGINT UNSIGNED NOT NULL,
    raw_observation_id BIGINT UNSIGNED NULL,
    interval_start_utc DATETIME(3) NOT NULL,
    interval_end_utc DATETIME(3) NOT NULL,
    normalized_value DOUBLE NULL,
    normalized_unit VARCHAR(40) NOT NULL,
    regulatory_mass_value DOUBLE NULL,
    regulatory_mass_unit VARCHAR(40) NULL,
    conversion_status VARCHAR(80) NOT NULL,
    percent_complete DOUBLE NULL,
    qc_flags JSON NOT NULL,
    eligible_native_strict BOOLEAN NOT NULL,
    eligible_mass_strict BOOLEAN NOT NULL,
    content_sha256 CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    updated_at_utc DATETIME(3) NOT NULL DEFAULT (UTC_TIMESTAMP(3)),
    UNIQUE KEY uq_normalized_slot (policy_id, sensor_id, interval_start_utc),
    KEY ix_normalized_raw (raw_observation_id),
    KEY ix_normalized_current (sensor_id, interval_start_utc, policy_id),
    CONSTRAINT fk_normalized_policy FOREIGN KEY (policy_id) REFERENCES normalization_policies(id),
    CONSTRAINT fk_normalized_sensor FOREIGN KEY (sensor_id) REFERENCES sensors(id),
    CONSTRAINT fk_normalized_raw FOREIGN KEY (raw_observation_id) REFERENCES raw_observations(id),
    CONSTRAINT ck_normalized_hour CHECK (TIMESTAMPDIFF(SECOND, interval_start_utc, interval_end_utc)=3600),
    CONSTRAINT ck_normalized_missing CHECK (raw_observation_id IS NOT NULL OR (normalized_value IS NULL AND regulatory_mass_value IS NULL AND eligible_native_strict=0 AND eligible_mass_strict=0))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
