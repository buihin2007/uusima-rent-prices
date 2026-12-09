import time
from datetime import date
import argparse
from playwright.sync_api import sync_playwright, Error, TimeoutError as PWTimeout
from common.put_json_landing import put_json

WEB = "sato"
BUCKET ="landing"
CITY = {"espoo", "helsinki","vantaa"}
URL = "https://www.sato.fi/en/rental-apartments/{city}?sort=RELEASE&isMapVisible=false"
JS = r"""() => {
  const seen = {};
  for (const p of document.querySelectorAll("body *")) {
    if (p.children.length || !/^€\s*\d/.test(p.textContent.trim())) continue;
    let el = p;
    while (el && !el.querySelector?.('a[href*="/apartment/"]')) el = el.parentElement;
    if (!el) continue;
    const a = el.querySelector('a[href*="/apartment/"]');
    const id = a.href.split("/apartment/")[1].split(/[?#]/)[0];
    if (seen[id]) continue;
    const raw = p.textContent.match(/€\s*(\d[\d,\s]*(?:\.\d+)?)/)[1];
    seen[id] = {
      listing_id: id,
      url: a.href.split(/[?#]/)[0],
      price_eur: Math.floor(parseFloat(raw.replace(/[\s,]/g, "")) + 0.5),
    };
  }
  return Object.values(seen);
}"""
MIN_COVERAGE=0.98


class Blocked(Exception): pass          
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
                raise RuntimeError(f"HTTP {res.status} at {url}")
            if res.status in (500, 502, 503, 504):
                print(f" server error, {i+1} tries, wait {wait} seconds before fetching again.")
                time.sleep(wait)
                continue
            return 
        raise RuntimeError(f"failed to fetch {url} after {maxretry} tries")
def crawl():
    seen = {}
    total_covered = 0
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=False)
        page = browser.new_page()
        try:
            for city in CITY:
                fetch(page, URL.format(city=city))
                deny_cookie = page.get_by_role("button", name="Deny")
                try:
                    deny_cookie.wait_for(state="visible",timeout=10_000)
                    deny_cookie.click()
                except Exception:
                    pass
                show_more = page.get_by_role("button", name="Show more", exact = True)
                while True:
                    try:
                        show_more.click(timeout=15_000)
                    except PWTimeout:
                        break
                if show_more.count()>0:
                    raise RuntimeError("Show more still present after timeout, list incomplete")
                cards = page.evaluate(JS)
                for card in cards:
                    seen[card["listing_id"]] = card
                    print(f"obtained {card["listing_id"]}")
                print(f"done page {city}, {len(seen)} listings obtained")
                total_covered += len(cards)     
        finally:
            browser.close()
    return seen, total_covered
def main(crawl_date: str):
    seen, total_on_web = crawl()
    if not seen:
        raise RuntimeError("0 listings")
    coverage = len(seen)/total_on_web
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