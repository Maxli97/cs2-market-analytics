-- Approved OpenSkin v1 listing-ask age limits. All values are in seconds.
-- Apply once per installation, separately from normal hourly publication.
BEGIN;
SET LOCAL lock_timeout='10s';
SELECT pg_advisory_xact_lock(20261227,1);
DO $policy$
DECLARE
    applied integer;
BEGIN
    UPDATE core.dim_market AS m
       SET freshness_seconds=p.cadence_seconds+3600
      FROM (VALUES ('steam',21600), ('skinport',600), ('buff',1800),
                   ('youpin',1800), ('csfloat',3600)) AS p(code,cadence_seconds)
     WHERE m.market_code=p.code
       AND m.observation_freshness_seconds=7200
       AND (m.freshness_seconds IS NULL OR m.freshness_seconds=p.cadence_seconds+3600);
    GET DIAGNOSTICS applied = ROW_COUNT;
    IF applied <> 5 THEN
        RAISE EXCEPTION 'Unexpected market or existing policy. Review before applying.';
    END IF;
END;
$policy$;
COMMIT;
