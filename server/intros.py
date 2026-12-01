"""Skip-intro / next-episode markers for Nimbus.

Where the markers come from, best first:
  1. "manual"      - the host corrected them in the player (stored by the server, not here).
  2. "chapters"    - container chapters named Intro / Opening / OP / Recap / Previously / Credits / Ending / ED ...
  3. "fingerprint" - audio fingerprints compared across the episodes of one season (like Jellyfin's intro skipper):
                     the longest stretch of identical audio near the start of two episodes is the intro, the one near
                     the end is the credits.
  4. "heuristic"   - credits only: the last black frame near the end (ffmpeg blackdetect, keyframes only), else
                     runtime - 45 s for an episode / a share of the runtime for a film.

Fingerprints: ffmpeg decodes only the audio (resampled INSIDE the filter chain - `-ar` would apply after the
filters and silently change the frame length, the bug once found in subsync.py), splits it into 17 log-spaced
bands, and outputs each band's envelope at 8 frames/s. Each frame becomes a 16-bit hash: bit b is set when the
energy difference between bands b and b+1 grew since the previous frame (Haitsma-Kalker). Matching two episodes:
exact-hash votes propose time shifts, then the longest run of near-identical hashes (Hamming <= 3, short gaps
allowed) along each candidate shift is the shared segment.

Stdlib + ffmpeg only; no numpy needed (the heavy lifting runs inside ffmpeg)."""
import array
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import threading
import time

FPS = 8                      # fingerprint frames per second
NBANDS = 17                  # 17 bands -> 16 bits per frame
DECODE_SR = 5512
INTRO_MIN, INTRO_MAX = 15.0, 150.0
CREDITS_MIN = 10.0
START_WIN, END_WIN = 600.0, 360.0           # seconds analysed at the start / end of a local episode
START_WIN_REMOTE, END_WIN_REMOTE = 300.0, 240.0   # Google Drive & co: read less
MAX_PAIR_PARTNERS = 4
QUICK_WIN = 210.0            # first pass for the episode on screen: just the opening minutes, answer in seconds
FP_LAG = 0.2                 # the band envelopes (3 Hz low-pass) trail the audio by about this much
VERSION = 3                  # bump to invalidate cached results

_NICE = shutil.which("nice")

INTRO_RE = re.compile(r"\b(intro|opening|op|opening (credits|titles)|title sequence|main titles?|theme( song)?)\b", re.I)
RECAP_RE = re.compile(r"\b(recap|previously( on)?|last time|story so far)\b", re.I)
CREDITS_RE = re.compile(r"\b(credits?|ending|ed|outro|end titles?|closing( credits)?)\b", re.I)
PREVIEW_RE = re.compile(r"\b(preview|next (episode|time)|coming up)\b", re.I)


def _cmd(args):
    return ([_NICE, "-n", "15"] + args) if _NICE else args


# ---------------------------------------------------------------- chapters
def chapters(ffprobe, path, timeout=60):
    """[(start, end, title)] from the container, [] when none."""
    if not ffprobe:
        return []
    try:
        r = subprocess.run([ffprobe, "-v", "error", "-print_format", "json", "-show_chapters", str(path)],
                           capture_output=True, text=True, timeout=timeout)
        raw = json.loads(r.stdout or "{}")
    except Exception:
        return []
    out = []
    for c in raw.get("chapters", []) or []:
        try:
            out.append((float(c.get("start_time")), float(c.get("end_time")), (c.get("tags") or {}).get("title") or ""))
        except (TypeError, ValueError):
            continue
    return out


def markers_from_chapters(chs, duration=None):
    """Named chapters -> {intro, recap, credits} (any may be None)."""
    intro = recap = credits = None
    for start, end, title in chs:
        t = (title or "").strip()
        if not t or PREVIEW_RE.search(t):
            continue
        if RECAP_RE.search(t) and recap is None and end > start:
            recap = {"start": round(start, 2), "end": round(end, 2)}
        elif INTRO_RE.search(t) and intro is None and end > start and (end - start) <= 300:
            intro = {"start": round(start, 2), "end": round(end, 2)}
        elif CREDITS_RE.search(t) and (duration is None or start >= duration * 0.5):
            if credits is None or start < credits["start"]:
                credits = {"start": round(start, 2)}
    return {"intro": intro, "recap": recap, "credits": credits}


# ---------------------------------------------------------------- fingerprints
def _band_filter():
    fs = [150.0 * (2600.0 / 150.0) ** (i / (NBANDS - 1)) for i in range(NBANDS)]
    parts = ["[0:a:0]aresample=%d,aformat=sample_fmts=flt:channel_layouts=mono,asplit=%d%s"
             % (DECODE_SR, NBANDS, "".join(f"[a{i}]" for i in range(NBANDS)))]
    for i, f in enumerate(fs):
        parts.append(f"[a{i}]bandpass=f={f:.0f}:width_type=q:w=3,aeval=abs(val(0)):c=same,lowpass=f=3,"
                     f"aresample={FPS}:filter_size=1:linear_interp=0,"
                     f"aformat=sample_fmts=flt:channel_layouts=mono:sample_rates={FPS}[b{i}]")
    parts.append("".join(f"[b{i}]" for i in range(NBANDS)) + f"amerge=inputs={NBANDS}[o]")
    return ";".join(parts)


def band_energies(ffmpeg, path, start, dur, timeout=600):
    """List of per-frame band-energy tuples (log scale) for [start, start+dur)."""
    args = [ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "error"]
    if start > 0:
        args += ["-ss", "%.3f" % start]           # input seek: only the needed window is read (matters on Drive)
    args += ["-t", "%.3f" % dur, "-i", str(path), "-vn", "-sn", "-dn",
             "-filter_complex", _band_filter(), "-map", "[o]", "-f", "f32le", "-"]
    r = subprocess.run(_cmd(args), capture_output=True, timeout=timeout)
    a = array.array("f")
    a.frombytes(r.stdout[: len(r.stdout) - len(r.stdout) % (4 * NBANDS)])
    frames = []
    for i in range(0, len(a), NBANDS):
        frames.append(tuple(math.log(1e-7 + abs(v)) for v in a[i:i + NBANDS]))
    return frames


def audio_start_offset(ffprobe, path, timeout=30):
    """Seconds the first audio stream starts after the file does (delayed audio tracks); 0.0 when unknown."""
    if not ffprobe:
        return 0.0
    try:
        r = subprocess.run([ffprobe, "-v", "error", "-select_streams", "a:0", "-show_entries",
                            "stream=start_time:format=start_time", "-print_format", "json", str(path)],
                           capture_output=True, text=True, timeout=timeout)
        raw = json.loads(r.stdout or "{}")
        a = float(((raw.get("streams") or [{}])[0]).get("start_time") or 0.0)
        f = float((raw.get("format") or {}).get("start_time") or 0.0)
        off = a - f
        return off if 0.0 < off < 30.0 else 0.0
    except Exception:
        return 0.0


def hashes_from_energies(frames):
    """16-bit hash per frame; -1 marks near-silent frames (they never match)."""
    if not frames:
        return []
    tot = sorted(sum(f) for f in frames)
    floor = tot[max(0, int(len(tot) * 0.05))] + 0.5 * NBANDS      # a bit above the quietest 5%
    out = [-1]
    for n in range(1, len(frames)):
        cur, prev = frames[n], frames[n - 1]
        if sum(cur) < floor:
            out.append(-1)
            continue
        h = 0
        for b in range(NBANDS - 1):
            if (cur[b] - cur[b + 1]) - (prev[b] - prev[b + 1]) > 0:
                h |= 1 << b
        out.append(h)
    return out


def _popcount(x):
    return bin(x).count("1")


def longest_common(ha, hb, min_len, max_len, max_ham=3, max_gap=6):
    """Longest shared segment of two hash lists -> (a_start, a_end, b_start, b_end) in frames, or None."""
    if not ha or not hb:
        return None
    index = {}
    for i, h in enumerate(ha):
        if h >= 0:
            index.setdefault(h, []).append(i)
    common = {h for h, v in index.items() if len(v) > 40}           # hashes all over the place (tones, hum)
    votes = {}
    for j, h in enumerate(hb):
        if h < 0 or h in common:
            continue
        for i in index.get(h, ()):
            votes[i - j] = votes.get(i - j, 0) + 1
    if not votes:
        return None
    cands = sorted(votes, key=lambda s: -votes[s])[:6]
    shifts = set()
    for s in cands:
        shifts.update((s - 1, s, s + 1))
    best = None
    for s in shifts:
        j0, j1 = max(0, -s), min(len(hb), len(ha) - s)
        run_start = last_hit = None
        for j in range(j0, j1):
            b = hb[j]
            # two files rarely line up on the same 1/8 s grid: let each frame match its neighbour on either side too,
            # or a fractional offset breaks the run into pieces and the intro "starts" seconds late
            hit = False
            if b >= 0:
                for d in (0, -1, 1):
                    i = j + s + d
                    if 0 <= i < len(ha) and ha[i] >= 0 and _popcount(ha[i] ^ b) <= max_ham:
                        hit = True
                        break
            if hit:
                if run_start is None or j - last_hit > max_gap:
                    run_start = j
                last_hit = j
                ln = last_hit - run_start + 1
                if best is None or ln > best[0]:
                    best = (ln, run_start + s, last_hit + s, run_start, last_hit)
    if best is None:
        return None
    ln = best[0]
    if ln < min_len:
        return None
    if ln > max_len:           # longer than any intro: keep the first max_len (the intro is at the start of it)
        return (best[1], best[1] + max_len - 1, best[3], best[3] + max_len - 1)
    return best[1:]


def extend_back(ha, hb, m, max_frames=4 * FPS, max_ham=5, max_miss=3):
    """A shared stretch that fades in (or opens quietly) only starts matching strictly a beat late: walk its start
    back while the two files still roughly agree. -> m with an earlier a_start / b_start (never later)."""
    if not m:
        return m
    a0, a1, b0, b1 = m
    k = best = miss = 0
    while k < max_frames and a0 - k - 1 >= 0 and b0 - k - 1 >= 0:
        a, b = ha[a0 - k - 1], hb[b0 - k - 1]
        if a >= 0 and b >= 0 and _popcount(a ^ b) <= max_ham:
            best, miss = k + 1, 0
        else:
            miss += 1
            if miss > max_miss:
                break
        k += 1
    # ... and over the near-silent frames right before it (the quiet first notes of a fade-in never hash)
    q = 0
    while q < 6 and a0 - best - 1 >= 0 and b0 - best - 1 >= 0 and (ha[a0 - best - 1] < 0 or hb[b0 - best - 1] < 0):
        best += 1
        q += 1
    return (a0 - best, a1, b0 - best, b1)


# ---------------------------------------------------------------- black frames (credits heuristic)
def black_segments(ffmpeg, path, start, dur, timeout=300):
    """[(black_start, black_end)] in absolute seconds, using keyframes only (cheap even for 4K HEVC)."""
    args = [ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "info", "-skip_frame", "nokey"]
    if start > 0:
        args += ["-ss", "%.3f" % start]
    args += ["-t", "%.3f" % dur, "-copyts", "-i", str(path), "-an", "-sn", "-dn",
             "-vf", "scale=96:-2,blackdetect=d=0:pix_th=0.12:pic_th=0.95", "-f", "null", "-"]
    try:
        r = subprocess.run(_cmd(args), capture_output=True, text=True, timeout=timeout)
    except Exception:
        return []
    out = []
    for m in re.finditer(r"black_start:\s*([\d.]+)\s+black_end:\s*([\d.]+)", r.stderr or ""):
        out.append((float(m.group(1)), float(m.group(2))))
    return out


def silence_segments(ffmpeg, path, start, dur, timeout=300):
    """[(silence_start, silence_end)] in absolute seconds (audio only, cheap)."""
    args = [ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "info"]
    if start > 0:
        args += ["-ss", "%.3f" % start]
    args += ["-t", "%.3f" % dur, "-i", str(path), "-vn", "-sn", "-dn",
             "-af", "aresample=8000,silencedetect=n=-45dB:d=0.6", "-f", "null", "-"]
    try:
        r = subprocess.run(_cmd(args), capture_output=True, text=True, timeout=timeout)
    except Exception:
        return []
    out, cur = [], None
    for line in (r.stderr or "").splitlines():
        m = re.search(r"silence_start:\s*(-?[\d.]+)", line)
        if m:
            cur = float(m.group(1)) + start
            continue
        m = re.search(r"silence_end:\s*([\d.]+)", line)
        if m and cur is not None:
            out.append((cur, float(m.group(1)) + start))
            cur = None
    return out


def credits_heuristic(ffmpeg, path, duration, is_episode, remote=False):
    if not duration or duration < 120:
        return None, "none"
    win = min(duration * 0.5, 300.0 if is_episode else 600.0)
    if ffmpeg and not remote:
        segs = black_segments(ffmpeg, path, max(0.0, duration - win), win)
        lo, hi = (15.0, 240.0) if is_episode else (60.0, 600.0)
        good = [e for s, e in segs if lo <= duration - e <= hi]
        if good:
            pick = max(good) if is_episode else min(good)
            return {"start": round(pick, 2)}, "heuristic"
    if ffmpeg and not remote:
        # no black frame: the credits music usually starts after a pause in the dialogue
        sil = silence_segments(ffmpeg, path, max(0.0, duration - win), win)
        lo, hi = (15.0, 240.0) if is_episode else (60.0, 600.0)
        good = [e for s, e in sil if lo <= duration - e <= hi and e - s >= 0.6]
        if good:
            pick = max(good) if is_episode else min(good)
            return {"start": round(pick, 2)}, "heuristic"
    if is_episode:
        return {"start": round(max(duration * 0.8, duration - 60.0), 2)}, "heuristic"
    return {"start": round(duration - min(600.0, max(150.0, duration * 0.06)), 2)}, "heuristic"


# ---------------------------------------------------------------- the detector (server wires paths + caching in)
class Detector:
    """One background worker; jobs are whole seasons (or one film). Results cached on disk per file version."""

    def __init__(self, data_dir, ffmpeg, ffprobe, busy=None):
        self.dir = os.path.join(str(data_dir), "markers")
        self.fpdir = os.path.join(self.dir, "fp")
        self.ffmpeg, self.ffprobe = ffmpeg, ffprobe
        self.busy = busy or (lambda: False)   # True while the server is remuxing/transcoding a stream
        self.lock = threading.Lock()
        self.queue = []          # list of job dicts (front = urgent)
        self.queued = set()      # job keys
        self.running = None      # key of the job being worked on
        self.running_job = None
        self.pending_files = set()
        self.done_jobs = 0
        self.paused = False
        self._mem = {}
        self._thread = None
        self.changed = threading.Condition()   # notified whenever a result is stored or a job ends (long-polls wait on it)

    # -------- cache
    @staticmethod
    def file_key(path):
        st = os.stat(str(path))
        return hashlib.sha1(f"{os.path.realpath(str(path))}|{st.st_size}|{int(st.st_mtime)}|v{VERSION}".encode()).hexdigest()

    def cached(self, path):
        try:
            k = self.file_key(path)
        except OSError:
            return None
        if k in self._mem:
            return self._mem[k]
        f = os.path.join(self.dir, k + ".json")
        try:
            with open(f, encoding="utf-8") as fh:
                d = json.load(fh)
            self._mem[k] = d
            return d
        except Exception:
            return None

    def store(self, path, result):
        try:
            k = self.file_key(path)
        except OSError:
            return
        os.makedirs(self.dir, exist_ok=True)
        tmp = os.path.join(self.dir, k + ".%s.tmp" % "%d-%d" % (os.getpid(), threading.get_ident()))
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(result, fh)
        os.replace(tmp, os.path.join(self.dir, k + ".json"))
        self._mem[k] = result
        with self.changed:
            self.changed.notify_all()

    def wait_change(self, timeout):
        """Block until some result is stored or a job finishes (or the timeout passes)."""
        with self.changed:
            self.changed.wait(timeout)

    def _store_intro_early(self, e, intro):
        """The intro is known but the credits aren't yet: publish it now so Skip Intro can show straight away."""
        cur = self.cached(e["path"])
        if cur is not None and not cur.get("partial"):
            return
        if cur is not None and cur.get("intro") and not intro:
            return
        self.store(e["path"], {"intro": intro, "recap": None, "credits": None, "source": "fingerprint" if intro else "none",
                               "sources": {"intro": "fingerprint"} if intro else {}, "peers": 0, "partial": True,
                               "at": int(time.time())})

    def _fp(self, path, which, start, dur):
        """Cached hash list for a window ('s' start / 'e' end)."""
        try:
            k = self.file_key(path)
        except OSError:
            return None
        f = os.path.join(self.fpdir, f"{k}-{which}.json")
        try:
            with open(f, encoding="utf-8") as fh:
                d = json.load(fh)
            return d
        except Exception:
            pass
        frames = band_energies(self.ffmpeg, path, start, dur)
        # without a seek the output starts at the first audio sample, which a delayed audio track puts after 0
        t0 = start if start > 0 else audio_start_offset(self.ffprobe, path)
        d = {"start": t0 - FP_LAG, "hashes": hashes_from_energies(frames)}
        os.makedirs(self.fpdir, exist_ok=True)
        with open(f, "w", encoding="utf-8") as fh:
            json.dump(d, fh)
        return d

    # -------- public
    def quick(self, path, duration, is_episode):
        """Chapters only (fast). Returns a result dict or None if chapters don't name anything useful."""
        m = markers_from_chapters(chapters(self.ffprobe, path), duration)
        if m["intro"] or m["credits"] or m["recap"]:
            return dict(m, source="chapters", sources={k: "chapters" for k in ("intro", "recap", "credits") if m[k]})
        return None

    def enqueue(self, key, episodes, is_episode, front=False, background=False):
        """episodes: [{"id", "path", "duration", "remote"}] - the season (or a single film), in the order to work on.
        front: jump the queue (the season being watched). background: precompute - waits while a stream is busy."""
        with self.lock:
            for e in episodes:
                self.pending_files.add(e["id"])
            if key == self.running:
                return
            if key in self.queued:
                if front:   # already waiting at the back: move it to the front
                    for i, j in enumerate(self.queue):
                        if j["key"] == key:
                            j["background"] = False
                            self.queue.insert(0, self.queue.pop(i))
                            break
                return
            job = {"key": key, "episodes": episodes, "episode": is_episode, "background": background and not front}
            self.queued.add(key)
            self.queue.insert(0, job) if front else self.queue.append(job)
            if not (self._thread and self._thread.is_alive()):
                self._thread = threading.Thread(target=self._run, name="intro-markers", daemon=True)
                self._thread.start()

    def is_pending(self, vid):
        return vid in self.pending_files

    def queue_position(self, vid):
        """0 = being worked on now, 1.. = jobs ahead + 1, None = not queued."""
        with self.lock:
            if self.running_job and any(e["id"] == vid for e in self.running_job["episodes"]):
                return 0
            for i, j in enumerate(self.queue):
                if any(e["id"] == vid for e in j["episodes"]):
                    return i + 1
        return None

    def status(self):
        with self.lock:
            cur = self.running_job
            return {"queue": len(self.queue), "running": bool(cur), "paused": self.paused, "done": self.done_jobs,
                    "current": {"key": cur["key"][:120], "episodes": len(cur["episodes"]),
                                "background": bool(cur.get("background"))} if cur else None,
                    "pendingFiles": len(self.pending_files)}

    def _wait_if_busy(self, job):
        """Background precompute never competes with a stream that's being remuxed/transcoded."""
        if not job.get("background"):
            return
        while self.busy():
            with self.lock:
                self.paused = True
                urgent = self.queue and not self.queue[0].get("background")
            if urgent:
                break
            time.sleep(2.0)
        with self.lock:
            self.paused = False

    def _run(self):
        while True:
            with self.lock:
                if not self.queue:
                    self.running = None
                    return
                job = self.queue.pop(0)
                self.queued.discard(job["key"])
                self.running = job["key"]
                self.running_job = job
            try:
                self.process(job)
            except Exception:
                pass
            finally:
                with self.lock:
                    self.running_job = None
                    self.done_jobs += 1
                    still = {e["id"] for j in self.queue for e in j["episodes"]}
                    for e in job["episodes"]:
                        if e["id"] not in still:
                            self.pending_files.discard(e["id"])
                with self.changed:
                    self.changed.notify_all()

    def process(self, job):
        eps = job["episodes"]
        if not job["episode"]:
            for e in eps:
                self._finish_single(e, False)
            return
        usable = [e for e in eps if self.ffmpeg and e.get("duration")]
        # Pass 0 (not for background precompute): the episode on screen is first in the job. Fingerprint only the
        # opening minutes of it and its neighbour, so Skip Intro is known seconds after pressing play; the full
        # windows and the credits follow below.
        if not job.get("background") and len(usable) >= 2:
            try:
                first = usable[0]
                cur = self.cached(first["path"])
                if cur is None:
                    qa = self._fp(first["path"], "q", 0.0, min(QUICK_WIN, first["duration"] * 0.45))
                    for other in usable[1:3]:
                        qb = self._fp(other["path"], "q", 0.0, min(QUICK_WIN, other["duration"] * 0.45))
                        m = extend_back(qa["hashes"], qb["hashes"],
                                        longest_common(qa["hashes"], qb["hashes"], INTRO_MIN * FPS, INTRO_MAX * FPS))
                        # only trust it when the shared stretch ends well inside both windows (not cut off by them)
                        if m and m[1] < len(qa["hashes"]) - 3 * FPS and m[3] < len(qb["hashes"]) - 3 * FPS:
                            self._store_intro_early(first, {"start": round(max(0.0, qa["start"] + m[0] / FPS), 2),
                                                            "end": round(qa["start"] + (m[1] + 1) / FPS, 2)})
                            if self.cached(other["path"]) is None:
                                self._store_intro_early(other, {"start": round(max(0.0, qb["start"] + m[2] / FPS), 2),
                                                                "end": round(qb["start"] + (m[3] + 1) / FPS, 2)})
                            break
            except Exception:
                pass
        # Pass 1: the start of every episode -> intros (published at once), pass 2: the ends -> credits.
        starts, ends = {}, {}
        for e in usable:
            self._wait_if_busy(job)
            sw = min(START_WIN_REMOTE if e.get("remote") else START_WIN, e["duration"] * 0.45)
            try:
                starts[e["id"]] = self._fp(e["path"], "s", 0.0, sw)
            except Exception:
                continue
        ids = [e["id"] for e in eps if e["id"] in starts]
        cand_intro = {i: [] for i in ids}
        cand_credits = {i: [] for i in ids}

        def pairs():
            for x, a in enumerate(ids):
                for b in [ids[(x + d) % len(ids)] for d in range(1, min(len(ids), MAX_PAIR_PARTNERS + 1))]:
                    if b != a:
                        yield a, b
        for a, b in pairs():
            sa, sb = starts[a], starts[b]
            m = extend_back(sa["hashes"], sb["hashes"], longest_common(sa["hashes"], sb["hashes"], INTRO_MIN * FPS, INTRO_MAX * FPS))
            if m:
                cand_intro[a].append((sa["start"] + m[0] / FPS, sa["start"] + (m[1] + 1) / FPS))
                cand_intro[b].append((sb["start"] + m[2] / FPS, sb["start"] + (m[3] + 1) / FPS))
        intros_found = {i: _consensus_interval(cand_intro.get(i, [])) for i in ids}
        # Second chance for episodes where no pair matched (cold open longer than the window partner, quieter mix,
        # a remastered intro...): look for any found intro's audio inside this episode with looser thresholds.
        refs = [(i, iv) for i, iv in intros_found.items() if iv]
        for i in ids:
            if intros_found.get(i) or not refs:
                continue
            sa = starts[i]
            for j, iv in sorted(refs, key=lambda r: abs(ids.index(r[0]) - ids.index(i)))[:6]:
                sb = starts[j]
                b0 = int(round((iv["start"] - sb["start"]) * FPS))
                b1 = int(round((iv["end"] - sb["start"]) * FPS))
                seg = sb["hashes"][max(0, b0):max(0, b1)]
                if len(seg) < 8 * FPS:
                    continue
                m = longest_common(sa["hashes"], seg, max(8 * FPS, len(seg) * 0.45), INTRO_MAX * FPS, max_ham=4, max_gap=10)
                if m:
                    # extend to the reference intro's full length from the matched point
                    a_start = sa["start"] + (m[0] - m[2]) / FPS
                    ln = iv["end"] - iv["start"]
                    if a_start >= -1:
                        intros_found[i] = {"start": round(max(0.0, a_start), 2), "end": round(max(0.0, a_start) + ln, 2),
                                           "verified": "neighbour"}
                        break
        for i in ids:
            iv = intros_found.get(i)
            if iv:
                iv["start"] = round(max(0.0, iv["start"]), 2)
        for e in eps:      # intros are final now: publish them before the (slower) credits pass
            if e["id"] in starts:
                iv = intros_found.get(e["id"])
                self._store_intro_early(e, {"start": iv["start"], "end": iv["end"]} if iv else None)
        for e in usable:
            if e["id"] not in starts:
                continue
            self._wait_if_busy(job)
            ew = min(END_WIN_REMOTE if e.get("remote") else END_WIN, e["duration"] * 0.35)
            try:
                ends[e["id"]] = self._fp(e["path"], "e", max(0.0, e["duration"] - ew), ew)
            except Exception:
                continue
        for a, b in pairs():
            if a not in ends or b not in ends:
                continue
            ea, eb = ends[a], ends[b]
            m = longest_common(ea["hashes"], eb["hashes"], CREDITS_MIN * FPS, 10 ** 6)
            if m:
                cand_credits[a].append(ea["start"] + m[0] / FPS)
                cand_credits[b].append(eb["start"] + m[2] / FPS)
        for e in eps:
            res = self.cached(e["path"]) or {}
            if res.get("source") == "chapters":
                continue
            intro = intros_found.get(e["id"])
            if intro and intro.get("verified"):
                intro = {"start": intro["start"], "end": intro["end"]}
            if not intro and res.get("partial") and res.get("intro"):
                intro = res["intro"]          # found by the quick first pass; keep it
            cstart = _consensus_point(cand_credits.get(e["id"], []))
            sources = {}
            credits = None
            if intro:
                sources["intro"] = "fingerprint"
            if cstart is not None and e.get("duration") and cstart >= e["duration"] * 0.5:
                credits = {"start": round(cstart, 2)}
                sources["credits"] = "fingerprint"
            else:
                credits, src = credits_heuristic(self.ffmpeg, e["path"], e.get("duration"), True, e.get("remote"))
                if credits:
                    sources["credits"] = src
            source = sources.get("intro") or sources.get("credits") or "none"
            self.store(e["path"], {"intro": intro, "recap": None, "credits": credits, "source": source,
                                   "sources": sources, "peers": len(ids), "at": int(time.time())})

    def _finish_single(self, e, is_episode):
        credits, src = credits_heuristic(self.ffmpeg, e["path"], e.get("duration"), is_episode, e.get("remote"))
        self.store(e["path"], {"intro": None, "recap": None, "credits": credits, "source": src if credits else "none",
                               "sources": {"credits": src} if credits else {}, "peers": 0, "at": int(time.time())})


def _consensus_interval(items, tol=2.5):
    """Most-supported (start, end) among pairwise matches; median of its cluster."""
    if not items:
        return None
    best = None
    for s, e in items:
        cl = [(s2, e2) for s2, e2 in items if abs(s2 - s) <= tol]
        if best is None or len(cl) > len(best):
            best = cl
    ss = sorted(x[0] for x in best)
    es = sorted(x[1] for x in best)
    s, e = ss[len(ss) // 2], es[len(es) // 2]
    # the start of an intro is better taken as the earliest well-supported start (a match can start a beat late)
    s = min(s, ss[0] + 1.0)
    if e - s < INTRO_MIN - 1:
        return None
    return {"start": round(s, 2), "end": round(e, 2)}


def _consensus_point(points, tol=3.0):
    if not points:
        return None
    best = None
    for p in points:
        cl = [q for q in points if abs(q - p) <= tol]
        if best is None or len(cl) > len(best):
            best = cl
    best.sort()
    return best[len(best) // 2]
