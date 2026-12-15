#!/usr/bin/env python3
"""Smoke test for the locked desktop size, run inside the smoke container.

Expects Xvnc on DISPLAY :1 with websocketPort PORT, a kasmpasswd owner USER/PASS,
-geometry 1920x1080, SizeLockSettleMs=1000 and SizeUnlockIdleSec=3.
Usage: smoke-size.py PORT USER PASS
"""
import base64, http.client, json, os, socket, struct, subprocess, sys, time

PORT, USER, PASS = int(sys.argv[1]), sys.argv[2], sys.argv[3]
AUTH = "Basic " + base64.b64encode(f"{USER}:{PASS}".encode()).decode()
SETTLE, UNLOCK = 1.0, 3.0


def check(cond, what):
    print(("ok   " if cond else "FAIL ") + what, flush=True)
    if not cond:
        sys.exit(1)


def sessions():
    c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=10)
    c.request("GET", "/api/get_sessions", headers={"Authorization": AUTH})
    body = c.getresponse().read().decode()
    print("get_sessions", body, flush=True)
    return json.loads(body)


class Viewer:
    """Minimal RFB client over the websocket: None security, Raw + ExtendedDesktopSize."""

    def __init__(self):
        self.s = socket.create_connection(("127.0.0.1", PORT), timeout=10)
        key = base64.b64encode(os.urandom(16)).decode()
        self.s.sendall((
            "GET /websockify HTTP/1.1\r\n"
            f"Host: 127.0.0.1:{PORT}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n"
            f"Sec-WebSocket-Protocol: binary\r\nOrigin: http://127.0.0.1:{PORT}\r\n"
            f"Authorization: {AUTH}\r\n\r\n").encode())
        buf = b""
        while b"\r\n\r\n" not in buf:
            buf += self.s.recv(4096)
        head, self.raw = buf.split(b"\r\n\r\n", 1)
        assert b" 101 " in head.split(b"\r\n")[0], head
        self.data = b""
        self.read(12)                      # server version
        self.send(b"RFB 003.008\n")
        n = self.read(1)[0]
        assert 1 in self.read(n), "security type None not offered"
        self.send(bytes([1]))
        assert self.read(4) == b"\0\0\0\0", "security failed"
        self.send(bytes([1]))              # ClientInit, shared
        self.w, self.h = struct.unpack(">HH", self.read(4))
        self.bpp = self.read(16)[0]
        self.read(struct.unpack(">I", self.read(4))[0])  # name
        self.send(struct.pack(">BxHii", 2, 2, 0, -308))  # SetEncodings Raw, ExtendedDesktopSize
        self.send(struct.pack(">BBHHHH", 3, 1, 0, 0, 1, 1))

    def send(self, payload):
        mask = os.urandom(4)
        n = len(payload)
        hdr = bytes([0x82]) + (bytes([0x80 | n]) if n < 126 else bytes([0x80 | 126]) + struct.pack(">H", n))
        self.s.sendall(hdr + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(payload)))

    def _fill_raw(self, n):
        while len(self.raw) < n:
            d = self.s.recv(65536)
            if not d:
                raise EOFError
            self.raw += d

    def read(self, n):
        while len(self.data) < n:
            self._fill_raw(2)
            ln, off = self.raw[1] & 0x7F, 2
            if ln == 126:
                self._fill_raw(4)
                ln, off = struct.unpack(">H", self.raw[2:4])[0], 4
            elif ln == 127:
                self._fill_raw(10)
                ln, off = struct.unpack(">Q", self.raw[2:10])[0], 10
            self._fill_raw(off + ln)
            self.data += self.raw[off:off + ln]
            self.raw = self.raw[off + ln:]
        out, self.data = self.data[:n], self.data[n:]
        return out

    def next_message(self):
        """Returns the (reason, result, w, h) of every ExtendedDesktopSize rect in the message."""
        t = self.read(1)[0]
        if t == 0:
            self.read(1)
            found = []
            for _ in range(struct.unpack(">H", self.read(2))[0]):
                x, y, w, h, enc = struct.unpack(">HHHHi", self.read(12))
                if enc == 0:
                    self.read(w * h * self.bpp // 8)
                elif enc == -308:
                    n = self.read(4)[0]
                    self.read(16 * n)
                    found.append((x, y, w, h))
                elif enc != -223:
                    raise ValueError(f"unexpected encoding {enc}")
            return found
        if t == 2:
            return []
        if t == 3:
            self.read(3)
            self.read(struct.unpack(">I", self.read(4))[0])
            return []
        raise ValueError(f"unexpected server message {t}")

    def resize(self, w, h):
        """SetDesktopSize with one screen; returns (result, w, h) of the reply to us."""
        self.send(struct.pack(">BxHHBxIHHHHI", 251, w, h, 1, 0, 0, 0, w, h, 0))
        while True:
            # The reply rides on a FramebufferUpdate, which the server only sends on request.
            self.send(struct.pack(">BBHHHH", 3, 1, 0, 0, 1, 1))
            # One update can carry several: the server's own notice (reason 0) and our reply (reason 1).
            for m in self.next_message():
                if m[0] == 1:              # reasonClient
                    print(f"SetDesktopSize {w}x{h} -> result {m[1]}, {m[2]}x{m[3]}", flush=True)
                    return m[1], m[2], m[3]

    def close(self):
        self.s.close()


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
