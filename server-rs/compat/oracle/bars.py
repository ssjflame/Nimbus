"""Burned-in black bar detection (letterbox / pillarbox) for the native player's display-only crop.

The Mac app crops bars itself for files on the Mac's own disk (app/.../BarDetector.swift, same rules as here). Files
on the Google Drive mount are never scanned during playback (every seek is a network round-trip that competes with
the stream), so the server scans them in the background while nothing is playing and the app picks the answer up the
next time the title is opened (GET /api/bars).

Decision rules (keep in sync with BarDetector.decide in Swift):
  * cropdetect with a FRACTIONAL limit (0.094 ~ 24/255): an absolute limit is compared against raw sample values, so
    on 10-bit video (all HDR / most 4K) limited-range black (64) is above 24 and nothing is ever found.
  * the candidate crop is the UNION of every usable sample (never cuts picture that any sample showed);
  * at least half the samples must reach the union edge on each cropped side (otherwise the edge is just dark
    content, or a rare wider scene - IMAX sections - and we don't crop);
  * any full-frame sample (an IMAX-expanded scene) cancels it;
  * it must remove at least 6 % of the height or width.
Dark scenes (cropdetect sees less than the bars) no longer veto a crop: they sit inside the union.
"""
import json
import os
import re
import shutil
import subprocess
import threading
import time

VERSION = 1
LIMIT = "0.094"
MIN_REMOVED = 0.06
TOL = 8
FIRST = [0.15, 0.38, 0.62, 0.85]
REST = [0.04 + i * (0.92 / 11) for i in range(12)]
IDLE_SECONDS = 90          # the native player reported playback within this long → wait

_NICE = shutil.which("nice")
_CROP_RE = re.compile(r"crop=(-?\d+):(-?\d+):(-?\d+):(-?\d+)")


def parse_crop_line(text):
    """Last `crop=W:H:X:Y` in ffmpeg's cropdetect log -> (w, h, x, y) or None (missing / negative = black frame)."""
    m = None
    for m in _CROP_RE.finditer(text or ""):
        pass
    if not m:
        return None
    w, h, x, y = (int(v) for v in m.groups())
    if w <= 0 or h <= 0 or x < 0 or y < 0:
        return None
    return (w, h, x, y)


def usable(c, width, height):
    return c is not None and c[0] > width // 3 and c[1] > height // 3


def union(samples):
    x1 = min(c[2] for c in samples)
    y1 = min(c[3] for c in samples)
    x2 = max(c[2] + c[0] for c in samples)
    y2 = max(c[3] + c[1] for c in samples)
    return (x2 - x1, y2 - y1, x1, y1)


def _even(c, width, height):
    """mod-2 crop inside the frame (chroma-subsampled video can't start/end on odd lines)."""
    w, h, x, y = c
    x += x % 2
    y += y % 2
    w = min(w - (w % 2), width - x)
    h = min(h - (h % 2), height - y)
    w -= w % 2
    h -= h % 2
    return (w, h, x, y)


def _edges_agree(samples, u):
    """Each side that would be cropped must be reached by at least half the samples."""
    w, h, x, y = u
    n = len(samples)
    need = (n + 1) // 2
    checks = []
    checks.append(lambda c: abs(c[2] - x) <= TOL)                      # left
    checks.append(lambda c: abs((c[2] + c[0]) - (x + w)) <= TOL)       # right
    checks.append(lambda c: abs(c[3] - y) <= TOL)                      # top
    checks.append(lambda c: abs((c[3] + c[1]) - (y + h)) <= TOL)       # bottom
    return all(sum(1 for c in samples if chk(c)) >= need for chk in checks)


def full_frame(c, width, height):
    return c[0] >= width - TOL and c[1] >= height - TOL


def removes_enough(c, width, height):
    return (height - c[1]) / float(height) >= MIN_REMOVED or (width - c[0]) / float(width) >= MIN_REMOVED


def quick_reject(samples, width, height):
    """After the first 4 samples: clearly nothing to crop (a full-frame sample, or the union keeps ~everything)."""
    if not samples:
        return True
    if any(full_frame(c, width, height) for c in samples):
        return True
    return not removes_enough(union(samples), width, height)


def decide(samples, width, height):
    """Pure decision step. Returns (w, h, x, y) or None.
    1920x1080 file, 14 samples 1920x800+0+140 and 2 dark ones 1920x620+0+230 -> 1920x800+0+140.
    Any 1920x1080 sample (IMAX scene) -> None. 12 samples 1920x800 + 4 samples 1920x1010 -> None (changing shape)."""
    if len(samples) < 12:
        return None
    if any(full_frame(c, width, height) for c in samples):
        return None
    u = union(samples)
    if not _edges_agree(samples, u):
        return None
    if not removes_enough(u, width, height):
        return None
    u = _even(u, width, height)
    return u if u[0] > 0 and u[1] > 0 else None


def mpv_value(c):
    return "%dx%d+%d+%d" % c if c else None


def sample(ffmpeg, path, at, timeout=20, abort=None):
    args = [ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "info", "-ss", "%.1f" % at, "-i", str(path),
            "-frames:v", "8", "-an", "-sn", "-dn", "-vf", "cropdetect=limit=%s:round=2:reset=0" % LIMIT, "-f", "null", "-"]
    if _NICE:
        args = [_NICE, "-n", "19"] + args
    try:
        p = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL)
    except OSError:
        return None
    out = []
    t = threading.Thread(target=lambda: out.append(p.stderr.read()), daemon=True)
    t.start()
    until = time.time() + timeout
    while p.poll() is None:
        if time.time() > until or (abort and abort()):
            p.kill()
            p.wait()
            return None
        time.sleep(0.1)
    t.join(2)
    text = (out[0] if out else b"").decode("utf-8", "replace")
    return parse_crop_line(text)


def detect(ffmpeg, path, width, height, duration, abort=None, sampler=None):
    """'abort' -> None (gave up), else ('none'|'WxH+X+Y'). sampler(at) is injectable for tests."""
    take = sampler or (lambda at: sample(ffmpeg, path, at, abort=abort))
    samples = []
    for f in FIRST:
        if abort and abort():
            return None
        c = take(duration * f)
        if usable(c, width, height):
            samples.append(c)
    if len(samples) < 3:
        return None
    if quick_reject(samples, width, height):
        return "none"
    for f in REST:
        if abort and abort():
            return None
        c = take(duration * f)
        if usable(c, width, height):
            samples.append(c)
    return mpv_value(decide(samples, width, height)) or "none"


class Scanner:
    """One background worker. Results cached in <data>/bars.json keyed by real path + size."""

    def __init__(self, data_dir, ffmpeg, ffprobe, busy=None):
        self.file = os.path.join(str(data_dir), "bars.json")
        self.ffmpeg, self.ffprobe = ffmpeg, ffprobe
        self.busy = busy or (lambda: False)
        self.lock = threading.Lock()
        self.queue = []
        self.thread = None
        self.last_play = 0.0
        self.state = "idle"
        self._cache = None

    @staticmethod
    def key(path):
        st = os.stat(str(path))
        return "%s|%d|v%d" % (os.path.realpath(str(path)), st.st_size, VERSION)

    def _load(self):
        if self._cache is None:
            try:
                with open(self.file, encoding="utf-8") as fh:
                    self._cache = json.load(fh)
            except Exception:
                self._cache = {}
        return self._cache

    def cached(self, path):
        try:
            k = self.key(path)
        except OSError:
            return None
        with self.lock:
            return self._load().get(k)

    def store(self, path, value):
        try:
            k = self.key(path)
        except OSError:
            return
        with self.lock:
            c = self._load()
            c[k] = value
            if len(c) > 5000:
                for old in list(c)[: len(c) - 5000]:
                    c.pop(old, None)
            tmp = self.file + ".%s.tmp" % "%d-%d" % (os.getpid(), threading.get_ident())
            try:
                with open(tmp, "w", encoding="utf-8") as fh:
                    json.dump(c, fh)
                os.replace(tmp, self.file)
            except OSError:
                pass

    def playing(self):
        """The native player pings while a video plays (POST /api/bars/playing)."""
        self.last_play = time.time()

    def _should_wait(self):
        return self.busy() or time.time() - self.last_play < IDLE_SECONDS

    def enqueue(self, path):
        with self.lock:
            sp = str(path)
            if sp in self.queue:
                return
            self.queue.append(sp)
            if not self.thread or not self.thread.is_alive():
                self.thread = threading.Thread(target=self._run, daemon=True)
                self.thread.start()

    def status(self, path=None):
        with self.lock:
            st = {"queue": len(self.queue), "state": self.state}
            if path is not None:
                st["queued"] = str(path) in self.queue
            return st

    def _probe(self, path):
        if not self.ffprobe:
            return None
        try:
            out = subprocess.run([self.ffprobe, "-v", "error", "-select_streams", "v:0", "-show_entries",
                                  "stream=width,height:stream_tags=rotate:stream_side_data=rotation:format=duration",
                                  "-of", "json", str(path)], capture_output=True, timeout=60).stdout
            d = json.loads(out or b"{}")
            s = (d.get("streams") or [{}])[0]
            rot = 0
            try:
                rot = int(float((s.get("tags") or {}).get("rotate") or 0))
                for sd in s.get("side_data_list") or []:
                    if "rotation" in sd:
                        rot = int(float(sd["rotation"]))
            except (TypeError, ValueError):
                pass
            return int(s.get("width") or 0), int(s.get("height") or 0), float((d.get("format") or {}).get("duration") or 0), rot
        except Exception:
            return None

    def _run(self):
        while True:
            with self.lock:
                if not self.queue:
                    self.state = "idle"
                    return
                path = self.queue[0]
            # (a None result that wasn't an interruption = unreadable file: dropped, not cached, retried next play)
            while self._should_wait():
                self.state = "waiting (playback)"
                time.sleep(5)
            self.state = "scanning"
            res = None
            try:
                if self.cached(path) is None and os.path.isfile(path):
                    info = self._probe(path)
                    if info and info[0] and info[1] and info[2] > 120:
                        w, h, dur, rot = info
                        if rot % 180 != 0:
                            res = "none"       # rotated (phone) video: crop coordinates would be sideways
                        else:
                            res = detect(self.ffmpeg, path, w, h, dur, abort=self._should_wait)
                    else:
                        res = "none"
                    if res is not None:
                        self.store(path, res)
            except Exception:
                res = "none"
            interrupted = res is None and self._should_wait()
            with self.lock:
                if interrupted and self.queue and self.queue[0] == path:
                    continue        # interrupted by playback: keep it at the front, wait, retry
                if path in self.queue:
                    self.queue.remove(path)
