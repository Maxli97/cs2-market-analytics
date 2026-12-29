-- Called after the hourly build only. Backfills and intentionally stopped nights
-- have no obligation to publish a current quote.
BEGIN READ ONLY;
SET LOCAL statement_timeout='30s';
SET LOCAL lock_timeout='3s';
DO $check$
DECLARE
    latest ops.ingestion_batch%ROWTYPE;
BEGIN
    SELECT * INTO latest FROM ops.ingestion_batch
    WHERE source_mode='live' AND bronze_schema_version=2 AND status='published'
      AND observed_at IS NOT NULL
    ORDER BY observed_at DESC, batch_id DESC LIMIT 1;
    IF latest.tested_at IS NULL OR latest.observed_at < now()-interval '2 hours'
       OR latest.observed_at > now()+interval '5 minutes' THEN
        RAISE EXCEPTION 'No recent validated live publication';
    END IF;
    IF NOT EXISTS (SELECT FROM marts.agg_price_daily
                   WHERE price_date=(latest.observed_at AT TIME ZONE 'UTC')::date
                     AND last_observed_at=latest.observed_at) THEN
        RAISE EXCEPTION 'Daily statistics lag the latest live publication';
    END IF;
    IF NOT EXISTS (SELECT FROM marts.market_prices
                   WHERE batch_id=latest.batch_id AND usable_ask IS NOT NULL) THEN
        RAISE EXCEPTION 'No market has an eligible current USD ask';
    END IF;
END
$check$;
COMMIT;
