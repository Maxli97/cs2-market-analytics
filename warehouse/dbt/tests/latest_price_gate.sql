-- Independently check both directions, including a view that withholds every ask.
with expected as (
 select *,
   (present_in_latest_batch and trusted_receipt and market_state='present'
    and ask_state='positive' and ask>0 and ask<'Infinity'::numeric and currency='USD'
    and source_freshness_seconds>0 and observation_freshness_seconds>0
    and isfinite(observed_at) and isfinite(source_updated_at)
    and observed_at<=checked_at+interval '5 minutes'
    and source_updated_at<=checked_at+interval '5 minutes'
    and source_updated_at<=observed_at+interval '5 minutes'
    and extract(epoch from checked_at-observed_at)<=observation_freshness_seconds
    and extract(epoch from checked_at-source_updated_at)<=source_freshness_seconds
   ) is true as eligible
 from {{ ref('market_prices') }}
)
select market_hash_name, market_code, freshness_status from expected
where eligible is distinct from (freshness_status='fresh')
   or usable_ask is distinct from (case when eligible then ask end)
   or eligible_until is distinct from (case when eligible then
       least(observed_at+make_interval(secs=>observation_freshness_seconds),
             source_updated_at+make_interval(secs=>source_freshness_seconds)) end)
