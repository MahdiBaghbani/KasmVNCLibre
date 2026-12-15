#!/usr/bin/env bash
# Build the KasmVNCLibre Debian Trixie package: upstream KasmVNC builder plus our web-client patches.
# Usage: libre/build.sh   (from anywhere inside the checkout; needs docker)
# Output: dist/kasmvncserver_<version>_trixie_amd64.deb and dist/SHA256SUMS
set -euo pipefail
cd "$(dirname "$0")/.."

[ -f kasmweb/package.json ] || { echo "kasmweb is missing: git submodule update --init kasmweb" >&2; exit 1; }

# Web-client patches: applied to the pinned kasmweb submodule, never committed into it.
for patch in libre/patches/kasmweb/*.patch; do
  [ -e "$patch" ] || continue
  if git -C kasmweb apply --reverse --check "../$patch" 2>/dev/null; then
    echo "already applied: $patch"
  else
    git -C kasmweb apply "../$patch"
    echo "applied: $patch"
  fi
done
# build-www skips the web build when the kasmweb directory looks unchanged; force a fresh bundle.
touch kasmweb

# The Xvnc banner carries this commit, so a running server names the exact source it came from.
export KASMVNC_COMMIT_ID="$(git rev-parse HEAD)"
builder/build-package debian trixie

version="$(dpkg-parsechangelog -S Version 2>/dev/null || sed -n '1s/.*(\(.*\)).*/\1/p' debian/changelog)"
asset_version="${version//+/-}"   # GitHub release assets avoid '+'
rm -rf dist && mkdir -p dist
deb="$(ls builder/build/debian_trixie/kasmvncserver_*_amd64.deb | grep -v dbgsym | head -1)"
cp "$deb" "dist/kasmvncserver_${asset_version}_trixie_amd64.deb"
(cd dist && sha256sum ./*.deb > SHA256SUMS)
cat dist/SHA256SUMS
