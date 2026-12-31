#!/usr/bin/env bash
# Only in a root-owned, digest-verified candidate on the approved pilot.
set -euo pipefail
cd "$(dirname "$0")/../.."
candidate=$PWD
app=/opt/cs2/app
py=/opt/cs2/venv/bin/python
ops=/var/lib/cs2-ops
db=/var/lib/cs2-recovery
units=(cs2-ops.service cs2-workflows.service cs2-backup.service cs2-ops.timer cs2-backup.timer)
files=(src/ops_{private,recovery,workflows,monitor}.py dashboard/ops_{quality,cost,ui}.py dashboard/app.py)
[[ $EUID == 0 && $candidate != "$app" && -f "$app/dashboard/app.py" && ! -L "$ops" && ! -L "$db" ]]
runner() {
  local user=$1
  shift
  runuser -u "$user" -- env -i PATH=/opt/cs2/venv/bin:/usr/bin:/bin HOME="/var/lib/$user" \
    PYTHONPATH="$PWD" PGHOST=/var/run/postgresql PGUSER="$user" PGDATABASE=cs2 AWS_EC2_METADATA_DISABLED=true \
    "$py" -B -u -m "$@"
}
reader() { runner cs2_dashboard "$@"; }
manifest() {
  sha256sum "${files[@]}" "${units[@]/#/infra/host/}" test/host_{ops,loopback}.py
}
health() {
  "$py" - <<'PY'
import time, urllib.request
for _ in range(22):
    try:
        with urllib.request.urlopen("http://127.0.0.1:8501/_stcore/health",timeout=2) as r:
            if r.read(32) == b"ok":
                break
    except OSError:
        pass
    time.sleep(1)
else:
    raise SystemExit("Dashboard health failed")
PY
}
case ${1:-} in
  prepare)
    systemd-analyze verify "${units[@]/#/infra/host/}"
    install -d -m 0700 -o cs2_dashboard -g cs2_dashboard "$ops"
    install -d -m 2750 -o cs2_loader -g cs2_dashboard "$db"
    install -m 0640 -o root -g cs2_dashboard "$app/dashboard/catalog.zh.json" dashboard/
    reader unittest discover -s test -p 'test_ops*.py'
    manifest > .ops-prepared
    echo 'PREPARED'
    ;;
  bill)
    manifest | cmp - .ops-prepared
    reader dashboard.ops_cost --root "$ops"
    ;;
  recovery|retry-drill)
    manifest | cmp - .ops-prepared
    hour=$(date -u +%H)
    if (( 10#$hour > 0 && 10#$hour < 14 )); then echo 'Outside recovery window'; exit 1; fi
    tasks=(drill)
    if [[ $1 == recovery ]]; then tasks=(backup drill); fi
    systemd-run --no-block --collect --unit="cs2-restore-check-$(date +%s)" \
      --working-directory="$candidate" --uid=cs2_loader --gid=cs2_loader \
      -p CPUQuota=45% -p MemoryMax=1800M -p Nice=10 -p UMask=0077 -p RuntimeMaxSec=3300 \
      -p PrivateNetwork=true -p ProtectSystem=strict -p ProtectHome=true -p NoNewPrivileges=true \
      -p ReadWritePaths="$db" -p InaccessiblePaths=/etc/cs2 -p PrivateTmp=true \
      /bin/bash -ec 'for mode; do /opt/cs2/venv/bin/python -B -u -m src.ops_recovery "$mode"; done' -- "${tasks[@]}"
    ;;
  inspect)
    manifest | cmp - .ops-prepared
    runner cs2_loader src.ops_workflows --root "$db"
    reader src.ops_monitor
    reader test.host_ops
    echo 'OPERATIONS PASS'
    ;;
  check)
    manifest | cmp - .ops-prepared
    reader test.host_ops --full
    reader test.host_dashboard
    manifest > .ops-verified
    echo 'ISOLATED PASS'
    ;;
  install)
    manifest | cmp - .ops-verified
    backup=$(mktemp -d /opt/cs2/ops-rollback.XXXXXXXX)
    echo "Previous app $backup"
    for unit in "${units[@]}"; do
      if [[ -e /etc/systemd/system/$unit ]]; then
        cmp "infra/host/$unit" "/etc/systemd/system/$unit"
      fi
    done
    for file in "${files[@]}"; do
      if [[ -e $app/$file ]]; then
        mkdir -p "$backup/$(dirname "$file")"
        cp -p "$app/$file" "$backup/$file"
      fi
    done
    rollback() {
      set +e
      systemctl disable --now cs2-ops.timer cs2-backup.timer
      for file in "${files[@]}"; do
        [[ ! -e $backup/$file ]] || cp -p "$backup/$file" "$app/$file"
      done
      systemctl restart cs2-dashboard
      echo 'Restored previous app. Check operations units.'
    }
    trap rollback ERR
    for file in "${files[@]}"; do
      install -m 0644 "$file" "$app/$file.v42"
      mv -f "$app/$file.v42" "$app/$file"
      cmp "$file" "$app/$file"
    done
    install -m 0644 "${units[@]/#/infra/host/}" /etc/systemd/system/
    systemctl daemon-reload
    systemctl start cs2-ops.service
    (cd "$app" && runuser -u cs2_dashboard -- env -i PATH=/opt/cs2/venv/bin:/usr/bin:/bin \
      HOME=/var/lib/cs2_dashboard PYTHONPATH="$app" PGHOST=/var/run/postgresql PGUSER=cs2_dashboard \
      PGDATABASE=cs2 AWS_EC2_METADATA_DISABLED=true "$py" -B -u "$candidate/test/host_ops.py" --full)
    systemctl restart cs2-dashboard
    health
    reader test.host_loopback
    systemctl enable --now cs2-ops.timer cs2-backup.timer
    for svc in cs2-ops.timer cs2-backup.timer cs2-risk.timer cs2-dashboard cs2-airflow-scheduler; do
      systemctl is-active --quiet "$svc"
    done
    systemctl list-timers cs2-ops.timer cs2-backup.timer cs2-risk.timer --no-pager
    trap - ERR
    echo 'INSTALLED PASS'
    ;;
  *) echo 'Use prepare, bill, recovery, inspect, check, install or retry-drill' >&2; exit 2 ;;
esac
