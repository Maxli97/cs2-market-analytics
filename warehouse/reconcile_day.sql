-- Recompute one day from intact observations before removing any detail.
WITH samples AS (
 SELECT h.item_id,h.market_id,h.ask,b.observed_at,
        h.ask_state='positive' AND coalesce(h.currency,'')='USD' AS valid,
        h.ask_state IN ('missing','null') AS missing
 FROM core.fact_price_history h JOIN ops.ingestion_batch b USING(batch_key)
 WHERE h.batch_key = ANY(%s)
), totals AS (
 SELECT item_id,market_id,count(*) AS n,count(*) FILTER(WHERE valid) AS v,
        count(*) FILTER(WHERE missing) AS m,
        coalesce(sum(ask) FILTER(WHERE valid),0) AS amount,
        min(ask) FILTER(WHERE valid) AS low,max(ask) FILTER(WHERE valid) AS high,
        min(observed_at) AS first_time,max(observed_at) AS last_time,
        min(observed_at) FILTER(WHERE valid) AS first_good,
        max(observed_at) FILTER(WHERE valid) AS last_good,
        (array_agg(ask ORDER BY observed_at) FILTER(WHERE valid))[1] AS opening,
        (array_agg(ask ORDER BY observed_at DESC) FILTER(WHERE valid))[1] AS closing
 FROM samples GROUP BY item_id,market_id
), saved AS (
 SELECT * FROM marts.agg_price_daily WHERE price_date=%s
)
SELECT count(*),coalesce(sum(n),0),count(*) FILTER(WHERE
 (n,v,m,n-v-m,amount,low,high,first_time,last_time,first_good,last_good,opening,closing)
 IS DISTINCT FROM
 (observed_sample_count,valid_sample_count,missing_sample_count,invalid_sample_count,
 ask_sum,min_observed_ask,max_observed_ask,first_observed_at,last_observed_at,
 first_valid_observed_at,last_valid_observed_at,first_observed_ask,last_observed_ask))
FROM totals FULL JOIN saved USING(item_id,market_id);
