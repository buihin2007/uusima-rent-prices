import argparse
from pyspark.sql import functions as F
from spark.create_session import get_spark

def main(crawl_date: str):
    spark = get_spark("load_snapshot_vuokraovi")
    path = f"s3a://landing/vuokraovi/list/crawl_date={crawl_date}/list.json"
    raw = spark.read.json(path)
    total = raw.count()
    df = raw.select(
        F.col("listing_id").cast("string"),
        F.col("url"),
        F.col("price_eur").cast("double")
    ).filter((F.col("price_eur").isNotNull()) & (F.col("price_eur")>0)).filter(F.col("url").isNotNull()).filter(F.col("listing_id").isNotNull()).dropDuplicates(["listing_id"]).withColumn("crawl_date",F.lit(crawl_date).cast("date"))
    kept = df.count()
    print(f"{crawl_date}: read {total}, kept {kept}")
    df.writeTo("lakehouse.silver.vuokraovi_list_snapshot").overwritePartitions()
    spark.stop()
if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", required=True) #when run, pass in: yyyy-mm-dd day need to load
    args = ap.parse_args()
    main(args.date)