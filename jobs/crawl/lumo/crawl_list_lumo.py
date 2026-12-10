import argparse
from collections import Counter
from datetime import date
import requests
from common.put_json_landing import put_json

WEB = "lumo"
BUCKET = "landing"
API = "https://lumo.fi/api/apartments/available"
DETAIL_URL = "https://lumo.fi/en/rental-apartments/apartment/{id}"    # id url opens the same page as the slug url
PARAMS = [
    ("searchCriteria.includeFinanciallyLimited", "true"),
    ("searchCriteria.location.municipalityIds", "f4705443-9b46-4a52-96ee-fc2a3c995818"),  # Espoo
    ("searchCriteria.location.municipalityIds", "67b603b9-d3c7-43fb-8484-b94c7778b77e"),  # Helsinki
    ("searchCriteria.location.municipalityIds", "992c6f49-10db-486a-a6a3-aafcbb1450e8"),  # Vantaa
    ("sortOrder", "Newest"),
    ("take", 2000),
    ("language", "en"),
]
s = requests.Session()
def fetch_items():
    res = s.get(API, params=PARAMS, timeout=60)
    res.raise_for_status()
    return res.json()
def main(crawl_date: str):
    data = fetch_items()
    items = data["items"]
    if data.get("hasMore") or len(items) != data.get("totalCount"):
        raise RuntimeError(f"got {len(items)} of {data.get('totalCount')}, hasMore={data.get('hasMore')}: raise take")
    rows = {}
    for it in items:
        rows[it["id"]] = {"listing_id": it["id"], "url": DETAIL_URL.format(id=it["id"]), "price_eur": it.get("rent")}
    if len(rows) != len(items):
        raise RuntimeError(f"{len(items) - len(rows)} duplicate ids in API response")
    print(dict(Counter(it["municipalityName"] for it in items)))
    key = f"{WEB}/list/crawl_date={crawl_date}/list.json"
    put_json(BUCKET, key, list(rows.values()))
    print(f"write {len(rows)} listings to s3://{BUCKET}/{key}")
if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default=date.today().isoformat())
    args = ap.parse_args()
    main(args.date)
