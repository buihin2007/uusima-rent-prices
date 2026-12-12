import argparse
import re
import time
import unicodedata
from collections import Counter
from datetime import date
import requests
from common.put_json_landing import put_json

WEB = "kodisto"
BUCKET = "landing"
API = "https://kodisto.fi/api/apartments/search/"
# c049 Espoo, c091 Helsinki, c092 Vantaa; Oldest: new listings go to the last page, so paging shifts less
PARAMS = {"alueet": "c049,c091,c092", "jarjestys": "Oldest"}
DETAIL_URL = "https://kodisto.fi/en/vuokra-asunnot/{city}/{district}/{listing_id}"   # site ignores city/district slugs
PAGE_SLEEP = 0
MIN_ROWS = 100
MAX_COUNT_GAP = 10          

s = requests.Session()


def slug(x):
    x = unicodedata.normalize("NFKD", (x or "").lower()).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", x).strip("-") or "-"


def listing_id_of(api_id):
    return api_id.lower().replace("_", "-")      # OPKS_HU00040905 -> opks-hu00040905, as in the site url


def round_half_up(x):
    return None if x is None else int(float(x) + 0.5)


def fetch_all():
    items, count, page = [], None, 1
    while True:                                  # past the last page the API returns an empty list
        res = s.get(API, params={**PARAMS, "sivu": page}, timeout=60)
        res.raise_for_status()
        data = res.json()
        count = data.get("count")
        if not data["apartments"]:
            return items, count
        items += data["apartments"]
        page += 1
        time.sleep(PAGE_SLEEP)


def main(crawl_date: str):
    items, count = fetch_all()
    rows = {}
    for it in items:
        lid = listing_id_of(it["id"])
        rows[lid] = {
            "listing_id": lid,
            "url": DETAIL_URL.format(city=slug(it.get("city")), district=slug(it.get("district")), listing_id=lid),
            "price_eur": round_half_up(it.get("rent")),
        }
    print(f"{len(items)} rows, {len(rows)} unique, API count {count}", flush=True)
    if count is None or abs(len(rows) - count) > MAX_COUNT_GAP:
        raise RuntimeError(f"got {len(rows)} unique listings but API count is {count}")
    if len(rows) < MIN_ROWS:
        raise RuntimeError(f"only {len(rows)} listings, expected at least {MIN_ROWS}")
    print(dict(Counter(it.get("city") for it in items)))
    key = f"{WEB}/list/crawl_date={crawl_date}/list.json"
    put_json(BUCKET, key, list(rows.values()))
    print(f"write {len(rows)} listings to s3://{BUCKET}/{key}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default=date.today().isoformat())
    args = ap.parse_args()
    main(args.date)
