
from datetime import timedelta, datetime
from airflow.sdk import dag, task

workdir = "/opt/airflow/jobs"
@dag(
    dag_id="listings_oikotie",
    schedule="0 2 * * *", #2:00 UTC daily
    start_date=datetime(2026,12,1),
    catchup=False,
    tags=["oikotie","daily"]
)
def run_pipeline():
    @task.bash(
        task_id="crawl_list",
        pool="chromium",
        cwd = workdir,
        execution_timeout =timedelta(minutes=60)
    )
    def crawl_list():
        return "python -m crawl.oikotie.crawl_list_oikotie --date {{ ds }}"
    @task.bash(
        task_id="load_snapshot",
        pool="spark",
        cwd=workdir,
        execution_timeout=timedelta(minutes=15),
        trigger_rule="all_success"
    )
    def load_snapshot():
        return "python -m spark.load_snapshot --source oikotie --date {{ds}}"
    @task.bash(
        task_id="diff",
        pool="spark",
        cwd=workdir,
        execution_timeout=timedelta(minutes=15),
        trigger_rule="all_success"
    )
    def diff():
        return "python -m spark.diff --source oikotie --date {{ds}}"
    @task.bash(
        task_id="crawl_detail",
        pool="spark",
        cwd=workdir,
        execution_timeout=timedelta(hours=3),
        trigger_rule="all_success"
    )
    def crawl_detail():
        return "python -m crawl.oikotie.crawl_detail_oikotie --date {{ds}}"
    @task.bash(
        task_id="merge",
        pool="spark",
        cwd=workdir,
        execution_timeout=timedelta(minutes=15),
        trigger_rule="all_success"
    )
    def merge():
        return "python -m spark.merge --source oikotie --date {{ds}}"
    crawl_list()>>load_snapshot()>>diff()>>crawl_detail()>>merge()
run_pipeline()
