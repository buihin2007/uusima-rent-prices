import argparse
import json
import math
import re
from datetime import date
import requests
from common.crawl_detail import run, Blocked

WEB = "inna"
BUCKET = "landing"
NEXT_DATA = re.compile(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', re.S)


def round_half_up(x):
    return None if x is None else math.floor(float(x) + 0.5)


def to_int(x):
    m = re.search(r"-?\d+", str(x or ""))
    return int(m.group()) if m else None


def to_float(x):
    try:
        return float(str(x).replace(",", ".").strip())
    except (TypeError, ValueError):
        return None


def text(x):
    x = (x or "").strip() if isinstance(x, str) else x
    return x or None


def flag_cost(v):            # True -> included, False -> paid separately, None -> unknown
    if v is True:
        return "included", None, None
    if v is False:
        return "extra_usage", None, None
    return "unknown", None, None


def water_of(hc):
    fee = to_float(hc.get("vesimaksu_kk_hlo"))
    if fee is not None:
        return ("included", None, None) if fee == 0 else ("extra_fixed", fee, "per_person_month")
    info = (hc.get("vesimaksu_lisatieto") or "").lower()
    if "kulutuksen mukaan" in info:
        return "extra_usage", None, None
    if "sisältyy" in info:
        return "included", None, None
    return "unknown", None, None


def smoking_of(a, hc):
    # page shows "Non-smoking" from the flags OR the text fields; no field ever says smoking is allowed
    text = f"{a.get('varustelut_lisatiedot') or ''} {hc.get('taloyhtio_lisatieto') or ''}".lower()
    if a.get("savuton") or hc.get("savuton_talo") or "savuton" in text:
        return False
    return None


def electricity_of(terms):
    t = (terms or "").lower()
    if re.search(r"sähkö\w* sisältyy|sisältyy\w*.{0,30}sähkö", t):
        return "included", None, None
    if "sähkösopimu" in t:                      # "Vuokralainen tekee oman sähkösopimuksen"
        return "extra_usage", None, None
    return "unknown", None, None


def parse_detail(item, res):
    """return (kind, payload): kind is 'details', 'gone' or 'failed'"""
    m = NEXT_DATA.search(res.text)
    if not m:
        raise ValueError("no __NEXT_DATA__")
    d = (json.loads(m.group(1))["props"]["pageProps"]).get("item")
    if not d:
        return "failed", "no item in pageProps"
    if d.get("julkaistu") is False:              # unpublished, page still answers 200
        return "gone", None
    if d.get("hintakk") is None:
        return "failed", "no rent"
    a = d.get("huoneisto") or {}                 # apartment
    hc = a.get("taloyhtio") or {}                # housing company / building
    out = {
        "listing_id":     item["listing_id"],
        "url":            item["url"],
        "price_eur":      round_half_up(d.get("hintakk")),
        "street_address": text(a.get("katuosoite")),
        "postal_code":    text(hc.get("postinumero")),
        "city":           text(hc.get("postitoimipaikka")),
        "district":       text(hc.get("kaupunginosa")),
        "area_m2":        to_float(a.get("pinta_ala_m2")),
        "rooms":          a.get("huoneiden_maara"),
        "floor":          to_int(a.get("kerros")),
        "floor_total":    a.get("kerroksia_rakennuksessa") or hc.get("kerrosten_lukumaara") or None,
        "condition":      text(a.get("huoneisto_kunto")),
        "building_type":  text(hc.get("talotyyppi")),
        "year_built":     hc.get("rakennusvuosi"),
        "year_in_use":    None,
        "housing_company": text(hc.get("nimi")),
        "has_balcony":    a.get("parveke"),
        "has_own_sauna":  a.get("sauna"),
        "has_shared_sauna": hc.get("sauna"),
        "has_elevator":   a.get("hissi"),
        "has_washing_machine": None,
        "furnished":      None,
        "pets_allowed":   a.get("lemmikit_sallittu"),
        "smoking_allowed": smoking_of(a, hc),
        "kitchen_equipment":  text(a.get("keittion_varustelu")),
        "bathroom_equipment": text(a.get("kylpyhuone_varustelu")),
    }
    cost = {
        "water":       water_of(hc),
        "electricity": electricity_of(d.get("muut_ehdot")),
        "sauna":       ("unknown", None, None),
        "internet":    flag_cost(hc.get("laajakaista_kuuluu_vuokraan")),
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
