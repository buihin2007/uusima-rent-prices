import argparse
import json
import math
import re
from datetime import date
import requests
from common.crawl_detail import run, Blocked

WEB = "lumo"
BUCKET = "landing"
STATE = re.compile(r"window\.initialReduxState\s*=\s*")
WATER = {"InhabitantCount": "per_person_month"}      # waterBilling value -> unit of waterFees


def round_half_up(x):
    return None if x is None else math.floor(float(x) + 0.5)


def first_year(text):
    m = re.search(r"\b(1[89]\d\d|20\d\d)\b", text or "")    # "1956, renovated 2005" -> 1956
    return int(m.group(1)) if m else None


def current(feature):
    return ((feature or {}).get("currentValue") or {}).get("value")


def flag_cost(v):            # True -> included, False -> paid separately, None -> unknown
    if v is True:
        return "included", None, None
    if v is False:
        return "extra_usage", None, None
    return "unknown", None, None


def water_of(a, be):
    billing = current(a.get("waterBilling"))
    fee = current(be.get("waterFees"))
    if billing in WATER and fee is not None:
        return "extra_fixed", fee, WATER[billing]
    if billing and "consumption" in billing.lower():
        return "extra_usage", None, None
    return "unknown", None, None


def parse_detail(item, res):
    """return (kind, payload): kind is 'details', 'gone' or 'failed'"""
    m = STATE.search(res.text)
    if not m:
        raise ValueError("no initialReduxState")
    state, _ = json.JSONDecoder().raw_decode(res.text[m.end():])
    page = state.get("apartmentPage") or {}
    a = page.get("apartment")
    if not a:
        return "failed", f"no apartment ({(page.get('apartmentState') or {}).get('result')})"
    if a.get("state") == "Unavailable":                 # rented / removed, page still answers 200
        return "gone", None
    if a.get("state") != "Available":
        return "failed", f"state {a.get('state')}"
    if a.get("rent") is None:
        return "failed", "no rent"
    be = a.get("businessEntity") or {}
    loc = (state.get("locationData") or {}).get("locationData") or {}
    sub = next((x for x in loc.get("municipalitySubAreas", []) if x["id"] == a.get("municipalitySubAreaId")), {})
    bld = next((x for x in loc.get("businessEntities", []) if x["id"] == a.get("businessEntityId")), {})
    feats = {current(f) for f in a.get("scheduledFeatures") or []}
    benefits = {b.get("technicalName") for b in a.get("benefits") or []}
    non_smoking = "NonSmoking" in feats or a.get("nonSmokingBuilding") or be.get("isNonSmoking")
    out = {
        "listing_id":     item["listing_id"],
        "url":            item["url"],
        "price_eur":      round_half_up(a.get("rent")),
        "street_address": a.get("streetAddress"),
        "postal_code":    a.get("zipCode"),
        "city":           a.get("municipalityName"),
        "district":       sub.get("name"),
        "area_m2":        a.get("areaInSqm"),
        "rooms":          a.get("roomCount"),
        "floor":          a.get("floor"),
        "floor_total":    a.get("buildingFloorCount"),
        "condition":      None,
        "building_type":  a.get("buildingType") or be.get("buildingType"),
        "year_built":     first_year(be.get("constructionYear")),
        "year_in_use":    None,
        "housing_company": bld.get("name"),
        "has_balcony":    a.get("balcony"),
        "has_own_sauna":  a.get("sauna"),
        "has_shared_sauna": a.get("sharedSauna"),
        "has_elevator":   a.get("elevator"),
        "has_washing_machine": None,
        "furnished":      None,
        "pets_allowed":   True if "PetsWelcome" in benefits else None,
        "smoking_allowed": False if non_smoking else None,
        "kitchen_equipment":  None,
        "bathroom_equipment": None,
    }
    broadband = be.get("broadband") or {}
    internet = broadband.get("includedInRent")
    if internet is None and any((b or "").startswith("Broadband") for b in benefits):
        internet = True                                   # broadband listed as a resident benefit
    cost = {
        "water":       water_of(a, be),
        "electricity": flag_cost(a.get("electricityIncludedInRent")),
        "sauna":       ("unknown", None, None),
        "internet":    flag_cost(internet),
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
