"""Manual, finite one-year backfill. Idle between slices and during nightly stops."""
from datetime import datetime, timedelta, timezone
import subprocess

from airflow import DAG
from airflow.sensors.python import PythonSensor


def advance():
    result = subprocess.run(["/opt/cs2/venv/bin/python", "-B", "-u", "-m", "src.annual_history"],
                            cwd="/opt/cs2/app", check=False)
    if result.returncode == 0:
        return True
    if result.returncode == 2:
        return False
    raise RuntimeError("Annual history stopped. Check the last checkpoint, provider and capacity guards.")


with DAG("cs2_annual_history", schedule=None, catchup=False, max_active_runs=1,
         start_date=datetime(2026, 12, 1, tzinfo=timezone.utc), tags=["cs2"]) as annual:
    PythonSensor(task_id="load_and_audit_year", python_callable=advance, mode="reschedule",
                 poke_interval=90, timeout=5*24*3600, execution_timeout=timedelta(minutes=45),
                 retries=0)
