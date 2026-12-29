#!/usr/bin/env bash
set -Eeuo pipefail
set -a
source /etc/cs2/loader.env
set +a
cd /opt/cs2/app
if [[ -n ${CS2_HOST_LOG:-} && -z ${CS2_AIRFLOW_JOB:-} ]]; then
  trap '/usr/bin/python3 infra/host/report.py ETL-FAILED || true' ERR
fi
exec 9>/var/lib/cs2_loader/etl.lock
flock -w 900 9
sync_status=0
/opt/cs2/venv/bin/python -m src.sync_bronze "$@" || sync_status=$?
if (( sync_status != 0 && sync_status != 3 )); then
  echo "Bronze sync failed"
  false
fi
through=$(psql -XAtq -v ON_ERROR_STOP=1 -c "SELECT coalesce(max(batch_key),0) FROM ops.ingestion_batch WHERE status='published'")
[[ $through =~ ^[0-9]+$ ]]
/opt/cs2/venv/bin/dbt build --project-dir warehouse/dbt --profiles-dir /var/lib/cs2_loader/dbt
psql -Xq -v ON_ERROR_STOP=1 -c "UPDATE ops.ingestion_batch SET tested_at=now() WHERE status='published' AND tested_at IS NULL AND batch_key<=$through"
if (( sync_status == 3 )); then
  echo "Incomplete Bronze range. See missing_hours and remaining above."
  false
fi
if [[ ${CS2_AIRFLOW_JOB:-} == hourly ]]; then
  psql -Xq -v ON_ERROR_STOP=1 -f warehouse/check_publication.sql
fi
if [[ -n ${CS2_HOST_LOG:-} ]]; then /usr/bin/python3 infra/host/report.py ETL-READY; fi
