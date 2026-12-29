-- Report quote age without inferring a provider SLA or converting currencies.
SELECT market_code, count(*) AS variants,
 count(*) FILTER (WHERE ask_state='positive' AND currency='USD') AS positive_usd,
 count(source_updated_at) AS with_source_time,
 count(*) FILTER (WHERE source_updated_at > observed_at + interval '5 minutes') AS future,
 count(*) FILTER (WHERE source_updated_at BETWEEN observed_at-interval '2 hours' AND observed_at
     AND currency='USD' AND ask_state='positive') AS within_two_hours,
 count(usable_ask) AS eligible, max(source_freshness_seconds) AS policy_seconds
FROM marts.market_prices GROUP BY market_code ORDER BY market_code;
