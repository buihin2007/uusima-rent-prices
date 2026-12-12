from datetime import timedelta, datetime
from airflow.sdk import dag, task

WORKDIR = "/opt/airflow/jobs"
SOURCES_POOL= {
    "oikotie":    "chromium",
    "vuokraovi": "default_pool",
    "sato": "chromium",
    "lumo": "default_pool",
    "inna": "default_pool",
    "kodisto": "default_pool"
}


def make_dag(web: str, cfg: dict):
    @dag(
        dag_id=f"listings_{web}",
        schedule="0 2 * * *",
        start_date=datetime(2026, 12, 1),
        catchup=False,
        tags=[web, "daily"],
    )
    def pipeline():
        @task.bash(task_id="crawl_list", pool=cfg, cwd=WORKDIR,
                   execution_timeout=timedelta(minutes=60))
        def crawl_list():
            return f"python -m crawl.{web}.crawl_list_{web} --date {{{{ ds }}}}"

        @task.bash(task_id="load_snapshot", pool="spark", cwd=WORKDIR,
                   execution_timeout=timedelta(minutes=15))
        def load_snapshot():
            return f"python -m spark.load_snapshot --source {web} --date {{{{ ds }}}}"

        @task.bash(task_id="diff", pool="spark", cwd=WORKDIR,
                   execution_timeout=timedelta(minutes=15))
        def diff():
            return f"python -m spark.diff --source {web} --date {{{{ ds }}}}"

        @task.bash(task_id="crawl_detail", cwd=WORKDIR,
                   execution_timeout=timedelta(hours=6))
        def crawl_detail():
            return f"python -m crawl.{web}.crawl_detail_{web} --date {{{{ ds }}}}"
        @task.bash(task_id="merge", pool="spark", cwd=WORKDIR,
                   execution_timeout=timedelta(minutes=15))
        def merge():
            return f"python -m spark.merge --source {web} --date {{{{ ds }}}}"
        @task.bash(task_id="inspect", pool="spark", cwd=WORKDIR,
                   execution_timeout=timedelta(minutes=15))
        def inspect():
            return f"python -m spark.inspect_listings --source {web} --date {{{{ ds }}}}"
        crawl_list() >> load_snapshot() >> diff() >> crawl_detail() >> merge() >> inspect()

    return pipeline()


for web, cfg in SOURCES_POOL.items():
    globals()[f"listings_{web}"] = make_dag(web, cfg)