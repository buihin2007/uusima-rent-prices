import argparse, json
import boto3
from pyspark.sql import functions as F, types as T
from spark.create_session import get_spark

SRC = "vuokraovi"
SNAP = f"lakehouse.silver.{SRC}_list_snapshot"
CHG = f"lakehouse.silver.{SRC}_changes"
LST = f"lakehouse.silver.{SRC}_listings"
URL_PREFIX = "https://www.vuokraovi.com/kohde/"
ORDERABLE = (T.NumericType, T.DateType, T.TimestampType, T.BooleanType)


def show(spark, title, sql, n=50):
    print(f"\n=== {title}")
    spark.sql(sql).show(n, truncate=False)


def profile(spark, table, where=None):
    df = spark.table(table)
    if where:
        df = df.where(where)
    print(f"\n##### PROFILE {table}{' WHERE ' + where if where else ''}  rows={df.count()}")
    simple = [f for f in df.schema.fields if not isinstance(f.dataType, (T.ArrayType, T.StructType, T.MapType))]
    aggs = []
    for f in simple:
        c = F.col(f.name)
        aggs += [F.count_if(c.isNull()).alias(f"{f.name}__null"),
                 F.approx_count_distinct(c).alias(f"{f.name}__distinct")]
        if isinstance(f.dataType, ORDERABLE):
            aggs += [F.min(c).cast("string").alias(f"{f.name}__min"),
                     F.max(c).cast("string").alias(f"{f.name}__max")]
    r = df.agg(*aggs).first().asDict()
    print(f"{'column':32} {'type':10} {'null':>7} {'distinct':>9}  min .. max")
    low_card = []
    for f in simple:
        n, dc = r[f"{f.name}__null"], r[f"{f.name}__distinct"]
        rng = f"{r[f.name + '__min']} .. {r[f.name + '__max']}" if f"{f.name}__min" in r else ""
        print(f"{f.name:32} {f.dataType.simpleString()[:10]:10} {n:>7} {dc:>9}  {rng}")
        if isinstance(f.dataType, (T.StringType, T.BooleanType)) and dc <= 25:
            low_card.append(f.name)
    for name in low_card:
        print(f"\n--- value counts: {name}")
        df.groupBy(name).count().orderBy(F.desc("count")).show(30, truncate=False)


def landing(d):
    print(f"\n=== landing files {d}")
    s3 = boto3.client("s3")
    n_parts, part_rows = 0, {"details": 0, "gone": 0, "failed": 0}
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket="landing", Prefix=f"{SRC}/"):
        for o in page.get("Contents", []):
            if f"crawl_date={d}" not in o["Key"]:
                continue
            body = json.loads(s3.get_object(Bucket="landing", Key=o["Key"])["Body"].read())
            if "/parts/" in o["Key"]:
                n_parts += 1
                for k in part_rows:
                    part_rows[k] += len(body.get(k, []))
            else:
                print(f"{o['Key']}: {len(body)}")
    if n_parts:
        print(f"backfill parts: {n_parts} files, {part_rows}")


def main(d=None):
    spark = get_spark(f"inspect_{SRC}")
    try:
        if d is None:
            d = str(spark.sql(f"SELECT max(crawl_date) FROM {SNAP}").first()[0])
        print(f"inspect {SRC} date: {d}")

        # ================= QUICK CHECKS =================
        show(spark, "snapshot per day", f"""
            SELECT crawl_date, count(*) n_rows, count(DISTINCT listing_id) n_ids,
                   count_if(price_eur IS NULL OR price_eur <= 0) bad_price
            FROM {SNAP} GROUP BY 1 ORDER BY 1""")
        show(spark, "snapshot vs previous day", f"""
            WITH t AS (SELECT listing_id FROM {SNAP} WHERE crawl_date = DATE'{d}'),
                 p AS (SELECT listing_id FROM {SNAP}
                       WHERE crawl_date = (SELECT max(crawl_date) FROM {SNAP} WHERE crawl_date < DATE'{d}'))
            SELECT (SELECT count(*) FROM t LEFT ANTI JOIN p USING (listing_id)) appeared,
                   (SELECT count(*) FROM p LEFT ANTI JOIN t USING (listing_id)) disappeared""")
        show(spark, "changes per day", f"""
            SELECT crawl_date, change_type, count(*) n FROM {CHG} GROUP BY 1, 2 ORDER BY 1, 2""", 100)
        show(spark, "changes sanity", f"""
            SELECT count_if(crawl_date IS NULL) null_date,
                   count_if(crawl_date = DATE'{d}' AND url IS NULL) null_url_today
            FROM {CHG}""")
        show(spark, "listings overview", f"""
            SELECT count(*) total, count(DISTINCT listing_id) ids,
                   count_if(price_eur IS NULL) null_price, count_if(city IS NULL) null_city,
                   count_if(size(price_history) > 1) price_changed_listings
            FROM {LST}""")
        show(spark, "listings vs today's snapshot", f"""
            WITH s AS (SELECT listing_id FROM {SNAP} WHERE crawl_date = DATE'{d}')
            SELECT (SELECT count(*) FROM {LST} LEFT ANTI JOIN s USING (listing_id)) in_listings_not_snapshot,
                   (SELECT count(*) FROM s LEFT ANTI JOIN {LST} USING (listing_id)) in_snapshot_not_listings""")

        # ================= VUOKRAOVI-SPECIFIC =================
        show(spark, "price: listings (detail page) vs snapshot (list page), same listing", f"""
            SELECT count(*) matched,
                   count_if(l.price_eur <> s.price_eur) price_differs,
                   count_if(abs(l.price_eur - s.price_eur) <= 1) within_1eur
            FROM {LST} l JOIN (SELECT listing_id, price_eur FROM {SNAP} WHERE crawl_date = DATE'{d}') s
            USING (listing_id)""")
        show(spark, "price differs sample", f"""
            SELECT l.listing_id, l.url, s.price_eur snapshot_price, l.price_eur listing_price
            FROM {LST} l JOIN (SELECT listing_id, price_eur FROM {SNAP} WHERE crawl_date = DATE'{d}') s
            USING (listing_id) WHERE l.price_eur <> s.price_eur""", 10)
        show(spark, "snapshot: suspicious rows", f"""
            SELECT count_if(url NOT LIKE '{URL_PREFIX}%') odd_url,
                   count_if(url <> concat('{URL_PREFIX}', listing_id)) url_id_mismatch,
                   count_if(listing_id RLIKE '^[0-9]+$') numeric_ids,
                   count_if(price_eur < 200) price_lt_200,
                   count_if(price_eur > 8000) price_gt_8000
            FROM {SNAP} WHERE crawl_date = DATE'{d}'""")
        show(spark, "listings: price per m2 outliers", f"""
            SELECT count_if(price_eur / area_m2 < 5) lt_5_per_m2,
                   count_if(price_eur / area_m2 > 100) gt_100_per_m2,
                   percentile_approx(price_eur / area_m2, array(0.01, 0.5, 0.99)) eur_m2_p01_50_99
            FROM {LST} WHERE area_m2 > 0""")

        # ================= PROFILES =================
        profile(spark, SNAP, f"crawl_date = DATE'{d}'")
        profile(spark, CHG, f"crawl_date = DATE'{d}'")
        profile(spark, LST)
        show(spark, "listings: price_history checks", f"""
            SELECT count_if(price_history IS NULL OR size(price_history) = 0) empty_history,
                   count_if(element_at(price_history, -1).price <> price_eur) last_point_ne_price,
                   count_if(size(price_history) <> size(array_distinct(transform(price_history, x -> x.date)))) same_day_dup,
                   max(size(price_history)) max_points
            FROM {LST}""")
        show(spark, "listings: price quantiles by city", f"""
            SELECT city, count(*) n, percentile_approx(price_eur, array(0.1, 0.5, 0.9)) p10_50_90
            FROM {LST} GROUP BY 1 ORDER BY 2 DESC""")
    finally:
        spark.stop()
    landing(d)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", help="yyyy-mm-dd, default: latest snapshot date")
    main(ap.parse_args().date)
