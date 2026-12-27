select * from {{ ref('daily_prices') }}
where observed_sample_count<>valid_sample_count+missing_sample_count+invalid_sample_count
 or valid_sample_count<0 or valid_sample_count>observed_sample_count
 or (valid_sample_count=0 and mean_observed_ask is not null)
 or (valid_sample_count>0 and mean_observed_ask<=0)
