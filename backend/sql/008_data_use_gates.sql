USE `shwas_v2`;
CREATE TABLE IF NOT EXISTS data_use_policies (
 policy_sha256 CHAR(64) CHARACTER SET ascii COLLATE ascii_bin PRIMARY KEY,
 policy_version VARCHAR(80) NOT NULL,
 definition JSON NOT NULL,
 created_at_utc DATETIME(3) NOT NULL DEFAULT (UTC_TIMESTAMP(3))
) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS station_weather_reviews (
 station_id BIGINT UNSIGNED NOT NULL,
 document_id BIGINT UNSIGNED NOT NULL,
 provider_column VARCHAR(80) NOT NULL,
 unit_status VARCHAR(100) NOT NULL,
 confirmed_unit VARCHAR(40) NULL,
 training_eligible BOOLEAN NOT NULL DEFAULT FALSE,
 evidence_json JSON NOT NULL,
 reviewed_at_utc DATETIME(3) NOT NULL,
 PRIMARY KEY(station_id,document_id,provider_column),
 FOREIGN KEY(station_id) REFERENCES stations(id),
 FOREIGN KEY(document_id) REFERENCES source_documents(id),
 CHECK (training_eligible=0 OR (confirmed_unit IS NOT NULL AND unit_status='station_verified'))
) ENGINE=InnoDB;
CREATE OR REPLACE VIEW mumbai_training_pollutants AS
SELECT p.* FROM mumbai_current_pollutants p
WHERE p.eligible=1 AND p.selected_value IS NOT NULL AND p.selected_value>=0
 AND p.selected_unit IS NOT NULL
 AND EXISTS (SELECT 1 FROM station_data_reviews r WHERE r.station_id=p.station_id
 AND p.interval_start_utc>=r.period_start_utc AND p.interval_end_utc<=r.period_end_exclusive_utc
 AND r.training_truth_eligible=1)
 AND NOT EXISTS (SELECT 1 FROM station_data_reviews r WHERE r.station_id=p.station_id
 AND p.interval_start_utc<r.period_end_exclusive_utc AND p.interval_end_utc>r.period_start_utc
 AND r.training_truth_eligible=0);
CREATE OR REPLACE VIEW mumbai_spatial_training_pollutants AS
SELECT p.* FROM mumbai_training_pollutants p
WHERE EXISTS (SELECT 1 FROM station_data_reviews r WHERE r.station_id=p.station_id
 AND p.interval_start_utc>=r.period_start_utc AND p.interval_end_utc<=r.period_end_exclusive_utc
 AND r.spatial_truth_eligible=1)
 AND NOT EXISTS (SELECT 1 FROM station_data_reviews r WHERE r.station_id=p.station_id
 AND p.interval_start_utc<r.period_end_exclusive_utc AND p.interval_end_utc>r.period_start_utc
 AND r.spatial_truth_eligible=0);
CREATE OR REPLACE VIEW mumbai_training_aqi AS
SELECT a.* FROM mumbai_current_aqi a
WHERE a.aqi IS NOT NULL AND a.status='calculated'
 AND EXISTS (SELECT 1 FROM station_data_reviews r WHERE r.station_id=a.station_id
 AND a.issue_time_utc>r.period_start_utc AND a.issue_time_utc<=r.period_end_exclusive_utc
 AND r.training_truth_eligible=1)
 AND NOT EXISTS (SELECT 1 FROM station_data_reviews r WHERE r.station_id=a.station_id
 AND a.issue_time_utc>r.period_start_utc AND a.issue_time_utc<=r.period_end_exclusive_utc
 AND r.training_truth_eligible=0);
CREATE OR REPLACE VIEW mumbai_verified_measured_weather AS
SELECT e.*,r.confirmed_unit verified_unit FROM mumbai_cpcb_fields e JOIN station_weather_reviews r
 ON r.station_id=e.station_id AND r.document_id=e.document_id AND r.provider_column=e.provider_column
WHERE r.training_eligible=1 AND r.unit_status='station_verified'
 AND e.reported_value IS NOT NULL;
CREATE OR REPLACE VIEW weather_assumed_8h_scenario AS
SELECT 'assumed_8h_not_publication_verified' evaluation_policy,
 r.model,r.model_initialization_time_utc,r.forecast_issue_time_utc,
 r.provider_available_at_utc,r.availability_status,h.*
FROM weather_forecast_runs r JOIN weather_forecast_hours h ON h.run_id=r.id
WHERE r.availability_status='historical_publication_unverified'
 AND r.availability_assumption_hours=8
 AND TIMESTAMPDIFF(SECOND,r.model_initialization_time_utc,r.forecast_issue_time_utc)>=28800
 AND h.valid_time_utc>r.forecast_issue_time_utc
 AND h.valid_time_utc<=DATE_ADD(r.forecast_issue_time_utc,INTERVAL 24 HOUR);
CREATE OR REPLACE VIEW mumbai_cpcb_weather AS
SELECT e.station,e.provider_column,e.parameter_name,e.interval_start_utc,e.interval_end_utc,
 e.reported_value,e.reported_unit,e.interpreted_unit,e.semantics_verified,e.document_id,
 COALESCE(r.unit_status,'unit_unresolved') unit_status,r.confirmed_unit,
 COALESCE(r.training_eligible,0) training_eligible
FROM mumbai_cpcb_fields e LEFT JOIN station_weather_reviews r
 ON r.station_id=e.station_id AND r.document_id=e.document_id AND r.provider_column=e.provider_column
WHERE e.value_kind='weather_or_other';
