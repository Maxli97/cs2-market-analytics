{{ config(materialized='view') }}
with newest as (
 select batch_key from ops.ingestion_batch
 where status='published' and source_mode='live' and bronze_schema_version=2
   and observed_at is not null
 order by observed_at desc,batch_id desc limit 1
), quotes as (
 select i.market_hash_name,m.market_code,h.item_id,h.market_id,h.ask,h.bid,h.currency,
 h.ask_state,h.bid_state,h.market_state,b.observed_at,h.source_updated_at,
 h.source_updated_at_raw,h.observation_provenance,b.batch_id,b.collection_hour,b.source_url,
 m.freshness_seconds as source_freshness_seconds,
 coalesce(h.batch_key=(select batch_key from newest),false) as present_in_latest_batch,
 (h.observation_provenance='receipt' and b.source_mode='live'
   and b.bronze_schema_version=2 and b.collection_hour is not null) as trusted_receipt,
 m.observation_freshness_seconds, statement_timestamp() as checked_at
 from core.price_latest l join core.fact_price_history h
 on (h.batch_key,h.item_id,h.market_id)=(l.batch_key,l.item_id,l.market_id)
 join core.dim_item i on i.item_id=h.item_id join core.dim_market m on m.market_id=h.market_id
 join ops.ingestion_batch b on b.batch_key=h.batch_key
 where b.status='published'
), prices as (
 select *, {{ ask_status() }} as freshness_status from quotes
)
select *,case when freshness_status='fresh' then ask end as usable_ask,
 case when freshness_status='fresh' then
   least(observed_at+make_interval(secs=>observation_freshness_seconds),
         source_updated_at+make_interval(secs=>source_freshness_seconds))
 end as eligible_until
from prices
