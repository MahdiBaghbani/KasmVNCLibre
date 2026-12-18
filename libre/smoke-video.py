#!/usr/bin/env python3
"""Smoke test for the H.264 video stream, run inside the smoke container after the other smoke tests.

Expects Xvnc on DISPLAY :1 started with the chart's stream params (CHART), -IgnoreClientSettingsKasm 1,
-desktop smoke, websocketPort PORT, a kasmpasswd owner USER/PASS and its log in /tmp/xvnc.log.
Step 9 starts Xvnc :3, step 10 Xvnc :5 and :4; step 11 installs ffmpeg, so it runs last.
A failed step prints FAIL and the next step still runs; any failure exits non-zero.
Usage: smoke-video.py PORT USER PASS DEB
"""
import glob, os, random, re, shutil, signal, subprocess, sys, threading, time

from Xlib import X, display

import smoke_rfb
from smoke_rfb import check, xvnc_cmd, MODE_IMAGE, MODE_H264, MODE_UNOFFERED

PORT, USER, PASS, DEB = int(sys.argv[1]), sys.argv[2], sys.argv[3], sys.argv[4]
AUTH = smoke_rfb.basic(USER, PASS)
LOG = "/tmp/xvnc.log"
NAME = "smoke"
PAUSED = "[INPUT PAUSED - recording not active] " + NAME
# The stream params exactly as the gitops chart renders them (desktop.display.stream)
CHART = ["-videoCodec", "h264", "-VideoQualityCRFCQP", "28", "-VideoPreset", "veryfast", "-VideoThreads", "4",
         "-FrameRate", "24", "-GroupOfPicture", "24"]
LIBDIR = "/usr/lib/x86_64-linux-gnu"
STREAM = "/tmp/s.h264"
# What a viewer asks for that the server must ignore: CRF 8, GOP 60, 60 fps
CLIENT_KASM = [smoke_rfb.QUALITY0 + 51 - 8, smoke_rfb.GOP1 + 60, smoke_rfb.FPS10 + 50]


def encs(mode):
    return [smoke_rfb.ENC_RAW, smoke_rfb.ENC_EXT_DESKTOP_SIZE, smoke_rfb.ENC_DESKTOP_NAME, smoke_rfb.ENC_LAST_RECT,
            *CLIENT_KASM, mode]


def log_count(pattern, log=LOG):
    with open(log, errors="replace") as f:
        return sum(pattern in line for line in f)


def wait_for(cond, timeout, step=0.02):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(step)
    return cond()


class Drawer:
    """Paints moving glyph-like blocks on the root window of an X display until stopped."""

    def __init__(self, disp):
        self.d = display.Display(disp)
        self.root = self.d.screen().root
        self.w, self.h = self.d.screen().width_in_pixels, self.d.screen().height_in_pixels
        cmap = self.d.screen().default_colormap
        self.bg = self.root.create_gc(foreground=self.d.screen().black_pixel)
        self.fg = self.root.create_gc(foreground=cmap.alloc_color(0xffff, 0xffff, 0xffff).pixel)
        self.stop = threading.Event()
        self.thread = None

    def start(self):
        def run():
            n = 0
            while not self.stop.is_set():
                self.root.fill_rectangle(self.bg, 0, 0, self.w, self.h)
                # 40 rows of 6x10 "glyphs" scrolling up by one row each frame
                rects = [(8 + 8 * c, 12 + 14 * r, 6, 10) for r in range(40) for c in range(80)
                         if (c * 7 + (r + n) * 13) % 5]
                self.root.poly_fill_rectangle(self.fg, rects)
                self.d.sync()
                n += 1
                time.sleep(1 / 30)
        self.thread = threading.Thread(target=run, daemon=True)
        self.thread.start()

    def end(self):
        self.stop.set()
        self.thread.join(5)


def sps_profile(payload):
    """profile_idc of the first SPS NAL unit in an Annex B payload, or None."""
    for m in re.finditer(rb"\x00\x00\x01", payload):
        i = m.end()
        if i < len(payload) and payload[i] & 0x1F == 7:
            return payload[i + 1]
    return None


def step1():
    deps = subprocess.run(["dpkg-deb", "-f", DEB, "Depends"], capture_output=True, text=True).stdout
    names = {d.strip().split()[0] for d in deps.replace("|", ",").split(",") if d.strip()}
    check({"libavcodec61", "libavutil59"} <= names, "Depends has libavcodec61 and libavutil59")
    check(not any(n.startswith(("libavformat", "libswscale")) for n in names),
          "Depends has no libavformat or libswscale")
    check(not any(n.startswith(("libva", "libdrm")) for n in names), "Depends has no libva or libdrm")
    recommends = subprocess.run(["dpkg-deb", "-f", DEB, "Recommends"], capture_output=True, text=True).stdout
    check("va-driver" not in recommends, f"Recommends no VA driver ({recommends.strip()!r})")


def step2():
    # The package defaults (codec h264, max_frame_rate 60) must not add a second value for any of them.
    argv = xvnc_cmd(*CHART)
    for name, value in zip(CHART[::2], CHART[1::2]):
        check(argv.count(name) == 1 and argv[argv.index(name) + 1] == value
              and not any(a.startswith(name + "=") for a in argv),
              f"vncserver passes {name} {value} exactly once")


def step3():
    lines = open(LOG, errors="replace").readlines()
    ready = [ln for ln in lines if "KasmVNCLibre: video encoder ready" in ln]
    print("".join(ready), end="", flush=True)
    check(len(ready) == 1 and re.search(r"video encoder ready: libx264, libavcodec 61\.\d+\.\d+, preset veryfast, "
                                        r"tune zerolatency, threads 4, crf 28, gop 24, fps 24$", ready[0].rstrip()),
          "exactly one ready line with the chart values")
    # No GPU encoder probe: started with -drinode as vncserver passes it, the start logs no FFmpeg,
    # CUDA or VA line before the ready line.
    before = lines[:lines.index(ready[0])] if ready else lines
    noisy = [ln for ln in before if re.search(r"ffmpeg:|cuda|VA display|vaapi|libva|renderD|acceleration", ln, re.I)]
    print("".join(noisy), end="", flush=True)
    check(not noisy, f"no FFmpeg, CUDA or VA line before the ready line ({len(noisy)})")


state = {}


def step4():
    before = log_count("client stream mode libx264")
    v = smoke_rfb.Viewer(PORT, AUTH, encodings=encs(MODE_H264), full=True)
    v.start_reader()
    state["viewer"] = v
    drawer = Drawer(":1")
    drawer.start()
    state["drawer"] = drawer
    time.sleep(3)
    frames = list(v.video)
    state["frames"] = len(frames)
    with open(STREAM, "wb") as f:
        f.write(b"".join(p for _, _, p in frames))
    check(len(frames) >= 20, f"{len(frames)} H.264 frame rects in 3 s (at least 20)")
    check(frames[0][1] == 1, "the first frame is a keyframe")
    check(log_count("client stream mode libx264") == before + 1, "log: client stream mode libx264")
    check(sps_profile(frames[0][2]) == 100, f"first SPS profile_idc 100, High ({sps_profile(frames[0][2])})")
    sei = frames[0][2]
    for opt in (b" crf=28.0 ", b" threads=4 ", b" sliced_threads=1 ", b" keyint=24 ", b" bframes=0 ", b" mbtree=0 "):
        check(opt in sei, f"x264 SEI of the first IDR has{opt.decode().rstrip()} (server settings, not the viewer's)")
    check(v.reader_error is None, f"viewer stream stayed in sync ({v.reader_error!r})")


def switch(v, mode):
    """SetEncodings to mode; returns the send time (one update already in flight may follow it)."""
    v.set_encodings(encs(mode))
    return time.monotonic()


def video_after(v, t0):
    """Frames that arrived after t0, minus at most one update already in flight when we switched."""
    late = [f for f in v.video if f[0] > t0]
    return late[1:] if late and late[0][0] - t0 < 0.5 else late


def step5():
    v = state["viewer"]
    before = log_count("client stream mode image")
    t0 = switch(v, MODE_IMAGE)
    time.sleep(1)
    check(not video_after(v, t0), "no H.264 frame within 1 s after -1025")
    check(any(t > t0 for t, *_ in v.images), "image rects arrive after -1025")
    check(log_count("client stream mode image") == before + 1, "log: client stream mode image")
    t1 = switch(v, MODE_H264)
    check(wait_for(lambda: any(f[0] > t1 for f in v.video), 2), "H.264 frames again after -1027")
    first = [f for f in v.video if f[0] > t1][0]
    check(first[1] == 1, "the first frame after -1027 is a keyframe (incremental requests only)")
    check(v.reader_error is None, f"viewer stream stayed in sync ({v.reader_error!r})")


def step6():
    v = state["viewer"]
    before = log_count("client stream mode image")
    t0 = switch(v, MODE_UNOFFERED)
    time.sleep(1)
    check(not video_after(v, t0), "-1032 (not offered): no video frame within 1 s")
    check(any(t > t0 for t, *_ in v.images), "-1032: image rects arrive")
    check(log_count("client stream mode image") == before + 1, "log: client stream mode image")


# A gate transition must send the desktop name only. The wakeup path refreshes within about one frame,
# so W (12 frame intervals at 24 fps) is long enough; the send_full_frame control proves it in each run.
W = 0.5


def log_lines(start, pattern=r"Input gate|client stream mode|video encode failed"):
    with open(LOG, errors="replace") as f:
        return [ln.rstrip() for ln in f.readlines()[start:] if re.search(pattern, ln)]


def gate_diagnostics(v, t_call, n_video, n_images, log_start):
    t_name = v.names[-1][0] if v.names else None
    for t, key, payload in v.video[n_video:]:
        after_name = f"{t - t_name:+.3f}" if t_name is not None else "n/a"
        print(f"  stray video frame: {t - t_call:+.3f} s after the gate call, {after_name} s after the name, "
              f"{'K' if key else 'P'}, {len(payload)} bytes", flush=True)
    stray = v.images[n_images:]
    if stray:
        print(f"  {len(stray)} image rects, {sum(w * h for *_, w, h in stray)} px, "
              f"first {stray[0][0] - t_call:+.3f} s after the gate call", flush=True)
    before = [t for t, *_ in v.images[:n_images]]
    print(f"  last image rect before the call: {f'{before[-1] - t_call:+.3f} s' if before else 'none'}", flush=True)
    print("  names:", [(round(t - t_call, 3), n) for t, n in v.names[-3:]], flush=True)
    for ln in log_lines(log_start):
        print("  log:", ln, flush=True)


def gate_sends_name_only(mode, label, seq):
    """A full-screen viewer in mode on a static screen: a gate open and a gate close each send the
    desktop name and no pixel rect within W; /api/send_full_frame sends one within W (the control)."""
    log_start = len(open(LOG, errors="replace").readlines())
    v = smoke_rfb.Viewer(PORT, AUTH, encodings=encs(mode), full=True)
    v.start_reader()
    try:
        stream = v.video if mode == MODE_H264 else v.images
        last = lambda: max([t for t, *_ in v.video[-1:] + v.images[-1:]] or [0])
        check(wait_for(lambda: stream, 5), f"{label}: the first update arrives")
        check(wait_for(lambda: time.monotonic() - last() > 1.0, 15, 0.05), f"{label}: screen is static")
        # A failed earlier variant may leave the gate open for its 2 s lease.
        check(v.wait_name(PAUSED, 3.0), f"{label}: the gate is closed, paused name ({v.name!r})")
        for what, ttl, is_open, name in (("open", 2000, True, NAME), ("close", 0, False, PAUSED)):
            n_video, n_images = len(v.video), len(v.images)
            st, js = smoke_rfb.gate(PORT, AUTH, ttl, seq)
            t_call = time.monotonic()
            seq += 1
            check(st == 200 and js["open"] is is_open, f"{label}: gate {what} ({js})")
            check(v.wait_name(name, 1.0), f"{label}: name {name!r} within 1 s of the gate {what} ({v.name!r})")
            stray = wait_for(lambda: len(v.video) > n_video or len(v.images) > n_images, W)
            if stray:
                gate_diagnostics(v, t_call, n_video, n_images, log_start)
            check(not stray, f"{label}: no pixel rect within {W} s after the gate {what} name")
        n = len(stream)
        st, _ = smoke_rfb.api_get(PORT, "/api/send_full_frame", AUTH)
        t_call = time.monotonic()
        check(st == 200 and wait_for(lambda: len(stream) > n, W),
              f"{label}: control, /api/send_full_frame sends pixels within {W} s "
              f"({[round(t - t_call, 3) for t, *_ in stream[n:]]})")
        check(v.reader_error is None, f"{label}: viewer stream stayed in sync ({v.reader_error!r})")
    finally:
        v.close()


def step7():
    state["drawer"].end()
    state["viewer"].close()
    failed = False
    for mode, label, seq in ((MODE_IMAGE, "idle image viewer", 10001), (MODE_H264, "idle video viewer", 10011)):
        try:
            gate_sends_name_only(mode, label, seq)
        except SystemExit:
            failed = True
    check(not failed, "both idle viewers got the desktop name only")


def step8():
    # Video rects need LastRect framing: a viewer without it that asks for -1027 gets images, and the
    # log says so.
    no_last_rect = [e for e in encs(MODE_H264) if e != smoke_rfb.ENC_LAST_RECT]
    h264 = log_count("client stream mode libx264")
    v = smoke_rfb.Viewer(PORT, AUTH, encodings=no_last_rect, full=True)
    v.start_reader()
    drawer = Drawer(":1")
    drawer.start()
    time.sleep(2)
    check(not v.video, f"no LastRect, -1027: no video frame ({len(v.video)})")
    check(len(v.images) > 0, f"no LastRect, -1027: image rects arrive ({len(v.images)})")
    check(log_count("client stream mode libx264") == h264, "no LastRect, -1027: no log line client stream mode libx264")
    t1 = switch(v, MODE_H264)
    check(wait_for(lambda: any(f[0] > t1 for f in v.video), 2), "LastRect added: H.264 frames")
    check(log_count("client stream mode libx264") == h264 + 1, "LastRect added: log client stream mode libx264")
    image = log_count("client stream mode image")
    v.set_encodings(no_last_rect)
    t2 = time.monotonic()
    time.sleep(1)
    check(not video_after(v, t2), "LastRect dropped, -1027: no H.264 frame within 1 s")
    check(any(t > t2 for t, *_ in v.images), "LastRect dropped, -1027: image rects arrive")
    check(log_count("client stream mode image") == image + 1, "LastRect dropped, -1027: log client stream mode image")
    drawer.end()
    time.sleep(0.5)
    check(v.reader_error is None, f"no LastRect, -1027: the viewer stays connected and in sync ({v.reader_error!r})")
    v.close()


def start_xvnc(disp, port, log, *args):
    return subprocess.Popen(["Xvnc", f":{disp}", "-depth", "24", "-ac", "-tst", "-desktop", NAME,
                             "-websocketPort", str(port), "-interface", "127.0.0.1",
                             "-KasmPasswordFile", "/root/.kasmpasswd", "-SecurityTypes", "None",
                             "-publicIP", "127.0.0.1", "-IgnoreClientSettingsKasm", "1", *args],
                            stdout=open(log, "w"), stderr=subprocess.STDOUT)


def step9():
    log, port = "/tmp/xvnc3.log", 6903
    args = list(CHART)
    args[args.index("-VideoQualityCRFCQP") + 1] = "0"   # lossless: a noise frame is far over 4 MiB
    x3 = start_xvnc(3, port, log, "-geometry", "4096x2160", *args)
    v = None
    try:
        def api_up():
            try:
                return smoke_rfb.gate(port, AUTH)[0] == 200
            except OSError:
                return False
        check(wait_for(api_up, 60, 0.5), "Xvnc :3 4096x2160 crf 0 is up")
        v = smoke_rfb.Viewer(port, AUTH, encodings=encs(MODE_H264), full=True)
        v.start_reader()
        d = display.Display(":3")
        root = d.screen().root
        gc = root.create_gc()
        w, h = d.screen().width_in_pixels, d.screen().height_in_pixels
        top = h * 3 // 4
        # Video paints the bottom strip: a white block there.
        root.fill_rectangle(root.create_gc(foreground=d.screen().white_pixel), 64, top + 64, 256, 256)
        d.sync()
        time.sleep(1)   # the block is in a video frame, not in the update that fails below
        check(len(v.video) > 0, f"video paints a block in the bottom strip ({len(v.video)} frames)")
        # Noise over the top three quarters in one CopyArea: one frame far over 4 MiB.
        pm = root.create_pixmap(w, top, d.screen().root_depth)
        rows = 15   # one PutImage stays under the 256 KiB core request limit
        for y in range(0, top, rows):
            pm.put_image(gc, 0, y, w, min(rows, top - y), X.ZPixmap, 24, 0, random.randbytes(w * min(rows, top - y) * 4))
        t_noise = time.monotonic()
        root.copy_area(gc, pm, 0, 0, w, top, 0, 0)
        d.sync()
        check(wait_for(lambda: log_count("over 4 MiB", log) > 0, 60, 0.1),
              "log: video encode failed ... frame over 4 MiB")
        print("".join(ln for ln in open(log, errors="replace") if "video encode failed" in ln), end="", flush=True)
        check(wait_for(lambda: any(t > t_noise and y >= top for t, _, y, _, _ in v.images), 10, 0.1),
              "the idle lossless refresh repaints the video-painted bottom strip as images")
        pm.free()
        n_video = len(v.video)
        t_fill = time.monotonic()
        root.fill_rectangle(root.create_gc(foreground=d.screen().white_pixel), 0, 0, w, h)
        d.sync()
        check(wait_for(lambda: any(t > t_fill for t, *_ in v.images), 60, 0.1) and v.reader_error is None,
              f"the viewer stays in sync and the next updates are images ({v.reader_error!r})")
        check(len(v.video) == n_video, "no video frame after the failure until the viewer asks again")
        t1 = switch(v, MODE_H264)
        time.sleep(0.3)
        root.fill_rectangle(root.create_gc(foreground=d.screen().black_pixel), 0, 0, w, h)
        d.sync()
        check(wait_for(lambda: any(f[0] > t1 for f in v.video), 10, 0.1), "H.264 again after re-sending -1027")
        check([f for f in v.video if f[0] > t1][0][1] == 1, "its first frame is a keyframe (fresh encoder)")
        check(v.reader_error is None, f"viewer stream stayed in sync ({v.reader_error!r})")
        v.close()
        d.close()
    finally:
        if v is not None and v.reader_error is not None:
            print(f"viewer stream out of sync: {v.reader_error!r}", flush=True)
        x3.terminate()
        try:
            x3.wait(10)
        except subprocess.TimeoutExpired:
            x3.kill()
            x3.wait()


def step10():
    log = "/tmp/xvnc5.log"
    x5 = start_xvnc(5, 6905, log, "-geometry", "800x600", *CHART[:1], "hevc", *CHART[2:])
    try:
        rc = x5.wait(10)
    except subprocess.TimeoutExpired:
        x5.kill()
        rc = None
    check(rc not in (None, 0), f"Xvnc with -videoCodec hevc exits non-zero within 10 s (rc {rc})")
    check(log_count("video encoder unavailable: videoCodec is hevc, the only codec is h264", log) > 0,
          "log: videoCodec is hevc, the only codec is h264")

    aside = "/tmp/libavcodec-aside"
    os.makedirs(aside, exist_ok=True)
    moved = []
    try:
        for path in glob.glob(f"{LIBDIR}/libavcodec.so.61*"):
            shutil.move(path, aside)
            moved.append(os.path.basename(path))
        check(bool(moved), f"moved {moved} aside")
        log = "/tmp/xvnc4.log"
        x4 = start_xvnc(4, 6904, log, "-geometry", "800x600", *CHART)
        try:
            rc = x4.wait(10)
        except subprocess.TimeoutExpired:
            x4.kill()
            rc = None
        print("".join(ln for ln in open(log, errors="replace") if "video encoder unavailable" in ln), end="",
              flush=True)
        check(rc not in (None, 0), f"Xvnc without libavcodec exits non-zero within 10 s (rc {rc})")
        check(log_count("KasmVNCLibre: video encoder unavailable", log) > 0, "log: video encoder unavailable")
    finally:
        for name in moved:
            shutil.move(os.path.join(aside, name), LIBDIR)
        shutil.rmtree(aside, ignore_errors=True)


def step11():
    r = subprocess.run("apt-get install -y -qq ffmpeg >/dev/null 2>&1", shell=True)
    check(r.returncode == 0, "ffmpeg installed")
    r = subprocess.run(["ffmpeg", "-v", "error", "-f", "h264", "-i", STREAM, "-f", "null", "-"],
                       capture_output=True, text=True)
    check(r.returncode == 0 and not r.stderr.strip(), f"ffmpeg decodes the step-4 stream cleanly ({r.stderr[-300:]!r})")
    r = subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-select_streams", "v:0", "-show_entries",
                        "stream=nb_read_frames", "-of", "csv=p=0", STREAM], capture_output=True, text=True)
    count = r.stdout.strip()
    check(count == str(state.get("frames")), f"decoded frames {count} == step-4 frame rects {state.get('frames')}")


def step_timeout(signum, frame):
    raise TimeoutError("step took over 300 s (a stalled stream blocks the X client)")


signal.signal(signal.SIGALRM, step_timeout)
failed = []
for n, step in enumerate((step1, step2, step3, step4, step5, step6, step7, step8, step9, step10, step11), 1):
    print(f"--- step {n}: {step.__name__}", flush=True)
    signal.alarm(300)
    try:
        step()
    except (SystemExit, Exception) as e:  # noqa: BLE001  (a failed check exits; report and go on)
        if not isinstance(e, SystemExit):
            print(f"FAIL step {n}: {e!r}", flush=True)
        failed.append(n)
    signal.alarm(0)
if failed:
    print(f"video smoke FAILED steps {failed}", flush=True)
    sys.exit(1)
print("video smoke OK", flush=True)
