-- Project retained, already verified daily checkpoints onto one queried item.
-- No new ingestion, copy of prices, or changes to the 30-day publication.
BEGIN;
SET LOCAL lock_timeout='3s';
CREATE OR REPLACE VIEW marts.annual_updates AS
SELECT i.market_hash_name,r.id AS revision,r.target AS last_day,r.first_fetch AS first_day,
       b.kind,b.market_code,b.request_id,b.wire_sha256,b.received_at,b.daily_sha256,
       b.payload->i.market_hash_name AS samples
FROM core.dim_item i
CROSS JOIN LATERAL (
    -- Each revision keeps its own ordered catalog. An item's page can change.
    SELECT a.id,a.target,a.first_fetch,(array_position(a.names,i.market_hash_name)-1)/500 AS page
    FROM provider.roll_run a
    WHERE a.completed_at IS NOT NULL AND a.target>DATE '2026-12-29'
    OFFSET 0
) r
JOIN provider.roll_batch b ON (b.run_id,b.page)=(r.id,r.page);
GRANT SELECT ON marts.annual_updates TO cs2_dashboard;
COMMIT;
