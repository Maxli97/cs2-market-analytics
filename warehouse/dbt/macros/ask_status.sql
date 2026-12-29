{# The caller supplies the fields below, including a single explicit query clock.
   Use the same expression in the production view and fixed-clock boundary tests. #}
{% macro ask_status() -%}
case
 when present_in_latest_batch is not true then 'absent_latest_batch'
 when trusted_receipt is not true then 'unverified_observation'
 when market_state is distinct from 'present' or ask_state is distinct from 'positive'
   or ask is null or ask <= 0 or ask >= 'Infinity'::numeric then 'unavailable'
 when currency is distinct from 'USD' then 'unsupported_currency'
 when observed_at is null or not isfinite(observed_at) then 'unknown'
 when observed_at > checked_at + interval '5 minutes'
   or source_updated_at > least(checked_at,observed_at) + interval '5 minutes'
   then 'future_timestamp'
 when observation_freshness_seconds is null or observation_freshness_seconds <= 0 then 'unknown'
 when observed_at < checked_at - make_interval(secs=>observation_freshness_seconds)
   then 'stale_observation'
 when source_updated_at is null or not isfinite(source_updated_at)
   or source_freshness_seconds is null or source_freshness_seconds <= 0 then 'unknown'
 when source_updated_at < checked_at - make_interval(secs=>source_freshness_seconds)
   then 'stale_source'
 else 'fresh'
end
{%- endmacro %}
