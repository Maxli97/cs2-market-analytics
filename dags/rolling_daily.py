"""Refresh hourly-derived daily candles at 08:15 fixed UTC-07."""
from datetime import datetime, timedelta, timezone

from airflow import DAG
from airflow.operators.bash import BashOperator
from airflow.timetables.interval import CronDataIntervalTimetable

from infra.host.airflow_alert import report_final_failure


# The first interval starts on Dec 29 and is scheduled at its end on Dec 30.
# Pin the interval timetable so a trigger-only cron default cannot run early.
with DAG("cs2_rolling_daily",
         schedule=CronDataIntervalTimetable("15 15 * * *", timezone="UTC"),
         start_date=datetime(2026, 12, 29, 15, 15, tzinfo=timezone.utc),
         catchup=False, max_active_runs=1, tags=["cs2"]) as rolling_daily:
    BashOperator(
        task_id="refresh_daily_candles",
        bash_command='cd /opt/cs2/app && /opt/cs2/venv/bin/python -B -m src.rolling_daily --target "$TARGET_UTC"',
        env={"TARGET_UTC": "{{ data_interval_end.in_timezone('UTC').subtract(days=1).to_date_string() }}"},
        append_env=True,
        on_failure_callback=report_final_failure,
        retries=1, retry_delay=timedelta(minutes=10),
        execution_timeout=timedelta(hours=3),
    )
