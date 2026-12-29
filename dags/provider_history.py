"""Manual, date-bounded import. Reuse the same label to resume."""
from datetime import datetime, timedelta, timezone

from airflow import DAG
from airflow.models.param import Param
from airflow.operators.bash import BashOperator

from infra.host.airflow_alert import report_final_failure

with DAG("cs2_provider_daily", schedule=None, catchup=False, max_active_runs=1,
         start_date=datetime(2026, 12, 1, tzinfo=timezone.utc), tags=["cs2"],
         params={"label": Param(type="string", pattern="^[A-Za-z0-9_][A-Za-z0-9_-]{0,63}$"),
                 "first": Param(type="string", format="date"),
                 "last": Param(type="string", format="date")}) as provider:
    BashOperator(task_id="import_closed_dates", retries=0,
                 on_failure_callback=report_final_failure,
                 env={key.upper(): "{{ params." + key + " }}" for key in ("label", "first", "last")},
                 append_env=True, execution_timeout=timedelta(hours=3),
                 bash_command='cd /opt/cs2/app && /opt/cs2/venv/bin/python -m src.provider '
                              '"$LABEL" "$FIRST" "$LAST" --limit 500')
