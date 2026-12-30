"""Airflow task callback for the existing host log metric. No payloads or user input."""
import os
import subprocess


def report_final_failure(context):
    if not os.environ.get("CS2_HOST_LOG"):
        return
    dag = context["task_instance"].dag_id
    if dag not in {"cs2_hourly", "cs2_backfill", "cs2_provider_daily", "cs2_rolling_daily"}:
        raise ValueError("Unknown CS2 DAG")
    # The host Python has boto3, independently of the Airflow environment.
    subprocess.run(["/usr/bin/python3", "/opt/cs2/app/infra/host/report.py",
                    f"ETL-FAILED final_task_failure dag={dag}"], check=True, timeout=30)
