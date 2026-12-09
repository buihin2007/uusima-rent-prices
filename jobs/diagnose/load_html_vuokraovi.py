import argparse, json, random, re, time
from pathlib import Path
import boto3, requests

BUCKET = "landing"
OUT = Path("diagnose/diagnose_html/vuokraovi")
NEXT_DATA = re.compile(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', re.S)
s = requests.Session()


def load_list(d):
    body = boto3.client("s3").get_object(Bucket=BUCKET, Key=f"vuokraovi/list/crawl_date={d}/list.json")["Body"].read()
    return json.loads(body)


def pick(rows, n_random):
    random.seed(42)
    groups = {
        "decimal_price": [r for r in rows if isinstance(r["price_eur"], float) and r["price_eur"] != int(r["price_eur"])][:10],
        "zero_price":    [r for r in rows if r["price_eur"] == 0],
        "very_low":      [r for r in rows if 0 < r["price_eur"] < 300],
        "numeric_id":    [r for r in rows if r["listing_id"].isdigit()][:10],
        "random":        random.sample(rows, n_random),
    }
    groups["not_found"] = [{"listing_id": "2791547", "url": "https://www.vuokraovi.com/kohde/2791547", "price_eur": None}]
    return groups


def main(d, n_random):
    summary = []
    for group, rows in pick(load_list(d), n_random).items():
        folder = OUT / group
        folder.mkdir(parents=True, exist_ok=True)
        for r in rows:
            res = s.get(r["url"], timeout=30)
            if res.status_code in (403, 429):
                print(f"blocked {res.status_code} at {r['url']}, stop")
                break
            (folder / f"{r['listing_id']}.html").write_text(res.text, encoding="utf-8")
            m = NEXT_DATA.search(res.text)
            rent = page_status = None
            if m:
                data = json.loads(m.group(1))
                (folder / f"{r['listing_id']}.next_data.json").write_text(
                    json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
                pp = data["props"]["pageProps"]
                page_status = pp.get("statusCode")
                rent = (pp.get("initialAnnouncementDetails") or {}).get("rent")
            row = {"group": group, "listing_id": r["listing_id"], "http": res.status_code,
                   "final_url": res.url, "redirects": [h.status_code for h in res.history],
                   "has_next_data": bool(m), "page_status": page_status,
                   "list_price": r["price_eur"], "detail_rent": rent,
                   "price_match": r["price_eur"] == rent}
            summary.append(row)
            print(row)
            
    (OUT / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"saved {len(summary)} pages to {OUT}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", required=True)
    ap.add_argument("--random", type=int, default=20)
    a = ap.parse_args()
    main(a.date, a.random)