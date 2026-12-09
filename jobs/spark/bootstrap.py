import argparse
from spark.create_session import get_spark
from common.sources import check_source

# create the 3 silver tables of one source (idempotent: IF NOT EXISTS)
#   python -m spark.bootstrap --source sato
#   python -m spark.bootstrap --source sato --drop    # DELETES the 3 tables and their data first
TABLES = ("list_snapshot", "changes", "listings")

DDL = {
    "list_snapshot": """
listing_id STRING,
url STRING,
price_eur INT,
crawl_date DATE)
using iceberg
partitioned by (crawl_date)
tblproperties('format-version' = '2')""",   # format v2: merge-on-read
    "changes": """
listing_id STRING,
url STRING,
change_type STRING,   -- new, changed or gone
old_price_eur INT,    -- null if new
new_price_eur INT,    -- null if gone
crawl_date DATE)
using iceberg
partitioned by (crawl_date)
tblproperties('format-version' = '2')""",
    "listings": """
listing_id STRING,
url STRING,
price_eur INT,
street_address STRING,
postal_code STRING,
city STRING,
district STRING,
area_m2 DOUBLE,
rooms INT,
floor INT,
floor_total INT,
condition STRING,
building_type STRING,
year_built INT,
year_in_use INT,
housing_company STRING,
has_balcony BOOLEAN,
has_own_sauna BOOLEAN,
has_shared_sauna BOOLEAN,
has_elevator BOOLEAN,
has_washing_machine BOOLEAN,
furnished BOOLEAN,
pets_allowed BOOLEAN,
smoking_allowed BOOLEAN,
kitchen_equipment STRING,
bathroom_equipment STRING,
water_status STRING,
water_eur DOUBLE,
water_unit STRING,
electricity_status STRING,
electricity_eur DOUBLE,
electricity_unit STRING,
sauna_status STRING,
sauna_eur DOUBLE,
sauna_unit STRING,
internet_status STRING,
internet_eur DOUBLE,
internet_unit STRING,
parking_status STRING,
parking_eur DOUBLE,
parking_unit STRING,
price_history ARRAY<STRUCT<date: DATE, price: INT>>)
using iceberg
tblproperties('format-version' = '2')""",
}


def main(source: str, drop: bool):
    spark = get_spark(f"bootstrap_{source}")
    try:
        spark.sql("CREATE NAMESPACE IF NOT EXISTS lakehouse.silver")
        for t in TABLES:
            name = f"lakehouse.silver.{source}_{t}"
            if drop:
                spark.sql(f"DROP TABLE IF EXISTS {name} PURGE")
                print(f"dropped {name}")
            spark.sql(f"CREATE TABLE IF NOT EXISTS {name} ({DDL[t]}")
            print(f"ok {name}")
    finally:
        spark.stop()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", required=True, type=check_source)
    ap.add_argument("--drop", action="store_true", help="drop the 3 tables (and their data) before creating")
    a = ap.parse_args()
    main(a.source, a.drop)
