"""FPL pipeline DAGs.

fpl_gameweek_pipeline
    Polls every 2 hours. When FPL marks a new gameweek finished and finalised,
    runs extract -> load -> dbt build -> predictions, then records the GW so
    it isn't processed twice. Otherwise the check skips and nothing runs.

        check_new_gameweek
          ├─ extract_fpl ─────── load_fpl ──┐
          ├─ extract_understat ─┐           ├─ dbt_build ─ predict ─ mark_gameweek_processed
          └─ extract_fbref ─────┴─ load_stats ┘

    Understat and FBref are optional: if either fails, load_stats still runs
    and keeps that source's previous data, so a blocked scraper never holds
    up the FPL data.
    FBref is off by default (FBREF_ENABLED=false): it blocks automated
    access with a Cloudflare check.

fpl_weekly_retrain
    Mondays 06:00 UTC: retrain the points model and recalibrate it.

Every task runs a step of pipeline.py in the project's own venv; run the
same commands locally to debug a step.
"""

from datetime import datetime, timedelta

from airflow.providers.standard.operators.bash import BashOperator
from airflow.sdk import DAG

PROJECT = "/opt/project"
PY = f"/opt/project-venv/bin/python {PROJECT}/pipeline.py"
DBT = f"cd {PROJECT}/football_dbt && /opt/project-venv/bin/dbt"

default_args = {
    "owner": "football",
    "retries": 2,
    "retry_delay": timedelta(minutes=10),
}

with DAG(
    dag_id="fpl_gameweek_pipeline",
    description="Extract, load, transform and predict after each finished gameweek",
    schedule="0 */2 * * *",
    start_date=datetime(2026, 12, 1),
    catchup=False,
    max_active_runs=1,
    default_args=default_args,
    tags=["fpl", "etl"],
    doc_md=__doc__,
) as gameweek_dag:
    # exit 99 = no new gameweek -> task (and everything after it) is skipped
    check = BashOperator(
        task_id="check_new_gameweek",
        bash_command=f"{PY} check-gw",
        retries=1,
        retry_delay=timedelta(minutes=5),
    )

    extract_fpl = BashOperator(
        task_id="extract_fpl",
        bash_command=f"{PY} extract-fpl",
        execution_timeout=timedelta(hours=1),
    )
    extract_understat = BashOperator(
        task_id="extract_understat",
        bash_command=f"{PY} extract-understat",
        execution_timeout=timedelta(minutes=45),
        retries=1,
    )
    extract_fbref = BashOperator(
        task_id="extract_fbref",
        bash_command=f"{PY} extract-fbref",
        execution_timeout=timedelta(minutes=45),
        retries=1,
    )

    load_fpl = BashOperator(task_id="load_fpl", bash_command=f"{PY} load-fpl")
    # none_skipped: runs if the optional extracts succeeded *or failed*, but
    # stays skipped when the whole run was skipped by check_new_gameweek
    load_stats = BashOperator(
        task_id="load_stats",
        bash_command=f"{PY} load-stats",
        trigger_rule="none_skipped",
    )

    dbt_build = BashOperator(
        task_id="dbt_build",
        bash_command=f"{DBT} build --profiles-dir .",
        execution_timeout=timedelta(minutes=30),
    )

    predict = BashOperator(
        task_id="predict",
        bash_command=(
            f"{PY} predict --gw {{{{ ti.xcom_pull(task_ids='check_new_gameweek') }}}}"
        ),
    )

    mark_processed = BashOperator(
        task_id="mark_gameweek_processed",
        bash_command=(
            f"{PY} mark-gw {{{{ ti.xcom_pull(task_ids='check_new_gameweek') }}}}"
        ),
    )

    check >> [extract_fpl, extract_understat, extract_fbref]
    extract_fpl >> load_fpl
    [extract_understat, extract_fbref] >> load_stats
    [load_fpl, load_stats] >> dbt_build >> predict >> mark_processed


with DAG(
    dag_id="fpl_weekly_retrain",
    description="Retrain and recalibrate the points predictor",
    schedule="0 6 * * 1",
    start_date=datetime(2026, 12, 1),
    catchup=False,
    max_active_runs=1,
    default_args=default_args,
    tags=["fpl", "ml"],
) as retrain_dag:
    BashOperator(
        task_id="retrain_model",
        bash_command=f"{PY} retrain",
        execution_timeout=timedelta(hours=1),
    )
