USE `shwas_v2`;
CREATE TABLE IF NOT EXISTS operations_resources (
 id CHAR(36) PRIMARY KEY,
 kind VARCHAR(20) NOT NULL,
 ward VARCHAR(12) NOT NULL,
 revision INT UNSIGNED NOT NULL,
 payload JSON NOT NULL,
 updated_at_utc DATETIME(3) NOT NULL,
 KEY ix_operations_kind(kind,ward)
) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS operations_resource_history (
 resource_id CHAR(36) NOT NULL,
 revision INT UNSIGNED NOT NULL,
 payload JSON NOT NULL,
 recorded_at_utc DATETIME(3) NOT NULL,
 PRIMARY KEY(resource_id,revision)
) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS operations_plans (
 id CHAR(36) PRIMARY KEY,
 ward VARCHAR(12) NOT NULL,
 status VARCHAR(20) NOT NULL,
 window_start_utc DATETIME(3) NOT NULL,
 window_end_utc DATETIME(3) NOT NULL,
 created_at_utc DATETIME(3) NOT NULL,
 approved_at_utc DATETIME(3) NULL,
 payload JSON NOT NULL,
 KEY ix_operations_plan_window(status,window_start_utc,window_end_utc)
) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS operations_events (
 id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
 plan_id CHAR(36) NOT NULL,
 event_key VARCHAR(100) NOT NULL,
 recorded_at_utc DATETIME(3) NOT NULL,
 payload JSON NOT NULL,
 UNIQUE KEY uq_operations_event(plan_id,event_key),
 FOREIGN KEY(plan_id) REFERENCES operations_plans(id)
) ENGINE=InnoDB;
