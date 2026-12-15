import argparse
from pyspark.sql import functions as F
from spark.create_session import get_spark
from common.sources import check_source
def main(source: str, crawl_date: str):
    spark = get_spark(f"diff_{source}")
    if spark.table(f"lakehouse.silver.{source}_list_snapshot").filter(F.col("crawl_date") == crawl_date).limit(1).count() == 0:
        raise SystemExit(f"Danger: snapshot {crawl_date} empty, system exit!")
    full_outer_join = spark.sql(f"""
with snapshot as (
select listing_id, 
url,
price_eur as new_price_eur
from lakehouse.silver.{source}_list_snapshot
where crawl_date = DATE '{crawl_date}' 
 ),
curlists as (
select listing_id,
url,
price_eur as old_price_eur,
try_element_at(price_history, -2).price as prev_price_eur  -- price before the current one
from lakehouse.silver.{source}_listings)
select 
coalesce(s.listing_id, c.listing_id) as listing_id,
coalesce(s.url, c.url) as url,
case
  when c.listing_id is null then 'new'
  when s.listing_id is null then 'gone'
  -- source flips by 1 EUR between two values (2004 -> 2005 -> 2004): back to the previous price is noise, not a change
  when old_price_eur != new_price_eur and abs(new_price_eur - old_price_eur) <= 1
       and new_price_eur <=> prev_price_eur then 'flip'
  when old_price_eur != new_price_eur then 'changed'
  else 'unchanged'
end as change_type,
c.old_price_eur,
s.new_price_eur,
DATE '{crawl_date}' as crawl_date
from snapshot s
full outer join curlists c
on s.listing_id = c.listing_id;
     """)
    flips = full_outer_join.filter(F.col("change_type") == 'flip').count()
    print(f"ignored 1 EUR flips back to previous price: {flips}")
    changes = full_outer_join.filter(~F.col("change_type").isin('unchanged', 'flip'))
    changes.groupBy("change_type").count().show()
    changes.writeTo(f"lakehouse.silver.{source}_changes").overwritePartitions()
    spark.stop()

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", required=True) #when run, pass in: yyyy-mm-dd day need to load
    ap.add_argument("--source", required=True, type=check_source)
    args = ap.parse_args()
    main(args.source, args.date)

    

