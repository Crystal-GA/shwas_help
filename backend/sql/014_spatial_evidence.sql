USE `shwas_v2`;
CREATE TABLE IF NOT EXISTS geo_snapshots (
 id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
 layer_name VARCHAR(60) NOT NULL,
 source_document_id BIGINT UNSIGNED NOT NULL,
 source_time_utc DATETIME(3) NULL,
 retrieved_at_utc DATETIME(3) NOT NULL,
 feature_count INT UNSIGNED NOT NULL,
 review JSON NOT NULL,
 UNIQUE KEY uq_geo_snapshot(layer_name,source_document_id),
 FOREIGN KEY(source_document_id) REFERENCES source_documents(id)
) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS geo_features (
 snapshot_id BIGINT UNSIGNED NOT NULL,
 feature_key VARCHAR(100) NOT NULL,
 geometry_json JSON NOT NULL,
 properties_json JSON NOT NULL,
 PRIMARY KEY(snapshot_id,feature_key),
 FOREIGN KEY(snapshot_id) REFERENCES geo_snapshots(id)
) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS monitor_plans (
 plan_key VARCHAR(100) PRIMARY KEY,
 name VARCHAR(255) NOT NULL,
 status VARCHAR(80) NOT NULL,
 latitude DOUBLE NULL,
 longitude DOUBLE NULL,
 source_document_id BIGINT UNSIGNED NULL,
 evidence JSON NOT NULL,
 reviewed_at_utc DATETIME(3) NOT NULL,
 FOREIGN KEY(source_document_id) REFERENCES source_documents(id)
) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS spatial_evidence_audits (
 id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
 kind VARCHAR(60) NOT NULL,
 completed_at_utc DATETIME(3) NOT NULL,
 report JSON NOT NULL,
 KEY ix_evidence_audit(kind,id)
) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS thermal_observations (
 source_document_id BIGINT UNSIGNED NOT NULL,
 satellite VARCHAR(40) NOT NULL,
 acquired_at_utc DATETIME(3) NOT NULL,
 latitude DOUBLE NOT NULL,
 longitude DOUBLE NOT NULL,
 frp_mw DOUBLE NULL,
 confidence VARCHAR(30) NOT NULL,
 properties_json JSON NOT NULL,
 PRIMARY KEY(satellite,acquired_at_utc,latitude,longitude),
 FOREIGN KEY(source_document_id) REFERENCES source_documents(id)
) ENGINE=InnoDB;
