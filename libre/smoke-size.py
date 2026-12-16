#!/usr/bin/env python3
"""Smoke test for the locked desktop size, run inside the smoke container.

Expects Xvnc on DISPLAY :1 with websocketPort PORT, a kasmpasswd owner USER/PASS,
-geometry 1920x1080, SizeLockSettleMs=1000 and SizeUnlockIdleSec=3.
Usage: smoke-size.py PORT USER PASS
"""
import subprocess, sys, time

import smoke_rfb
from smoke_rfb import check

PORT, USER, PASS = int(sys.argv[1]), sys.argv[2], sys.argv[3]
AUTH = smoke_rfb.basic(USER, PASS)
SETTLE, UNLOCK = 1.0, 3.0


def sessions():
    return smoke_rfb.sessions(PORT, AUTH)


def Viewer():
    return smoke_rfb.Viewer(PORT, AUTH)


def x_screen_size():
    from Xlib import display
    d = display.Display(":1")
    s = d.screen()
    size = (s.width_in_pixels, s.height_in_pixels)
    d.close()
    return size


def randr_set_screen_size(w, h):
    """Raw RRSetScreenSize (no client-side range check); returns the X error class name or None."""
    from Xlib import display
    from Xlib.ext import randr  # noqa: F401  (registers the extension methods)
    d = display.Display(":1")
    errors = []
    d.set_error_handler(lambda err, req: errors.append(type(err).__name__))
    d.screen().root.xrandr_set_screen_size(w, h, 264, 185)
    d.sync()
    d.close()
    return errors[0] if errors else None


RESULT_SUCCESS, RESULT_PROHIBITED = 0, 1

s = sessions()
check(s["users"] == [] and s["display"] == {"w": 1920, "h": 1080, "locked": False},
      "idle: no users, display 1920x1080 unlocked")

# 7680x2024 (aspect 3.79) scales down uniformly into the 4096 box: 4096 x floor_even(2024*4096/7680) = 4096x1078
v = Viewer()
check(v.resize(7680, 2024) == (RESULT_SUCCESS, 4096, 1078), "7680x2024 is applied as 4096x1078")
time.sleep(SETTLE + 1)
s = sessions()
check(len(s["users"]) == 1 and s["display"] == {"w": 4096, "h": 1078, "locked": True},
      "after the settle time: one user, display 4096x1078 locked")

r = subprocess.run(["xrandr", "-display", ":1", "--fb", "1000x700"], capture_output=True, text=True)
print("xrandr --fb 1000x700:", r.returncode, (r.stdout + r.stderr).strip(), flush=True)
check(r.returncode != 0, "xrandr --fb 1000x700 fails after the lock")
# Growing the screen fits every CRTC and is inside the policy box, so only the size lock can refuse it.
err = randr_set_screen_size(4096, 1200)
check(err is not None, f"raw RRSetScreenSize 4096x1200 is refused after the lock (got {err})")
check(x_screen_size() == (4096, 1078), "X screen is still 4096x1078")

check(v.resize(1920, 1080) == (RESULT_PROHIBITED, 4096, 1078),
      "a second SetDesktopSize gets resultProhibited (1) and the locked size")
v.close()

time.sleep(0.5)
s = sessions()
check(s["users"] == [] and s["display"]["locked"] is True, "viewer gone: still locked during the idle time")

# A reconnect inside the idle time cancels the unlock: the session keeps its size, the browser scales it.
v = Viewer()
time.sleep(UNLOCK + 1)
s = sessions()
check(len(s["users"]) == 1 and s["display"] == {"w": 4096, "h": 1078, "locked": True},
      "reconnect within the idle time keeps the lock past SizeUnlockIdleSec")
check(v.resize(1366, 632) == (RESULT_PROHIBITED, 4096, 1078), "the reconnected viewer cannot resize")
v.close()
time.sleep(UNLOCK + 1)
s = sessions()
check(s["users"] == [] and s["display"] == {"w": 4096, "h": 1078, "locked": False},
      "unlocked after SizeUnlockIdleSec without a viewer")

# A fresh connect sets a new size again; 800x600 scales up uniformly to the 1024 minimum width: 1024x768
v = Viewer()
check(v.resize(800, 600) == (RESULT_SUCCESS, 1024, 768), "after unlock, 800x600 is applied as 1024x768")
time.sleep(SETTLE + 1)
check(sessions()["display"] == {"w": 1024, "h": 768, "locked": True}, "locked again at 1024x768")
v.close()
print("size smoke OK", flush=True)
