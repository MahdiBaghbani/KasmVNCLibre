#!/usr/bin/env bash
# Install the built package in a clean Debian Trixie container and check it starts and names its commit,
# then run the locked desktop size checks (libre/smoke-size.py) against a running Xvnc.
set -euo pipefail
cd "$(dirname "$0")/.."
deb="$(ls dist/kasmvncserver_*_trixie_amd64.deb | head -1)"
commit="$(git rev-parse HEAD)"
docker run --rm -v "$PWD/dist:/dist:ro" -v "$PWD/libre:/libre:ro" -e DEB="/dist/$(basename "$deb")" -e COMMIT="$commit" debian:trixie-slim bash -euc '
  apt-get update -qq
  DEBIAN_FRONTEND=noninteractive apt-get install -y -qq "$DEB" python3 python3-xlib x11-xserver-utils >/dev/null
  banner="$(Xvnc -version 2>&1 | head -3)"
  echo "$banner"
  echo "$banner" | grep -q "$COMMIT" || { echo "Xvnc banner does not name commit $COMMIT" >&2; exit 1; }
  grep -rqF "prohibited\",this._resizeSession=!1,this._clipViewport=!1,this._scaleViewport=!0" /usr/share/kasmvnc/www/ \
    || { echo "patched web client not found in the bundle" >&2; exit 1; }
  # Locked desktop size: throwaway owner credentials, short settle and unlock times.
  printf "smokepw\nsmokepw\n" | kasmvncpasswd -u smoke -rwo /root/.kasmpasswd >/dev/null
  Xvnc :1 -geometry 1920x1080 -depth 24 -ac -websocketPort 6901 -interface 127.0.0.1 \
    -KasmPasswordFile /root/.kasmpasswd -SecurityTypes None \
    -SizeLockSettleMs 1000 -SizeUnlockIdleSec 3 >/tmp/xvnc.log 2>&1 &
  for i in $(seq 30); do [ -S /tmp/.X11-unix/X1 ] && break; sleep 1; done
  sleep 2
  python3 /libre/smoke-size.py 6901 smoke smokepw || { tail -40 /tmp/xvnc.log; exit 1; }
  grep -E "Desktop size (locked|unlocked)" /tmp/xvnc.log
  echo "smoke OK"
'
