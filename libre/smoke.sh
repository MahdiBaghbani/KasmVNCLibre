#!/usr/bin/env bash
# Install the built package in a clean Debian Trixie container and check it starts and names its commit,
# then run the locked desktop size checks (libre/smoke-size.py) and the input gate checks
# (libre/smoke-input.py) against a running Xvnc.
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
  grep -rqF "KasmVNCLibre: desktop size fixed by the server, scaling it to the window" /usr/share/kasmvnc/www/ \
    || { echo "patched web client not found in the bundle" >&2; exit 1; }
  grep -rqF "KasmVNCLibre: input paused banner" /usr/share/kasmvnc/www/ \
    || { echo "input paused banner not found in the bundle" >&2; exit 1; }
  # Locked desktop size: throwaway owner credentials, short settle and unlock times.
  printf "smokepw\nsmokepw\n" | kasmvncpasswd -u smoke -rwo /root/.kasmpasswd >/dev/null
  # A write user that is not an owner: the owner API must refuse it.
  printf "viewerpw\nviewerpw\n" | kasmvncpasswd -u viewer -w /root/.kasmpasswd >/dev/null
  # -tst: no XTEST, as in the desktop image. -desktop: the input smoke checks the exact name.
  Xvnc :1 -geometry 1920x1080 -depth 24 -ac -tst -desktop smoke -websocketPort 6901 -interface 127.0.0.1 \
    -KasmPasswordFile /root/.kasmpasswd -SecurityTypes None \
    -SizeLockSettleMs 1000 -SizeUnlockIdleSec 3 -publicIP 127.0.0.1 >/tmp/xvnc.log 2>&1 &
  # Wait for the API, not the X socket: startup can stall on the WebRTC public IP lookup before the port opens.
  python3 -c "import socket,sys,time
for _ in range(90):
    try: socket.create_connection((\"127.0.0.1\", 6901), 1).close(); sys.exit(0)
    except OSError: time.sleep(1)
sys.exit(1)" || { tail -40 /tmp/xvnc.log; exit 1; }
  python3 /libre/smoke-size.py 6901 smoke smokepw || { tail -40 /tmp/xvnc.log; exit 1; }
  grep -E "Desktop size (locked|unlocked)" /tmp/xvnc.log
  python3 /libre/smoke-input.py 6901 smoke smokepw viewer viewerpw || { tail -40 /tmp/xvnc.log; exit 1; }
  grep -E "Input gate (open|closed)" /tmp/xvnc.log
  echo "smoke OK"
'
