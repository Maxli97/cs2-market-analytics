"""Reconcile saved Bronze manifests on the daytime host, including overnight gaps."""

from datetime import datetime, timedelta, timezone

from airflow import DAG
from airflow.models.param import Param
from airflow.operators.bash import BashOperator


START = datetime(2026, 12, 1, tzinfo=timezone.utc)
HOUR = r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:00:00Z$"
RUN = "/opt/cs2/run-etl.sh"

with DAG("cs2_hourly", schedule="@hourly", start_date=START, catchup=False,
         max_active_runs=1, tags=["cs2"]) as hourly:
    BashOperator(task_id="reconcile_and_test", bash_command=RUN + " --max-batches 24",
                 retries=1, retry_delay=timedelta(minutes=5),
                 execution_timeout=timedelta(minutes=90))

with DAG("cs2_backfill", schedule=None, start_date=START, catchup=False,
         max_active_runs=1, tags=["cs2"], params={
             "start": Param(type="string", pattern=HOUR, description="First included UTC hour"),
             "end": Param(type="string", pattern=HOUR, description="First excluded UTC hour"),
         }) as backfill:
    BashOperator(task_id="reconcile_saved_range",
                 bash_command=RUN + ' --start "$START_UTC" --end "$END_UTC" --max-batches 24',
                 env={"START_UTC": "{{ params.start }}", "END_UTC": "{{ params.end }}"},
                 append_env=True, execution_timeout=timedelta(minutes=90))
