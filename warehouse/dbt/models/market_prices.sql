{{ config(materialized='view') }}
with newest as (
 select batch_key from ops.ingestion_batch
 where status='published' and observed_at is not null
 order by observed_at desc,batch_id desc limit 1
), prices as (
 select i.market_hash_name,m.market_code,h.item_id,h.market_id,h.ask,h.bid,h.currency,
 h.ask_state,h.bid_state,h.market_state,b.observed_at,h.source_updated_at,
 h.source_updated_at_raw,h.observation_provenance,b.batch_id,b.collection_hour,b.source_url,
 m.freshness_seconds as source_freshness_seconds,
 (h.batch_key=(select batch_key from newest)) as present_in_latest_batch,
 case
 when h.batch_key<>(select batch_key from newest) then 'absent_latest_batch'
 when h.ask_state<>'positive' then 'unavailable'
 when h.currency is distinct from 'USD' then 'unsupported_currency'
 when b.observed_at>now()+interval '5 minutes' or h.source_updated_at>now()+interval '5 minutes' then 'future_timestamp'
 when b.observed_at<now()-make_interval(secs=>m.observation_freshness_seconds) then 'stale_observation'
 when h.source_updated_at is null or m.freshness_seconds is null then 'unknown'
 when h.source_updated_at<now()-make_interval(secs=>m.freshness_seconds) then 'stale_source'
 else 'fresh' end as freshness_status
 from core.price_latest l join core.fact_price_history h
 on (h.batch_key,h.item_id,h.market_id)=(l.batch_key,l.item_id,l.market_id)
 join core.dim_item i on i.item_id=h.item_id join core.dim_market m on m.market_id=h.market_id
 join ops.ingestion_batch b on b.batch_key=h.batch_key
 where b.status='published'
)
select *,case when freshness_status='fresh' then ask end as usable_ask from prices
