import argparse, json
import boto3
from pyspark.sql import functions as F, types as T
from spark.create_session import get_spark
from common.sources import check_source

# one inspect for every source:  python -m diagnose.inspect_listings --source sato [--date yyyy-mm-dd]
URL_PREFIX = {
    "oikotie":   "https://asunnot.oikotie.fi/vuokra-asunnot/",
    "vuokraovi": "https://www.vuokraovi.com/kohde/",
    "sato":      "https://www.sato.fi/en/rental-apartments/",
    "lumo":      "https://lumo.fi/en/rental-apartments/apartment/",
    "inna":      "https://asunnot.inna.fi/en/apartments/",
    "kodisto":   "https://kodisto.fi/en/vuokra-asunnot/",
}
ID_PATTERN = {
    "oikotie":   "^[0-9]+$",
    "vuokraovi": "^[a-z0-9]+$",
    "sato":      "^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$",
    "lumo":      "^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$",
    "inna":      "^[0-9]+$",
    "kodisto":   "^[a-z]+-hu[0-9]+$",               # OPKS_HU00040905 -> opks-hu00040905
}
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


def landing(src, d):
    print(f"\n=== landing files {src} {d}")
    s3 = boto3.client("s3")
    parts = {}                                   # folder -> [files, {kind: rows}]
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket="landing", Prefix=f"{src}/"):
        for o in page.get("Contents", []):
            key = o["Key"]
            if f"crawl_date={d}" not in key or not key.endswith(".json"):
                continue
            body = json.loads(s3.get_object(Bucket="landing", Key=key)["Body"].read())
            folder = key.rsplit("/", 1)[0]
            if folder.endswith("parts"):         # parts/ (daily, backfill) and refresh_parts/
                files, rows = parts.setdefault(folder, [0, {"details": 0, "gone": 0, "failed": 0}])
                parts[folder][0] += 1
                for k in rows:
                    rows[k] += len(body.get(k, []))
            else:
                print(f"{key}: {len(body)}")
    for folder, (files, rows) in parts.items():
        print(f"{folder}/: {files} files, {rows}")


def null_today_vs_all(spark, lst, chg, d, min_rows=20, alert_pp=20):
    """null rate per column: listings merged today (new/changed) vs the whole table.
    a parser that silently breaks shows up as a column much more null today than overall"""
    all_df = spark.table(lst)
    today = all_df.join(spark.table(chg).where(f"crawl_date = DATE'{d}' AND change_type IN ('new', 'changed')")
                        .select("listing_id"), "listing_id")
    cols = [f.name for f in all_df.schema.fields
            if not isinstance(f.dataType, (T.ArrayType, T.StructType, T.MapType))]
    rate = lambda df: df.agg(F.count(F.lit(1)).alias("__n"),
                             *[F.avg(F.col(c).isNull().cast("int")).alias(c) for c in cols]).first().asDict()
    a, t = rate(all_df), rate(today)
    print(f"\n=== null rate: merged today (new/changed, n={t['__n']}) vs all listings (n={a['__n']})")
    if t["__n"] < min_rows:
        print(f"only {t['__n']} rows merged today, too few to compare")
        return
    print(f"{'column':32} {'all %':>7} {'today %':>8} {'diff pp':>8}")
    for c in cols:
        pa, pt = 100 * (a[c] or 0), 100 * (t[c] or 0)
        flag = "  <-- CHECK PARSER" if pt - pa >= alert_pp else ""
        print(f"{c:32} {pa:7.1f} {pt:8.1f} {pt - pa:+8.1f}{flag}")


def main(src, d=None):
    snap, chg, lst = (f"lakehouse.silver.{src}_{t}" for t in ("list_snapshot", "changes", "listings"))
    spark = get_spark(f"inspect_{src}")
    try:
        if d is None:
            d = str(spark.sql(f"SELECT max(crawl_date) FROM {snap}").first()[0])
        print(f"inspect {src} date: {d}")

        # ================= QUICK CHECKS =================
        show(spark, "snapshot per day", f"""
            SELECT crawl_date, count(*) n_rows, count(DISTINCT listing_id) n_ids,
                   count_if(price_eur IS NULL OR price_eur <= 0) bad_price
            FROM {snap} GROUP BY 1 ORDER BY 1""")
        show(spark, "snapshot vs previous day", f"""
            WITH t AS (SELECT listing_id FROM {snap} WHERE crawl_date = DATE'{d}'),
                 p AS (SELECT listing_id FROM {snap}
                       WHERE crawl_date = (SELECT max(crawl_date) FROM {snap} WHERE crawl_date < DATE'{d}'))
            SELECT (SELECT count(*) FROM t LEFT ANTI JOIN p USING (listing_id)) appeared,
                   (SELECT count(*) FROM p LEFT ANTI JOIN t USING (listing_id)) disappeared""")
        show(spark, "changes per day", f"""
            SELECT crawl_date, change_type, count(*) n FROM {chg} GROUP BY 1, 2 ORDER BY 1, 2""", 100)
        show(spark, "changes sanity", f"""
            SELECT count_if(crawl_date IS NULL) null_date,
                   count_if(crawl_date = DATE'{d}' AND url IS NULL) null_url_today
            FROM {chg}""")
        show(spark, "listings overview", f"""
            SELECT count(*) total, count(DISTINCT listing_id) ids,
                   count_if(price_eur IS NULL) null_price, count_if(city IS NULL) null_city,
                   count_if(size(price_history) > 1) price_changed_listings
            FROM {lst}""")
        show(spark, "listings vs today's snapshot", f"""
            WITH s AS (SELECT listing_id FROM {snap} WHERE crawl_date = DATE'{d}')
            SELECT (SELECT count(*) FROM {lst} LEFT ANTI JOIN s USING (listing_id)) in_listings_not_snapshot,
                   (SELECT count(*) FROM s LEFT ANTI JOIN {lst} USING (listing_id)) in_snapshot_not_listings""")
        show(spark, "price: listings (detail page) vs snapshot (list page), same listing", f"""
            SELECT count(*) matched,
                   count_if(l.price_eur <> s.price_eur) price_differs,
                   count_if(abs(l.price_eur - s.price_eur) <= 1) within_1eur
            FROM {lst} l JOIN (SELECT listing_id, price_eur FROM {snap} WHERE crawl_date = DATE'{d}') s
            USING (listing_id)""")
        show(spark, "price differs sample", f"""
            SELECT l.listing_id, l.url, s.price_eur snapshot_price, l.price_eur listing_price
            FROM {lst} l JOIN (SELECT listing_id, price_eur FROM {snap} WHERE crawl_date = DATE'{d}') s
            USING (listing_id) WHERE l.price_eur <> s.price_eur""", 10)

        # ================= SNAPSHOT DETAIL =================
        show(spark, "snapshot: price quantiles per day", f"""
            SELECT crawl_date, percentile_approx(price_eur, array(0.01,0.25,0.5,0.75,0.99)) p01_25_50_75_99,
                   min(price_eur) mn, max(price_eur) mx
            FROM {snap} GROUP BY 1 ORDER BY 1""")
        show(spark, "snapshot: suspicious rows", f"""
            SELECT count_if(listing_id NOT RLIKE '{ID_PATTERN[src]}') odd_id,
                   count_if(url NOT LIKE '{URL_PREFIX[src]}%') odd_url,
                   count_if(url NOT LIKE concat('%/', listing_id)) url_id_mismatch,
                   count_if(price_eur < 200) price_lt_200,
                   count_if(price_eur > 8000) price_gt_8000
            FROM {snap} WHERE crawl_date = DATE'{d}'""")
        profile(spark, snap, f"crawl_date = DATE'{d}'")

        # ================= CHANGES DETAIL =================
        show(spark, "changes: logic checks (all days)", f"""
            SELECT crawl_date,
                   count_if(change_type = 'changed' AND old_price_eur <=> new_price_eur) changed_but_equal,
                   count_if(change_type = 'new' AND old_price_eur IS NOT NULL) new_with_old_price,
                   count_if(change_type = 'gone' AND new_price_eur IS NOT NULL) gone_with_new_price
            FROM {chg} GROUP BY 1 ORDER BY 1""")
        show(spark, "changes: size of price moves (changed only)", f"""
            SELECT crawl_date, count(*) n,
                   count_if(abs(new_price_eur - old_price_eur) <= 1) diff_le_1eur,
                   percentile_approx(new_price_eur - old_price_eur, array(0.05,0.5,0.95)) diff_p05_50_95,
                   round(avg((new_price_eur - old_price_eur) / old_price_eur) * 100, 2) avg_pct
            FROM {chg} WHERE change_type = 'changed' GROUP BY 1 ORDER BY 1""")
        show(spark, "changes today vs listings", f"""
            WITH c AS (SELECT * FROM {chg} WHERE crawl_date = DATE'{d}')
            SELECT c.change_type, count(*) n, count(l.listing_id) now_in_listings
            FROM c LEFT JOIN {lst} l USING (listing_id) GROUP BY 1""")
        profile(spark, chg, f"crawl_date = DATE'{d}'")

        # ================= LISTINGS DETAIL =================
        profile(spark, lst)
        null_today_vs_all(spark, lst, chg, d)
        show(spark, "listings: price_history checks", f"""
            SELECT count_if(price_history IS NULL OR size(price_history) = 0) empty_history,
                   count_if(element_at(price_history, -1).price <> price_eur) last_point_ne_price,
                   count_if(transform(price_history, x -> x.date)
                            <> array_sort(transform(price_history, x -> x.date))) unsorted_dates,
                   count_if(size(price_history) <> size(array_distinct(transform(price_history, x -> x.date)))) same_day_dup,
                   max(size(price_history)) max_points,
                   min(element_at(price_history, 1).date) first_seen_min,
                   max(element_at(price_history, -1).date) last_change_max
            FROM {lst}""")
        show(spark, "listings: history length distribution", f"""
            SELECT size(price_history) points, count(*) n FROM {lst} GROUP BY 1 ORDER BY 1""")
        show(spark, "listings: price quantiles by city", f"""
            SELECT city, count(*) n, percentile_approx(price_eur, array(0.1, 0.5, 0.9)) p10_50_90
            FROM {lst} GROUP BY 1 ORDER BY 2 DESC""")
        show(spark, "listings: price per m2 outliers", f"""
            SELECT count_if(price_eur / area_m2 < 5) lt_5_per_m2,
                   count_if(price_eur / area_m2 > 100) gt_100_per_m2,
                   percentile_approx(price_eur / area_m2, array(0.01, 0.5, 0.99)) eur_m2_p01_50_99
            FROM {lst} WHERE area_m2 > 0""")
        show(spark, "listings: alive but not in today's snapshot (sample)", f"""
            SELECT l.listing_id, l.url, l.city, l.price_eur
            FROM {lst} l LEFT ANTI JOIN
                 (SELECT listing_id FROM {snap} WHERE crawl_date = DATE'{d}') s USING (listing_id)""", 20)
    finally:
        spark.stop()
    landing(src, d)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", required=True, type=check_source)
    ap.add_argument("--date", help="yyyy-mm-dd, default: latest snapshot date")
    a = ap.parse_args()
    main(a.source, a.date)
