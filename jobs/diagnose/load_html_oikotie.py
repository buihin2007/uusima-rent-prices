# jobs/tools/fetch_risky_html.py
import random, re, time, pathlib, requests
from pyiceberg.catalog import load_catalog

OUT = pathlib.Path("/opt/airflow/jobs/diagnose/diagnose_html")      # trên máy: jobs/diagnose_html
PREFIX = {"Helsinki": "00", "Vantaa": "01", "Espoo": "02"}

rows = load_catalog("lakehouse").load_table("silver.oikotie_listings").scan().to_arrow().to_pylist()

GROUPS = {   # nhóm nhỏ trước để có kết quả sớm
    "smoking_true":      lambda r: r["smoking_allowed"] is True,
    "floor_0":           lambda r: r["floor"] == 0,
    "postal_city":       lambda r: r["postal_code"] and r["city"] and not r["postal_code"].startswith(PREFIX[r["city"]]),
    "street_no_number":  lambda r: r["street_address"] and not re.search(r"\d", r["street_address"]),
    "area_small":        lambda r: r["area_m2"] and r["rooms"] and r["area_m2"] / r["rooms"] < 8,
    "rooms_0":           lambda r: r["rooms"] == 0,
    "price_outlier":     lambda r: r["area_m2"] and not 5 <= r["price_eur"] / r["area_m2"] <= 60,
    "water_per_month":   lambda r: r["water_unit"] == "per_month",
}

todo = [(name, r) for name, cond in GROUPS.items() for r in rows if cond(r)]
print(f"{len(todo)} entries")

with requests.Session() as s:
    for name, r in todo:
        lid = r["listing_id"]
        path = OUT / name / f"{lid}.html"
        if path.exists() or any(OUT.glob(f"*/{lid}.html")):      # đã tải (ở nhóm này hoặc nhóm khác)
            continue
        res = s.get(r["url"], timeout=30)
        if res.status_code in (403, 429):
            print(f"blocked at {lid}, stop. Chạy lại sau vài giờ để tiếp tục.")
            break
        if res.ok:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(res.text, encoding="utf-8")
        print(res.status_code, name, lid)
        time.sleep(random.uniform(0.5,1))