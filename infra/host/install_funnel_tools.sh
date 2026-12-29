#!/usr/bin/env bash
# Prepare tools only on the approved Ubuntu 24.04 ARM64 pilot.
# No daemon, listener, account registration or public route is started here.
set -euo pipefail
[[ $EUID == 0 && $(uname -m) == aarch64 && $(dpkg --print-architecture) == arm64 ]]
dest=/opt/cs2/funnel
version=1.106.6
archive="tailscale_${version}_arm64.tgz"
expected=76acc25127c51ea02241030e996e986144d8b9e1097140bba84bd37853ed0c28
install -d -o root -g root -m 0755 "$dest"
work=$(mktemp -d /var/tmp/cs2-tools.XXXXXXXX)
cd "$work"
python3 - "$archive" <<'PY'
from pathlib import Path
import shutil
import sys
from urllib.request import urlopen

name = sys.argv[1]
with urlopen("https://pkgs.tailscale.com/stable/" + name, timeout=60) as stream:
    with Path(name).open("xb") as target:
        shutil.copyfileobj(stream, target)
PY
printf '%s  %s\n' "$expected" "$archive" | sha256sum --check -
tar xzf "$archive" --no-same-owner "tailscale_${version}_arm64/tailscale" "tailscale_${version}_arm64/tailscaled"
# Use Ubuntu's authenticated package indexes. Extract just the binary,
# avoiding the distro package's default, all-interfaces HTTP service.
apt-get download nginx
dpkg-deb --extract nginx_*.deb nginx-files
nginx-files/usr/sbin/nginx -V 2>&1 | grep -q -- '--with-http_realip_module'
install -m 0755 "tailscale_${version}_arm64"/{tailscale,tailscaled} nginx-files/usr/sbin/nginx "$dest/"
"$dest/tailscale" version
"$dest/nginx" -v
echo "Staged in $work"
