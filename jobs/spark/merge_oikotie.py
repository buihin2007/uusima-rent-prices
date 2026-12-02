import argparse
from pyspark.sql import functions as F
from spark.create_session import get_spark

def main(crawl_date: str):
    spark = get_spark("merge_oikotie")
    print(spark.table("lakehouse.silver.oikotie_listings").count(), "listings before merge")
    detail_schema=spark.table("lakehouse.silver.oikotie_listings").drop("price_history").schema
    path_detail = f"s3a://landing/oikotie/detail/crawl_date={crawl_date}/details.json"
    path_gone = f"s3a://landing/oikotie/detail/crawl_date={crawl_date}/gone.json"
    spark.read.schema(detail_schema).json(path_detail).createOrReplaceTempView("raw_detail")
    spark.read.schema("listing_id STRING").json(path_gone).createOrReplaceTempView("raw_gone")
    cols = [c.name for c in detail_schema]
    new_price_his = f"array(struct(DATE '{crawl_date}' as date, r.price_eur as price))"
    col_set = ", ".join(f"{c} = r.{c}" for c in cols if c != "listing_id")
    spark.sql(f"""
merge into lakehouse.silver.oikotie_listings t 
using raw_detail r
on t.listing_id = r.listing_id
when matched then update set {col_set},
price_history = case when t.price_eur = r.price_eur then t.price_history
when element_at(t.price_history, -1).date = DATE '{crawl_date}'
then concat(slice(t.price_history,1, size(t.price_history)-1), {new_price_his})
else concat(t.price_history, {new_price_his}) end
when not matched then insert ({", ".join(cols)}, price_history)
values ({", ".join(f"r.{c}" for c in cols)}, {new_price_his});""")
    spark.sql("""
merge into lakehouse.silver.oikotie_listings t
using raw_gone r
on t.listing_id = r.listing_id
when matched then delete;""")
    print(spark.table("lakehouse.silver.oikotie_listings").count(), "listings after merge")
    spark.stop()
if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", required=True) #when run, pass in: yyyy-mm-dd day need to load
    args = ap.parse_args()
    main(args.date)