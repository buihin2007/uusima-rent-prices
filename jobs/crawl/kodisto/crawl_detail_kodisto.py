import argparse
import json
import re
from datetime import date
import requests
from common.crawl_detail import run, Blocked

WEB = "kodisto"
BUCKET = "landing"
NEXT_DATA = re.compile(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', re.S)


def round_half_up(x):
    return None if x is None else int(float(x) + 0.5)


def to_int(x):
    m = re.search(r"-?\d+", str(x or ""))
    return int(m.group()) if m else None


def text(x):
    x = x.strip() if isinstance(x, str) else x
    return x or None


def first_set(*vals):
    return next((v for v in vals if v is not None), None)


def balcony_of(a):
    if a.get("has_balcony") or a.get("has_french_balcony"):      # french balcony counts as balcony
        return True
    return a.get("has_balcony")


def water_of(a):
    fee, kind = a.get("water_fee"), a.get("water_fee_type")
    if fee is None:
        if re.search(r"ei erillistä vesimaks|no separate water", (a.get("description") or "").lower()):
            return "included", None, None        # "no separate water fee"
        return "unknown", None, None
    if float(fee) == 0:
        return "included", None, None
    unit = {"per_person_per_month": "per_person_month", "per_month": "per_month"}.get(kind)
    return "extra_fixed", float(fee), unit


ROOM_WORDS = {"yksiö": 1, "kaksio": 2, "kolmio": 3, "neliö": 4}


def electricity_of(desc, rooms):
    t = (desc or "").lower()
    if "sähkösopimu" in t or "electricity contract" in t:   # tenant makes own electricity contract
        return "extra_usage", None, None
    if "huoneistokohtainen sähkömaksu" in t:     # fixed fee to landlord by apartment size, e.g. "kaksioissa 40 €/kk"
        fees = {ROOM_WORDS[w]: float(eur) for w, eur in
                re.findall(r"(yksiö|kaksio|kolmio|neliö)\w*\s+(?:on\s+)?(\d+(?:[.,]\d+)?)\s*€", t.replace(",", "."))}
        eur = fees.get(rooms)
        return "extra_fixed", eur, "per_month" if eur is not None else None
    if re.search(r"sähkö\w* sisältyy|sisältyy[^.\n]{0,30}sähkö|electricity (is )?included", t):
        return "included", None, None
    return "unknown", None, None


def internet_of(desc):
    t = (desc or "").lower()
    net = r"(internet|laajakaista|nettiyhteys|tietoliikenne)"
    if re.search(rf"(sisälty\w*|includes?|included)[^.\n]{{0,40}}{net}|{net}[^.\n]{{0,40}}(sisälty|included)", t):
        return "included", None, None
    if re.search(rf"•\s*\d+\s*m\S*\s+[\w-]*{net}", t):   # perks bullet list: "• 50m internetyhteys"
        return "included", None, None
    return "unknown", None, None


def smoking_of(a, b):
    if a.get("is_smoking_allowed") is not None:
        return a["is_smoking_allowed"]
    return False if b.get("extensive_smoking_ban") else None


def parse_detail(item, res):
    """return (kind, payload): kind is 'details', 'gone' or 'failed'"""
    m = NEXT_DATA.search(res.text)
    if not m:
        raise ValueError("no __NEXT_DATA__")
    pp = json.loads(m.group(1))["props"]["pageProps"]
    if pp.get("apartmentNotFound"):              # removed listing (site also answers 404)
        return "gone", None
    a = pp.get("initialApartment") or {}
    b = pp.get("initialBuilding") or {}
    if not a:
        return "failed", "no initialApartment"
    if a.get("rent") is None:
        return "failed", "no rent"
    desc = a.get("description")
    out = {
        "listing_id":     item["listing_id"],
        "url":            item["url"],
        "price_eur":      round_half_up(a.get("rent")),
        "street_address": text(a.get("street_address")),
        "postal_code":    text(a.get("postcode")),
        "city":           text(a.get("city")),
        "district":       text(a.get("district")),
        "area_m2":        a.get("size"),
        "rooms":          to_int(a.get("rooms")),
        "floor":          to_int(a.get("floor")) or None,       # 0 = multi-storey apartment
        "floor_total":    to_int(a.get("floors")) or to_int(b.get("floors")) or None,
        "condition":      text(a.get("condition")),
        "building_type":  text(first_set(a.get("housing_type"), b.get("housing_type"))),
        "year_built":     to_int(b.get("construction_year")),
        "year_in_use":    None,
        "housing_company": text(b.get("name")),
        "has_balcony":    balcony_of(a),
        "has_own_sauna":  a.get("has_sauna"),
        "has_shared_sauna": b.get("has_common_sauna"),
        "has_elevator":   first_set(a.get("has_elevator"), b.get("has_elevator")),
        "has_washing_machine": None,
        "furnished":      None,
        "pets_allowed":   a.get("is_pets_allowed"),
        "smoking_allowed": smoking_of(a, b),
        "kitchen_equipment":  text(a.get("kitchen_type")),
        "bathroom_equipment": None,
    }
    cost = {
        "water":       water_of(a),
        "electricity": electricity_of(desc, to_int(a.get("rooms"))),
        "sauna":       ("unknown", None, None),
        "internet":    internet_of(desc),
        "parking":     ("unknown", None, None),
    }
    for k, (st, eur, unit) in cost.items():
        out[f"{k}_status"], out[f"{k}_eur"], out[f"{k}_unit"] = st, eur, unit
    return "details", out


s = requests.Session()
BASE_SLEEP = 0


def main(crawl_date: str):
    # stored url has no trailing slash (ends with listing_id); fetch with the slash to skip the redirect
    run(WEB, crawl_date, s, parse_detail, BASE_SLEEP, url_of=lambda item: item["url"] + "/")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default=date.today().isoformat())
    args = ap.parse_args()
    main(args.date)
