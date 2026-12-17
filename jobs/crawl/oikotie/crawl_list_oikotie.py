import math
import re
import time
from datetime import date
import argparse
from playwright.sync_api import sync_playwright, Error
from common.put_json_landing import put_json

WEB = "oikotie"
BUCKET ="landing"
URL = "https://asunnot.oikotie.fi/vuokra-asunnot?pagination={page}&locations=%5B%5B64,6,%22Helsinki%22%5D,%5B65,6,%22Vantaa%22%5D,%5B39,6,%22Espoo%22%5D%5D&cardType=101&secondarySearchType=1"
JS = r"""() => [...document.querySelectorAll(".cards-v3__card card-v3")].map(c => {
  const a = c.querySelector("a.ot-card-v3");
  if (!a) return null;
  const raw = c.querySelector(".card-v3-text-container__heading")?.innerText || "";
  const m = raw.replace(/\u00a0/g, " ").match(/(\d[\d ]*)(?:,(\d+))?/);
  return {
    listing_id: new URL(a.href).pathname.split("/").pop(),
    url:       a.href.split("?")[0],
    price_eur: m ? Number(m[1].replace(/ /g, "") + (m[2] ? "." + m[2] : "")) : null,
  };
}).filter(Boolean)"""
CARD = ".cards-v3__card card-v3"
NO_RESULTS = "ei nyt löytynyt ilmoituksia"   
MIN_COVERAGE = 0.98 #crawl under 98%, raise error
PAGE_SIZE = 24          # normal cards per page (the sponsored "Viikon asunto" card is not counted)
MAX_PAGES = 800         # guard against a misread total
MIN_TOTAL = 3000        # Helsinki+Espoo+Vantaa has ~9000; a smaller number means the regex hit something else
# total listings of the search, e.g. "9213 Kohdetta"; read from the page text, not from a CSS class
# (the old pagination-indication element was removed by Oikotie in Dec 2026)
TOTAL_JS = r"""() => { const m = document.body.innerText.replace(/\u00a0/g, " ").match(/(\d[\d ]*)\s*kohdetta/i);
  return m ? Number(m[1].replace(/ /g, "")) : null; }"""

class Blocked(Exception): pass


def fetch(page, url, maxretry=3):
    for i in range(maxretry):
        wait = 3 ** (i + 1)
        try:
            res = page.goto(url, timeout=30000)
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


def read_cards(page):
    """cards of the loaded page; [] if the page says there are no results"""
    try:
        page.wait_for_selector(CARD, timeout=30000)
    except Error:
        if NO_RESULTS in page.content().lower():
            return []
        raise RuntimeError(f"no cards and no 'no results' text at {page.url}")
    return page.evaluate(JS)


def crawl():
    """returns (listings by id, total listings the site reports)"""
    seen = {}
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=False)
        page = browser.new_page()
        try:
            fetch(page, URL.format(page=1))
            cards = read_cards(page)
            total = page.evaluate(TOTAL_JS)
            if not total:
                raise RuntimeError("total listings ('... Kohdetta') not found on page 1, page layout changed?")
            if total < MIN_TOTAL:
                raise RuntimeError(f"site total {total} < MIN_TOTAL {MIN_TOTAL}, misread or search filter broken")
            pages = math.ceil(total / PAGE_SIZE)
            if pages > MAX_PAGES:
                raise RuntimeError(f"{total} listings -> {pages} pages > MAX_PAGES {MAX_PAGES}")
            print(f"site reports {total} listings -> {pages} pages")
            n = 1
            while True:
                if not cards:
                    print(f"page {n} has no cards, end.")
                    break
                for card in cards:
                    seen[card["listing_id"]] = card
                print(f"done page {n}/{pages}, {len(cards)} cards, {len(seen)} listings obtained")
                n += 1
                if n > pages:
                    break
                fetch(page, URL.format(page=n))
                cards = read_cards(page)
        finally:
            browser.close()
    return seen, total


def main(crawl_date: str):
    seen, total_on_web = crawl()
    if not seen:
        raise RuntimeError("0 listings")
    coverage = len(seen) / total_on_web          # compared with the site's own total, not with our page count
    print(f"coverage {len(seen)}/{total_on_web} = {coverage:.3f}")
    if coverage < MIN_COVERAGE:
        raise RuntimeError(f"covered {coverage:.3f} < min coverage: {MIN_COVERAGE}")
    key = f"{WEB}/list/crawl_date={crawl_date}/list.json"
    put_json(BUCKET, key, list(seen.values()))
    print(f"write {len(seen)} listings to s3://{BUCKET}/{key}")

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default=date.today().isoformat())
    args = ap.parse_args()
    main(args.date)
