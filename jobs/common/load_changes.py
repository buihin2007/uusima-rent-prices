from pyiceberg.catalog import load_catalog

def load_changes(source:str, crawl_date:str):
    return load_catalog("lakehouse").load_table(f"silver.{source}_changes").scan(row_filter=f"crawl_date = '{crawl_date}'",selected_fields=("listing_id", "url", "change_type")).to_arrow().to_pylist()