import argparse
import json
import time
import boto3
from pyiceberg.catalog import load_catalog
from common.crawl_detail import BUCKET, detail_dir, get, exclude_reason, Blocked
from common.put_json_landing import put_json
from crawl.oikotie.crawl_detail_oikotie import WEB, s, parse_detail

# one-off re-crawl of oikotie listings already in silver, then rerun merge for the same --date
#   --date must be the LAST date merged by the daily DAG (merge appends price points by date)
#   todo = listings that look like the Forenom template (no housing company, no balcony row,
#          elevator false/null), or every listing with --all
#   results are added to the daily files of --date (old files kept in before_refresh/)
SLEEP = 1.5


def read_json(key):
    try:
        return json.loads(boto3.client("s3").get_object(Bucket=BUCKET, Key=key)["Body"].read())
    except boto3.client("s3").exceptions.NoSuchKey:
        return []


def load_todo(everything):
    rows = (load_catalog("lakehouse").load_table(f"silver.{WEB}_listings")
            .scan(selected_fields=("listing_id", "url", "housing_company", "has_balcony", "has_elevator"))
            .to_arrow().to_pylist())
    if not everything:
        rows = [r for r in rows if r["housing_company"] is None and r["has_balcony"] is None
                and r["has_elevator"] is not True]
    return [{"listing_id": r["listing_id"], "url": r["url"]} for r in rows]


def main(crawl_date, everything):
    todo = load_todo(everything)
    print(f"{WEB} refresh {crawl_date}: todo {len(todo)}", flush=True)
    new = {"details": {}, "gone": {}, "failed": {}, "excluded": {}}
    try:
        for i, item in enumerate(todo, 1):
            res, err = get(s, item["url"])
            if res is None:
                kind, payload = "failed", err
            elif res.status_code in (403, 429):
                raise Blocked(f"HTTP {res.status_code} at {item['listing_id']}")
            elif res.status_code in (404, 410):
                kind, payload = "gone", None
            elif res.status_code >= 400:
                kind, payload = "failed", f"HTTP {res.status_code}"
            else:
                try:
                    kind, payload = parse_detail(item, res)
                except Exception as e:
                    kind, payload = "failed", f"parse error: {type(e).__name__}: {e}"
            if kind == "details" and (reason := exclude_reason(payload)):
                kind, payload = "excluded", reason
            if kind == "details":
                new["details"][item["listing_id"]] = payload
            elif kind in ("excluded", "failed"):
                new[kind][item["listing_id"]] = {**item, "reason": payload}
            else:
                new["gone"][item["listing_id"]] = item
            print(f"{i}/{len(todo)} {item['listing_id']} {kind}"
                  + (f" ({payload})" if kind in ("failed", "excluded") else ""), flush=True)
            time.sleep(SLEEP)
    finally:                      # keep whatever was fetched, even after a block
        save(crawl_date, new)


def save(crawl_date, new):
    d = detail_dir(WEB, crawl_date)
    # daily files written before the excluded filter existed: apply it again, so the merge rerun
    # does not bring back listings that were deleted (no area, rent < 200)
    for x in read_json(f"{d}/details.json"):
        if x["listing_id"] not in new["details"] and (reason := exclude_reason(x)):
            new["excluded"][x["listing_id"]] = {"listing_id": x["listing_id"], "url": x["url"], "reason": reason}
    for kind in new:
        old = read_json(f"{d}/{kind}.json")
        put_json(BUCKET, f"{d}/before_refresh/{kind}.json", old)
        merged = {x["listing_id"]: x for x in old}
        merged.update(new[kind])
        if kind == "details":
            merged = {k: v for k, v in merged.items() if k not in new["excluded"] and k not in new["gone"]}
        if kind == "gone":                                   # excluded must also leave listings
            merged.update({k: {"listing_id": k, "url": v["url"]} for k, v in new["excluded"].items()})
        put_json(BUCKET, f"{d}/{kind}.json", list(merged.values()))
    print(f"saved into {d}/: " + ", ".join(f"{k}=+{len(v)}" for k, v in new.items()), flush=True)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", required=True, help="last date merged by the daily DAG")
    ap.add_argument("--all", action="store_true", help="re-crawl every listing, not only Forenom-like ones")
    a = ap.parse_args()
    main(a.date, a.all)
