import datetime
from airflow.sdk import dag, task

@dag(
    dag_id="listings_oikotie",
    schedule="0 2 * * *", #2:00 UTC daily
    start_date=datetime(2026,12,1),
    max_active_tasks=1,
    catchup=False,
    tags=["oikotie","daily"]
)
def run_pipeline():
    
