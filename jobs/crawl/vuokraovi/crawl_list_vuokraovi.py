import requests
import time
from datetime import date
import re
import argparse
import json
from common.put_json_landing import put_json
import random

WEB = "vuokraovi"
BUCKET = "landing"
URL = "https://www.vuokraovi.com/vuokra-asunnot?haku=m2663550080&sivu={page}"
NEXT_DATA = re.compile(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', re.S) #where the data needed lives
MIN_COVERAGE=0.98

s=requests.Session()
class Blocked(Exception): pass
def fetch(url, maxretry = 3):
    for i in range(maxretry):
        wait = 3 ** (i+1)
        try:
            res = s.get(url, timeout = 30)
        except requests.RequestException as e:
            print(f"timeout or network connection problem: {e}, {i+1} tries")
            time.sleep(wait)
            continue
        if res.status_code in (403, 429):
            raise Blocked(f"HTTP {res.status_code} at {url}")
        if res.status_code in (500, 502, 503, 504):
            print(f" server error, {i+1} tries, wait {wait} seconds before fetching again.")
            time.sleep(wait)
            continue
        if res.status_code >=400:
            raise RuntimeError(f"HTTP {res.status_code} at {url}")
        return res
    raise RuntimeError(f"failed to fetch {url} after {maxretry} tries")
def crawl():
    seen={}
    n=1
    total_covered = 0
    while True:
        html = fetch(URL.format(page=n)).text
        time.sleep(random.uniform(1,2))
        next_data = NEXT_DATA.search(html)
        if next_data is None:
            raise ValueError(f"NEXT_DATA not found")
        data=json.loads(next_data.group(1))["props"]["pageProps"]["initialAnnouncements"]
        lists = data["announcements"]
        if len(lists) ==0:
            print(f"empty page, end.")
            break
        for item in lists:
            out={
                "listing_id": item["friendlyId"],
                "url": f"https://www.vuokraovi.com/kohde/{item["friendlyId"]}",
                "price_eur": item["searchRent"]
            }
            seen[out["listing_id"]]=out
            print(f"obtained {out['listing_id']}")
        print(f"done page {n}, {len(seen)} listings obtained")
        total_covered+=len(lists)
        n+=1
    return seen, total_covered
def main(crawl_date: str):
    seen, total_covered = crawl()
    if not seen:
        raise RuntimeError("0 listings")
    coverage = len(seen)/total_covered
    if coverage < MIN_COVERAGE:
        raise RuntimeError(f"covered {coverage} < min coverage: {MIN_COVERAGE}")
    key = f"{WEB}/list/crawl_date={crawl_date}/list.json"
    put_json(BUCKET, key, list(seen.values()))
    print(f"write {len(seen)} listings to s3://{BUCKET}/{key}")

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default=date.today().isoformat())
    args = ap.parse_args()
    main(args.date)

            

