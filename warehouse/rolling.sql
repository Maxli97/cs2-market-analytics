-- Dependencies: warehouse/provider.sql and warehouse/candles.sql.
BEGIN;
CREATE TABLE IF NOT EXISTS provider.roll_run (
    id bigint GENERATED ALWAYS AS IDENTITY (START WITH 1000000) PRIMARY KEY,
    target date UNIQUE NOT NULL,
    first_fetch date NOT NULL CHECK (target - first_fetch BETWEEN 0 AND 29),
    names text[] NOT NULL CHECK (cardinality(names) > 0),
    completed_at timestamptz
);
CREATE TABLE IF NOT EXISTS provider.roll_batch (
    run_id bigint REFERENCES provider.roll_run,
    page integer CHECK (page >= 0),
    market_code text,
    kind text CHECK (kind IN ('hourly','daily')),
    request_id text NOT NULL CHECK (request_id ~ '^[0-9a-f]{64}$'),
    wire_sha256 text NOT NULL CHECK (wire_sha256 ~ '^[0-9a-f]{64}$'),
    received_at timestamptz NOT NULL,
    daily_sha256 text NOT NULL CHECK (daily_sha256 ~ '^[0-9a-f]{64}$'),
    payload jsonb NOT NULL CHECK (jsonb_typeof(payload)='object' AND payload <> '{}'::jsonb),
    PRIMARY KEY (run_id,page,market_code,kind),
    UNIQUE (run_id,request_id), UNIQUE (run_id,wire_sha256)
);
-- Only the published window is materialized. The batch checkpoints and both
-- original snapshots remain immutable. Negative source IDs denote a seed.
CREATE TABLE IF NOT EXISTS provider.roll_series (
    run_id bigint, page integer NOT NULL, market_code text, kind text,
    market_hash_name text COLLATE "C",
    samples jsonb NOT NULL,
    seed_run bigint, seed_page integer,
    refs jsonb NOT NULL,
    PRIMARY KEY (kind,market_hash_name,market_code,run_id),
    FOREIGN KEY (run_id,page,market_code,kind)
        REFERENCES provider.roll_batch(run_id,page,market_code,kind)
);
CREATE OR REPLACE VIEW provider.roll_sources AS
SELECT run_id,page,market_code,kind,request_id,wire_sha256,received_at,daily_sha256
  FROM provider.roll_batch
UNION ALL
SELECT -run_id,page,market_code,'hourly',request_id,wire_sha256,received_at,daily_sha256
  FROM provider.candle_batch
UNION ALL
SELECT -run_id,ordinal,request->>'marketplace','daily',request_id,wire_sha256,received_at,NULL::text
  FROM provider.batch;

-- Expand the small [run,page] references only when a reader selects lineage.
-- Every present date resolves independently, including retained corrections.
CREATE OR REPLACE VIEW provider.roll_visible AS
SELECT s.market_hash_name,s.market_code,r.target-29 AS first_day,r.target AS last_day,
       r.id AS revision,b.request_id,b.wire_sha256,b.received_at,s.samples,b.daily_sha256,s.kind,
       (SELECT coalesce(jsonb_object_agg(d.day, jsonb_build_array(
                   p.request_id,p.wire_sha256,p.received_at,p.daily_sha256)), '{}'::jsonb)
        FROM jsonb_object_keys(s.samples) d(day)
        JOIN provider.roll_sources p
          ON p.run_id=coalesce((s.refs->d.day->>0)::bigint,s.seed_run)
         AND p.page=coalesce((s.refs->d.day->>1)::integer,s.seed_page)
         AND p.kind=s.kind AND p.market_code=s.market_code) AS lineage
FROM provider.roll_series s
JOIN provider.roll_batch b USING (run_id,page,market_code,kind)
JOIN provider.roll_run r ON r.id=s.run_id
WHERE r.completed_at IS NOT NULL;

CREATE OR REPLACE VIEW marts.candle_daily AS
SELECT market_hash_name,market_code,first_day,last_day,revision,request_id,wire_sha256,
       received_at,samples,daily_sha256,lineage
FROM provider.roll_visible WHERE kind='hourly'
UNION ALL
SELECT s.market_hash_name,s.market_code,r.first_day,r.last_day,r.id,
       b.request_id,b.wire_sha256,b.received_at,s.samples,b.daily_sha256,'{}'::jsonb
FROM provider.candle_run r
JOIN provider.candle_series s ON s.run_id=r.id
JOIN provider.candle_batch b USING (run_id,page,market_code)
WHERE r.id=(SELECT max(id) FROM provider.candle_run WHERE completed_at IS NOT NULL)
  AND NOT EXISTS (SELECT FROM provider.roll_run WHERE completed_at IS NOT NULL);

CREATE OR REPLACE VIEW marts.provider_daily AS
SELECT market_hash_name,market_code,first_day,last_day,revision,request_id,wire_sha256,
       received_at,samples,lineage
FROM provider.roll_visible WHERE kind='daily'
UNION ALL
SELECT s.market_hash_name,s.market_code,r.first_day,r.last_day,r.id,
       b.request_id,b.wire_sha256,b.received_at,s.samples,'{}'::jsonb
FROM provider.run r JOIN provider.series s ON s.run_id=r.id
JOIN provider.batch b USING (run_id,ordinal)
WHERE r.id=(SELECT max(id) FROM provider.run WHERE completed_at IS NOT NULL)
  AND NOT EXISTS (SELECT FROM provider.roll_run WHERE completed_at IS NOT NULL);
COMMIT;
