-- Ages are seconds at a fixed query time. Negative ages are in the future.
with cases(label,receipt_age,source_age,source_limit,amount,ccy,current_slot,trusted,expected) as (
 values
  ('at source limit',3600,5400,5400,1,'USD',true,true,'fresh'),
  ('past source limit',3600,5401,5400,1,'USD',true,true,'stale_source'),
  ('at receipt limit',7200,7300,25200,1,'USD',true,true,'fresh'),
  ('past receipt limit',7201,7300,25200,1,'USD',true,true,'stale_observation'),
  ('at skew limit',600,300,5400,1,'USD',true,true,'fresh'),
  ('ahead at receipt',600,299,5400,1,'USD',true,true,'future_timestamp'),
  ('future source',0,-301,5400,1,'USD',true,true,'future_timestamp'),
  ('future receipt',-301,10,5400,1,'USD',true,true,'future_timestamp'),
  ('missing receipt',null,10,5400,1,'USD',true,true,'unknown'),
  ('missing source',5,null,5400,1,'USD',true,true,'unknown'),
  ('missing policy',5,10,null,1,'USD',true,true,'unknown'),
  ('absent item',5,10,5400,1,'USD',false,true,'absent_latest_batch'),
  ('legacy or replay',5,10,5400,1,'USD',true,false,'unverified_observation'),
  ('no currency',5,10,5400,1,null,true,true,'unsupported_currency'),
  ('native quote',5,10,5400,1,'CNY',true,true,'unsupported_currency'),
  ('zero',5,10,5400,0,'USD',true,true,'unavailable'),
  ('missing ask',5,10,5400,null,'USD',true,true,'unavailable'),
  ('negative',5,10,5400,-1,'USD',true,true,'unavailable'),
  ('not finite',5,10,5400,'NaN'::numeric,'USD',true,true,'unavailable')
), clock as (
 select timestamptz '2026-12-29 12:00:00+00' as checked_at
), inputs as (
 select label,expected,checked_at,checked_at-make_interval(secs=>receipt_age) as observed_at,
   checked_at-make_interval(secs=>source_age) as source_updated_at,
   source_limit as source_freshness_seconds,7200 as observation_freshness_seconds,
   'present' as market_state,'positive' as ask_state,amount as ask,ccy as currency,
   current_slot as present_in_latest_batch,trusted as trusted_receipt
 from cases cross join clock
), results as (
 select label,expected,{{ ask_status() }} as actual from inputs
)
select * from results where actual is distinct from expected
