import argparse
import json
import re
from collections import Counter
from datetime import date
import requests
from common.put_json_landing import put_json

WEB = "inna"
BUCKET = "landing"
LIST_URL = "https://asunnot.inna.fi/en/apartments"         # server returns every listing in Finland, paging is client-side
DETAIL_URL = "https://asunnot.inna.fi/en/apartments/{id}"
CITIES = {"Helsinki", "Espoo", "Vantaa"}
NEXT_DATA = re.compile(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', re.S)
MIN_ROWS = 100                                               # far below normal (~650): fewer means the page changed
s = requests.Session()


def fetch_items():
    res = s.get(LIST_URL, timeout=60)
    res.raise_for_status()
    m = NEXT_DATA.search(res.text)
    if not m:
        raise RuntimeError("no __NEXT_DATA__ on list page")
    return json.loads(m.group(1))["props"]["pageProps"]["items"]


def main(crawl_date: str):
    items = fetch_items()
    keep = [it for it in items if (it.get("cityDistrict") or {}).get("city") in CITIES]
    rows = {}
    for it in keep:
        lid = str(it["id"])
        rows[lid] = {"listing_id": lid, "url": DETAIL_URL.format(id=lid), "price_eur": it.get("price")}
    if len(rows) != len(keep):
        raise RuntimeError(f"{len(keep) - len(rows)} duplicate ids on list page")
    if len(rows) < MIN_ROWS:
        raise RuntimeError(f"only {len(rows)} listings in {sorted(CITIES)} (of {len(items)} in total)")
    print(f"{len(items)} listings in Finland, {len(rows)} kept:",
          dict(Counter(it["cityDistrict"]["city"] for it in keep)))
    key = f"{WEB}/list/crawl_date={crawl_date}/list.json"
    put_json(BUCKET, key, list(rows.values()))
    print(f"write {len(rows)} listings to s3://{BUCKET}/{key}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default=date.today().isoformat())
    args = ap.parse_args()
    main(args.date)
