select market_hash_name,market_code,count(*) from {{ ref('market_prices') }}
group by 1,2 having count(*)<>1
