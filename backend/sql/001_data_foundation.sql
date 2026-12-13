-- Shwas v2: raw data foundation only. All DATETIME columns use UTC.
-- Run against the separate shwas_v2 database. No DROP, DELETE or ALTER statements.
USE `shwas_v2`;
SET time_zone = '+00:00';

CREATE TABLE IF NOT EXISTS sources (
    id SMALLINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    code VARCHAR(40) NOT NULL UNIQUE,
    name VARCHAR(160) NOT NULL,
    base_url VARCHAR(255) NOT NULL,
    created_at_utc DATETIME(3) NOT NULL DEFAULT (UTC_TIMESTAMP(3))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS stations (
    id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    source_id SMALLINT UNSIGNED NOT NULL,
    upstream_location_id BIGINT UNSIGNED NOT NULL,
    name VARCHAR(255) NOT NULL,
    provider_name VARCHAR(160) NULL,
    owner_name VARCHAR(255) NULL,
    latitude DOUBLE NULL,
    longitude DOUBLE NULL,
    timezone VARCHAR(80) NULL,
    is_monitor BOOLEAN NULL,
    is_mobile BOOLEAN NULL,
    location_first_utc DATETIME(3) NULL,
    location_last_utc DATETIME(3) NULL,
    metadata JSON NOT NULL,
    retrieved_at_utc DATETIME(3) NOT NULL,
    UNIQUE KEY uq_station_upstream (source_id, upstream_location_id),
    UNIQUE KEY uq_station_source (id, source_id),
    CONSTRAINT fk_station_source FOREIGN KEY (source_id) REFERENCES sources(id),
    CONSTRAINT ck_station_latitude CHECK (latitude IS NULL OR latitude BETWEEN -90 AND 90),
    CONSTRAINT ck_station_longitude CHECK (longitude IS NULL OR longitude BETWEEN -180 AND 180)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS sensors (
    id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    source_id SMALLINT UNSIGNED NOT NULL,
    station_id BIGINT UNSIGNED NOT NULL,
    upstream_sensor_id BIGINT UNSIGNED NOT NULL,
    parameter_id BIGINT UNSIGNED NOT NULL,
    parameter_name VARCHAR(80) NOT NULL,
    original_unit VARCHAR(80) NOT NULL,
    sensor_name VARCHAR(160) NULL,
    sensor_first_utc DATETIME(3) NULL,
    sensor_last_utc DATETIME(3) NULL,
    history_status VARCHAR(80) NOT NULL DEFAULT 'unverified',
    metadata JSON NOT NULL,
    retrieved_at_utc DATETIME(3) NOT NULL,
    UNIQUE KEY uq_sensor_upstream (source_id, upstream_sensor_id),
    UNIQUE KEY uq_sensor_source (id, source_id),
    KEY ix_sensor_station_parameter (station_id, parameter_name),
    CONSTRAINT fk_sensor_station FOREIGN KEY (station_id, source_id) REFERENCES stations(id, source_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS ingestion_batches (
    id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    source_id SMALLINT UNSIGNED NOT NULL,
    endpoint_path VARCHAR(255) NOT NULL,
    request_parameters JSON NOT NULL COMMENT 'Non-secret parameters only; never API keys',
    request_sha256 CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    response_sha256 CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    retrieved_at_utc DATETIME(3) NOT NULL,
    requested_start_utc DATETIME(3) NULL,
    requested_end_utc DATETIME(3) NULL COMMENT 'Exclusive application window end',
    row_count INT UNSIGNED NOT NULL,
    artifact_path VARCHAR(512) NULL,
    UNIQUE KEY uq_batch_content (source_id, request_sha256, response_sha256),
    UNIQUE KEY uq_batch_source (id, source_id),
    CONSTRAINT fk_batch_source FOREIGN KEY (source_id) REFERENCES sources(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS raw_observations (
    id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    source_id SMALLINT UNSIGNED NOT NULL,
    sensor_id BIGINT UNSIGNED NOT NULL,
    batch_id BIGINT UNSIGNED NOT NULL,
    interval_start_utc DATETIME(3) NOT NULL,
    interval_end_utc DATETIME(3) NOT NULL,
    averaging_period_seconds INT UNSIGNED NOT NULL,
    reported_value DOUBLE NULL,
    reported_unit VARCHAR(80) NOT NULL,
    percent_complete DOUBLE NULL,
    has_flags BOOLEAN NULL,
    provider_period JSON NULL,
    provider_coverage JSON NULL,
    provider_summary JSON NULL,
    provider_flag_info JSON NULL,
    raw_payload JSON NOT NULL,
    raw_payload_text LONGTEXT NULL,
    qc_flags JSON NOT NULL,
    revision INT UNSIGNED NOT NULL DEFAULT 1,
    record_sha256 CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    retrieved_at_utc DATETIME(3) NOT NULL,
    UNIQUE KEY uq_observation_revision (sensor_id, interval_start_utc, interval_end_utc, revision),
    UNIQUE KEY uq_observation_content (sensor_id, interval_start_utc, interval_end_utc, record_sha256),
    KEY ix_observation_time (interval_start_utc),
    KEY ix_observation_batch (batch_id, source_id),
    CONSTRAINT fk_observation_sensor FOREIGN KEY (sensor_id, source_id) REFERENCES sensors(id, source_id),
    CONSTRAINT fk_observation_batch FOREIGN KEY (batch_id, source_id) REFERENCES ingestion_batches(id, source_id),
    CONSTRAINT ck_observation_interval CHECK (interval_end_utc > interval_start_utc),
    CONSTRAINT ck_observation_period CHECK (averaging_period_seconds > 0),
    CONSTRAINT ck_observation_revision CHECK (revision > 0)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

SHOW TABLES;
