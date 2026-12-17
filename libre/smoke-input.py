#!/usr/bin/env python3
"""Smoke test for the fail-closed input gate, run inside the smoke container.

Expects Xvnc on DISPLAY :1 started with -tst -desktop smoke, websocketPort PORT, a kasmpasswd
owner USER/PASS, a write-only (not owner) user VIEWER/VIEWERPASS and its log in /tmp/xvnc.log.
Steps 10-11 start a second Xvnc :2 (XTEST argument, then blacklist expiry on its owner API).
Usage: smoke-input.py PORT USER PASS VIEWER VIEWERPASS
"""
import os, shlex, subprocess, sys, time

from Xlib import X, XK, display

import smoke_rfb
from smoke_rfb import check

PORT, USER, PASS, VUSER, VPASS = int(sys.argv[1]), sys.argv[2], sys.argv[3], sys.argv[4], sys.argv[5]
AUTH = smoke_rfb.basic(USER, PASS)
LOG = "/tmp/xvnc.log"
NAME = "smoke"
PAUSED = "[INPUT PAUSED - recording not active] " + NAME
POS = (123, 77)

d = display.Display(":1")
KEY_A = d.keysym_to_keycode(XK.string_to_keysym("a"))
CLIPBOARD = d.intern_atom("CLIPBOARD")
PRIMARY = d.intern_atom("PRIMARY")


def gate(ttl=None, seq=None, auth=AUTH, query=None):
    return smoke_rfb.gate(PORT, auth, ttl, seq, query)


def a_down():
    keymap = d.query_keymap()
    return bool(keymap[KEY_A // 8] & (1 << (KEY_A % 8)))


def pointer():
    p = d.screen().root.query_pointer()
    return (p.root_x, p.root_y), p.mask


def clip_owner(selection=CLIPBOARD):
    owner = d.get_selection_owner(selection)  # X.NONE (0) or a Window
    return getattr(owner, "id", owner)


def settle():
    """Give Xvnc a moment to process what we sent; X queries are then current."""
    time.sleep(0.3)
    d.sync()


def wait_for(cond, timeout, step=0.02):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(step)
    return cond()


def log_count(pattern):
    with open(LOG, errors="replace") as f:
        return sum(pattern in line for line in f)


# 1. Auth and baseline (upstream auth code: cheap regressions, not gate coverage)
check(gate(auth=None)[0] == 401, "no auth: 401")
check(gate(auth=smoke_rfb.basic(VUSER, VPASS))[0] == 401, "write user that is not an owner: 401")
st, js = gate()
check(st == 200 and js is not None and js["open"] is False, f"owner query: closed ({st} {js})")

# 2. No XTEST in Xvnc (-tst)
check(d.query_extension("XTEST") is None, "XTEST extension is absent")

# 3. A viewer connects to a closed gate: paused name, and no key, button or clipboard reaches X
v = smoke_rfb.Viewer(PORT, AUTH, encodings=(smoke_rfb.ENC_RAW, smoke_rfb.ENC_EXT_DESKTOP_SIZE,
                                            smoke_rfb.ENC_DESKTOP_NAME))
check(v.name == PAUSED, f"ServerInit name is the paused name ({v.name!r})")
v.start_reader()
v.key(XK.XK_a, True)
settle()
check(not a_down(), "closed: key a down does not reach X")
v.pointer(*POS, 1)
settle()
pos, mask = pointer()
check(pos != POS and not mask & X.Button1Mask, f"closed: pointer move and button 1 do not reach X ({pos}, mask {mask:#x})")
v.clipboard("x")
settle()
check(clip_owner() == 0, "closed: clipboard does not take the CLIPBOARD selection")
v.key(XK.XK_a, False)
v.pointer(*POS, 0)

# 4. A lease opens the gate: plain name, key, button and clipboard reach X
t_open = time.monotonic()
st, js = gate(2000, 10)
check(st == 200 and js["open"] is True and 0 < js["remaining_ms"] <= 2000, f"ttl_ms=2000 seq=10: open ({js})")
check(v.wait_name(NAME, 1.0), f"DesktopName update to {NAME!r} within 1 s ({v.name!r})")
v.key(XK.XK_a, True)
check(wait_for(a_down, 0.5), "open: key a is pressed in X")
v.pointer(*POS, 1)
check(wait_for(lambda: pointer()[0] == POS and pointer()[1] & X.Button1Mask, 0.5),
      f"open: pointer at {POS} with button 1 held ({pointer()})")
v.clipboard("x")
check(wait_for(lambda: clip_owner() != 0, 0.5), "open: clipboard takes the CLIPBOARD selection")
check(time.monotonic() - t_open < 1.5, "open checks done well inside the lease")

# 5. No renewal: the lease lapses, held input is released and the selection dropped
check(a_down(), "key a still held before the lease ends")
closed = lambda: (not a_down() and not pointer()[1] & X.Button1Mask and clip_owner() == 0  # noqa: E731
                  and clip_owner(PRIMARY) == 0 and v.name == PAUSED)
check(wait_for(closed, 3.0 - (time.monotonic() - t_open)), "lapsed: key released, button released, "
      "CLIPBOARD and PRIMARY owners dropped, paused name back")
t_closed = time.monotonic() - t_open
check(1.8 <= t_closed <= 3.0, f"lapse closed the gate {t_closed:.2f} s after the lease (1.8-3.0)")
v.clipboard("y")
settle()
check(clip_owner() == 0 and clip_owner(PRIMARY) == 0,
      "closed: a new clipboard takes neither CLIPBOARD nor PRIMARY")
v.key(XK.XK_a, False)
v.pointer(*POS, 0)
st, js = gate()
check(js["open"] is False and js["remaining_ms"] == 0, f"query after the lapse: closed ({js})")

# 6. Renewals keep it open; ttl_ms=0 closes it at once
seq = 11
end = time.monotonic() + 3.0
toggles_ok = True
while time.monotonic() < end:
    t_tick = time.monotonic()
    st, js = gate(2000, seq)
    seq += 1
    toggles_ok &= st == 200 and js["open"] is True
    v.key(XK.XK_a, True)
    toggles_ok &= wait_for(a_down, 0.2)
    v.key(XK.XK_a, False)
    toggles_ok &= wait_for(lambda: not a_down(), 0.2)
    time.sleep(max(0.0, 0.5 - (time.monotonic() - t_tick)))
check(toggles_ok, "renewals every 0.5 s for 3 s: open throughout, key a toggles")
t0 = time.monotonic()
st, js = gate(0, seq)
seq += 1
check(st == 200 and js["open"] is False, f"ttl_ms=0: closed ({js})")
check(v.wait_name(PAUSED, 0.3), f"paused name back within 300 ms ({time.monotonic() - t0:.2f} s)")
v.key(XK.XK_a, True)
settle()
check(not a_down(), "closed by ttl_ms=0: key a does not reach X")
v.key(XK.XK_a, False)

# 7. Stale seq: a late renewal never reopens; a close always applies
check(gate(2000, 100)[1]["open"] is True, "ttl_ms=2000 seq=100: open")
check(gate(0, 101)[1]["open"] is False, "ttl_ms=0 seq=101: closed")
check(gate(2000, 100)[1]["open"] is False, "stale ttl_ms=2000 seq=100: still closed")
check(gate(0, 50)[1]["open"] is False, "ttl_ms=0 seq=50: closed (a close always applies)")
check(gate(2000, 102)[1]["open"] is True, "ttl_ms=2000 seq=102: open")
check(gate(0, 103)[1]["open"] is False, "ttl_ms=0 seq=103: closed")

# 8. Malformed sets are rejected
for q in ("ttl_ms=6000&seq=1", "ttl_ms=abc&seq=1", "ttl_ms=&seq=1", "ttl_ms=100",
          "ttl_ms=100&seq=0", "ttl_ms=100&seq=x", "ttl_ms=100&seq=18446744073709551616",
          "ttl_ms=+1&seq=1", "ttl_ms=-1&seq=1", "ttl_ms=5001&seq=1", "ttl_ms=01000&seq=1",
          "ttl_msx=100&seq=1", "ttl_ms=100&seq=1&x=1", "ttl_ms=100&seq=1&seq=2", "seq=1"):
    st, js = gate(query=q)
    check(st == 400, f"{q}: 400 (got {st})")
check(gate()[1]["open"] is False, "still closed after the rejected sets")

# 9. Renewals do not flood the log
before = (log_count("got client connection from 127.0.0.1"), log_count("/api/input_gate"))
seq = 200
for _ in range(20):
    gate(2000, seq)
    seq += 1
gate(0, seq)
time.sleep(0.3)
after = (log_count("got client connection from 127.0.0.1"), log_count("/api/input_gate"))
check(after == before, f"20 renewals add no loopback accept or access log lines ({before} -> {after})")

check(v.reader_error is None, f"viewer stream stayed in sync ({v.reader_error!r})")
v.close()
d.close()

# 10. Nothing outside root-owned config re-enables XTEST or adds an owner
INJECT = "x' +extension XTEST -KasmPasswordFile /tmp/evil 'y"


def xvnc_cmd(*extra):
    """The Xvnc argv that vncserver would run (dry run), split like the shell splits it."""
    r = subprocess.run(["vncserver", ":2", "-dry-run", "-test-output-topic", "xvnc-cmd", "-noxstartup",
                        *extra], capture_output=True, text=True, timeout=120, cwd="/root")
    line = [ln for ln in r.stdout.splitlines() if "Xvnc :2" in ln]
    check(len(line) == 1, f"vncserver dry run prints the Xvnc command (rc {r.returncode}: {r.stderr[-300:]!r})")
    return shlex.split(line[0].split(" >> ")[0])


os.makedirs("/root/.vnc", exist_ok=True)
with open("/root/.vnc/kasmvnc.yaml", "w") as f:
    f.write(f'desktop:\n  gpu:\n    drinode: "{INJECT}"\n')
argv = xvnc_cmd()
check(not any("evil" in a for a in argv), "~/.vnc/kasmvnc.yaml is not read by vncserver")
with open("/tmp/inject.yaml", "w") as f:
    f.write(f'desktop:\n  gpu:\n    drinode: "{INJECT}"\n'
            f'server:\n  http:\n    headers:\n      - "A=b{INJECT}"\n')
argv = xvnc_cmd("-config", "/usr/share/kasmvnc/kasmvnc_defaults.yaml,/etc/kasmvnc/kasmvnc.yaml,/tmp/inject.yaml")
check(argv[argv.index("-drinode") + 1] == INJECT, "a quote in a config value stays inside its argument (-drinode)")
check(f"A=b{INJECT}" in argv, "a quote in a config value stays inside its argument (-http-header)")
check("+extension" not in argv and argv.count("-KasmPasswordFile") == 1,
      "config values add no +extension and no second -KasmPasswordFile")
os.remove("/root/.vnc/kasmvnc.yaml")
os.remove("/tmp/inject.yaml")

# +extension XTEST on the Xvnc command line still leaves it off
x2 = subprocess.Popen(["Xvnc", ":2", "-geometry", "800x600", "-depth", "24", "-ac", "+extension", "XTEST",
                       "-websocketPort", "6902", "-interface", "127.0.0.1", "-KasmPasswordFile", "/root/.kasmpasswd",
                       "-SecurityTypes", "None", "-publicIP", "127.0.0.1"],
                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
d2 = None
for _ in range(60):
    try:
        d2 = display.Display(":2")
        break
    except Exception:  # noqa: BLE001  (not up yet)
        time.sleep(0.5)
check(d2 is not None, "second Xvnc started with +extension XTEST")
check(d2.query_extension("XTEST") is None, "+extension XTEST on the command line: XTEST still absent")
d2.close()

# 11. Blacklist: a block ends BlacklistTimeout after it starts, even while the client keeps retrying.
# On the second Xvnc, whose blacklist has no earlier failures from 127.0.0.1.
PORT2, BL_TIMEOUT = 6902, 10  # BlacklistTimeout default


def api2_up():
    try:
        return smoke_rfb.gate(PORT2, AUTH)[0] == 200
    except OSError:
        return False


check(wait_for(api2_up, 60, 0.5), "second Xvnc owner API answers")
bad = smoke_rfb.basic(USER, PASS + "x")
for _ in range(5):
    smoke_rfb.gate(PORT2, bad)
t_bad5 = time.monotonic()
check(smoke_rfb.gate(PORT2, AUTH)[0] == 401, "after 5 bad passwords from loopback the right one is refused")
st = 401
while st != 200 and time.monotonic() - t_bad5 < BL_TIMEOUT + 3:
    time.sleep(0.4)
    st = smoke_rfb.gate(PORT2, AUTH)[0]
t_free = time.monotonic() - t_bad5
check(st == 200, f"polling every 0.4 s with the right password: accepted within {BL_TIMEOUT + 3} s of the "
      f"5th bad one ({'accepted' if st == 200 else 'still refused'} after {t_free:.1f} s)")
check(t_free >= BL_TIMEOUT - 1, f"the block lasted about BlacklistTimeout ({t_free:.1f} s)")
check(smoke_rfb.gate(PORT2, AUTH, 2000, 1)[1]["open"] is True, "after the block the gate opens again")
check(smoke_rfb.gate(PORT2, AUTH, 0, 2)[1]["open"] is False, "and closes again")
for _ in range(4):
    smoke_rfb.gate(PORT2, bad)
check(smoke_rfb.gate(PORT2, AUTH)[0] == 200, "the failure count restarted: 4 more bad passwords do not block")
x2.terminate()
x2.wait(timeout=10)
print("input smoke OK", flush=True)
