{{ config(materialized='view') }}
select i.market_hash_name,m.market_code,d.*,
 d.valid_sample_count::numeric/nullif(d.observed_sample_count,0) as valid_sample_fraction,
 'USD'::text as metric_currency,
 'UTC hourly observed ask mean; no gap filling or time weighting'::text as metric_definition
from marts.agg_price_daily d
join core.dim_item i using(item_id) join core.dim_market m using(market_id)
