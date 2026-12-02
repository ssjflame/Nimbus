"""Nimbus subtitle auto-sync: line a subtitle file up with the speech in a video.

Stdlib + ffmpeg only (numpy is used when available, purely for speed).

How it works (the same idea as ffsubsync, much simpler):
  1. ffmpeg decodes only the audio, band-passed to the voice range (200-3000 Hz), and its `astats` filter
     prints the loudness of every 100 ms frame. So Python never touches raw samples.
  2. Loudness becomes a "speech-ish" signal (z-scored dB, clipped).
  3. The subtitle cues become a +1 (someone talking) / -1 (silence) signal on the same 100 ms grid.
  4. Cross-correlate the two over offsets of +-OFFSET_RANGE seconds, for a handful of frame-rate
     conversion factors (23.976<->25 etc. cause steady drift), coarse at 1 s then refined at 0.1 s.
  5. Confidence = how far the best peak stands above all the other offsets (a z-score squashed to 0..1).

Result model:  video_time = scale * subtitle_time + offset
For long files on slow disks (e.g. a Google Drive mount) only a window at the start and one near the end are
decoded, which is also enough to measure frame-rate drift.
"""
import hashlib
import os
import json
import math
import re
import subprocess
import threading
import time

try:
    import numpy as _np
except Exception:  # pragma: no cover - numpy is optional
    _np = None

FRAME = 0.1                     # seconds per analysis frame
OFFSET_RANGE = 60.0             # search +- this many seconds
FULL_DECODE_MAX = 30 * 60       # decode whole files up to 30 min (local files)
HEAD_WINDOW = 12 * 60           # otherwise: first 12 minutes ...
TAIL_WINDOW = 4 * 60            # ... plus the last 4 minutes
SCALES = [1.0,
          25 / 23.976, 23.976 / 25,
          25 / 24, 24 / 25,
          24 / 23.976, 23.976 / 24,
          29.97 / 23.976, 23.976 / 29.97,
          30 / 25, 25 / 30,
          29.97 / 25, 25 / 29.97]
APPLY_CONFIDENCE = 0.5          # background auto-apply threshold

_TS = re.compile(r"(?:(\d+):)?(\d{1,2}):(\d{2})[.,](\d{1,3})\s*-->\s*(?:(\d+):)?(\d{1,2}):(\d{2})[.,](\d{1,3})")


def _secs(h, m, s, ms):
    return int(h or 0) * 3600 + int(m) * 60 + int(s) + int(ms.ljust(3, "0")) / 1000.0


def parse_cues(text):
    """[(start, end), ...] from SRT or WebVTT text."""
    out = []
    for m in _TS.finditer(text):
        a = _secs(*m.group(1, 2, 3, 4))
        b = _secs(*m.group(5, 6, 7, 8))
        if b > a:
            out.append((a, b))
    out.sort()
    return out


def last_cue_end(text):
    cues = parse_cues(text)
    return cues[-1][1] if cues else 0.0


# ---------------------------------------------------------------- audio side
_LVL = re.compile(r"RMS_level=(-?[\d.]+|-inf|inf|nan)")


def _levels(ffmpeg, path, start, dur, timeout):
    """Loudness (dB) of each 100 ms frame of [start, start+dur) as a list (None = digital silence)."""
    args = [ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "error"]
    if start > 0:
        args += ["-ss", f"{start:.3f}"]
    args += ["-i", str(path)]
    if dur:
        args += ["-t", f"{dur:.3f}"]
    # Resample INSIDE the filter graph: "-ar" only applies after the filters, so with a 48 kHz source an
    # 800-sample frame would be 16.7 ms instead of 100 ms and every measured offset would be off by 6x.
    args += ["-vn", "-sn", "-dn", "-map", "0:a:0",
             "-af", "aresample=8000,aformat=sample_fmts=fltp:channel_layouts=mono,"
                    "highpass=f=200,lowpass=f=3000,asetnsamples=n=800:p=0,"
                    "astats=metadata=1:reset=1:measure_overall=RMS_level:measure_perchannel=none,"
                    "ametadata=print:key=lavfi.astats.Overall.RMS_level:file=-",
             "-f", "null", "-"]
    r = subprocess.run(args, capture_output=True, timeout=timeout)
    if r.returncode != 0:
        raise RuntimeError("ffmpeg couldn't read the audio: " + r.stderr.decode("utf-8", "replace")[-300:])
    # place each level by its pts_time (robust to the frame size and to gaps), on the FRAME grid
    out = []
    t = None
    for line in r.stdout.decode("utf-8", "replace").splitlines():
        if line.startswith("frame:"):
            m = re.search(r"pts_time:\s*(-?[\d.]+)", line)
            t = float(m.group(1)) if m else None
            continue
        m = _LVL.search(line)
        if not m:
            continue
        try:
            f = float(m.group(1))
            v = f if math.isfinite(f) else None
        except ValueError:
            v = None
        i = len(out) if t is None else int(round(t / FRAME))
        if i < 0:
            continue
        while len(out) < i:
            out.append(None)
        if i == len(out):
            out.append(v)
        else:
            out[i] = v
    return out


def _speech_signal(levels):
    """z-scored dB, clipped to [-2, 2]; silence -> -2."""
    vals = [v for v in levels if v is not None]
    if len(vals) < 50:
        return [0.0] * len(levels)
    vals.sort()
    # robust centre/spread: median and inter-quartile range
    med = vals[len(vals) // 2]
    iqr = max(3.0, vals[(3 * len(vals)) // 4] - vals[len(vals) // 4])
    out = []
    for v in levels:
        if v is None:
            out.append(-2.0)
        else:
            z = (v - med) / iqr * 1.35
            out.append(max(-2.0, min(2.0, z)))
    # light smoothing (3 frames) so a single loud frame doesn't dominate
    sm = out[:]
    for i in range(1, len(out) - 1):
        sm[i] = (out[i - 1] + out[i] + out[i + 1]) / 3.0
    return sm


def audio_windows(ffmpeg, path, duration, full_ok=True, timeout=600):
    """[(window_start_seconds, speech_signal_list), ...]"""
    if duration and (full_ok and duration <= FULL_DECODE_MAX or duration <= HEAD_WINDOW + TAIL_WINDOW + 60):
        return [(0.0, _speech_signal(_levels(ffmpeg, path, 0, 0, timeout)))]
    wins = [(0.0, HEAD_WINDOW)]
    if duration:
        wins.append((max(HEAD_WINDOW, duration - TAIL_WINDOW), TAIL_WINDOW))
    return [(s, _speech_signal(_levels(ffmpeg, path, s, d, timeout))) for s, d in wins]


# ---------------------------------------------------------------- subtitle side
def _sub_value(cues, n_frames, window_start, offset, scale):
    """Subtitle activity (+1 talking / -1 silent) for the window frames, given video = scale*sub + offset."""
    out = [-1.0] * n_frames
    for a, b in cues:
        va = scale * a + offset - window_start
        vb = scale * b + offset - window_start
        i0 = max(0, int(math.floor(va / FRAME)))
        i1 = min(n_frames, int(math.ceil(vb / FRAME)))
        for i in range(i0, i1):
            out[i] = 1.0
    return out


def _score_py(windows, cues, offset, scale):
    tot = 0.0
    n = 0
    for ws, sig in windows:
        sv = _sub_value(cues, len(sig), ws, offset, scale)
        tot += sum(x * y for x, y in zip(sig, sv))
        n += len(sig)
    return tot / max(n, 1)


def _search_numpy(windows, cues, scales):
    """Exact cross-correlation per scale via FFT. Returns list of (score, offset, scale) on the 0.1 s grid."""
    np = _np
    pad = int(OFFSET_RANGE / FRAME)
    results = []
    for sc in scales:
        total = None
        for ws, sig in windows:
            a = np.asarray(sig, dtype=np.float64)
            n = len(a)
            # subtitle signal at offset 0, over [ws - range, ws + n*FRAME + range]
            m = n + 2 * pad
            s = -np.ones(m)
            base = ws - OFFSET_RANGE
            for st, en in cues:
                i0 = int(math.floor((sc * st - base) / FRAME))
                i1 = int(math.ceil((sc * en - base) / FRAME))
                if i1 <= 0 or i0 >= m:
                    continue
                s[max(0, i0):min(m, i1)] = 1.0
            # corr[k] = sum_i a[i] * s[i + 2*pad - k]  ->  offset = (k - pad) * FRAME
            size = 1
            while size < m + n:
                size *= 2
            fa = np.fft.rfft(a[::-1], size)
            fs = np.fft.rfft(s, size)
            full = np.fft.irfft(fa * fs, size)
            # full[j] = sum_i a[n-1-i'] ... ; index for shift t (s starting at t): j = t + n - 1
            ts = np.arange(0, 2 * pad + 1)
            vals = full[ts + n - 1]          # vals[t] = sum_i a[i] * s[i + t]
            # s index i + t corresponds to video time ws + i*F when sub shifted by offset = (pad - t)*F
            corr = vals[::-1]                # corr[k] for offset (k - pad)*F
            total = corr if total is None else total + corr
        nframes = sum(len(sig) for _, sig in windows)
        total = total / max(nframes, 1)
        for k in range(len(total)):
            results.append((float(total[k]), (k - pad) * FRAME, sc))
    return results


def find_offset(windows, cues, scales=None):
    """Best (offset, scale, confidence, details)."""
    scales = scales or SCALES
    if not cues or not windows or not any(len(s) for _, s in windows):
        return 0.0, 1.0, 0.0, {"reason": "nothing to compare"}
    if _np is not None:
        res = _search_numpy(windows, cues, scales)
        by_scale = {}
        for sc_, off, sc in res:
            by_scale.setdefault(sc, []).append((sc_, off))
        best = max(res)
        best_score, best_off, best_sc = best
        curve = [s for s, _ in by_scale[best_sc]]
    else:
        # coarse: 1 s steps for every scale, using 0.5 s-downsampled signals
        def down(sig, k=5):
            return [sum(sig[i:i + k]) / len(sig[i:i + k]) for i in range(0, len(sig), k)]
        coarse_w = [(ws, down(sig)) for ws, sig in windows]
        global FRAME
        old = FRAME
        FRAME = old * 5
        try:
            cand = []
            for sc in scales:
                for o in range(-int(OFFSET_RANGE), int(OFFSET_RANGE) + 1):
                    cand.append((_score_py(coarse_w, cues, float(o), sc), float(o), sc))
        finally:
            FRAME = old
        cand.sort(reverse=True)
        best_sc = cand[0][2]
        curve = [c[0] for c in cand if c[2] == best_sc]
        # refine top 3 candidates at 0.1 s
        best = None
        for _, o, sc in cand[:3]:
            for d in range(-12, 13):
                off = o + d * 0.1
                s = _score_py(windows, cues, off, sc)
                if best is None or s > best[0]:
                    best = (s, off, sc)
        best_score, best_off, best_sc = best
    # confidence: peak z-score against the rest of the curve for the winning scale
    mean = sum(curve) / len(curve)
    var = sum((c - mean) ** 2 for c in curve) / len(curve)
    sd = math.sqrt(var) or 1e-9
    z = (best_score - mean) / sd
    conf = max(0.0, min(1.0, (z - 3.0) / 5.0))
    if best_score <= 0:
        conf = min(conf, 0.2)
    return round(best_off, 2), round(best_sc, 6), round(conf, 3), {"z": round(z, 2), "score": round(best_score, 4)}


# ---------------------------------------------------------------- top level + cache
_cache_lock = threading.Lock()


def sync(ffmpeg, video_path, sub_text, duration=0.0, cache_file=None, file_key="", remote=False):
    """Run (or fetch cached) auto-sync. Returns dict(offset, scale, confidence, method, seconds)."""
    cues = parse_cues(sub_text)
    key = hashlib.sha1((file_key + "|" + hashlib.sha1(sub_text.encode("utf-8", "replace")).hexdigest()).encode()).hexdigest()
    cache = {}
    if cache_file is not None:
        with _cache_lock:
            try:
                cache = json.loads(cache_file.read_text("utf-8"))
            except Exception:
                cache = {}
        if key in cache:
            return dict(cache[key], cached=True)
    t0 = time.time()
    if len(cues) < 10:
        res = {"offset": 0.0, "scale": 1.0, "confidence": 0.0, "method": "none", "reason": "too few subtitle lines"}
    else:
        wins = audio_windows(ffmpeg, video_path, duration, full_ok=not remote)
        off, sc, conf, info = find_offset(wins, cues)
        method = "audio" if abs(sc - 1.0) < 1e-6 else "fps"
        if conf < 0.05:
            method = "none"
        res = {"offset": off, "scale": sc, "confidence": conf, "method": method, **info}
    res["seconds"] = round(time.time() - t0, 2)
    if cache_file is not None:
        with _cache_lock:
            try:
                cache = json.loads(cache_file.read_text("utf-8"))
            except Exception:
                cache = {}
            cache[key] = res
            if len(cache) > 500:
                for k in list(cache)[:100]:
                    cache.pop(k, None)
            cache_file.parent.mkdir(parents=True, exist_ok=True)
            tmp = cache_file.with_name(cache_file.name + ".%s.tmp" % "%d-%d" % (os.getpid(), threading.get_ident()))
            tmp.write_text(json.dumps(cache), "utf-8")
            tmp.replace(cache_file)
    return res


def scale_text(text, scale):
    """Multiply every SRT/VTT timestamp by `scale` (frame-rate fix). Offsets are applied by the player."""
    if abs(scale - 1.0) < 1e-6:
        return text

    def fmt(t, sep):
        t = max(0.0, t)
        h = int(t // 3600)
        m = int((t % 3600) // 60)
        s = t - h * 3600 - m * 60
        whole = int(s)
        ms = int(round((s - whole) * 1000))
        if ms == 1000:
            whole, ms = whole + 1, 0
        return f"{h:02d}:{m:02d}:{whole:02d}{sep}{ms:03d}"

    def rep(m):
        sep = "," if "," in m.group(0).split("-->")[0] else "."
        a = _secs(*m.group(1, 2, 3, 4)) * scale
        b = _secs(*m.group(5, 6, 7, 8)) * scale
        return f"{fmt(a, sep)} --> {fmt(b, sep)}"

    return _TS.sub(rep, text)
