-- Execute in database cs2 as its owner. No passwords or LOGIN roles are created.
BEGIN;
CREATE SCHEMA IF NOT EXISTS ops;
CREATE SCHEMA IF NOT EXISTS core;
CREATE SCHEMA IF NOT EXISTS marts;
CREATE TABLE IF NOT EXISTS ops.ingestion_batch (
 batch_key bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 batch_id text NOT NULL UNIQUE CHECK(length(batch_id)=64),
 rows_sha256 text NOT NULL, raw_sha256 text NOT NULL, source_url text NOT NULL,
 source_mode text NOT NULL CHECK(source_mode IN ('live','replay')),
 observed_at timestamptz, collection_hour text, bronze_schema_version integer NOT NULL,
 transform_version text NOT NULL, raw_location text,
 row_count integer NOT NULL CHECK(row_count>0 AND row_count%5=0),
 status text NOT NULL CHECK(status IN ('validated','published')),
 loaded_at timestamptz NOT NULL DEFAULT now(), published_at timestamptz
);
CREATE INDEX IF NOT EXISTS ingestion_batch_observed ON ops.ingestion_batch(observed_at DESC) WHERE status='published';
CREATE UNIQUE INDEX IF NOT EXISTS ingestion_batch_live_slot ON ops.ingestion_batch(source_url,collection_hour)
 WHERE source_mode='live' AND collection_hour IS NOT NULL;
ALTER TABLE ops.ingestion_batch ADD COLUMN IF NOT EXISTS tested_at timestamptz;
CREATE TABLE IF NOT EXISTS core.dim_item (
 item_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 market_hash_name text COLLATE "C" NOT NULL UNIQUE,
 item_type text, weapon text, skin text, exterior text, rarity text,
 is_stattrak boolean, is_souvenir boolean, metadata_batch_id text, metadata_observed_at timestamptz
);
CREATE TABLE IF NOT EXISTS core.dim_market (
 market_id smallint PRIMARY KEY, market_code text NOT NULL UNIQUE,
 freshness_seconds integer CHECK(freshness_seconds>0),
 observation_freshness_seconds integer NOT NULL DEFAULT 7200 CHECK(observation_freshness_seconds>0)
);
INSERT INTO core.dim_market(market_id,market_code) VALUES
 (1,'steam'),(2,'skinport'),(3,'buff'),(4,'youpin'),(5,'csfloat') ON CONFLICT DO NOTHING;
CREATE TABLE IF NOT EXISTS core.fact_price_history (
 batch_key bigint NOT NULL REFERENCES ops.ingestion_batch,
 item_id bigint NOT NULL REFERENCES core.dim_item,
 market_id smallint NOT NULL REFERENCES core.dim_market,
 market_state text NOT NULL CHECK(market_state IN ('present','missing','null')),
 ask numeric, bid numeric, currency text,
 ask_state text NOT NULL, bid_state text NOT NULL,
 native_ask numeric, native_bid numeric, native_currency text,
 native_ask_state text NOT NULL, native_bid_state text NOT NULL,
 source_updated_at timestamptz, source_updated_at_raw text, payload_updated_at_raw text,
 observation_provenance text NOT NULL,
 PRIMARY KEY(batch_key,item_id,market_id),
 CHECK(ask_state IN ('missing','null','zero','negative','positive')),
 CHECK(bid_state IN ('missing','null','zero','negative','positive'))
);
CREATE INDEX IF NOT EXISTS history_item_market ON core.fact_price_history(item_id,market_id,batch_key DESC);
CREATE TABLE IF NOT EXISTS core.price_latest (
 item_id bigint NOT NULL, market_id smallint NOT NULL, batch_key bigint NOT NULL,
 observed_at timestamptz NOT NULL, batch_id text NOT NULL,
 PRIMARY KEY(item_id,market_id),
 FOREIGN KEY(batch_key,item_id,market_id) REFERENCES core.fact_price_history(batch_key,item_id,market_id)
);
CREATE TABLE IF NOT EXISTS marts.agg_price_daily (
 item_id bigint NOT NULL REFERENCES core.dim_item,
 market_id smallint NOT NULL REFERENCES core.dim_market,
 price_date date NOT NULL,
 observed_sample_count integer NOT NULL, valid_sample_count integer NOT NULL,
 missing_sample_count integer NOT NULL, invalid_sample_count integer NOT NULL,
 ask_sum numeric NOT NULL, mean_observed_ask numeric GENERATED ALWAYS AS
 (ask_sum / NULLIF(valid_sample_count,0)) STORED,
 min_observed_ask numeric, max_observed_ask numeric,
 first_observed_ask numeric, last_observed_ask numeric,
 first_valid_observed_at timestamptz, last_valid_observed_at timestamptz,
 first_observed_at timestamptz NOT NULL, last_observed_at timestamptz NOT NULL,
 computed_at timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY(item_id,market_id,price_date)
);
CREATE INDEX IF NOT EXISTS daily_date_market ON marts.agg_price_daily(price_date,market_id);
COMMIT;
