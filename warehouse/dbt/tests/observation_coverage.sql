-- Daily sample totals must reconcile even after old detail is retired.
with expected as (
 select (observed_at at time zone 'UTC')::date as price_date, sum(row_count) as n
 from ops.ingestion_batch
 where status='published' and source_mode='live' and bronze_schema_version=2
 and observed_at is not null group by 1
), actual as (
 select price_date,sum(observed_sample_count) as n from {{ ref('daily_prices') }} group by 1
)
select price_date from expected full join actual using(price_date)
where expected.n is distinct from actual.n
