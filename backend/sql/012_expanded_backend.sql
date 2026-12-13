USE shwas_v2;
CREATE TABLE IF NOT EXISTS expanded_input_receipts (
 sha256 CHAR(64) CHARACTER SET ascii COLLATE ascii_bin PRIMARY KEY,
 captured_at_utc DATETIME(3) NOT NULL,
 payload_text LONGTEXT NOT NULL
) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS expanded_outputs (
 sha256 CHAR(64) CHARACTER SET ascii COLLATE ascii_bin PRIMARY KEY,
 input_receipt_sha256 CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 kind VARCHAR(16) NOT NULL,
 query_key VARCHAR(80) NOT NULL,
 issued_at_utc DATETIME(3) NOT NULL,
 model_sha256 CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 payload_text LONGTEXT NOT NULL,
 KEY ix_expanded_query (kind,query_key,issued_at_utc),
 FOREIGN KEY(input_receipt_sha256) REFERENCES expanded_input_receipts(sha256)
) ENGINE=InnoDB;
