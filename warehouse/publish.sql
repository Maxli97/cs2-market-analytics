-- Bound to one session's temp incoming table and Python's current batch_key.
INSERT INTO core.dim_item(market_hash_name)
 SELECT DISTINCT market_hash_name FROM incoming ON CONFLICT DO NOTHING;
INSERT INTO core.fact_price_history
 (batch_key,item_id,market_id,market_state,ask,bid,currency,ask_state,bid_state,
 native_ask,native_bid,native_currency,native_ask_state,native_bid_state,
 source_updated_at,source_updated_at_raw,payload_updated_at_raw,observation_provenance)
 SELECT b.batch_key,i.item_id,m.market_id,s.market_state,s.ask,s.bid,s.currency,s.ask_state,s.bid_state,
 s.native_ask,s.native_bid,s.native_currency,s.native_ask_state,s.native_bid_state,
 s.source_updated_at,s.source_updated_at_raw,s.payload_updated_at_raw,s.observation_provenance
 FROM incoming s JOIN core.dim_item i USING(market_hash_name)
 JOIN core.dim_market m USING(market_code) CROSS JOIN current_batch b;

INSERT INTO core.price_latest AS old(item_id,market_id,batch_key,observed_at,batch_id)
 SELECT h.item_id,h.market_id,b.batch_key,b.observed_at,b.batch_id
 FROM current_batch b JOIN core.fact_price_history h USING(batch_key)
 WHERE b.observed_at IS NOT NULL
 ON CONFLICT(item_id,market_id) DO UPDATE SET batch_key=excluded.batch_key,
 observed_at=excluded.observed_at,batch_id=excluded.batch_id
 WHERE (excluded.observed_at,excluded.batch_id)>(old.observed_at,old.batch_id);

INSERT INTO marts.agg_price_daily AS old
 (item_id,market_id,price_date,observed_sample_count,valid_sample_count,missing_sample_count,
 invalid_sample_count,ask_sum,min_observed_ask,max_observed_ask,first_observed_ask,last_observed_ask,
 first_valid_observed_at,last_valid_observed_at,first_observed_at,last_observed_at)
 SELECT h.item_id,h.market_id,(b.observed_at AT TIME ZONE 'UTC')::date,1,
 (h.ask_state='positive' AND coalesce(h.currency,'')='USD')::int,
 (h.ask_state IN ('missing','null'))::int,
 (h.ask_state NOT IN ('missing','null') AND NOT(h.ask_state='positive' AND coalesce(h.currency,'')='USD'))::int,
 CASE WHEN h.ask_state='positive' AND h.currency='USD' THEN h.ask ELSE 0 END,
 CASE WHEN h.ask_state='positive' AND h.currency='USD' THEN h.ask END,
 CASE WHEN h.ask_state='positive' AND h.currency='USD' THEN h.ask END,
 CASE WHEN h.ask_state='positive' AND h.currency='USD' THEN h.ask END,
 CASE WHEN h.ask_state='positive' AND h.currency='USD' THEN h.ask END,
 CASE WHEN h.ask_state='positive' AND h.currency='USD' THEN b.observed_at END,
 CASE WHEN h.ask_state='positive' AND h.currency='USD' THEN b.observed_at END,
 b.observed_at,b.observed_at
 FROM current_batch b JOIN core.fact_price_history h USING(batch_key)
 WHERE b.source_mode='live' AND b.bronze_schema_version=2 AND b.observed_at IS NOT NULL
 ON CONFLICT(item_id,market_id,price_date) DO UPDATE SET
 observed_sample_count=old.observed_sample_count+excluded.observed_sample_count,
 valid_sample_count=old.valid_sample_count+excluded.valid_sample_count,
 missing_sample_count=old.missing_sample_count+excluded.missing_sample_count,
 invalid_sample_count=old.invalid_sample_count+excluded.invalid_sample_count,
 ask_sum=old.ask_sum+excluded.ask_sum,
 min_observed_ask=least(old.min_observed_ask,excluded.min_observed_ask),
 max_observed_ask=greatest(old.max_observed_ask,excluded.max_observed_ask),
 first_observed_ask=CASE WHEN old.first_valid_observed_at IS NULL OR excluded.first_valid_observed_at<old.first_valid_observed_at THEN excluded.first_observed_ask ELSE old.first_observed_ask END,
 last_observed_ask=CASE WHEN old.last_valid_observed_at IS NULL OR excluded.last_valid_observed_at>old.last_valid_observed_at THEN excluded.last_observed_ask ELSE old.last_observed_ask END,
 first_valid_observed_at=least(old.first_valid_observed_at,excluded.first_valid_observed_at),
 last_valid_observed_at=greatest(old.last_valid_observed_at,excluded.last_valid_observed_at),
 first_observed_at=least(old.first_observed_at,excluded.first_observed_at),
 last_observed_at=greatest(old.last_observed_at,excluded.last_observed_at),computed_at=now();
