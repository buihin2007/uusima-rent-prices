
from datetime import timedelta, datetime
from airflow.sdk import dag, task

workdir = "/opt/airflow/jobs"
WEB = "vuokraovi"
@dag(
    dag_id=F"listings_{WEB}",
    schedule="0 2 * * *", #2:00 UTC daily
    start_date=datetime(2026,12,1),
    catchup=False,
    tags=[WEB,"daily"]
)
def run_pipeline():
    @task.bash(
        task_id="crawl_list",
        pool="chromium",
        cwd = workdir,
        execution_timeout =timedelta(minutes=60)
    )
    def crawl_list():
        return f"python -m crawl.{WEB}.crawl_list_{WEB} --date {{{{ ds }}}}"
    @task.bash(
        task_id="load_snapshot",
        cwd=workdir,
        execution_timeout=timedelta(minutes=15),
        trigger_rule="all_success"
    )
    def load_snapshot():
        return f"python -m spark.load_snapshot --source {WEB} --date {{{{ds}}}}"
    @task.bash(
        task_id="diff",
        pool="spark",
        cwd=workdir,
        execution_timeout=timedelta(minutes=15),
        trigger_rule="all_success"
    )
    def diff():
        return f"python -m spark.diff --source {WEB} --date {{{{ds}}}}"
    @task.bash(
        task_id="crawl_detail",
        pool="spark",
        cwd=workdir,
        execution_timeout=timedelta(hours=3),
        trigger_rule="all_success"
    )
    def crawl_detail():
        return f"python -m crawl.{WEB}.crawl_detail_{WEB} --date {{{{ds}}}}"
    @task.bash(
        task_id="merge",
        cwd=workdir,
        execution_timeout=timedelta(minutes=15),
        trigger_rule="all_success"
    )
    def merge():
        return f"python -m spark.merge --source {WEB} --date {{{{ds}}}}"
    crawl_list()>>load_snapshot()>>diff()>>crawl_detail()>>merge()
run_pipeline()
