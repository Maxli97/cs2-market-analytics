-- Independent one-off daily archive. Existing live and rolling tables stay intact.
BEGIN;
CREATE TABLE IF NOT EXISTS provider.annual_run (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    label text UNIQUE NOT NULL, first_day date NOT NULL, last_day date NOT NULL,
    seed_id bigint NOT NULL REFERENCES provider.roll_run,
    names text[] NOT NULL, planned int NOT NULL CHECK (planned > 0),
    plan_sha256 text NOT NULL, started_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    finished_at timestamptz, audit jsonb, attempts integer NOT NULL DEFAULT 0,
    CHECK (last_day-first_day=364), CHECK ((finished_at IS NULL)=(audit IS NULL))
);
-- Freeze the verified 30 dates before the live materialization advances.
CREATE TABLE IF NOT EXISTS provider.annual_seed (
    run_id bigint REFERENCES provider.annual_run,
    market_hash_name text COLLATE "C", market_code text, kind text,
    samples jsonb NOT NULL, seed_run bigint, seed_page integer, refs jsonb NOT NULL,
    PRIMARY KEY (run_id,market_hash_name,market_code,kind)
);
CREATE TABLE IF NOT EXISTS provider.annual_batch (
    run_id bigint REFERENCES provider.annual_run, ordinal int,
    market_code text NOT NULL, kind text NOT NULL CHECK (kind IN ('hourly','daily')),
    first_day date NOT NULL, last_day date NOT NULL,
    request_id text NOT NULL, received_at timestamptz NOT NULL,
    wire_sha256 text NOT NULL, daily_sha256 text NOT NULL,
    wire_bytes integer NOT NULL, items integer NOT NULL CHECK (items BETWEEN 1 AND 500),
    n_days integer NOT NULL, n_valid integer NOT NULL, n_hours integer NOT NULL,
    PRIMARY KEY (run_id,ordinal), UNIQUE (run_id,request_id),
    CHECK (first_day<=last_day AND n_valid BETWEEN 0 AND n_days)
);
CREATE TABLE IF NOT EXISTS provider.annual_series (
    run_id bigint, ordinal int, market_hash_name text COLLATE "C",
    samples jsonb NOT NULL CHECK (jsonb_typeof(samples)='object'),
    PRIMARY KEY (run_id,ordinal,market_hash_name),
    FOREIGN KEY (run_id,ordinal) REFERENCES provider.annual_batch
);
CREATE INDEX IF NOT EXISTS annual_item ON provider.annual_series(market_hash_name,run_id,ordinal);

-- Each result is one non-overlapping date slice of an exact item and market.
-- The final 30 dates retain the rolling import's date-specific provenance.
CREATE OR REPLACE VIEW marts.annual_daily AS
SELECT r.label, s.market_hash_name, b.market_code, b.kind, b.first_day, b.last_day, s.samples,
       b.request_id,b.wire_sha256,b.received_at,b.daily_sha256,'{}'::jsonb AS lineage
FROM provider.annual_run r JOIN provider.annual_batch b ON b.run_id=r.id
JOIN provider.annual_series s ON (s.run_id,s.ordinal)=(b.run_id,b.ordinal)
WHERE r.finished_at IS NOT NULL
UNION ALL
SELECT r.label,s.market_hash_name,s.market_code,s.kind,r.last_day-29,r.last_day,s.samples,
       NULL::text,NULL::text,NULL::timestamptz,NULL::text,
       (SELECT coalesce(jsonb_object_agg(d.day,jsonb_build_array(
          p.request_id,p.wire_sha256,p.received_at,p.daily_sha256)), '{}'::jsonb)
        FROM jsonb_object_keys(s.samples) d(day) JOIN provider.roll_sources p
          ON p.run_id=coalesce((s.refs->d.day->>0)::bigint,s.seed_run)
         AND p.page=coalesce((s.refs->d.day->>1)::integer,s.seed_page)
         AND p.kind=s.kind AND p.market_code=s.market_code)
FROM provider.annual_run r JOIN provider.annual_seed s ON s.run_id=r.id
WHERE r.finished_at IS NOT NULL;
GRANT SELECT ON marts.annual_daily TO cs2_dashboard;
COMMIT;
