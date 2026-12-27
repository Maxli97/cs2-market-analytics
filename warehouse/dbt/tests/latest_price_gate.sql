select * from {{ ref('market_prices') }}
where usable_ask is not null and
 (usable_ask<=0 or currency<>'USD' or freshness_status<>'fresh' or not present_in_latest_batch)
