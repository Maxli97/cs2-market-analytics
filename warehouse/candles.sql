-- Separate from native daily history and our own hourly observations.
BEGIN;
CREATE SCHEMA IF NOT EXISTS provider;
CREATE SCHEMA IF NOT EXISTS marts;
CREATE TABLE IF NOT EXISTS provider.candle_run (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    first_day date NOT NULL, last_day date NOT NULL,
    catalog text NOT NULL,
    archive_sha256 text NOT NULL CHECK (archive_sha256 ~ '^[0-9a-f]{64}$'),
    manifest_sha256 text UNIQUE NOT NULL CHECK (manifest_sha256 ~ '^[0-9a-f]{64}$'),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    completed_at timestamptz,
    CHECK (last_day - first_day BETWEEN 0 AND 29)
);
CREATE TABLE IF NOT EXISTS provider.candle_batch (
    run_id bigint REFERENCES provider.candle_run,
    page integer CHECK (page >= 0), market_code text,
    request jsonb NOT NULL, request_id text NOT NULL CHECK (request_id ~ '^[0-9a-f]{64}$'),
    wire_sha256 text NOT NULL CHECK (wire_sha256 ~ '^[0-9a-f]{64}$'),
    daily_sha256 text NOT NULL CHECK (daily_sha256 ~ '^[0-9a-f]{64}$'),
    received_at timestamptz NOT NULL,
    wire_bytes integer NOT NULL CHECK (wire_bytes > 0),
    daily_bytes integer NOT NULL CHECK (daily_bytes > 0),
    points integer NOT NULL, valid integer NOT NULL CHECK (valid BETWEEN 0 AND points),
    daily_rows integer NOT NULL, valid_days integer NOT NULL CHECK (valid_days BETWEEN 0 AND daily_rows),
    PRIMARY KEY (run_id, page, market_code),
    UNIQUE (run_id, request_id), UNIQUE (run_id, wire_sha256), UNIQUE (run_id, daily_sha256)
);
CREATE TABLE IF NOT EXISTS provider.candle_series (
    run_id bigint, page integer NOT NULL, market_code text,
    market_hash_name text COLLATE "C",
    samples jsonb NOT NULL CHECK (jsonb_typeof(samples) = 'object'),
    PRIMARY KEY (run_id, market_hash_name, market_code),
    FOREIGN KEY (run_id, page, market_code)
        REFERENCES provider.candle_batch (run_id, page, market_code)
);
CREATE OR REPLACE VIEW marts.candle_daily AS
SELECT s.market_hash_name, s.market_code, r.first_day, r.last_day, r.id AS revision,
       b.request_id, b.wire_sha256, b.received_at, s.samples, b.daily_sha256
FROM provider.candle_run r
JOIN provider.candle_series s ON s.run_id = r.id
JOIN provider.candle_batch b USING (run_id, page, market_code)
WHERE r.id = (SELECT max(id) FROM provider.candle_run WHERE completed_at IS NOT NULL);
DO $grant$
BEGIN
    IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'cs2_dashboard') THEN
        GRANT SELECT ON marts.candle_daily TO cs2_dashboard;
    END IF;
END $grant$;
COMMIT;
