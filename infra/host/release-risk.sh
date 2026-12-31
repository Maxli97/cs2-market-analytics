#!/usr/bin/env bash
# Run only from a verified, root-owned release tree, outside the live app.
set -euo pipefail
cd "$(dirname "$0")/../.."
app=/opt/cs2/app
py=/opt/cs2/venv/bin/python
[[ $EUID == 0 && $PWD != "$app" && -f "$app/dashboard/app.py" ]]
files=(src/risk_{calendar,journal,valve}.py dashboard/risk_{links,prices}.py
       dashboard/risk_weapons.json dashboard/{favorites,favorite_prices}.py src/risk_monitor.py
       dashboard/{favorite_ui,risk_ui,app}.py)
units=(cs2-risk.service cs2-risk.timer)
dropin=/etc/systemd/system/cs2-dashboard.service.d/41-favorites.conf
reader() {
  runuser -u cs2_dashboard -- env -i PATH=/opt/cs2/venv/bin:/usr/bin:/bin \
    HOME=/var/lib/cs2_dashboard PYTHONPATH="$PWD" PGHOST=/var/run/postgresql \
    PGUSER=cs2_dashboard PGDATABASE=cs2 AWS_EC2_METADATA_DISABLED=true \
    "$py" -B -u -m "$@"
}
manifest() {
  sha256sum "${files[@]}" infra/host/cs2-risk.{service,timer} infra/host/cs2-dashboard-risk.conf test/host_risk.py
}
health() {
  "$py" - <<'PY'
import time, urllib.request
for _ in range(20):
    try:
        with urllib.request.urlopen("http://127.0.0.1:8501/_stcore/health",timeout=2) as response:
            if response.read(32)==b"ok":
                break
    except OSError:
        pass
    time.sleep(1)
else:
    raise SystemExit("Dashboard health failed")
PY
}
case ${1:-} in
  check)
    install -m 0640 -o root -g cs2_dashboard "$app/dashboard/catalog.zh.json" dashboard/
    mkdir -p unit-check
    install -m 0600 /etc/systemd/system/cs2-dashboard.service unit-check/
    printf '\n' >> unit-check/cs2-dashboard.service
    cat infra/host/cs2-dashboard-risk.conf >> unit-check/cs2-dashboard.service
    systemd-analyze verify infra/host/cs2-risk.service infra/host/cs2-risk.timer unit-check/cs2-dashboard.service
    reader unittest discover -s test -p 'test_risk*.py'
    reader test.host_risk
    reader test.host_dashboard
    reader test.host_year
    manifest > .risk-verified
    echo 'ISOLATED PASS'
    ;;
  install)
    manifest | cmp - .risk-verified
    # Preserve the local dashboard unit and unrelated overrides.
    [[ ! -e $dropin ]] || cmp infra/host/cs2-dashboard-risk.conf "$dropin"
    existing=0
    [[ ! -e $dropin ]] || existing=1
    timer_active=0
    systemctl is-active --quiet cs2-risk.timer && timer_active=1
    backup=$(mktemp -d /opt/cs2/risk-backup.XXXXXXXX)
    echo "Rollback files $backup"
    for file in "${files[@]}"; do
      if [[ -e $app/$file ]]; then
        mkdir -p "$backup/$(dirname "$file")"
        cp -p "$app/$file" "$backup/$file"
      fi
    done
    for unit in "${units[@]}"; do
      [[ ! -e /etc/systemd/system/$unit ]] || cp -p "/etc/systemd/system/$unit" "$backup/"
    done
    rollback() {
      set +e
      systemctl stop cs2-risk.timer
      for file in "${files[@]}"; do
        [[ ! -e $backup/$file ]] || cp -p "$backup/$file" "$app/$file"
      done
      for unit in "${units[@]}"; do
        [[ ! -e $backup/$unit ]] || cp -p "$backup/$unit" /etc/systemd/system/
      done
      if [[ $existing == 0 && -f $dropin ]] && cmp -s infra/host/cs2-dashboard-risk.conf "$dropin"; then
        mv "$dropin" "$backup/new-41-favorites.conf"
      fi
      systemctl daemon-reload
      systemctl restart cs2-dashboard
      if [[ $timer_active == 1 ]]; then systemctl start cs2-risk.timer; fi
      echo 'Restored previous app and timer state'
    }
    trap rollback ERR
    if [[ $timer_active == 1 ]]; then systemctl stop cs2-risk.timer; fi
    install -d -m 0700 -o cs2_dashboard -g cs2_dashboard /var/lib/cs2-risk /var/lib/cs2-risk/preferences
    for file in "${files[@]}"; do
      install -m 0644 "$file" "$app/$file.v4"
      mv -f "$app/$file.v4" "$app/$file"
      cmp "$file" "$app/$file"
    done
    install -m 0644 infra/host/cs2-risk.{service,timer} /etc/systemd/system/
    install -D -m 0644 infra/host/cs2-dashboard-risk.conf "$dropin"
    systemctl daemon-reload
    systemctl start cs2-risk.service
    (cd "$app" && reader src.risk_monitor --verify)
    (cd "$app" && runuser -u cs2_dashboard -- env -i PATH=/opt/cs2/venv/bin:/usr/bin:/bin \
      HOME=/var/lib/cs2_dashboard PYTHONPATH="$app" PGHOST=/var/run/postgresql \
      PGUSER=cs2_dashboard PGDATABASE=cs2 AWS_EC2_METADATA_DISABLED=true \
      "$py" -B -c 'import runpy,sys; runpy.run_path(sys.argv[1])["check_ui"](sys.argv[2])' \
      "$OLDPWD/test/host_risk.py" "$app/dashboard/app.py")
    systemctl restart cs2-dashboard
    health
    pid=$(systemctl show -p MainPID --value cs2-dashboard)
    awk '$5=="/var/lib/cs2-risk/preferences" && $6~/^rw(,|$)/ {ok=1} END {exit !ok}' "/proc/$pid/mountinfo"
    systemctl enable --now cs2-risk.timer
    systemctl is-active cs2-risk.timer
    systemctl is-active cs2-dashboard
    systemctl list-timers cs2-risk.timer --no-pager
    trap - ERR
    echo 'INSTALLED PASS'
    ;;
  *) echo 'Expected check or install' >&2; exit 2 ;;
esac
