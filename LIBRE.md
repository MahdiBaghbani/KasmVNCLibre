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
| `common/network/websocket.c`, `GetAPIMessager.cxx`, `common/rfb/VNCServerST.cxx`, `VNCSConnectionST.cxx` | Fail-closed input gate. Viewer KeyEvent (incl. QEMU extended keys), PointerEvent, DirectMouseEvent, clipboard announces and UnixRelay reach X only while a lease is live; SetDesktopSize and keepalive stay ungated. The lease is set on the owner API: `GET /api/input_gate` queries, `?ttl_ms=N&seq=S` sets it (exactly these two parameters, each once; N 0..5000 ms in at most 4 digits, S a nonzero u64; anything else is 400). `ttl_ms=0` always closes; a renewal applies only with a seq above every seq seen, so a late renewal never reopens a closed gate; it replaces the deadline. Reply `{"open":bool,"remaining_ms":N}`. Every Xvnc start is closed. On close (lapse, `ttl_ms=0`, or a lapse followed by a renewal) each viewer's held keys and pointer buttons are released, Xvnc drops its CLIPBOARD/PRIMARY ownership, and `Input gate closed (released N keys, buttons yes/no)` / `Input gate open` are logged. While closed the desktop name carries the prefix `[INPUT PAUSED - recording not active] `. The endpoint writes no access log line and loopback (`127.0.0.1`) accepts are not logged. There is no off switch. After a reopen, a browser button still held produces a fresh press on its next motion (recorded like any input). The lease lapses on the monotonic clock: the main loop checks it on every pass and wakes for its deadline. Not covered: X clients of the same uid can still kill Xvnc or synthesize events with `XSendEvent`/`XWarpPointer` (only XTEST is removed), and five bad loopback logins blacklist 127.0.0.1 for `BlacklistTimeout` (10 s), which pauses input (fail closed). |
| `common/network/Blacklist.cxx` | A websocket/HTTP blacklist block ends `BlacklistTimeout` seconds after it started, however often the client retries (upstream extended it on every retry, so a polling client such as the recorder was blocked until Xvnc restarted); the failure count then starts over. |
| `unix/xserver/hw/vnc/xvnc.c` | XTEST (and RECORD, which shares the switch) is always off: no `+extension XTEST` or other argument turns it on. |
| `unix/vncserver`, `unix/KasmVNC/CliOption.pm` | `vncserver` reads only `/usr/share/kasmvnc/kasmvnc_defaults.yaml` and `/etc/kasmvnc/kasmvnc.yaml` (or `-config`); there is no `~/.vnc/kasmvnc.yaml`, it is neither read nor created. Every config value is shell-quoted on the Xvnc command line, so a value cannot add arguments. |
| `libre/patches/kasmweb/` | Web client: when the server refuses a resize, scale the desktop to fit the browser instead of showing it 1:1. While the desktop name carries the input paused prefix, a red top banner says input is paused. |

## Build and release

- `libre/build.sh` builds the Debian Trixie amd64 package with the upstream builder (needs docker, about 45 minutes) into `dist/` with `SHA256SUMS`.
- `libre/smoke.sh` installs it in a clean `debian:trixie-slim` container and checks the Xvnc banner and the patched web client, then runs the locked-size checks in `libre/smoke-size.py` and the input gate and blacklist expiry checks in `libre/smoke-input.py` (Xvnc started with `-tst`; shared RFB helpers in `libre/smoke_rfb.py`).
- `.github/workflows/build.yml` builds and smoke-tests on every push and pull request; a tag `vX.Y.Z-libre.N` also publishes the package and `SHA256SUMS` as a GitHub release with build provenance.
- The Debian version is `<upstream>-1+libreN`; the release asset name uses `-` instead of `+`.

## Updating from upstream

1. `git fetch upstream --tags` and merge the new upstream release tag into `master`.
2. Resolve conflicts in our changes, bump the top `debian/changelog` entry to `<new upstream>-1+libre1`, refresh `libre/patches/kasmweb/` against the new `kasmweb` pin.
3. Push, run the workflow manually, then tag `v<new upstream>-libre.1`.
