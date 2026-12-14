import json
import time
import boto3
import requests
from common.put_json_landing import put_json
from common.load_changes import load_changes

# shared loop for every crawl_detail_<web>.py:
#   todo = changes of the date: new/changed are fetched, gone go straight to gone.json
#   each source only gives its session, parse_detail(item, res) and its own base sleep
#   429 -> write a part file, wait Retry-After, +SLEEP_STEP per request; MAX_429 -> stop
#   403 or MAX_503 consecutive 503 -> stop; parts make a rerun continue where it stopped,
#   parts are deleted after a finished run, so a rerun of a finished date re-crawls everything
#   details/gone/failed.json are written only when every item is done (combine)
#   excluded: parsed fine but not a usable listing (no area, rent < MIN_PRICE); written to excluded.json
#   and also to gone.json so merge drops them if they were in listings before
BUCKET = "landing"
KINDS = ("details", "gone", "failed", "excluded")
MIN_PRICE = 200
SLEEP_STEP = 0.5
MAX_429 = 3
MAX_503 = 5
RETRY_5XX_WAIT = 10


class Blocked(Exception):
    pass


def detail_dir(web, crawl_date):
    return f"{web}/detail/crawl_date={crawl_date}"


def load_parts(web, crawl_date):
    s3, prefix = boto3.client("s3"), f"{detail_dir(web, crawl_date)}/parts/"
    keys = [o["Key"] for page in s3.get_paginator("list_objects_v2").paginate(Bucket=BUCKET, Prefix=prefix)
            for o in page.get("Contents", [])]
    parts = [json.loads(s3.get_object(Bucket=BUCKET, Key=k)["Body"].read()) for k in sorted(keys)]
    return [{k: p.get(k, []) for k in KINDS} for p in parts]      # parts written before "excluded" existed


def retry_after(res, default=1200):
    try:
        return int(res.headers.get("Retry-After"))
    except (TypeError, ValueError):
        return default


def get(session, url):
    """GET with one retry on 5xx; returns (res, None) or (None, reason) on network error"""
    for attempt in range(2):
        try:
            res = session.get(url, timeout=60)
        except requests.RequestException as e:
            return None, f"network: {type(e).__name__}"
        if res.status_code < 500 or attempt == 1:
            return res, None
        time.sleep(RETRY_5XX_WAIT)


def run(web, crawl_date, session, parse_detail, base_sleep, url_of=lambda item: item["url"]):
    changes = load_changes(web, crawl_date)
    parts = load_parts(web, crawl_date)
    done = {x["listing_id"] for p in parts for k in ("details", "gone", "excluded") for x in p[k]}
    todo = [x for x in changes if x["change_type"] in ("new", "changed") and x["listing_id"] not in done]
    gone_by_diff = [{"listing_id": x["listing_id"], "url": x["url"]} for x in changes if x["change_type"] == "gone"]
    print(f"{web} {crawl_date}: already done {len(done)}, todo {len(todo)}, gone by diff {len(gone_by_diff)}",
          flush=True)

    batch, n_part = {k: [] for k in KINDS}, len(parts)
    sleep_s, hits_429, streak_503 = base_sleep, 0, 0

    def flush(reason):
        nonlocal batch, n_part
        if any(batch.values()):
            put_json(BUCKET, f"{detail_dir(web, crawl_date)}/parts/part_{n_part:05d}.json", batch)
            print(f"flush part {n_part} ({reason}): " + ", ".join(f"{k}={len(v)}" for k, v in batch.items()),
                  flush=True)
            n_part += 1
            batch = {k: [] for k in KINDS}

    try:
        for i, item in enumerate(todo, 1):
            url = url_of(item)
            while True:                                    # same item again after a 429 wait
                res, err = get(session, url)
                if res is None or res.status_code != 429:
                    break
                hits_429 += 1
                flush("429")
                if hits_429 >= MAX_429:
                    raise Blocked(f"429 #{hits_429} at {item['listing_id']}, stop")
                wait = retry_after(res) + 60
                sleep_s += SLEEP_STEP
                print(f"429 #{hits_429} at {item['listing_id']}, Retry-After {wait - 60}s, "
                      f"sleep {wait}s, then {sleep_s}s per request", flush=True)
                time.sleep(wait)

            if res is None:
                kind, payload = "failed", err
            else:
                if res.status_code == 403:
                    raise Blocked(f"HTTP 403 at {item['listing_id']}")
                streak_503 = streak_503 + 1 if res.status_code == 503 else 0
                if streak_503 >= MAX_503:
                    raise Blocked(f"{streak_503} consecutive 503 at {item['listing_id']}, stop")
                if res.status_code in (404, 410):
                    kind, payload = "gone", None
                elif res.status_code >= 400:
                    kind, payload = "failed", f"HTTP {res.status_code}"
                else:
                    try:
                        kind, payload = parse_detail(item, res)
                    except Exception as e:                 # keep the page to debug the parser
                        put_json(BUCKET, f"{web}/parse_error_html/crawl_date={crawl_date}/{item['listing_id']}.html",
                                 res.text)
                        kind, payload = "failed", f"parse error: {type(e).__name__}: {e}"

            if kind == "details" and (reason := exclude_reason(payload)):
                kind, payload = "excluded", reason
            if kind == "details":
                batch["details"].append(payload)
            elif kind == "excluded":
                batch["excluded"].append({"listing_id": item["listing_id"], "url": item["url"], "reason": payload})
            elif kind == "gone":
                batch["gone"].append({"listing_id": item["listing_id"], "url": item["url"]})
            else:
                batch["failed"].append({"listing_id": item["listing_id"], "url": item["url"], "reason": payload})
            print(f"{i}/{len(todo)} {item['listing_id']} {kind}"
                  + (f" ({payload})" if kind in ("failed", "excluded") else "") + f" (sleep {sleep_s}s)", flush=True)
            time.sleep(sleep_s)
    finally:
        flush("end of run")

    combine(web, crawl_date, gone_by_diff)


def exclude_reason(d):
    """None if the listing is usable, else why it is left out of silver"""
    if not d.get("area_m2") or d["area_m2"] <= 0:
        return "no area"
    if d.get("price_eur") is None or d["price_eur"] < MIN_PRICE:
        return f"rent < {MIN_PRICE}"
    return None


def clear_parts(web, crawl_date):
    boto3.resource("s3").Bucket(BUCKET).objects.filter(Prefix=f"{detail_dir(web, crawl_date)}/parts/").delete()


def combine(web, crawl_date, gone_by_diff=()):
    parts = load_parts(web, crawl_date)
    out = {k: {x["listing_id"]: x for p in parts for x in p[k]} for k in KINDS}
    out["gone"].update({x["listing_id"]: x for x in gone_by_diff})
    out["gone"].update({k: {"listing_id": k, "url": v["url"]} for k, v in out["excluded"].items()})
    ok = set(out["details"]) | set(out["gone"])
    out["failed"] = {k: v for k, v in out["failed"].items() if k not in ok}     # failed, then ok on a rerun
    for k in KINDS:
        put_json(BUCKET, f"{detail_dir(web, crawl_date)}/{k}.json", list(out[k].values()))
    print(f"combined into {detail_dir(web, crawl_date)}/: " + ", ".join(f"{k}={len(v)}" for k, v in out.items()),
          flush=True)
    clear_parts(web, crawl_date)          # run finished: a rerun of this date starts fresh (crash keeps parts to resume)
