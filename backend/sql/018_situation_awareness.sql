USE shwas_v2;
CREATE TABLE IF NOT EXISTS situation_runs (
 sha256 CHAR(64) CHARACTER SET ascii COLLATE ascii_bin PRIMARY KEY,
 observed_through_utc DATETIME(3) NOT NULL,
 evaluated_at_utc DATETIME(3) NOT NULL,
 policy_version VARCHAR(40) NOT NULL,
 payload JSON NOT NULL,
 KEY ix_situation_time(evaluated_at_utc)
) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS pollution_episodes (
 id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
 station_id BIGINT UNSIGNED NOT NULL,
 parameter_name VARCHAR(20) NOT NULL,
 started_at_utc DATETIME(3) NOT NULL,
 last_observed_at_utc DATETIME(3) NOT NULL,
 ended_at_utc DATETIME(3) NULL,
 status VARCHAR(24) NOT NULL,
 evidence JSON NOT NULL,
 UNIQUE KEY uq_episode(station_id,parameter_name,started_at_utc),
 KEY ix_episode_open(ended_at_utc,station_id,parameter_name)
) ENGINE=InnoDB;
