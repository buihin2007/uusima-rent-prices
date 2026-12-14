import argparse
from pyspark.sql import functions as F
from spark.create_session import get_spark
from common.sources import check_source
def main(source:str, crawl_date: str):
    spark = get_spark(f"load_snapshot_{source}")
    path = f"s3a://landing/{source}/list/crawl_date={crawl_date}/list.json"
    raw = spark.read.schema("listing_id STRING, url STRING, price_eur DOUBLE").option("multiLine", True).json(path)
    total = raw.count()
    df = raw.filter(
        F.col("listing_id").isNotNull() & F.col("url").isNotNull() & (F.col("price_eur") > 0)
    ).withColumn("price_eur", F.round("price_eur").cast("int")).filter(F.col("price_eur") >= 200) \
     .dropDuplicates(["listing_id"]).withColumn("crawl_date",F.lit(crawl_date).cast("date"))
    kept = df.count()                            # rent < 200 (parking, 1 EUR placeholders) never enters diff
    print(f"{crawl_date}: read {total}, kept {kept}")
    df.writeTo(f"lakehouse.silver.{source}_list_snapshot").overwritePartitions()
    spark.stop()
if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", required=True) #when run, pass in: yyyy-mm-dd day need to load
    ap.add_argument("--source", required=True, type=check_source)
    args = ap.parse_args()
    main(args.source, args.date)