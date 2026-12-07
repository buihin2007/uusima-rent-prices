from spark.create_session import get_spark
spark = get_spark("bootstrap_vuokraovi")
spark.sql('DROP TABLE lakehouse.silver.vuokraovi_list_snapshot PURGE;')
spark.sql('DROP TABLE lakehouse.silver.vuokraovi_changes PURGE;')
spark.sql('DROP TABLE lakehouse.silver.vuokraovi_listings PURGE;')
spark.sql('CREATE NAMESPACE IF NOT EXISTS lakehouse.silver;')
spark.sql("""
create table if not exists silver.vuokraovi_list_snapshot (
listing_id STRING,
url STRING,
price_eur INT,
crawl_date DATE)
using iceberg
partitioned by (crawl_date)
tblproperties('format-version' = '2');""") #format ver2: merge-on-read
spark.sql("""
create table if not exists silver.vuokraovi_changes(
listing_id STRING,
url STRING,
change_type STRING, --new,changed, or gone
old_price_eur INT, --null if type new
new_price_eur INT, --null if type gone
crawl_date DATE
)
using iceberg
partitioned by (crawl_date)
tblproperties('format-version' ='2');""")
spark.sql("""
create table if not exists lakehouse.silver.vuokraovi_listings(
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
furnished             BOOLEAN,
pets_allowed          BOOLEAN,
smoking_allowed       BOOLEAN,
kitchen_equipment     STRING,
bathroom_equipment    STRING,
water_status          STRING,   
water_eur             DOUBLE,
water_unit            STRING,   
electricity_status    STRING,
electricity_eur       DOUBLE,
electricity_unit      STRING,
sauna_status          STRING,
sauna_eur             DOUBLE,
sauna_unit            STRING,
internet_status       STRING,
internet_eur          DOUBLE,
internet_unit         STRING,
parking_status        STRING,
parking_eur           DOUBLE,
parking_unit          STRING,
price_history         ARRAY<STRUCT<date: DATE, price: INT>>
)
using iceberg
tblproperties('format-version'='2');
""")
spark.stop()