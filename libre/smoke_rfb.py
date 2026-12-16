"""Shared helpers for the KasmVNCLibre smoke tests (run inside the smoke container).

A minimal RFB client over the plain websocket listener and owner API calls on 127.0.0.1.
"""
import base64, http.client, json, os, socket, struct, sys, threading, time

ENC_RAW, ENC_DESKTOP_SIZE, ENC_DESKTOP_NAME, ENC_EXT_DESKTOP_SIZE = 0, -223, -307, -308


def basic(user, password):
    return "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()


def check(cond, what):
    print(("ok   " if cond else "FAIL ") + what, flush=True)
    if not cond:
        sys.exit(1)


def api_get(port, path, auth=None):
    """GET an owner API path; returns (status, body text)."""
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    c.request("GET", path, headers={"Authorization": auth} if auth else {})
    r = c.getresponse()
    body = r.read().decode(errors="replace")
    c.close()
    return r.status, body


def sessions(port, auth):
    status, body = api_get(port, "/api/get_sessions", auth)
    print("get_sessions", body, flush=True)
    return json.loads(body)


def gate(port, auth, ttl=None, seq=None, query=None):
    """/api/input_gate; returns (status, json or None). query overrides the built query string."""
    if query is None:
        parts = []
        if ttl is not None:
            parts.append(f"ttl_ms={ttl}")
        if seq is not None:
            parts.append(f"seq={seq}")
        query = "&".join(parts)
    status, body = api_get(port, "/api/input_gate" + ("?" + query if query else ""), auth)
    try:
        return status, json.loads(body)
    except ValueError:
        return status, None


class Viewer:
    """Minimal RFB client over the websocket: None security, Raw plus the given pseudo-encodings."""

    def __init__(self, port, auth, encodings=(ENC_RAW, ENC_EXT_DESKTOP_SIZE)):
        self.s = socket.create_connection(("127.0.0.1", port), timeout=10)
        self.send_lock = threading.Lock()
        key = base64.b64encode(os.urandom(16)).decode()
        self.s.sendall((
            "GET /websockify HTTP/1.1\r\n"
            f"Host: 127.0.0.1:{port}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n"
            f"Sec-WebSocket-Protocol: binary\r\nOrigin: http://127.0.0.1:{port}\r\n"
            f"Authorization: {auth}\r\n\r\n").encode())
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
        self.name = self.read(struct.unpack(">I", self.read(4))[0]).decode()
        self.names = []                    # (time, name) of every DesktopName update
        self.reader = None
        self.reader_error = None
        self.send(struct.pack(">BxH", 2, len(encodings)) + b"".join(struct.pack(">i", e) for e in encodings))
        self.request()

    def send(self, payload):
        mask = os.urandom(4)
        n = len(payload)
        hdr = bytes([0x82]) + (bytes([0x80 | n]) if n < 126 else bytes([0x80 | 126]) + struct.pack(">H", n))
        with self.send_lock:
            self.s.sendall(hdr + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(payload)))

    def request(self):
        """Incremental FramebufferUpdateRequest for the top-left pixel."""
        self.send(struct.pack(">BBHHHH", 3, 1, 0, 0, 1, 1))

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
        """Returns the (reason, result, w, h) of every ExtendedDesktopSize rect in the message.

        A DesktopName rect updates self.name and appends to self.names.
        """
        t = self.read(1)[0]
        if t == 0:
            self.read(1)
            found = []
            for _ in range(struct.unpack(">H", self.read(2))[0]):
                x, y, w, h, enc = struct.unpack(">HHHHi", self.read(12))
                if enc == ENC_RAW:
                    self.read(w * h * self.bpp // 8)
                elif enc == ENC_EXT_DESKTOP_SIZE:
                    n = self.read(4)[0]
                    self.read(16 * n)
                    found.append((x, y, w, h))
                elif enc == ENC_DESKTOP_NAME:
                    self.name = self.read(struct.unpack(">I", self.read(4))[0]).decode()
                    self.names.append((time.monotonic(), self.name))
                elif enc != ENC_DESKTOP_SIZE:
                    raise ValueError(f"unexpected encoding {enc}")
            return found
        if t == 2:
            return []
        if t == 3:
            self.read(3)
            self.read(struct.unpack(">I", self.read(4))[0])
            return []
        raise ValueError(f"unexpected server message {t}")

    def start_reader(self):
        """Drain server messages in a thread, keeping one update request outstanding."""
        def run():
            try:
                while True:
                    self.next_message()
                    self.request()
            except Exception as e:  # noqa: BLE001  (socket closed by close() ends the loop)
                self.reader_error = e
        self.reader = threading.Thread(target=run, daemon=True)
        self.reader.start()

    def wait_name(self, name, timeout):
        """Wait until the current desktop name equals name; returns True if it did in time."""
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if self.name == name:
                return True
            time.sleep(0.02)
        return self.name == name

    def resize(self, w, h):
        """SetDesktopSize with one screen; returns (result, w, h) of the reply to us."""
        self.send(struct.pack(">BxHHBxIHHHHI", 251, w, h, 1, 0, 0, 0, w, h, 0))
        while True:
            # The reply rides on a FramebufferUpdate, which the server only sends on request.
            self.request()
            # One update can carry several: the server's own notice (reason 0) and our reply (reason 1).
            for m in self.next_message():
                if m[0] == 1:              # reasonClient
                    print(f"SetDesktopSize {w}x{h} -> result {m[1]}, {m[2]}x{m[3]}", flush=True)
                    return m[1], m[2], m[3]

    def key(self, keysym, down):
        self.send(struct.pack(">BBxxI", 4, 1 if down else 0, keysym))

    def pointer(self, x, y, mask):
        # KasmVNC PointerEvent: U16 button mask, x, y, then S16 scrollX and scrollY
        self.send(struct.pack(">BHHHhh", 5, mask, x, y, 0, 0))

    def clipboard(self, text):
        # KasmVNC binary clipboard: one mime, U8 mime length, mime, U32 length, data
        data, mime = text.encode(), b"text/plain"
        self.send(struct.pack(">BBB", 180, 1, len(mime)) + mime + struct.pack(">I", len(data)) + data)

    def close(self):
        self.s.close()
