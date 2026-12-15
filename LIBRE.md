# KasmVNCLibre

KasmVNCLibre is KasmVNC (https://github.com/kasmtech/KasmVNC) plus a small set of our own patches.
It follows upstream releases: each upstream release is merged in and our patches are carried on top.
It is licensed like upstream (GPLv2, see LICENSE.TXT). It is not affiliated with Kasm Technologies.

## Our changes

| Area | Change |
|---|---|
| `common/rfb/VNCSConnectionST.cxx` | Permissions are initialised before use (no uninitialised reads in getPerms callers). |
| `common/rfb/VNCServerST.cxx` | `/api/get_sessions` resets to `{"users":[]}` when the last viewer disconnects. |
| `common/network/GetAPIMessager.cxx` | The session user list is updated and read under its lock (no skipped updates, no torn reads). |
| `common/rfb/VNCServerST.cxx`, `VNCSConnectionST.cxx`, `unix/xserver/hw/vnc/RandrGlue.c` | Locked desktop size. A client `SetDesktopSize` is fitted to a policy (even sizes, aspect 2:5 to 5:1, scaled uniformly up to `DesktopMinSize` and down into `DesktopMaxSize` and `DesktopMaxArea`) and the reply carries the real size. `SizeLockSettleMs` after the first viewer the RandR size range is pinned to the current size, so every resize (client, `xrandr`, apps) is refused; it reopens after `SizeUnlockIdleSec` without a viewer. `/api/get_sessions` adds `display{w,h,locked}`. |
| `libre/patches/kasmweb/` | Web client: when the server refuses a resize, scale the desktop to fit the browser instead of showing it 1:1. |

## Build and release

- `libre/build.sh` builds the Debian Trixie amd64 package with the upstream builder (needs docker, about 45 minutes) into `dist/` with `SHA256SUMS`.
- `libre/smoke.sh` installs it in a clean `debian:trixie-slim` container and checks the Xvnc banner and the patched web client, then runs the locked-size checks in `libre/smoke-size.py`.
- `.github/workflows/build.yml` builds and smoke-tests on every push and pull request; a tag `vX.Y.Z-libre.N` also publishes the package and `SHA256SUMS` as a GitHub release with build provenance.
- The Debian version is `<upstream>-1+libreN`; the release asset name uses `-` instead of `+`.

## Updating from upstream

1. `git fetch upstream --tags` and merge the new upstream release tag into `master`.
2. Resolve conflicts in our changes, bump the top `debian/changelog` entry to `<new upstream>-1+libre1`, refresh `libre/patches/kasmweb/` against the new `kasmweb` pin.
3. Push, run the workflow manually, then tag `v<new upstream>-libre.1`.
