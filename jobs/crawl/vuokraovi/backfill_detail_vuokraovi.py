import argparse
import json
import time
import boto3
import requests
from pyiceberg.catalog import load_catalog
from common.put_json_landing import put_json
from common.load_changes import load_changes
from crawl.vuokraovi.crawl_detail_vuokraovi import (
    WEB, BUCKET, URL, NEXT_DATA, CHARGE_KINDS, Blocked, s,
    round_half_up, yes_no, charge, rooms_of, balcony_of, washing_machine_of,
)

# long runs for vuokraovi details, resumable through part files
#   --mode backfill : todo = changes of --date (first full load)
#   --mode refresh  : todo = every listing in silver listings (re-parse all fields),
#                     run AFTER the daily DAG of --date has merged, then rerun merge for --date
# sleep SLEEPS[0] per request; each 429 -> write a part file, wait Retry-After,
# continue at the next level in SLEEPS; when SLEEPS runs out -> write a part file and stop.
# parse_detail mirrors the rules in crawl_detail_vuokraovi.main: keep them in sync.
SLEEPS = [2, 2.5, 3]   # seconds between requests, one level per 429
MAX_503 = 5            # consecutive 503s = soft block, stop instead of hammering
KINDS = ("details", "gone", "failed")


def parse_detail(item, html):
    """return (kind, payload): kind is 'details', 'gone' or 'failed'"""
    next_data = NEXT_DATA.search(html)
    if next_data is None:
        return "failed", "no __NEXT_DATA__"
    pp = json.loads(next_data.group(1))["props"]["pageProps"]
    data = pp.get("initialAnnouncementDetails")
    status_flag = (data or {}).get("status")
    if pp.get("statusCode") in (404, 410) or status_flag == "UNPUBLISHED":  # removed listing still answers HTTP 200
        return "gone", None
    if not data:
        return "failed", "no initialAnnouncementDetails"
    if status_flag != "PUBLISHED":
        return "failed", f"status {status_flag}"
    if data.get("rent") is None:
        return "failed", "published but no rent"
    p = data.get("property") or {}
    r = data.get("residenceDetailsDTO") or {}
    hc = p.get("housingCompany") or {}
    feats = set(r.get("generalDwellingFeatures") or [])
    hc_feats = set(hc.get("housingCompanyFeatures") or [])
    charges = p.get("periodicCharges") or []
    cost = {k: charge(charges, kinds) for k, kinds in CHARGE_KINDS.items()}
    out = {
        "listing_id":    item["listing_id"],
        "url":           item["url"],
        "price_eur":     round_half_up(data.get("rent")),
        "street_address": p.get("streetAddressFreeForm"),
        "postal_code":   (p.get("postCode") or {}).get("postCode"),
        "city":          (p.get("municipality") or {}).get("defaultName") or p.get("municipalityNameFreeForm"),
        "district":      (p.get("district") or {}).get("defaultName") or p.get("districtNameFreeForm"),
        "area_m2":       r.get("livingArea"),
        "rooms":         rooms_of(r),
        "floor":         (r.get("housingCompanyApartmentInformationDTO") or {}).get("floorLevel"),
        "floor_total":   hc.get("floorCount") or r.get("floorCount"),
        "condition":     (r.get("inspection") or {}).get("overallCondition"),
        "building_type": p.get("residentialPropertyType"),
        "year_built":    r.get("constructionFinishedYear"),
        "year_in_use":   hc.get("usageStartYear"),
        "housing_company": hc.get("name"),
        "has_balcony":   balcony_of(feats, p, r),
        "has_own_sauna": True if "OWN_SAUNA" in feats or r.get("saunaDescription")
                         else False if "HAS_NO_SAUNA" in feats else None,
        "has_shared_sauna": True if "SAUNA" in hc_feats or cost["sauna"][0] != "unknown" else None,
        "has_elevator":  True if "ELEVATOR" in hc_feats or "ELEVATOR" in feats else None,
        "has_washing_machine": washing_machine_of(r),
        "furnished":     True if "FURNITURED" in feats else None,
        "pets_allowed":  yes_no(data.get("petsAllowed")),
        "smoking_allowed": yes_no(data.get("smokingAllowed")),
        "kitchen_equipment":  r.get("kitchenDescription"),
        "bathroom_equipment": r.get("bathroomDescription"),
    }
    for k, (st, eur, unit) in cost.items():
        out[f"{k}_status"], out[f"{k}_eur"], out[f"{k}_unit"] = st, eur, unit
    return "details", out


def detail_dir(crawl_date):
    return f"{WEB}/detail/crawl_date={crawl_date}"


def parts_prefix(crawl_date, mode):
    return f"{detail_dir(crawl_date)}/{'parts' if mode == 'backfill' else 'refresh_parts'}/"


def read_json(key, default=None):
    try:
        return json.loads(boto3.client("s3").get_object(Bucket=BUCKET, Key=key)["Body"].read())
    except boto3.client("s3").exceptions.NoSuchKey:
        return default


def load_parts(crawl_date, mode):
    s3 = boto3.client("s3")
    keys = []
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=BUCKET, Prefix=parts_prefix(crawl_date, mode)):
        keys += [o["Key"] for o in page.get("Contents", [])]
    return [json.loads(s3.get_object(Bucket=BUCKET, Key=k)["Body"].read()) for k in sorted(keys)]


def load_todo(crawl_date, mode):
    if mode == "backfill":
        return load_changes(WEB, crawl_date)
    table = load_catalog("lakehouse").load_table(f"silver.{WEB}_listings")
    return table.scan(selected_fields=("listing_id", "url")).to_arrow().to_pylist()


def retry_after(res, default=1200):
    try:
        return int(res.headers.get("Retry-After"))
    except (TypeError, ValueError):
        return default


def combine(crawl_date, mode, todo_ids):
    parts = load_parts(crawl_date, mode)
    new = {kind: {x["listing_id"]: x for p in parts for x in p[kind]} for kind in KINDS}
    left = todo_ids - set(new["details"]) - set(new["gone"])
    if left:
        print(f"{len(left)} listings still not done (failed), rerun to retry")
    if mode == "refresh":
        # keep the daily files of this date, refresh results win on the same listing
        for kind in KINDS:
            old = read_json(f"{detail_dir(crawl_date)}/{kind}.json", [])
            put_json(BUCKET, f"{detail_dir(crawl_date)}/before_refresh/{kind}.json", old)
            merged = {x["listing_id"]: x for x in old}
            merged.update(new[kind])
            new[kind] = merged
        done = set(new["details"]) | set(new["gone"])
        new["failed"] = {k: v for k, v in new["failed"].items() if k not in done}
    for kind in KINDS:
        put_json(BUCKET, f"{detail_dir(crawl_date)}/{kind}.json", list(new[kind].values()))
    print(f"combined into {detail_dir(crawl_date)}/: "
          + ", ".join(f"{k}={len(new[k])}" for k in KINDS))


def main(crawl_date: str, mode: str):
    parts = load_parts(crawl_date, mode)
    done = {x["listing_id"] for p in parts for k in ("details", "gone") for x in p[k]}
    all_todo = load_todo(crawl_date, mode)
    todo = [x for x in all_todo if x["listing_id"] not in done]
    print(f"mode {mode}: already done {len(done)}, todo {len(todo)}", flush=True)
    batch = {kind: [] for kind in KINDS}
    n_part, hits_429 = len(parts), 0
    sleep_s = SLEEPS[0]
    streak_503 = 0

    def flush(reason):
        nonlocal batch, n_part
        if any(batch.values()):
            put_json(BUCKET, f"{parts_prefix(crawl_date, mode)}part_{n_part:05d}.json", batch)
            print(f"flush part {n_part} ({reason}): {len(batch['details'])} ok, "
                  f"{len(batch['gone'])} gone, {len(batch['failed'])} failed", flush=True)
            n_part += 1
            batch = {kind: [] for kind in KINDS}

    try:
        for i, item in enumerate(todo, 1):
            while True:
                try:
                    res = s.get(URL.format(listing_id=item["listing_id"]), timeout=30)
                except requests.RequestException as e:
                    res = None
                    batch["failed"].append({**item, "reason": f"network: {e}"})
                    result = "failed (network)"
                    break
                if res.status_code != 429:
                    break
                hits_429 += 1
                flush("429")
                if hits_429 >= len(SLEEPS):
                    raise Blocked(f"429 #{hits_429} at {item['listing_id']}, stop")
                wait = retry_after(res) + 60
                sleep_s = SLEEPS[hits_429]
                print(f"429 #{hits_429} at {item['listing_id']}, Retry-After {wait - 60}s, "
                      f"sleep {wait}s, then {sleep_s}s per request", flush=True)
                time.sleep(wait)
            if res is not None:
                if res.status_code == 403:
                    raise Blocked(f"HTTP 403 at {item['listing_id']}")
                streak_503 = streak_503 + 1 if res.status_code == 503 else 0
                if streak_503 >= MAX_503:
                    raise Blocked(f"{streak_503} consecutive 503 at {item['listing_id']}, stop")
                if res.status_code in (404, 410):
                    batch["gone"].append({"listing_id": item["listing_id"], "url": item["url"]})
                    result = "gone"
                elif res.status_code >= 400:
                    batch["failed"].append({**item, "reason": f"HTTP {res.status_code}"})
                    result = f"failed (HTTP {res.status_code})"
                else:
                    kind, payload = parse_detail(item, res.text)
                    if kind == "details":
                        batch["details"].append(payload)
                        result = "ok"
                    elif kind == "gone":
                        batch["gone"].append({"listing_id": item["listing_id"], "url": item["url"]})
                        result = "gone (unpublished)"
                    else:
                        batch["failed"].append({**item, "reason": payload})
                        result = f"failed ({payload})"
            print(f"{i}/{len(todo)} {item['listing_id']} {result} (sleep {sleep_s}s)", flush=True)
            time.sleep(sleep_s)
    finally:
        flush("end of run")

    combine(crawl_date, mode, {x["listing_id"] for x in all_todo})


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", required=True)
    ap.add_argument("--mode", choices=["backfill", "refresh"], default="backfill")
    a = ap.parse_args()
    main(a.date, a.mode)
