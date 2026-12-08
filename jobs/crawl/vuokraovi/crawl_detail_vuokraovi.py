import requests
import time
from datetime import date
import re
import argparse
import json
from common.put_json_landing import put_json
from common.load_changes import load_changes
import random
import math

WEB = "vuokraovi"
BUCKET = "landing"
URL = "https://www.vuokraovi.com/kohde/{listing_id}"
NEXT_DATA = re.compile(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', re.S) #where the data needed lives
ROOMS = {"ONE_ROOM": 1, "TWO_ROOMS": 2, "THREE_ROOMS": 3, "FOUR_ROOMS": 4,
         "FIVE_ROOMS": 5, "MORE_THAN_FIVE_ROOMS": 6}
UNIT = {"MONTH": "per_month", "MONTH_PER_PERSON": "per_person_month"}
CHARGE_KINDS = {
    "water":       {"WATER"},
    "electricity": {"ELECTRICITY"},                    # chưa gặp trong mẫu, đoán tên
    "sauna":       {"SAUNA"},
    "internet":    {"TELECOM_CONNECTION_CHARGE"},
    "parking":     {"CAR_STORAGE", "OUTDOOR_PARKING_SPACE_CHARGE",
                    "SPACE_IN_CARPORT_WITH_ELECTRICAL_PLUG_CHARGE"},
}

def round_half_up(x):
    return None if x is None else math.floor(float(x) + 0.5)

def yes_no(v, yes="ALLOWED", no="NOT_ALLOWED"):
    return True if v == yes else False if v == no else None

def charge(charges, kinds):
    c = next((c for c in charges if c.get("periodicCharge") in kinds), None)
    if c is None:
        return "unknown", None, None
    if c.get("includedInOverallCost"):
        return "included", None, None
    unit = UNIT.get(c.get("chargePeriod"), (c.get("chargePeriod") or "").lower() or None)
    if c.get("basedOnConsumption"):
        return "extra_usage", c.get("price"), unit
    if c.get("price") is not None:
        return "extra_fixed", c.get("price"), unit
    return "unknown", None, None

def rooms_of(r):
    n = ROOMS.get(r.get("roomCount"))
    if n is None:                                          
        m = re.match(r"\s*(\d+)\s*h", r.get("roomStructure") or "", re.I)
        n = int(m.group(1)) if m else None
    return n

def balcony_of(feats, p, r):
    if "BALCONY" in feats or r.get("balconyDescription"):
        return True
    desc = (p.get("description") or "").lower()
    if re.search(r"ei parveke", desc):
        return False
    if "parveke" in desc:                                   
        return True
    return None

def washing_machine_of(r):
    text = " ".join(str(v) for k, v in r.items() if k.endswith("Description") and v).lower()
    if re.search(r"pesukone(?!\s*liitäntä|\s*paikka)", text):  # có máy, không chỉ có chỗ cắm
        return True
    return None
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
        if res.status_code in (404,410):
            return "gone", res
        if res.status_code >=400:
            return "failed", res
        return "ok", res
    return "failed", None
def main(crawl_date:str):
    listings = load_changes(WEB,crawl_date)
    full_field_listing, gone, failed ={}, {}, {}
    for item in listings:
        status, res = fetch(URL.format(listing_id = item["listing_id"]))
        time.sleep(random.uniform(0.5,1))
        if status == "gone":
            gone[item["listing_id"]]={"listing_id": item["listing_id"], "url": item["url"]}
            print(f"page of {item['listing_id']} gone")
            continue
        if status == "failed":
            failed[item["listing_id"]]={"listing_id": item["listing_id"], "url": item["url"],
               "reason": f"HTTP {res.status_code}" if res is not None else "network/5xx after retries"}
            print(f"fail to fetch {item['listing_id']}")
            continue
        next_data = NEXT_DATA.search(res.text)
        if next_data is None:
            print(f"no data in {item['listing_id']}")
            continue
        data=json.loads(next_data.group(1))["props"]["pageProps"].get("initialAnnouncementDetails")
        if not data:
            put_json(BUCKET, f"{WEB}/parse_error_html/crawl_date={crawl_date}/{item['listing_id']}.html", res.text)
            print(f"fail to parse {item['listing_id']}")
            continue
        p = data.get("property") or {}
        r = data.get("residenceDetailsDTO") or {}
        feats = set(r.get("generalDwellingFeatures") or [])
        charges = p.get("periodicCharges") or []
        cost = {k: charge(charges, kinds) for k, kinds in CHARGE_KINDS.items()}

        out = {
            "listing_id":    item["listing_id"],
            "url":           item["url"],
            "price_eur":     round_half_up(data.get("rent")),
            "street_address": p.get("streetAddressFreeForm"),
            "postal_code":   (p.get("postCode") or {}).get("postCode") or p.get("postCodeFreeForm"),
            "city":          (p.get("municipality") or {}).get("defaultName") or p.get("municipalityNameFreeForm"),
            "district":      (p.get("district") or {}).get("defaultName") or p.get("districtNameFreeForm"),
            "area_m2":       r.get("livingArea"),
            "rooms":         ROOMS.get(r.get("roomCount")),
            "floor":         (r.get("housingCompanyApartmentInformationDTO") or {}).get("floorLevel"),
            "floor_total":   (p.get("housingCompany") or {}).get("floorCount") or r.get("floorCount"),
            "condition":     (r.get("inspection") or {}).get("overallCondition"),
            "building_type": p.get("residentialPropertyType"),
            "year_built":    r.get("constructionFinishedYear"),
            "year_in_use":   None,
            "housing_company": None,
            "has_balcony":   True if "BALCONY" in feats else None,
            "has_own_sauna": True if "OWN_SAUNA" in feats else False if "HAS_NO_SAUNA" in feats else None,
            "has_shared_sauna": True if cost["sauna"][0] != "unknown" else None,
            "has_elevator":  True if "ELEVATOR" in feats else None,
            "has_washing_machine": None,
            "furnished":     True if "FURNITURED" in feats else None,
            "pets_allowed":  yes_no(data.get("petsAllowed")),
            "smoking_allowed": yes_no(data.get("smokingAllowed")),
            "kitchen_equipment":  r.get("kitchenDescription"),
            "bathroom_equipment": r.get("bathroomDescription"),
        }
        for k, (status, eur, unit) in cost.items():
            out[f"{k}_status"], out[f"{k}_eur"], out[f"{k}_unit"] = status, eur, unit
        full_field_listing[out["listing_id"]]=out
        print(f"obtained {out['listing_id']}, total: {len(full_field_listing)}")
    put_json(BUCKET, f"{WEB}/detail/crawl_date={crawl_date}/details.json", list(full_field_listing.values()))
    put_json(BUCKET, f"{WEB}/detail/crawl_date={crawl_date}/gone.json", list(gone.values()))
    put_json(BUCKET, f"{WEB}/detail/crawl_date={crawl_date}/failed.json", list(failed.values()))
    print(f"ok={len(full_field_listing)} gone={len(gone)} failed={len(failed)}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default=date.today().isoformat())
    args = ap.parse_args()
    main(args.date)

            

