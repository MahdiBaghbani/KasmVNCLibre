#!/usr/bin/env bash
# Install the built package in a clean Debian Trixie container and check it starts and names its commit.
set -euo pipefail
cd "$(dirname "$0")/.."
deb="$(ls dist/kasmvncserver_*_trixie_amd64.deb | head -1)"
commit="$(git rev-parse HEAD)"
docker run --rm -v "$PWD/dist:/dist:ro" -e DEB="/dist/$(basename "$deb")" -e COMMIT="$commit" debian:trixie-slim bash -euc '
  apt-get update -qq
  DEBIAN_FRONTEND=noninteractive apt-get install -y -qq "$DEB" >/dev/null
  banner="$(Xvnc -version 2>&1 | head -3)"
  echo "$banner"
  echo "$banner" | grep -q "$COMMIT" || { echo "Xvnc banner does not name commit $COMMIT" >&2; exit 1; }
  grep -rqF "prohibited\",this._resizeSession=!1,this._clipViewport=!1,this._scaleViewport=!0" /usr/share/kasmvnc/www/ \
    || { echo "patched web client not found in the bundle" >&2; exit 1; }
  echo "smoke OK"
'
