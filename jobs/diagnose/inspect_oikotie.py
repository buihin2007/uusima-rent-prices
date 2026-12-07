import argparse, json
import boto3
from pyspark.sql import functions as F, types as T
from spark.create_session import get_spark

SNAP = "lakehouse.silver.oikotie_list_snapshot"
CHG = "lakehouse.silver.oikotie_changes"
LST = "lakehouse.silver.oikotie_listings"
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
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket="landing", Prefix="oikotie/"):
        for o in page.get("Contents", []):
            if f"crawl_date={d}" in o["Key"]:
                body = s3.get_object(Bucket="landing", Key=o["Key"])["Body"].read()
                try:
                    n = len(json.loads(body))
                except Exception:
                    n = body.count(b"\n")
                print(f"{o['Key']}: {n}")


def main(d):
    spark = get_spark("inspect_oikotie")
    try:
        # ================= QUICK CHECKS =================
        show(spark, "snapshot per day", f"""
            SELECT crawl_date, count(*) n_rows, count(DISTINCT listing_id) n_ids,
                   count_if(price_eur IS NULL) null_price
            FROM {SNAP} GROUP BY 1 ORDER BY 1""")
        show(spark, "snapshot vs previous day", f"""
            WITH t AS (SELECT listing_id FROM {SNAP} WHERE crawl_date = DATE'{d}'),
                 p AS (SELECT listing_id FROM {SNAP}
                       WHERE crawl_date = (SELECT max(crawl_date) FROM {SNAP} WHERE crawl_date < DATE'{d}'))
            SELECT (SELECT count(*) FROM t LEFT ANTI JOIN p USING (listing_id)) appeared,
                   (SELECT count(*) FROM p LEFT ANTI JOIN t USING (listing_id)) disappeared""")
        show(spark, "changes per day", f"""
            SELECT crawl_date, change_type, count(*) n
            FROM {CHG} GROUP BY 1, 2 ORDER BY 1, 2""", 100)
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

        # ================= SNAPSHOT DETAIL =================
        profile(spark, SNAP, f"crawl_date = DATE'{d}'")
        show(spark, "snapshot: price quantiles per day", f"""
            SELECT crawl_date, percentile_approx(price_eur, array(0.01,0.25,0.5,0.75,0.99)) p01_25_50_75_99,
                   min(price_eur) mn, max(price_eur) mx
            FROM {SNAP} GROUP BY 1 ORDER BY 1""")
        show(spark, "snapshot: suspicious rows", f"""
            SELECT count_if(listing_id NOT RLIKE '^[0-9]+$') non_numeric_id,
                   count_if(url NOT LIKE 'https://asunnot.oikotie.fi/vuokra-asunnot/%') odd_url,
                   count_if(url NOT LIKE concat('%/', listing_id)) url_id_mismatch,
                   count_if(price_eur < 200) price_lt_200,
                   count_if(price_eur > 8000) price_gt_8000
            FROM {SNAP} WHERE crawl_date = DATE'{d}'""")

        # ================= CHANGES DETAIL =================
        profile(spark, CHG, f"crawl_date = DATE'{d}'")
        show(spark, "changes: logic checks (all days)", f"""
            SELECT crawl_date,
                   count_if(change_type = 'changed' AND old_price_eur <=> new_price_eur) changed_but_equal,
                   count_if(change_type = 'new' AND old_price_eur IS NOT NULL) new_with_old_price,
                   count_if(change_type = 'gone' AND new_price_eur IS NOT NULL) gone_with_new_price
            FROM {CHG} GROUP BY 1 ORDER BY 1""")
        show(spark, "changes: size of price moves (changed only)", f"""
            SELECT crawl_date, count(*) n,
                   count_if(abs(new_price_eur - old_price_eur) <= 1) diff_le_1eur,
                   percentile_approx(new_price_eur - old_price_eur, array(0.05,0.5,0.95)) diff_p05_50_95,
                   round(avg((new_price_eur - old_price_eur) / old_price_eur) * 100, 2) avg_pct
            FROM {CHG} WHERE change_type = 'changed' GROUP BY 1 ORDER BY 1""")
        show(spark, "changes today vs listings", f"""
            WITH c AS (SELECT * FROM {CHG} WHERE crawl_date = DATE'{d}')
            SELECT c.change_type, count(*) n, count(l.listing_id) now_in_listings
            FROM c LEFT JOIN {LST} l USING (listing_id) GROUP BY 1""")

        # ================= LISTINGS DETAIL =================
        profile(spark, LST)
        show(spark, "listings: price_history checks", f"""
            SELECT count_if(price_history IS NULL OR size(price_history) = 0) empty_history,
                   count_if(element_at(price_history, -1).price <> price_eur) last_point_ne_price,
                   count_if(transform(price_history, x -> x.date)
                            <> array_sort(transform(price_history, x -> x.date))) unsorted_dates,
                   count_if(size(price_history) <> size(array_distinct(transform(price_history, x -> x.date)))) same_day_dup,
                   max(size(price_history)) max_points,
                   min(element_at(price_history, 1).date) first_seen_min,
                   max(element_at(price_history, -1).date) last_change_max
            FROM {LST}""")
        show(spark, "listings: history length distribution", f"""
            SELECT size(price_history) points, count(*) n FROM {LST} GROUP BY 1 ORDER BY 1""")
        show(spark, "listings: price quantiles by city", f"""
            SELECT city, count(*) n, percentile_approx(price_eur, array(0.1,0.5,0.9)) p10_50_90
            FROM {LST} GROUP BY 1 ORDER BY 2 DESC""")
        show(spark, "listings: alive but not in today's snapshot (sample)", f"""
            SELECT l.listing_id, l.url, l.city, l.price_eur
            FROM {LST} l LEFT ANTI JOIN
                 (SELECT listing_id FROM {SNAP} WHERE crawl_date = DATE'{d}') s USING (listing_id)""", 20)
    finally:
        spark.stop()
    landing(d)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", required=True)
    main(ap.parse_args().date)