#!/usr/bin/env bash
# Run as root on the authorized Ubuntu 24.04 host after verified app extraction.
set -Eeuo pipefail
umask 022
[[ ${EUID} -eq 0 ]] || { echo 'Run setup.sh as root' >&2; exit 1; }
: "${BRONZE_BUCKET:?BRONZE_BUCKET is required}"
: "${AWS_DEFAULT_REGION:?AWS_DEFAULT_REGION is required}"
APP=/opt/cs2/app
[[ -f "$APP/warehouse/init.sql" ]] || { echo 'Verified application package is missing' >&2; exit 1; }
exec > >(tee -a /var/log/cs2-bootstrap.log) 2>&1
status() {
  echo "# CS2-$*"
  if [[ -w /dev/console ]]; then printf '# CS2-%s\n' "$*" > /dev/console; fi
}
trap 'status "FAILED line=$LINENO"; echo "Inspect /var/log/cs2-bootstrap.log" >&2' ERR
status 'INSTALLING host packages'
export DEBIAN_FRONTEND=noninteractive
apt-get -o Acquire::Retries=3 install -y -qq python3.12-venv postgresql-16 postgresql-client-16 ca-certificates curl libpq-dev build-essential python3.12-dev
for account in cs2_loader cs2_dashboard; do
  id "$account" >/dev/null 2>&1 || useradd --system --create-home --home-dir "/var/lib/$account" --shell /usr/sbin/nologin "$account"
done
install -d -m 0755 /opt/cs2
install -d -m 0750 -o cs2_loader -g cs2_loader "$APP/data" /var/lib/cs2_loader/airflow
install -d -m 0755 /etc/cs2
install -d -m 2750 -o root -g cs2_dashboard /etc/cs2/dashboard-access
install -d -m 0750 -o cs2_loader -g cs2_loader "$APP/warehouse/dbt/target" "$APP/warehouse/dbt/logs" "$APP/warehouse/dbt/dbt_packages"
python3.12 -m venv /opt/cs2/venv
/opt/cs2/venv/bin/pip install --disable-pip-version-check \
 'psycopg[binary]>=3.2,<4' 'dbt-core>=1.10,<1.11' 'dbt-postgres>=1.9,<1.10' 'streamlit>=1.40,<2' 'boto3>=1.35,<2'
/opt/cs2/venv/bin/pip freeze > /opt/cs2/python-requirements-installed.txt

# PostgreSQL remains local: no public DB listener, no login passwords, peer maps OS identity.
systemctl enable --now postgresql
runuser -u postgres -- psql -v ON_ERROR_STOP=1 <<'SQL'
ALTER SYSTEM SET listen_addresses='localhost';
ALTER SYSTEM SET shared_buffers='1GB';
ALTER SYSTEM SET work_mem='16MB';
ALTER SYSTEM SET maintenance_work_mem='256MB';
ALTER SYSTEM SET max_connections='40';
DO $$ BEGIN
 IF NOT EXISTS(SELECT FROM pg_roles WHERE rolname='cs2_loader') THEN CREATE ROLE cs2_loader LOGIN; END IF;
 IF NOT EXISTS(SELECT FROM pg_roles WHERE rolname='cs2_dashboard') THEN CREATE ROLE cs2_dashboard LOGIN; END IF;
END $$;
ALTER ROLE cs2_loader NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION;
ALTER ROLE cs2_dashboard NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION;
ALTER ROLE cs2_dashboard SET default_transaction_read_only=on;
ALTER ROLE cs2_dashboard SET statement_timeout='5s';
ALTER ROLE cs2_dashboard SET lock_timeout='2s';
ALTER ROLE cs2_dashboard SET idle_in_transaction_session_timeout='10s';
SQL
systemctl restart postgresql
for database in cs2 airflow; do
  exists=$(runuser -u postgres -- psql -Atqc "SELECT 1 FROM pg_database WHERE datname='$database'")
  [[ $exists == 1 ]] || runuser -u postgres -- createdb -O cs2_loader "$database"
done
runuser -u postgres -- psql -v ON_ERROR_STOP=1 -d cs2 <<'SQL'
REVOKE ALL ON DATABASE cs2 FROM PUBLIC;
GRANT CONNECT ON DATABASE cs2 TO cs2_loader,cs2_dashboard;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
SQL
runuser -u postgres -- psql -v ON_ERROR_STOP=1 -d airflow <<'SQL'
REVOKE ALL ON DATABASE airflow FROM PUBLIC;
GRANT CONNECT,TEMP ON DATABASE airflow TO cs2_loader;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT ALL ON SCHEMA public TO cs2_loader;
SQL
runuser -u cs2_loader -- psql -v ON_ERROR_STOP=1 -h /var/run/postgresql -d cs2 -f "$APP/warehouse/init.sql"
runuser -u cs2_loader -- psql -v ON_ERROR_STOP=1 -h /var/run/postgresql -d cs2 -f "$APP/warehouse/ask_policy.sql"
runuser -u cs2_loader -- psql -v ON_ERROR_STOP=1 -h /var/run/postgresql -d cs2 -f "$APP/warehouse/provider.sql"
runuser -u cs2_loader -- psql -v ON_ERROR_STOP=1 -h /var/run/postgresql -d cs2 <<'SQL'
GRANT USAGE ON SCHEMA core,marts,ops TO cs2_dashboard;
GRANT SELECT ON ALL TABLES IN SCHEMA core,marts,ops TO cs2_dashboard;
ALTER DEFAULT PRIVILEGES IN SCHEMA core,marts,ops GRANT SELECT ON TABLES TO cs2_dashboard;
SQL

# Generate systemd EnvironmentFile syntax without shell interpolation or credential output.
export BEDROCK_MODEL_ID="${BEDROCK_MODEL_ID:-}"
python3.12 - <<'PY'
import os
from pathlib import Path
def quoted(value):
    if any(c in value for c in '\n\r\x00'):
        raise ValueError('Environment values must be single line')
    return '"' + value.replace('\\', '\\\\').replace('"', '\\"').replace('$', '\\$').replace('`', '\\`') + '"'
common = {'PGHOST':'/var/run/postgresql','PGPORT':'5432','PGDATABASE':'cs2','PGPASSWORD':'',
          'AWS_DEFAULT_REGION':os.environ['AWS_DEFAULT_REGION'],'AWS_REGION':os.environ['AWS_DEFAULT_REGION'],
          'BRONZE_BUCKET':os.environ['BRONZE_BUCKET'],'BEDROCK_MODEL_ID':os.environ['BEDROCK_MODEL_ID'],
          'PYTHONUNBUFFERED':'1','PYTHONPATH':'/opt/cs2/app',
          'DBT_SEND_ANONYMOUS_USAGE_STATS':'false','DO_NOT_TRACK':'1',
          'CS2_HOST_LOG':os.environ.get('CS2_HOST_LOG','')}
for kind, user in [('loader','cs2_loader'),('dashboard','cs2_dashboard')]:
    values = dict(common, PGUSER=user)
    Path(f'/etc/cs2/{kind}.env').write_text(''.join(f'{k}={quoted(v)}\n' for k,v in values.items()))
PY
chown root:cs2_loader /etc/cs2/loader.env
chown root:cs2_dashboard /etc/cs2/dashboard.env
chmod 0640 /etc/cs2/loader.env /etc/cs2/dashboard.env
install -d -m 0750 -o cs2_loader -g cs2_loader /var/lib/cs2_loader/dbt
install -m 0644 "$APP/warehouse/dbt/profiles.yml" /var/lib/cs2_loader/dbt/
install -m 0755 "$APP/infra/host/run-etl.sh" /opt/cs2/run-etl.sh
install -d -m 0700 -o cs2_dashboard -g cs2_dashboard /var/lib/cs2-risk /var/lib/cs2-risk/preferences
install -m 0644 "$APP/infra/host/cs2-dashboard.service" /etc/systemd/system/
install -D -m 0644 "$APP/infra/host/cs2-dashboard-risk.conf" /etc/systemd/system/cs2-dashboard.service.d/41-favorites.conf
install -m 0644 "$APP/infra/host/cs2-risk.service" "$APP/infra/host/cs2-risk.timer" /etc/systemd/system/
systemctl daemon-reload

# Catch up and build the serving views, even when the bucket is initially empty.
runuser -u cs2_loader -- /opt/cs2/run-etl.sh
systemctl enable --now cs2-dashboard
systemctl enable --now cs2-risk.timer
curl --silent --show-error --fail --retry 10 --retry-delay 2 --retry-connrefused \
  http://127.0.0.1:8501/_stcore/health >/dev/null
counts=$(runuser -u cs2_loader -- psql -h /var/run/postgresql -d cs2 -Atqc "SELECT 'items='||(SELECT count(*) FROM core.dim_item)||' batches='||(SELECT count(*) FROM ops.ingestion_batch WHERE status='published')||' latest='||(SELECT count(*) FROM core.price_latest)")
systemctl is-active --quiet cs2-dashboard
status "CORE-READY postgres16 dbt-built dashboard-started $counts"
runuser -u cs2_dashboard -- bash -c 'set -a; source /etc/cs2/dashboard.env; set +a; cd /opt/cs2/app; /opt/cs2/venv/bin/python -m dashboard.smoke'
if [[ -n ${CS2_HOST_LOG:-} ]]; then /usr/bin/python3 "$APP/infra/host/report.py" CORE; fi

# Airflow metadata is PostgreSQL; scheduler only, no webserver or public admin account.
python3.12 -m venv /opt/cs2/airflow-venv
status 'INSTALLING airflow'
/opt/cs2/airflow-venv/bin/pip install --disable-pip-version-check \
 'apache-airflow[postgres]==2.11.0' \
 --constraint 'https://raw.githubusercontent.com/apache/airflow/constraints-2.11.0/constraints-3.12.txt'
/opt/cs2/airflow-venv/bin/pip freeze > /opt/cs2/airflow-requirements-installed.txt
install -m 0640 -o root -g cs2_loader "$APP/infra/host/airflow.conf" /etc/cs2/airflow.env
install -m 0644 "$APP/infra/host/cs2-airflow-scheduler.service" /etc/systemd/system/
runuser -u cs2_loader -- bash -c 'set -a; source /etc/cs2/loader.env; source /etc/cs2/airflow.env; set +a; /opt/cs2/airflow-venv/bin/airflow db migrate'
runuser -u cs2_loader -- bash -c 'set -a; source /etc/cs2/loader.env; source /etc/cs2/airflow.env; set +a; /opt/cs2/airflow-venv/bin/airflow dags list | grep -E "^cs2_" | tee /var/lib/cs2_loader/dag-list; grep -q cs2_hourly /var/lib/cs2_loader/dag-list && grep -q cs2_backfill /var/lib/cs2_loader/dag-list'
systemctl daemon-reload
systemctl enable --now cs2-airflow-scheduler
systemctl is-active --quiet cs2-airflow-scheduler
status 'READY postgres16 dbt-built dashboard-started airflow-scheduler-started'
