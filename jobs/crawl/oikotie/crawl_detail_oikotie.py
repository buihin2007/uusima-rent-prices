import json, re, math, time, random, os
from datetime import date
import argparse
import requests
from bs4 import BeautifulSoup
from pyiceberg.catalog import load_catalog
from common.put_json_landing import put_json

YES = {"kyllä": True, "ei": False}
CITIES = {"helsinki": "Helsinki", "espoo": "Espoo", "vantaa": "Vantaa"}
FREE_TEXT = ["Muut kustannukset", "Lisätiedot", "Muut ehdot", "Vuokrauksen erityisehdot"]
COSTS = {  # khoản: (nhãn chính, từ khoá trong văn bản tự do, € tối thiểu, € tối đa)
    "water":       (["Vesimaksu", "Vesimaksun lisätiedot"], ["vesi", "vede", "water"], 5, 150),
    "electricity": (["Sähkömaksu", "Keskimääräinen sähkönkulutus"], ["sähkö", "electric"], 5, 200),
    "sauna":       (["Saunamaksu"], ["sauna"], 1, 100),
    "internet":    (["Kiinteistön laajakaistayhteys", "Tietoliikennepalvelut"], ["laajakaista", "internet", "netti"], 1, 100),
    "parking":     (["Autopaikan kustannukset", "Pysäköintimaksu"], ["autopaik", "pysäköinti", "autohalli", "parking"], 5, 300),
}
M2_RANGE = (0.05, 1)                                   
PERIOD = ["kk", "kuuk", "month", "hlö", "henk", "kerta", "vuosi", "year"]
EUR = r"(\d{1,3}(?:[ \xa0]\d{3})+(?:[.,]\d+)?|\d+(?:[.,]\d+)?)"  
MAX_YEAR = date.today().year + 2


def to_int(t):
    m = re.search(r"\d+", t or "")
    return int(m.group()) if m else None


def to_eur(t):
    """'1 029 € / kk' -> 1029.0 ; '772,41 € / kk' -> 772.41"""
    m = re.search(EUR, (t or "").replace("\xa0", " "))
    return float(m.group(1).replace(" ", "").replace(",", ".")) if m else None


def classify(t, need_period=False):
    """văn bản về 1 khoản phí -> (status, eur, unit), không chắc -> None"""
    t = t.lower().replace("\xa0", " ")
    num = lambda s: float(s.replace(" ", "").replace(",", "."))

    m2 = re.search(EUR + r"\s*(?:€|e\b|eur)\s*/\s*(?:m2|m²)", t)  
    if m2:
        return "extra_fixed", num(m2.group(1)), "per_m2_month"
    if "neliö" in t or re.search(r"/\s*m2|/\s*m²", t):
        return None

    m = re.search(EUR + r"\s*(?:€|e\b|eur)", t)
    if any(k in t for k in ["sisältyy", "sis.", "kuuluu vuokra", "maksuton", "ilmai", "included"]):
        if m and num(m.group(1)) > 0:
            return None                                
        return "included", None, None
    if m and need_period and not any(p in t for p in PERIOD):
        m = None                                     

    if re.search(r"hlö|hkö|henk|asuka|person|/pers", t): unit = "per_person_month"
    elif "kerta" in t and "kk" not in t:                unit = "per_use"
    else:                                               unit = "per_month"

    if m:
        eur = num(m.group(1))
        return ("included", None, None) if eur == 0 else ("extra_fixed", eur, unit)
    if any(k in t for k in ["kulutuksen mukaan", "kulutukseen perustuv", "kulutuksen perusteella",
                            "sopimu", "toteutuneen", "ennakko"]):
        return "extra_usage", None, None
    if "hinnaston" in t:
        return "extra_fixed", None, None
    return None


def cost(tbl, primary, keywords, lo, hi, free_text):
    r = None
    joined = " ".join(tbl[l] for l in primary if l in tbl)      
    if joined:
        r = classify(joined)
    if r is None:
        for part in re.split(r"[.,;](?=\s|$)|\n", free_text):     
            if any(k in part.lower() for k in keywords) and (r := classify(part, need_period=True)):
                break
    if r is None:
        return "unknown", None, None
    lo_, hi_ = M2_RANGE if r[2] == "per_m2_month" else (lo, hi)
    if r[1] is not None and not lo_ <= r[1] <= hi_:               
        return "unknown", None, None
    return r


def parse(soup, url, listing_id):
    ld = None
    for sc in soup.find_all("script", type="application/ld+json"):
        if not sc.string:
            continue
        data = json.loads(sc.string)
        if isinstance(data, dict) and "Apartment" in str(data.get("@type")):
            ld = data; break
    if ld is None:
        raise ValueError("no Apartment ld+json")
    addr = ld.get("address") or {}

    tbl = {}                                                     
    for row in soup.select(".info-table__row"):
        k, v = row.select_one(".info-table__title"), row.select_one(".info-table__value")
        if k and v:
            tbl[k.get_text(" ", strip=True)] = v.get_text(" ", strip=True).replace("\xa0", " ")
    grid = {}                                                       
    for it in soup.select(".details-grid__item"):
        for k, v in zip(it.select(".details-grid__item-title"), it.select(".details-grid__item-value")):
            grid[k.get_text(" ", strip=True)] = v.get_text(" ", strip=True).replace("\xa0", " ")
    get = tbl.get
    yes = lambda k: YES.get((get(k) or "").lower())
    free_text = "\n".join(get(k) or "" for k in FREE_TEXT)
    low = free_text.lower()

    slug = url.rstrip("/").split("/")[-2].lower()
    region = (addr.get("addressRegion") or "").lower()
    city = (CITIES.get(slug)
            or CITIES.get((grid.get("Kaupunki") or "").strip().lower())
            or next((v for k, v in CITIES.items() if k in region), None))

    postal = addr.get("postalCode")                               
    postal = postal if re.fullmatch(r"0[0-2]\d{3}", postal or "") else None

    district = re.sub(r"\(.*?\)", "", (get("Kaupunginosa") or "").split("/")[0]).strip()
    district = district.title() if district and not re.search(r"\d", district) else None

    rent = (ld.get("offers") or {}).get("price") or to_eur(get("Vuokra/kk")) or to_eur(grid.get("Vuokra/kk"))
    price_eur = math.floor(float(rent) + 0.5) if rent else None   

    area = (ld.get("floorSize") or {}).get("value")
    area = float(area) if area and area > 0 else None

    floors = re.findall(r"\d+", get("Kerros") or "")
    floor = int(floors[0]) if floors else None
    floor_total = int(floors[1]) if len(floors) > 1 else to_int(get("Kerroksia"))
    if floor is not None and floor_total is not None and floor > floor_total:
        floor = None

    year_built = to_int(get("Rakennusvuosi"))
    if year_built is not None and not 1800 <= year_built <= MAX_YEAR:
        year_built = None
    year_in_use = to_int(get("Rakennuksen käyttöönottovuosi"))
    if year_in_use is not None and not 1800 <= year_in_use <= MAX_YEAR:
        year_in_use = None

    equip = f'{get("Kylpyhuoneen varusteet") or ""} {get("Keittiön varusteet") or ""}'.lower()
    if re.search(r"pesukone\s*liitä|pesukoneen liitä", equip):  washing = False
    elif re.search(r"(?<!astian)pesukone", equip):              washing = True
    else:                                                       washing = None

    if re.search(r"tupakointi (on )?kielletty|tupakointi sallittu: ?ei|ei tupakoida|savuton"
                 r"|sallittu (vain )?(huoneiston )?(parvekkeella|ulkona)", low):                   smoking = False
    elif re.search(r"tupakointi (on )?sallittu(?!: ?ei)", low):                                    smoking = True
    else:                                                                                          smoking = None

    rooms = ld.get("numberOfRooms") or None                        
    if not rooms:
        m = re.match(r"\s*(\d+)\s*h", get("Huoneiston kokoonpano") or "")
        rooms = int(m.group(1)) if m else None

    pets = yes("Lemmikkieläimet sallittu")
    if pets is None and re.search(r"lemmik\w* (on )?sallittu", low):
        pets = True

    out = {
        "listing_id":     listing_id,
        "url":            url,
        "price_eur":      price_eur,
        "street_address": (get("Sijainti") or "").split(",")[0].strip() or None,
        "postal_code":    postal,
        "city":           city,
        "district":       district,
        "area_m2":        area,
        "rooms":          rooms,
        "floor":          floor,
        "floor_total":    floor_total,
        "condition":      get("Kunto"),
        "has_balcony":    yes("Parveke"),
        "has_own_sauna":  yes("Asunnossa sauna"),
        "furnished":      yes("Vuokrataan kalustettuna"),
        "has_washing_machine": washing,
        "pets_allowed":   pets,
        "smoking_allowed": smoking,
        "kitchen_equipment":  get("Keittiön varusteet"),
        "bathroom_equipment": get("Kylpyhuoneen varusteet"),
    }
    for name, (primary, keywords, lo, hi) in COSTS.items():
        out[f"{name}_status"], out[f"{name}_eur"], out[f"{name}_unit"] = cost(tbl, primary, keywords, lo, hi, free_text)
    out.update({
        "building_type":    get("Rakennuksen tyyppi"),
        "year_built":       year_built,
        "year_in_use":      year_in_use,
        "has_elevator":     yes("Hissi"),
        "has_shared_sauna": yes("Taloyhtiössä on sauna"),
        "housing_company":  get("Taloyhtiön nimi"),
    })
    return out
s= requests.Session()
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
        if res is None:
            print(f"no response, try {i+1}")
            time.sleep(wait)
            continue
        if res.status_code in (403, 429):
            raise Blocked(f"HTTP {res.status_code} at {url}")
        if res.status_code in (404,410):
            return "gone", res
        if res.status_code in (500, 502, 503, 504):
            print(f" server error, {i+1} tries, wait {wait} seconds before fetching again.")
            time.sleep(wait)
            continue
        if res.status_code >= 400:
            return "failed", res
        return "ok", res
    return "failed", None

def main(crawl_date: str):
    load_changes = load_catalog("lakehouse").load_table("silver.oikotie_changes")
    listings = load_changes.scan(row_filter=f"crawl_date = '{crawl_date}'",selected_fields=("listing_id", "url", "change_type")).to_arrow().to_pylist()
    full_field_listing = {}
    gone, failed = [], []
    for item in listings:
        status, res = fetch(item["url"])
        time.sleep(random.uniform(0.5,1))
        if status == "gone":
            gone.append(item)
            print(f"page of {item['listing_id']} gone")
            continue
        if status == "failed":
            failed.append({"listing_id": item["listing_id"], "url": item["url"],
               "reason": f"HTTP {res.status_code}" if res is not None else "network/5xx after retries"})
            print(f"fail to fetch {item['listing_id']}")
            continue

        soup = BeautifulSoup(res.text, "html.parser")

        if soup.select_one(".listing-inactive") or item["listing_id"] not in res.url:
            gone.append(item)
            print(f"{item['listing_id']} expired")
            continue

        try:
            full_field_listing[item["listing_id"]] = parse(soup, item["url"], item["listing_id"])
        except Exception as e:                        
            print(f"parse error {item['listing_id']}: {e}")
            put_json("landing", f"oikotie/parse_error_html/crawl_date={crawl_date}/{item['listing_id']}.html", res.text)
            continue
        print(f"ok {item['listing_id']} ({len(full_field_listing)})")
        
    put_json("landing", f"oikotie/detail/crawl_date={crawl_date}/details.json", list(full_field_listing.values()))
    put_json("landing", f"oikotie/detail/crawl_date={crawl_date}/gone.json", gone)
    put_json("landing", f"oikotie/detail/crawl_date={crawl_date}/failed.json", failed)
    print(f"ok={len(full_field_listing)} gone={len(gone)} failed={len(failed)}")

if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--date", required=True) # --date yyyy-mm-dd
    main(p.parse_args().date)

    
 
        
