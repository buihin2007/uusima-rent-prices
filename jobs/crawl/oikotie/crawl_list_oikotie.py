import json
import boto3
import time
from datetime import date
import argparse
from playwright.sync_api import sync_playwright, Error
from airflow.exceptions import AirflowFailException

WEB = "oikotie"
BUCKET ="landing"
URL = "https://asunnot.oikotie.fi/vuokra-asunnot?pagination={page}&locations=%5B%5B64,6,%22Helsinki%22%5D,%5B65,6,%22Vantaa%22%5D,%5B39,6,%22Espoo%22%5D%5D&cardType=101&secondarySearchType=1"
JS = r"""() => [...document.querySelectorAll(".cards-v3__card card-v3")].map(c => {
  const a = c.querySelector("a.ot-card-v3");
  if (!a) return null;
  const raw = c.querySelector(".card-v3-text-container__heading")?.innerText || "";
  const num = raw.split(",")[0].replace(/\D/g, "");
  return {
    id:        new URL(a.href).pathname.split("/").pop(),
    url:       a.href.split("?")[0],
    price_eur: num ? Number(num) : null,
  };
}).filter(Boolean)"""
CARD = ".cards-v3__card card-v3"
NO_RESULTS = "ei nyt löytynyt ilmoituksia"   
MIN_COVERAGE = 0.98 #crawl under 98%, raise error

class Blocked(Exception):
    """403/429, Airflow retries after retry-delay"""            
def current_page(page):
    txt = page.locator("pagination-indication span[ng-bind]").first.inner_text()
    return int(txt.strip().split("/")[0])
def fetch(page, url, maxretry =3):
        for i in range(maxretry):
            wait = 3 ** (i+1)
            try:
                res = page.goto(url, timeout = 30000)
            except Error as e:
                print(f"timeout or network connection problem: {e}, {i+1} tries")
                time.sleep(wait)
                continue
            if res is None:
                print(f"no response, try {i+1}")
                time.sleep(wait)
                continue
            if res.status in (403, 429):
                raise Blocked(f"HTTP {res.status} at {url}")
            if res.status in (404, 410):
                raise AirflowFailException(f"HTTP {res.status} at {url}")
            if res.status in (500, 502, 503, 504):
                print(f" server error, {i+1} tries, wait {wait} seconds before fetching again.")
                time.sleep(wait)
                continue
            return 
        return RuntimeError(f"failed to fetch {url} after {maxretry} tr")
def crawl():
    seen = {}
    n=1
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=False, slow_mo=500)
        page = browser.new_page()
        try:
            while True:
                status = fetch(page, URL.format(page=n))
                if n>current_page(page):
                    print(f"end.")
                    break
                page.wait_for_selector(CARD)
                cards = page.evaluate(JS)
                for card in cards:
                    seen[card["id"]] = card
                    print(f"obtained {card["id"]}")
                print(f"done page {n}, {len(seen)} listings obtained")
                total_on_web = (n-1)*24+len(cards)
                n+=1
                
        finally:
            browser.close()
    return seen, total_on_web
def main(crawl_date: str):
    seen, total_on_web = crawl()
    if not seen:
        raise AirflowException("0 listings")
    coverage = len(seen)/total_on_web
    if coverage < MIN_COVERAGE:
        raise RuntimeError(f"covered {coverage} < min coverage: {MIN_COVERAGE}")
    key = f"{WEB}/list/crawl_date={crawl_date}/list.json"
    s3 = boto3.client("s3")
    s3.put_object(Bucket = BUCKET, Key=key,Body=json.dumps(list(seen.values()), ensure_ascii =False).encode("utf-8"))
    print(f"write {len(seen)} listings to s3://{BUCKET}/{key}")

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default=date.today().isoformat())
    args = ap.parse_args()
    main(args.date)