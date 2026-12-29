-- Use the same query-time decision as the dashboard. Show unknowns and gaps.
SELECT market_code, count(*) AS variants,
 count(*) FILTER (WHERE ask_state='positive' AND currency='USD') AS positive_usd,
 count(source_updated_at) AS with_source_time,
 count(*) FILTER (WHERE freshness_status='future_timestamp') AS future,
 count(*) FILTER (WHERE freshness_status='stale_source') AS stale_source,
 count(*) FILTER (WHERE freshness_status='stale_observation') AS stale_receipt,
 count(*) FILTER (WHERE freshness_status='unknown') AS unknown,
 count(usable_ask) AS eligible, max(source_freshness_seconds) AS policy_seconds,
 max(checked_at) AS checked_at
FROM marts.market_prices GROUP BY market_code ORDER BY market_code;
