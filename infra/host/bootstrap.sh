#!/usr/bin/env bash
set -Eeuo pipefail
umask 022
export AWS_DEFAULT_REGION='@Region@' BRONZE_BUCKET='@BronzeBucket@'
export CS2_HOST_LOG='@HostLogs@' BEDROCK_MODEL_ID='@Model@'
export DEBIAN_FRONTEND=noninteractive
exec > >(tee -a /var/log/cs2-install.log) 2>&1
trap 'echo "# CS2-FAILED bootstrap at $LINENO" >/dev/console; if [[ -f /opt/cs2/app/infra/host/report.py ]]; then /usr/bin/python3 /opt/cs2/app/infra/host/report.py FAILED || true; fi' ERR
echo '# CS2-DOWNLOADING' >/dev/console
apt-get -o Acquire::Retries=3 update -qq
apt-get -o Acquire::Retries=3 install -y -qq ca-certificates curl python3-boto3
install -d -m 0755 /opt/cs2/app
archive=$(mktemp /opt/cs2/release.XXXXXXXX)
curl -fsSL --max-time 120 --retry 2 --proto '=https' --proto-redir '=https' \
  'https://codeload.github.com/Maxli97/cs2-market-analytics/tar.gz/@Release@' -o "$archive"
printf '%s  %s\n' '@ReleaseSHA256@' "$archive" | sha256sum --check -
tar -xzf "$archive" --no-same-owner --strip-components=1 -C /opt/cs2/app
cd /opt/cs2/app
echo '@Release@' > /opt/cs2/release.txt
/usr/bin/python3 infra/host/report.py VERIFIED
bash infra/host/setup.sh
/usr/bin/python3 infra/host/report.py FINISHED
