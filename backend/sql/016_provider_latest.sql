USE shwas_v2;
CREATE TABLE IF NOT EXISTS provider_latest_readings (
 id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
 station_id BIGINT UNSIGNED NOT NULL,
 upstream_location_id BIGINT UNSIGNED NOT NULL,
 upstream_sensor_id BIGINT UNSIGNED NOT NULL,
 parameter_name VARCHAR(60) NOT NULL,
 reported_value DOUBLE NOT NULL,
 reported_unit VARCHAR(40) NOT NULL,
 observed_at_utc DATETIME(3) NOT NULL,
 retrieved_at_utc DATETIME(3) NOT NULL,
 document_id BIGINT UNSIGNED NOT NULL,
 UNIQUE KEY uq_latest_receipt(document_id,upstream_sensor_id),
 KEY ix_latest_station(station_id,observed_at_utc),
 CHECK(reported_value>=0)
) ENGINE=InnoDB;
