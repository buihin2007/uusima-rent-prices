import argparse
from pyspark.sql import functions as F
from spark.create_session import get_spark

def main(crawl_date: str):
    spark = get_spark("diff_oikotie")
    if spark.table("lakehouse.silver.oikotie_list_snapshot").filter(F.col("crawl_date") == crawl_date).limit(1).count() == 0:
        raise SystemExit(f"Danger: snapshot {crawl_date} empty, system exit!")
    full_outer_join = spark.sql(f"""
with snapshot as (
select listing_id, 
url,
price_eur as new_price_eur
from lakehouse.silver.oikotie_list_snapshot
where crawl_date = DATE '{crawl_date}' 
 ),
curlists as (
select listing_id,
url,
price_eur as old_price_eur
from lakehouse.silver.oikotie_listings)
select 
coalesce(s.listing_id, c.listing_id) as listing_id,
coalesce(s.url, c.url) as url,
case
  when c.listing_id is null then 'new'
  when s.listing_id is null then 'gone'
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
    changes = full_outer_join.filter(F.col("change_type")!= 'unchanged')
    changes.groupBy("change_type").count().show()
    changes.writeTo("lakehouse.silver.oikotie_changes").overwritePartitions()
    spark.stop()

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", required=True) #when run, pass in: yyyy-mm-dd day need to load
    args = ap.parse_args()
    main(args.date)

    

