import argparse, json, random, re, time
from pathlib import Path
import boto3, requests

# download every SATO detail page of one list date into diagnose_html/sato/<id>.html
# resumable: pages already on disk are skipped; stops on 403/429 or 5 consecutive 503
BUCKET = "landing"
OUT = Path("diagnose/diagnose_html/sato")
QS = re.compile(r"__QUERY_STATE__\s*=\s*(.*?)\s*;?\s*</script>", re.S)
s = requests.Session()
s.headers["User-Agent"] = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                           "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")


def load_list(d):
    body = boto3.client("s3").get_object(Bucket=BUCKET, Key=f"sato/list/crawl_date={d}/list.json")["Body"].read()
    return json.loads(body)


def query_state(html):
    m = QS.search(html)
    if not m:
        return None
    try:
        return json.loads(re.sub(r"\bundefined\b", "null", m.group(1)))
    except json.JSONDecodeError:
        return None


def main(d):
    OUT.mkdir(parents=True, exist_ok=True)
    rows = load_list(d)
    summary_path = OUT / "summary.json"
    summary = {r["listing_id"]: r for r in json.loads(summary_path.read_text(encoding="utf-8"))} \
        if summary_path.exists() else {}
    n, streak_503 = len(rows), 0
    try:
        for i, r in enumerate(rows, 1):
            lid = r["listing_id"]
            if (OUT / f"{lid}.html").exists():
                continue
            res = s.get(r["url"], timeout=30)
            if res.status_code in (403, 429):
                print(f"{i}/{n} {lid} blocked {res.status_code} retry-after={res.headers.get('Retry-After')}, stop")
                break
            streak_503 = streak_503 + 1 if res.status_code == 503 else 0
            if streak_503 >= 5:
                print(f"{i}/{n} {lid} {streak_503} consecutive 503, stop")
                break
            qs = query_state(res.text) if res.status_code == 200 else None
            if res.status_code == 200:
                (OUT / f"{lid}.html").write_text(res.text, encoding="utf-8")
                if qs is not None:
                    (OUT / f"{lid}.query_state.json").write_text(
                        json.dumps(qs, ensure_ascii=False, indent=1), encoding="utf-8")
            summary[lid] = {"listing_id": lid, "http": res.status_code, "url": r["url"],
                            "final_url": res.url, "redirects": [h.status_code for h in res.history],
                            "has_query_state": qs is not None,
                            "id_in_query_state": qs is not None and lid in json.dumps(qs),
                            "list_price": r["price_eur"]}
            print(f"{i}/{n} {lid} http={res.status_code} qs={qs is not None} ", flush=True)
            
    finally:
        summary_path.write_text(json.dumps(list(summary.values()), ensure_ascii=False, indent=1), encoding="utf-8")
        ok = sum(x["http"] == 200 for x in summary.values())
        print(f"summary: {len(summary)} fetched, {ok} http 200, saved to {OUT}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", required=True)
    a = ap.parse_args()
    main(a.date)
