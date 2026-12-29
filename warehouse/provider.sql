-- Independent provider snapshots. No write path into the five observation tables.
BEGIN;
CREATE SCHEMA IF NOT EXISTS provider;
CREATE TABLE IF NOT EXISTS provider.run (
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 label text UNIQUE NOT NULL, first_day date NOT NULL, last_day date NOT NULL,
 expected integer NOT NULL CHECK(expected>0), created_at timestamptz NOT NULL DEFAULT now(),
 completed_at timestamptz, CHECK(last_day-first_day BETWEEN 0 AND 29)
);
CREATE TABLE IF NOT EXISTS provider.batch (
 run_id bigint REFERENCES provider.run, ordinal integer NOT NULL, request jsonb NOT NULL,
 request_id text NOT NULL, received_at timestamptz, wire bytea, wire_sha256 text,
 points integer, empty_count integer, PRIMARY KEY(run_id,ordinal), UNIQUE(run_id,request_id)
);
CREATE TABLE IF NOT EXISTS provider.series (
 run_id bigint, ordinal integer, market_hash_name text COLLATE "C", market_code text,
 samples jsonb NOT NULL, PRIMARY KEY(run_id,market_hash_name,market_code),
 FOREIGN KEY(run_id,ordinal) REFERENCES provider.batch
);
CREATE TABLE IF NOT EXISTS provider.pause (
 singleton boolean PRIMARY KEY CHECK(singleton), paused_at timestamptz NOT NULL, retry_after text
);
CREATE OR REPLACE VIEW marts.provider_daily AS
 SELECT s.market_hash_name,s.market_code,r.first_day,r.last_day,r.id AS revision,
 b.request_id,b.wire_sha256,b.received_at,s.samples
 FROM provider.run r JOIN provider.series s ON s.run_id=r.id
 JOIN provider.batch b USING(run_id,ordinal)
 WHERE r.id=(SELECT max(id) FROM provider.run WHERE completed_at IS NOT NULL);
COMMIT;
