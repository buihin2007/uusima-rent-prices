import requests
import time
from datetime import date
import re
import argparse
import json
from common.put_json_landing import put_json
from common.crawl_detail import run, Blocked
import random
import math

WEB = "sato"
BUCKET = "landing"
QS = re.compile(r"__QUERY_STATE__\s*=\s*(.*?)\s*;?\s*</script>", re.S)
BALCONY = {"YES": True, "GLAZED_BALCONY": True, "FRENCH_BALCONY": True,
           "TWO_BALCONIES": True, "NO": False}

def round_half_up(x):
    return None if x is None else math.floor(float(x) + 0.5)

def to_int(x):
    try:
        return int(str(x).split("/")[0])          
    except (TypeError, ValueError):
        return None

def apartment_of(html, listing_id):
    m = QS.search(html)
    if not m:
        return None
    qs = json.loads(re.sub(r"\bundefined\b", "null", m.group(1)))
    return next((q["state"]["data"] for q in qs.get("queries", [])
                 if (q.get("queryKey") or [None, None])[:2] == ["apartment", listing_id]), None)

def water_of(w):
    t, amt = w.get("type"), (w.get("amount") or {}).get("value")
    if t == "INCLUDED_IN_RENT":
        return "included", None, None
    if t == "USAGE":
        return "extra_usage", None, None
    if t == "PER_PERSON" and amt is not None:
        return "extra_fixed", amt, "per_person_month"
    return "unknown", None, None

def flag_cost(v):            # True -> included, False -> paid separately, None -> unknown
    if v is True:
        return "included", None, None
    if v is False:
        return "extra_usage", None, None
    return "unknown", None, None

def parse_detail(item, res):
    """return (kind, payload): kind is 'details', 'gone' or 'failed'"""
    data = apartment_of(res.text, item["listing_id"])
    if data is None:
        return "failed", "no apartment query"
    if data.get("status") != "SHOWN_AND_RENTABLE":
        return "failed", f"status {data.get('status')}"
    a, rest = data.get("apartment") or {}, data.get("realEstate") or {}
    if (a.get("state") or {}).get("status") == "ON_CONTRACT":     # rented, page still up
        return "gone", None
    price = ((a.get("rent") or {}).get("normal") or {}).get("value")
    if price is None:
        return "failed", "no rent"
    addr = (a.get("addresses") or [{}])[0]
    radr = (rest.get("addresses") or [{}])[0]
    floor = addr.get("floor") or {}
    flags, rflags = a.get("flags") or {}, rest.get("flags") or {}
    feats, rfeats = set(a.get("features") or []), set(rest.get("features") or [])
    smoke_free = rflags.get("smokeFree")
    out = {
        "listing_id":     item["listing_id"],
        "url":            item["url"],
        "price_eur":      round_half_up(price),
        "street_address": addr.get("streetAddress"),
        "postal_code":    radr.get("postCode"),
        "city":           (radr.get("municipality") or {}).get("name"),
        "district":       (radr.get("district") or {}).get("name"),
        "area_m2":        (a.get("livingArea") or {}).get("value"),
        "rooms":          (a.get("rooms") or {}).get("total"),
        "floor":          to_int(floor.get("number")),
        "floor_total":    floor.get("total"),
        "condition":      None,
        "building_type":  a.get("buildingType"),
        "year_built":     a.get("constructionYear"),
        "year_in_use":    None,
        "housing_company": rest.get("name"),
        "has_balcony":    BALCONY.get(flags.get("balcony")),
        "has_own_sauna":  None if not feats else "APARTMENT_SAUNA" in feats,
        "has_shared_sauna": True if "REAL_ESTATE_SAUNA" in rfeats else None,
        "has_elevator":   True if "ELEVATOR" in feats else None,
        "has_washing_machine": None,
        "furnished":      None,
        "pets_allowed":   rflags.get("petsAllowed"),
        "smoking_allowed": None if smoke_free is None else not smoke_free,
        "kitchen_equipment":  flags.get("kitchen"),
        "bathroom_equipment": None,
    }
    cost = {
        "water":       water_of(a.get("waterCharge") or {}),
        "electricity": flag_cost(flags.get("electricityIncludedInRent")),
        "sauna":       ("unknown", None, None),
        "internet":    flag_cost(((a.get("services") or {}).get("internet") or {}).get("includedInRent")),
        "parking":     ("unknown", None, None),
    }
    for k, (st, eur, unit) in cost.items():
        out[f"{k}_status"], out[f"{k}_eur"], out[f"{k}_unit"] = st, eur, unit
    return "details", out
s = requests.Session()
BASE_SLEEP = 0


def main(crawl_date: str):
    run(WEB, crawl_date, s, parse_detail, BASE_SLEEP)

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default=date.today().isoformat())
    args = ap.parse_args()
    main(args.date)

            

