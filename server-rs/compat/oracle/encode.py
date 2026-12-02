"""Shrink library files: a persistent, resumable encode queue (Python 3.9, stdlib + ffmpeg).

Design
------
* One job at a time; unlimited queue persisted in <data>/encode/queue.json (rewritten atomically after every change).
* Video is encoded in fixed-length chunks (CHUNK_SECONDS) with an exact frame count each, written as
  chunk_NNN.part.mkv and renamed to chunk_NNN.mkv when finished -> a crash/quit only loses the chunk in progress.
* Audio is one separate (cheap) pass, then everything is muxed with the source's subtitles/chapters/metadata.
* Verify (duration, stream counts, clean decode at start + end) BEFORE the original is touched; local originals go to
  the macOS Trash, Google Drive originals go to Drive's trash via rclone after the new file was uploaded and checked.
* CPU modes: background (efficiency cores via `taskpolicy -c background`, nice 19, few x265 threads),
  balanced (nice 10, about half the cores), full (normal priority, every core).

server.py wires this up with init(ctx) - see the ctx keys used below - so this module has no import-time side effects.
"""
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import threading
import time
import uuid
from pathlib import Path

CHUNK_SECONDS = int(os.environ.get("NIMBUS_ENCODE_CHUNK") or 180)   # tests use a few seconds
SAMPLE_COUNT = 4
SAMPLE_SECONDS = 6
MODES = ("background", "balanced", "full")
# How much slower than full speed each mode runs on a base M4 (4P+6E). Background is pinned to the efficiency cores.
MODE_FACTOR = {"full": 1.0, "balanced": 0.62, "background": 0.30}
CRF = {"4k": 20, "1080p": 19, "720p": 20}
TARGET_W = {"4k": 3840, "1080p": 1920, "720p": 1280}
TARGET_H = {"4k": 2160, "1080p": 1080, "720p": 720}
AUDIO = {
    "keep": {"label": "Original audio", "kbps": None},
    "opus71": {"label": "Transparent 7.1 (Opus 768 kbps)", "kbps": 768, "channels": 8},
    "eac351": {"label": "Streaming 5.1 (Dolby Digital Plus 640 kbps)", "kbps": 640, "channels": 6},
    "aac20": {"label": "Stereo (AAC 256 kbps)", "kbps": 256, "channels": 2},
}
VIDEO = {
    "keep": "Keep original video",
    "4k": "4K · HEVC 10-bit (x265 slow)",
    "1080p": "1080p · HEVC 10-bit (x265 slow)",
    "720p": "720p · HEVC 10-bit (x265 slow)",
}
DEFAULT_SETTINGS = {"video": "keep", "hdr": "keep", "audio": "keep", "audioTracks": None,
                    "keepOriginalAudio": False, "subs": None,
                    # which tracks stay (see select_tracks): rules, or explicit languages (season-wide), or per-track lists
                    "audioRule": None, "audioLangs": None, "subRule": None, "subLangs": None, "subTracks": None,
                    "keepCommentary": None, "keepForced": None}
# Host-wide defaults for the track rules (config "encode_defaults"); "smart" audio = English + the title's original
# language, "english" subs = English (full, SDH, forced) only.
TRACK_DEFAULTS = {"audioRule": "smart", "subRule": "english", "keepCommentary": False, "keepForced": True,
                  "extraAudioLangs": [], "extraSubLangs": []}
AUDIO_RULES = ("smart", "all", "primary")
SUB_RULES = ("english", "smart", "all", "none")
PRESETS = [
    {"key": "loved", "name": "Loved", "desc": "Keep everything exactly as it is", "settings": None},
    {"key": "tidy", "name": "Tidy tracks only", "desc": "Remove extra languages & subtitles — no re-encode, lossless",
     "settings": {"video": "keep", "audio": "keep"}},
    {"key": "fine", "name": "Fine", "desc": "Picture untouched, audio to transparent 7.1",
     "settings": {"video": "keep", "audio": "opus71"}},
    {"key": "mid", "name": "Mid", "desc": "1080p best quality, transparent 7.1",
     "settings": {"video": "1080p", "audio": "opus71"}},
    {"key": "archive", "name": "Archive", "desc": "720p, streaming 5.1 — smallest",
     "settings": {"video": "720p", "audio": "eac351"}},
    {"key": "custom", "name": "Custom", "desc": "Pick video and audio yourself", "settings": {}},
]
STATES_ACTIVE = ("queued", "running", "paused", "verifying", "uploading", "replacing")
STATES_DONE = ("done", "failed", "cancelled")

_ctx = {}
_lock = threading.RLock()
_wake = threading.Event()
_q = {"loaded": False, "mode": "background", "paused": False, "jobs": []}
_proc = {"p": None, "job": None}           # running ffmpeg / rclone, so pause/cancel/mode can reach it
_est = {}                                   # estimate key -> {status, progress, result, error}
_worker = {"t": None}
_caps_cache = {"at": 0, "v": None}


# ---------------------------------------------------------------- setup / small helpers
def init(ctx):
    """ctx: data_dir, ffmpeg, ffprobe, lib_path(vid)->Path, inside_lib(p), rel(p)->vid, media_info(vid)->dict,
    is_remote(path)->bool, title_of(vid)->str, remap(old_vid, new_vid), invalidate(), load_config()->dict."""
    _ctx.update(ctx)
    with _lock:
        _load()
        for j in _q["jobs"]:   # a running job at shutdown resumes from its last finished chunk
            if j["state"] in ("running", "verifying", "uploading", "replacing"):
                j["state"], j["reason"] = "queued", "Resuming after restart"
        _save()
    _start_worker()


def _dir():
    d = Path(_ctx["data_dir"]) / "encode"
    d.mkdir(parents=True, exist_ok=True)
    return d


def work_root():
    d = _dir() / "work"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _qfile():
    return _dir() / "queue.json"


def _load():
    if _q["loaded"]:
        return
    try:
        d = json.loads(_qfile().read_text("utf-8"))
        _q["mode"] = d.get("mode") if d.get("mode") in MODES else "background"
        _q["paused"] = bool(d.get("paused"))
        _q["jobs"] = [j for j in d.get("jobs", []) if isinstance(j, dict) and j.get("id")]
    except Exception:
        pass
    _q["loaded"] = True


def _save():
    f = _qfile()
    tmp = f.with_name(f.name + ".%s.tmp" % "%d-%d" % (os.getpid(), threading.get_ident()))
    tmp.write_text(json.dumps({"mode": _q["mode"], "paused": _q["paused"], "jobs": _q["jobs"]}, indent=1), "utf-8")
    os.replace(tmp, f)


def _log(job, msg):
    try:
        lf = _dir() / "logs"
        lf.mkdir(exist_ok=True)
        with open(lf / (job["id"] + ".log"), "a", encoding="utf-8") as fh:
            fh.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg.rstrip() + "\n")
    except Exception:
        pass


def job_log(job_id):
    if not re.fullmatch(r"[0-9a-f]{12}", str(job_id or "")):
        raise ValueError("Unknown job")
    f = _dir() / "logs" / (job_id + ".log")
    return f.read_text("utf-8") if f.exists() else ""


def _have_bin(name):
    return shutil.which(name) is not None


def _ff():
    return _ctx.get("ffmpeg") or shutil.which("ffmpeg")


def _fp():
    return _ctx.get("ffprobe") or shutil.which("ffprobe")


def _cfg():
    try:
        return _ctx["load_config"]() or {}
    except Exception:
        return {}


def free_bytes(p=None):
    try:
        return shutil.disk_usage(str(p or work_root())).free
    except Exception:
        return 0


def _cores():
    total = os.cpu_count() or 4
    perf = eff = None
    try:
        out = subprocess.run(["sysctl", "-n", "hw.perflevel0.physicalcpu", "hw.perflevel1.physicalcpu"],
                             capture_output=True, text=True, timeout=3).stdout.split()
        if len(out) == 2:
            perf, eff = int(out[0]), int(out[1])
    except Exception:
        pass
    return {"total": total, "perf": perf, "eff": eff}


def caps(force=False):
    now = time.time()
    if not force and _caps_cache["v"] and now - _caps_cache["at"] < 60:
        v = dict(_caps_cache["v"])
        v["freeBytes"] = free_bytes()
        return v
    ff = _ff()
    enc = filt = ""
    x265v = None
    if ff:
        try:
            enc = subprocess.run([ff, "-hide_banner", "-encoders"], capture_output=True, text=True, timeout=20).stdout
            filt = subprocess.run([ff, "-hide_banner", "-filters"], capture_output=True, text=True, timeout=20).stdout
        except Exception:
            pass
        if " libx265 " in enc:
            try:
                r = subprocess.run([ff, "-hide_banner", "-f", "lavfi", "-i", "color=black:s=64x64:d=0.04", "-frames:v", "1",
                                    "-c:v", "libx265", "-f", "null", "-"], capture_output=True, text=True, timeout=30)
                m = re.search(r"x265 \[info\]: HEVC encoder version ([\w.+-]+)", r.stderr)
                x265v = m.group(1) if m else "yes"
            except Exception:
                x265v = "yes"
    has = lambda name: re.search(r"\s%s\s" % re.escape(name), enc) is not None
    hasf = lambda name: re.search(r"\s%s\s" % re.escape(name), filt) is not None
    v = {"available": bool(ff and x265v), "ffmpeg": bool(ff), "x265": {"ok": bool(x265v), "version": x265v},
         "opus": has("libopus"), "eac3": has("eac3"), "aac": has("aac"), "vmaf": hasf("libvmaf"),
         "zscale": hasf("zscale"), "tonemap": hasf("tonemap"), "taskpolicy": _have_bin("taskpolicy"),
         "rclone": _have_bin("rclone"), "workDir": str(work_root()), "freeBytes": free_bytes(), "cores": _cores(),
         "defaultMode": "background", "presets": PRESETS, "trackDefaults": track_defaults(),
         "audioRules": list(AUDIO_RULES), "subRules": list(SUB_RULES),
         "videoOptions": [{"key": k, "label": l} for k, l in VIDEO.items()],
         "audioOptions": [{"key": k, "label": a["label"], "kbps": a["kbps"]} for k, a in AUDIO.items()]}
    if not ff:
        v["reason"] = "ffmpeg isn't installed (brew install ffmpeg)"
    elif not x265v:
        v["reason"] = "This ffmpeg has no x265 encoder"
    _caps_cache.update(at=now, v=v)
    return dict(v)


# ---------------------------------------------------------------- settings
def track_defaults():
    d = dict(TRACK_DEFAULTS)
    cfg = _cfg().get("encode_defaults") or {}
    if isinstance(cfg, dict):
        if cfg.get("audioRule") in AUDIO_RULES:
            d["audioRule"] = cfg["audioRule"]
        if cfg.get("subRule") in SUB_RULES:
            d["subRule"] = cfg["subRule"]
        for k in ("keepCommentary", "keepForced"):
            if isinstance(cfg.get(k), bool):
                d[k] = cfg[k]
        for k in ("extraAudioLangs", "extraSubLangs"):
            if isinstance(cfg.get(k), list):
                d[k] = sorted({norm_lang(x) for x in cfg[k] if norm_lang(x) != "und"})
    return d


def set_track_defaults(new):
    """Save host-wide track defaults (validated) into config.json; returns the effective defaults."""
    if not isinstance(new, dict):
        raise ValueError("Bad defaults")
    cur = track_defaults()
    if "audioRule" in new:
        if new["audioRule"] not in AUDIO_RULES:
            raise ValueError("Unknown audio rule")
        cur["audioRule"] = new["audioRule"]
    if "subRule" in new:
        if new["subRule"] not in SUB_RULES:
            raise ValueError("Unknown subtitle rule")
        cur["subRule"] = new["subRule"]
    for k in ("keepCommentary", "keepForced"):
        if k in new:
            cur[k] = bool(new[k])
    for k in ("extraAudioLangs", "extraSubLangs"):
        if k in new:
            if not isinstance(new[k], list):
                raise ValueError("%s must be a list of language codes" % k)
            cur[k] = sorted({norm_lang(x) for x in new[k] if norm_lang(x) != "und"})[:20]
    save = _ctx.get("save_config")
    if not save:
        raise ValueError("Saving settings isn't available")
    cfg = dict(_cfg())
    cfg["encode_defaults"] = cur
    save(cfg)
    _caps_cache["at"] = 0
    return track_defaults()


def _lang_list(v, what):
    if v is None:
        return None
    if not isinstance(v, list):
        raise ValueError("%s must be a list of language codes" % what)
    out = []
    for x in v:
        c = norm_lang(x)
        if c not in out:
            out.append(c)
    return out


def _index_actions(v, allowed, what):
    if not isinstance(v, list):
        return None
    clean = []
    for t in v:
        try:
            idx, act = int(t.get("index")), str(t.get("action") or "")
        except Exception:
            raise ValueError("Bad %s list" % what)
        if act not in allowed or idx < 0:
            raise ValueError("Bad %s action" % what)
        clean.append({"index": idx, "action": act})
    return clean


def resolve_settings(preset=None, settings=None):
    preset = (preset or "custom").lower()
    if preset == "loved":
        raise ValueError("“Loved” keeps the file as it is — nothing to do")
    base = dict(DEFAULT_SETTINGS)
    p = next((x for x in PRESETS if x["key"] == preset), None)
    if p is None:
        raise ValueError("Unknown preset")
    base.update(p["settings"] or {})
    settings = settings or {}
    for k, v in settings.items():
        if k in DEFAULT_SETTINGS:
            base[k] = v
    if base["video"] not in VIDEO:
        raise ValueError("Unknown video option")
    if base["audio"] not in AUDIO:
        raise ValueError("Unknown audio option")
    base["hdr"] = "sdr" if base.get("hdr") == "sdr" else "keep"
    td = track_defaults()
    # --- audio: per-track list (one file) > language list (season-wide) > rule
    at = base.get("audioTracks")
    if isinstance(at, list):
        clean = _index_actions(at, ("keep", "convert", "drop"), "audio track")
        if clean and all(t["action"] == "drop" for t in clean):
            raise ValueError("At least one audio track has to stay")
        base["audioTracks"] = clean
    else:
        base["audioTracks"] = None
        if at in ("all", "primary") and not settings.get("audioRule"):
            base["audioRule"] = at                      # older clients: audioTracks "all" / "primary"
    base["audioLangs"] = _lang_list(base.get("audioLangs"), "audioLangs")
    if base["audioLangs"] is not None and not base["audioLangs"]:
        raise ValueError("At least one audio language has to stay")
    if base.get("audioRule") not in AUDIO_RULES:
        base["audioRule"] = td["audioRule"]
    # --- subtitles
    base["subTracks"] = _index_actions(base.get("subTracks"), ("keep", "drop"), "subtitle track")
    base["subLangs"] = _lang_list(base.get("subLangs"), "subLangs")
    sr = base.get("subRule")
    if sr not in SUB_RULES:
        legacy = base.get("subs")
        sr = "none" if legacy == "none" else ("all" if legacy == "all" and "subs" in settings else td["subRule"])
    base["subRule"] = sr
    base.pop("subs", None)
    base["subs"] = "none" if sr == "none" else "rule"
    base["keepCommentary"] = bool(td["keepCommentary"] if base.get("keepCommentary") is None else base["keepCommentary"])
    base["keepForced"] = bool(td["keepForced"] if base.get("keepForced") is None else base["keepForced"])
    base["extraAudioLangs"] = td["extraAudioLangs"]
    base["extraSubLangs"] = td["extraSubLangs"]
    base["keepOriginalAudio"] = bool(base.get("keepOriginalAudio")) and base["audio"] != "keep"
    if base["video"] == "keep":
        base["hdr"] = "keep"
    return preset, base


def _settings_key(s):
    keys = sorted(set(DEFAULT_SETTINGS) | {"extraAudioLangs", "extraSubLangs"})
    return json.dumps({k: s.get(k) for k in keys}, sort_keys=True)


# ---------------------------------------------------------------- languages
_B2T = {"fre": "fra", "ger": "deu", "chi": "zho", "dut": "nld", "cze": "ces", "gre": "ell", "per": "fas", "rum": "ron",
        "slo": "slk", "alb": "sqi", "arm": "hye", "baq": "eus", "bur": "mya", "geo": "kat", "ice": "isl", "mac": "mkd",
        "mao": "mri", "may": "msa", "tib": "bod", "wel": "cym", "scc": "srp", "scr": "hrv"}
_2TO3 = {"en": "eng", "ja": "jpn", "ko": "kor", "fr": "fra", "de": "deu", "es": "spa", "it": "ita", "pt": "por",
         "zh": "zho", "cn": "zho", "ru": "rus", "hi": "hin", "ar": "ara", "nl": "nld", "sv": "swe", "da": "dan",
         "no": "nor", "nb": "nob", "nn": "nno", "fi": "fin", "pl": "pol", "tr": "tur", "th": "tha", "id": "ind",
         "ms": "msa", "vi": "vie", "he": "heb", "iw": "heb", "el": "ell", "cs": "ces", "hu": "hun", "ro": "ron",
         "uk": "ukr", "ta": "tam", "te": "tel", "tl": "tgl", "fil": "tgl", "bn": "ben", "fa": "fas", "ur": "urd",
         "sk": "slk", "sl": "slv", "hr": "hrv", "sr": "srp", "bg": "bul", "ca": "cat", "eu": "eus", "gl": "glg",
         "is": "isl", "lt": "lit", "lv": "lav", "et": "est", "ml": "mal", "kn": "kan", "mr": "mar", "pa": "pan",
         "gu": "guj", "cy": "cym", "ga": "gle", "af": "afr", "sw": "swa", "zu": "zul"}
_LANG_NAME = {"eng": "English", "jpn": "Japanese", "kor": "Korean", "fra": "French", "deu": "German", "spa": "Spanish",
              "ita": "Italian", "por": "Portuguese", "zho": "Chinese", "rus": "Russian", "hin": "Hindi", "ara": "Arabic",
              "nld": "Dutch", "swe": "Swedish", "dan": "Danish", "nor": "Norwegian", "nob": "Norwegian Bokmål",
              "fin": "Finnish", "pol": "Polish", "tur": "Turkish", "tha": "Thai", "ind": "Indonesian", "msa": "Malay",
              "vie": "Vietnamese", "heb": "Hebrew", "ell": "Greek", "ces": "Czech", "hun": "Hungarian", "ron": "Romanian",
              "ukr": "Ukrainian", "tam": "Tamil", "tel": "Telugu", "tgl": "Filipino", "ben": "Bengali", "fas": "Persian",
              "slk": "Slovak", "slv": "Slovenian", "hrv": "Croatian", "srp": "Serbian", "bul": "Bulgarian",
              "cat": "Catalan", "isl": "Icelandic", "und": "Unknown language"}
_COUNTRY_LANG = {"JP": "jpn", "KR": "kor", "CN": "zho", "TW": "zho", "HK": "zho", "FR": "fra", "DE": "deu",
                 "ES": "spa", "IT": "ita", "BR": "por", "PT": "por", "RU": "rus", "IN": "hin", "TH": "tha",
                 "SE": "swe", "DK": "dan", "NO": "nor", "FI": "fin", "PL": "pol", "TR": "tur", "MX": "spa",
                 "NL": "nld", "BE": "nld", "ID": "ind", "PH": "tgl", "VN": "vie", "IL": "heb", "GR": "ell"}


def norm_lang(code):
    """Any language tag (eng / en / fre / fra / pt-BR / 'English') -> ISO 639-2/T three-letter code, or 'und'."""
    c = str(code or "").strip().lower().replace("_", "-")
    if not c:
        return "und"
    c = c.split("-")[0]
    if len(c) == 2 or c == "fil":
        return _2TO3.get(c, "und")
    if len(c) == 3:
        return _B2T.get(c, c) if c not in ("mis", "mul", "zxx") else "und"
    for k, v in _LANG_NAME.items():
        if v.lower() == c:
            return k
    return "und"


def lang_name(code):
    c = norm_lang(code)
    return _LANG_NAME.get(c, c.upper() if c != "und" else "Unknown language")


def country_lang(cc):
    return _COUNTRY_LANG.get(str(cc or "").upper())


# ---------------------------------------------------------------- source analysis
def _probe_raw(f):
    r = subprocess.run([_fp(), "-v", "error", "-print_format", "json", "-show_format", "-show_streams", "-show_chapters",
                        str(f)], capture_output=True, text=True, timeout=300)
    d = json.loads(r.stdout or "{}")
    if not d.get("streams"):
        raise ValueError("Couldn't read that file (ffprobe)")
    return d


def _frac(v):
    try:
        if isinstance(v, (int, float)):
            return float(v)
        a, _, b = str(v).partition("/")
        return float(a) / float(b or 1)
    except Exception:
        return None


_FRAME_TRC = {}   # (path, size, mtime) -> the first video frame's colour transfer


def frame_trc(f, v):
    """The first frame's colour transfer, asked only when the stream's tag is missing/'unknown' on a 10/12-bit picture:
    FFmpeg 8.1 reports the stream as 'unknown' when only the bitstream (not the container) says PQ/HLG. Cached per file."""
    trc = (v.get("color_transfer") or "").lower()
    if trc not in ("", "unknown"):
        return trc
    pix = v.get("pix_fmt") or ""
    if not ("10" in pix or "12" in pix or int(v.get("bits_per_raw_sample") or 0) >= 10):
        return trc
    try:
        st = os.stat(f)
        key = (str(f), st.st_size, int(st.st_mtime))
    except OSError:
        return trc
    if key not in _FRAME_TRC:
        got = ""
        try:
            r = subprocess.run([_fp(), "-v", "error", "-select_streams", "v:0", "-read_intervals", "%+#1",
                                "-show_entries", "frame=color_transfer", "-of", "default=nw=1:nk=1", str(f)],
                               capture_output=True, text=True, timeout=60)
            got = next((t.strip().lower() for t in r.stdout.splitlines() if t.strip()), "")
        except Exception:
            pass
        if len(_FRAME_TRC) > 4096:
            _FRAME_TRC.clear()
        _FRAME_TRC[key] = got
    return _FRAME_TRC[key] or trc


def _hdr_meta(f):
    """Mastering display + content light level from the first video frame -> x265 strings (or {})."""
    try:
        r = subprocess.run([_fp(), "-v", "error", "-select_streams", "v:0", "-read_intervals", "%+#1", "-show_frames",
                            "-show_entries", "frame=side_data_list", "-print_format", "json", str(f)],
                           capture_output=True, text=True, timeout=120)
        frames = json.loads(r.stdout or "{}").get("frames") or []
    except Exception:
        return {}
    out = {}
    for sd in (frames[0].get("side_data_list") or []) if frames else []:
        t = (sd.get("side_data_type") or "").lower()
        if "mastering display" in t:
            try:
                c = lambda k: int(round((_frac(sd[k]) or 0) * 50000))
                l_ = lambda k: int(round((_frac(sd[k]) or 0) * 10000))
                out["master-display"] = "G(%d,%d)B(%d,%d)R(%d,%d)WP(%d,%d)L(%d,%d)" % (
                    c("green_x"), c("green_y"), c("blue_x"), c("blue_y"), c("red_x"), c("red_y"),
                    c("white_point_x"), c("white_point_y"), l_("max_luminance"), l_("min_luminance"))
            except Exception:
                pass
        elif "content light level" in t:
            try:
                out["max-cll"] = "%d,%d" % (int(sd.get("max_content", 0)), int(sd.get("max_average", 0)))
            except Exception:
                pass
    return out


def analyse(f):
    raw = _probe_raw(f)
    streams = raw["streams"]
    v = next((s for s in streams if s.get("codec_type") == "video" and not (s.get("disposition") or {}).get("attached_pic")), None)
    if not v:
        raise ValueError("No video stream in that file")
    audio = [s for s in streams if s.get("codec_type") == "audio"]
    subs = [s for s in streams if s.get("codec_type") == "subtitle"]
    atts = [s for s in streams if s.get("codec_type") == "attachment"]
    fmt = raw.get("format", {})
    dur = float(fmt.get("duration") or 0) or float(v.get("duration") or 0)
    fps = _frac(v.get("avg_frame_rate")) or _frac(v.get("r_frame_rate")) or 24.0
    if not fps or fps > 240 or fps < 1:
        fps = 24.0
    trc = (v.get("color_transfer") or "").lower()
    eff = frame_trc(f, v)
    dovi = any("dovi" in (sd.get("side_data_type") or "").lower() or "dolby vision" in (sd.get("side_data_type") or "").lower()
               for sd in (v.get("side_data_list") or []))
    hdr = "dv" if dovi else "hdr10" if eff == "smpte2084" else "hlg" if eff == "arib-std-b67" else None
    prim = 0
    for i, a in enumerate(audio):
        if (a.get("disposition") or {}).get("default"):
            prim = i
            break
    atmos = any("atmos" in ((a.get("profile") or "") + " " + ((a.get("tags") or {}).get("title") or "")).lower() for a in audio)
    return {"duration": dur, "fps": fps, "width": int(v.get("width") or 0), "height": int(v.get("height") or 0),
            "vcodec": v.get("codec_name"), "pix": v.get("pix_fmt") or "", "hdr": hdr, "trc": trc,
            "primaries": v.get("color_primaries") or "", "matrix": v.get("color_space") or "",
            "audio": [{"codec": a.get("codec_name"), "channels": int(a.get("channels") or 2),
                       "layout": a.get("channel_layout") or "", "lang": ((a.get("tags") or {}).get("language") or "und"),
                       "title": (a.get("tags") or {}).get("title") or "", "profile": a.get("profile") or "",
                       "bitrate": int(a.get("bit_rate") or 0) or _tag_bps(a), "disp": a.get("disposition") or {},
                       "abs": int(a.get("index", 0)), "bytes": _stream_bytes(a, dur)}
                      for a in audio],
            "subList": [{"abs": int(x.get("index", 0)), "codec": x.get("codec_name") or "",
                         "lang": ((x.get("tags") or {}).get("language") or "und"),
                         "title": (x.get("tags") or {}).get("title") or "", "disp": x.get("disposition") or {},
                         "bytes": _stream_bytes(x, dur), "bytesEstimated": _stream_bytes(x, dur, exact=True) is None}
                        for x in subs],
            "attachments": [{"abs": int(x.get("index", 0)), "codec": x.get("codec_name") or "",
                             "filename": (x.get("tags") or {}).get("filename") or "",
                             "mimetype": (x.get("tags") or {}).get("mimetype") or "",
                             "bytes": int(x.get("extradata_size") or 0)} for x in atts],
            "primary": prim, "atmos": atmos, "subs": len(subs),
            "size": int(fmt.get("size") or 0) or (f.stat().st_size if f.exists() else 0),
            "chapters": len(raw.get("chapters") or [])}


def source_info(vid, f):
    """analyse() + HDR metadata + the title's original language (TMDB, via the server) for the track rules."""
    src = analyse(f)
    if src.get("hdr") in ("hdr10", "dv"):
        src["hdrMeta"] = _hdr_meta(f)
    try:
        src["origLang"] = norm_lang((_ctx.get("orig_lang") or (lambda v: None))(vid))
    except Exception:
        src["origLang"] = "und"
    return src


def _tag_bps(st):
    tags = st.get("tags") or {}
    for k, v in tags.items():
        if k.upper().startswith("BPS"):
            try:
                return int(v)
            except Exception:
                pass
    return 0


def _tag_num(st, key):
    for k, v in (st.get("tags") or {}).items():
        if k.upper() == key or k.upper().startswith(key + "-"):
            try:
                return int(v)
            except Exception:
                pass
    return None


_BITMAP_SUBS = ("hdmv_pgs_subtitle", "dvd_subtitle", "dvb_subtitle", "xsub")


def _stream_bytes(st, dur, exact=False):
    """Size of one stream: MKV statistics tags (NUMBER_OF_BYTES / BPS) or bit_rate x duration. With exact=False a
    rough guess is returned when nothing is known (text subs ~3 KB/min, bitmap subs ~150 KB/min, audio by codec)."""
    n = _tag_num(st, "NUMBER_OF_BYTES")
    if n:
        return n
    bps = _tag_num(st, "BPS") or int(st.get("bit_rate") or 0)
    if bps and dur:
        return int(bps / 8.0 * dur)
    if exact:
        return None
    mins = (dur or 0) / 60.0
    t = st.get("codec_type")
    if t == "subtitle":
        return int(mins * (150e3 if st.get("codec_name") in _BITMAP_SUBS else 3e3))
    if t == "audio":
        kbps = {"truehd": 4000, "dts": 1500, "flac": 2000, "pcm_s24le": 4600, "ac3": 640, "eac3": 768,
                "aac": 192, "opus": 256}.get(st.get("codec_name"), 640)
        return int(kbps * 1000 / 8.0 * (dur or 0))
    return 0


def _target_dims(src, video):
    if video == "keep":
        return src["width"], src["height"]
    tw, th = TARGET_W[video], TARGET_H[video]
    w, h = src["width"] or tw, src["height"] or th
    scale = min(1.0, tw / float(w), th / float(h))
    nw, nh = int(round(w * scale / 2.0)) * 2, int(round(h * scale / 2.0)) * 2
    return max(nw, 2), max(nh, 2)


def _video_label(w, h):
    if w >= 3000 or h >= 1800:
        return "4K"
    if w >= 1800 or h >= 1000:
        return "1080p"
    if w >= 1200 or h >= 700:
        return "720p"
    return "%dp" % h


_SUB_FMT = {"subrip": "SRT", "srt": "SRT", "ass": "ASS", "ssa": "SSA", "hdmv_pgs_subtitle": "PGS", "dvd_subtitle": "VobSub",
            "dvb_subtitle": "DVB", "mov_text": "Text", "webvtt": "WebVTT", "text": "Text"}


def _is_commentary(a):
    return bool((a.get("disp") or {}).get("comment")) or "commentary" in (a.get("title") or "").lower()


def _is_forced(x):
    return bool((x.get("disp") or {}).get("forced")) or "forced" in (x.get("title") or "").lower()


def _is_sdh(x):
    t = (x.get("title") or "").lower()
    return bool((x.get("disp") or {}).get("hearing_impaired")) or "sdh" in t or "hearing" in t or "cc" == t.strip()


def original_language(src):
    """The title's original language (set from TMDB when the job/estimate is created), else the first audio track's."""
    o = norm_lang(src.get("origLang"))
    if o != "und":
        return o
    for a in src.get("audio") or []:
        if norm_lang(a.get("lang")) != "und" and not _is_commentary(a):
            return norm_lang(a.get("lang"))
    return "und"


def select_tracks(src, s):
    """Which audio / subtitle / attachment streams survive, and why. Rules (defaults from config):
    audio  smart  = English + the title's original language (+ extra languages), commentary dropped unless kept;
                    nothing matching -> the default track.  all / primary as named.  audioLangs = explicit languages
                    (season-wide, matched by language, not index).  audioTracks = per-track keep/convert/drop (one file).
    subs   english = every English track (full, SDH, forced) [+ untagged ones when no track is tagged English];
           smart = english + forced tracks in the kept audio languages; all; none; subLangs / subTracks like audio.
    fonts  attachments kept only when an ASS/SSA track stays (they style it); cover images always kept."""
    audio = src.get("audio") or []
    subs = src.get("subList") or []
    atts = src.get("attachments") or []
    n = len(audio)
    default_act = "keep" if s["audio"] == "keep" else "convert"
    orig = original_language(src)
    keep_a = [False] * n
    why_a = [""] * n
    acts = {}
    if isinstance(s.get("audioTracks"), list):
        acts = {t["index"]: t["action"] for t in s["audioTracks"]}
        for i in range(n):
            keep_a[i] = acts.get(i, default_act) != "drop"
            why_a[i] = "chosen" if i in acts else "default"
    else:
        rule = s.get("audioRule") or "smart"
        if s.get("audioLangs") is not None:
            want = set(s["audioLangs"])
            for i, a in enumerate(audio):
                keep_a[i] = norm_lang(a["lang"]) in want and (s["keepCommentary"] or not _is_commentary(a))
                why_a[i] = "language chosen" if keep_a[i] else ("commentary" if _is_commentary(a) and norm_lang(a["lang"]) in want else "language not chosen")
        elif rule == "all":
            keep_a = [True] * n
            why_a = ["keep all"] * n
        elif rule == "primary":
            if n:
                keep_a[src["primary"]] = True
                why_a[src["primary"]] = "main track"
        else:
            want = {"eng"} | ({orig} if orig != "und" else set()) | set(s.get("extraAudioLangs") or [])
            for i, a in enumerate(audio):
                lg = norm_lang(a["lang"])
                if _is_commentary(a) and not s["keepCommentary"]:
                    why_a[i] = "commentary"
                    continue
                if lg in want:
                    keep_a[i] = True
                    why_a[i] = "original language" if lg == orig and lg != "eng" else "English" if lg == "eng" else "extra language"
            if orig not in ("und", "eng") and not any(keep_a[i] and norm_lang(audio[i]["lang"]) == orig for i in range(n)):
                for i, a in enumerate(audio):      # untagged tracks are probably the original language
                    if norm_lang(a["lang"]) == "und" and not _is_commentary(a):
                        keep_a[i], why_a[i] = True, "untagged (probably original)"
        if n and not any(keep_a):
            keep_a[src["primary"]] = True
            why_a[src["primary"]] = "main track (nothing else matched)"
    plan = []
    for i in range(n):
        if keep_a[i]:
            act = acts.get(i, default_act) if acts else default_act
            if act == "convert" and s["audio"] == "keep":
                act = "keep"
            plan.append((i, "keep" if act == "drop" else act))
    kept_langs = {norm_lang(audio[i]["lang"]) for i, _ in plan}
    # --- subtitles
    keep_s = [False] * len(subs)
    why_s = [""] * len(subs)
    sacts = {t["index"]: t["action"] for t in (s.get("subTracks") or [])}
    rule = s.get("subRule") or "english"
    any_eng = any(norm_lang(x["lang"]) == "eng" for x in subs)
    for i, x in enumerate(subs):
        lg = norm_lang(x["lang"])
        if i in sacts:
            keep_s[i], why_s[i] = sacts[i] == "keep", "chosen"
            continue
        if s.get("subLangs") is not None:
            ok = lg in set(s["subLangs"])
            why_s[i] = "language chosen" if ok else "language not chosen"
        elif rule == "none":
            ok, why_s[i] = False, "subtitles removed"
        elif rule == "all":
            ok, why_s[i] = True, "keep all"
        else:
            ok = lg == "eng" or lg in set(s.get("extraSubLangs") or []) or (lg == "und" and not any_eng)
            why_s[i] = "English" if lg == "eng" else "extra language" if ok and lg != "und" else "untagged (no English track)" if ok else "other language"
        if not ok and s["keepForced"] and _is_forced(x) and (lg in kept_langs or lg == "eng") and rule != "none":
            ok, why_s[i] = True, "forced"
        keep_s[i] = ok
    kept_subs = [i for i in range(len(subs)) if keep_s[i]]
    need_fonts = any((subs[i]["codec"] or "") in ("ass", "ssa") for i in kept_subs)
    kept_att = []
    why_t = []
    for i, t in enumerate(atts):
        img = (t.get("mimetype") or "").startswith("image/")
        k = img or need_fonts
        why_t.append("cover image" if img else "needed for styled subtitles" if need_fonts else "no styled subtitles left")
        if k:
            kept_att.append(i)
    info = {
        "originalLanguage": orig, "originalLanguageName": lang_name(orig),
        "audio": [{"index": i, "lang": norm_lang(a["lang"]), "langName": lang_name(a["lang"]), "title": a["title"],
                   "label": _alabel(a), "codec": a["codec"], "channels": a["channels"], "bytes": a.get("bytes") or 0,
                   "commentary": _is_commentary(a), "default": bool((a.get("disp") or {}).get("default")),
                   "keep": keep_a[i], "action": dict(plan).get(i) or "drop", "why": why_a[i]} for i, a in enumerate(audio)],
        "subs": [{"index": i, "lang": norm_lang(x["lang"]), "langName": lang_name(x["lang"]), "title": x["title"],
                  "format": _SUB_FMT.get(x["codec"], (x["codec"] or "").upper()), "codec": x["codec"],
                  "forced": _is_forced(x), "sdh": _is_sdh(x), "bytes": x.get("bytes") or 0,
                  "bytesEstimated": bool(x.get("bytesEstimated")), "keep": keep_s[i], "why": why_s[i]} for i, x in enumerate(subs)],
        "attachments": [{"index": i, "filename": t.get("filename") or "", "mimetype": t.get("mimetype") or "",
                         "bytes": t.get("bytes") or 0, "keep": i in kept_att, "why": why_t[i]} for i, t in enumerate(atts)],
    }
    return {"audio": plan, "subs": kept_subs, "attach": kept_att, "info": info}


def has_changes(src, s, sel=None):
    sel = sel or select_tracks(src, s)
    if s["video"] != "keep" or s["keepOriginalAudio"]:
        return True
    if any(act == "convert" for _, act in sel["audio"]):
        return True
    return (len(sel["audio"]) < len(src.get("audio") or []) or len(sel["subs"]) < len(src.get("subList") or [])
            or len(sel["attach"]) < len(src.get("attachments") or []))


def track_plan(src, s):
    """[(source audio index, "convert"|"keep")] in source order — see select_tracks."""
    return select_tracks(src, s)["audio"]


def _audio_tracks(src, s):
    return [i for i, _ in track_plan(src, s)]


def notes_for(src, s, caps_=None):
    n = []
    if s["audio"] != "keep" and src.get("atmos"):
        n.append("Dolby Atmos height layer will be dropped (the full 7.1 bed is kept)" if s["audio"] == "opus71"
                 else "Dolby Atmos will be dropped")
    if s["video"] != "keep" and src.get("hdr") == "dv":
        n.append("Dolby Vision → HDR10 (looks almost identical on most screens)")
    if s["video"] != "keep" and s["hdr"] == "sdr" and src.get("hdr"):
        n.append("HDR will be converted to standard dynamic range")
    if s["audio"] in ("eac351", "aac20") and any(a["channels"] > AUDIO[s["audio"]]["channels"] for a in src["audio"]):
        n.append("Surround channels will be mixed down to %s" % ("5.1" if s["audio"] == "eac351" else "stereo"))
    sel = select_tracks(src, s)
    inf = sel["info"]
    kept_a = [a for a in inf["audio"] if a["keep"]]
    drop_a = [a for a in inf["audio"] if not a["keep"]]
    if kept_a:
        n.append("Audio kept: %s" % ", ".join(sorted({a["langName"] for a in kept_a})))
    if drop_a:
        n.append("%d audio track%s removed (%s)" % (len(drop_a), "" if len(drop_a) == 1 else "s",
                                                   ", ".join("%s%s" % (a["langName"], " commentary" if a["commentary"] else "") for a in drop_a)))
    ks = [x for x in inf["subs"] if x["keep"]]
    ds = len(inf["subs"]) - len(ks)
    if inf["subs"]:
        n.append("Subtitles kept: %s" % (", ".join(sorted({x["langName"] + (" (forced)" if x["forced"] else "") for x in ks})) or "none"))
    if ds:
        n.append("%d subtitle track%s removed" % (ds, "" if ds == 1 else "s"))
    dt = [t for t in inf["attachments"] if not t["keep"]]
    if dt:
        n.append("%d font attachment%s removed (no styled subtitles left)" % (len(dt), "" if len(dt) == 1 else "s"))
    if s["video"] in ("1080p", "720p") and src["width"] and src["width"] < TARGET_W[s["video"]] * 0.9 \
            and src["height"] < TARGET_H[s["video"]] * 0.9:
        n.append("The file is already %s or smaller — the picture is re-encoded at its own size" % _video_label(src["width"], src["height"]))
    c = caps_ or caps()
    if s["audio"] == "opus71" and not c.get("opus"):
        n.append("This ffmpeg has no Opus encoder — install a full ffmpeg (brew install ffmpeg)")
    return n


# ---------------------------------------------------------------- ffmpeg command builders
def _x265_params(src, s, mode):
    p = ["log-level=error"]
    if s["video"] != "keep" and s["hdr"] == "keep" and src.get("hdr") in ("hdr10", "dv"):
        p += ["hdr10=1", "hdr10-opt=1", "repeat-headers=1", "colorprim=bt2020", "transfer=smpte2084", "colormatrix=bt2020nc"]
        meta = src.get("hdrMeta") or {}
        if meta.get("master-display"):
            p.append("master-display=" + meta["master-display"])
        if meta.get("max-cll"):
            p.append("max-cll=" + meta["max-cll"])
    elif s["video"] != "keep" and s["hdr"] == "keep" and src.get("hdr") == "hlg":
        p += ["repeat-headers=1", "colorprim=bt2020", "transfer=arib-std-b67", "colormatrix=bt2020nc"]
    else:
        p += ["repeat-headers=1"]
    cores = os.cpu_count() or 4
    if mode == "background":
        p.append("pools=%d" % max(1, min(4, cores)))
    elif mode == "balanced":
        p.append("pools=%d" % max(1, cores // 2))
    return ":".join(p)


def _vfilter(src, s):
    w, h = _target_dims(src, s["video"])
    f = []
    if s["hdr"] == "sdr" and src.get("hdr"):
        f.append("zscale=t=linear:npl=100,format=gbrpf32le,zscale=p=bt709,tonemap=hable:desat=0,"
                 "zscale=t=bt709:m=bt709:r=tv")
    if (w, h) != (src["width"], src["height"]):
        f.append("scale=%d:%d:flags=lanczos" % (w, h))
    f.append("format=yuv420p10le")
    return ",".join(f)


def video_chunk_cmd(src_path, src, s, start, frames, out, mode):
    cmd = [_ff(), "-hide_banner", "-nostdin", "-y", "-loglevel", "error", "-progress", "pipe:1", "-nostats"]
    if start > 0:
        cmd += ["-ss", "%.6f" % start]
    cmd += ["-i", str(src_path), "-map", "0:v:0", "-an", "-sn", "-dn"]
    if frames:
        cmd += ["-frames:v", str(int(frames))]
    cmd += ["-vf", _vfilter(src, s), "-c:v", "libx265", "-preset", "slow", "-crf", str(CRF[s["video"]]),
            "-profile:v", "main10", "-x265-params", _x265_params(src, s, mode)]
    if s["hdr"] == "sdr" and src.get("hdr"):
        cmd += ["-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709"]
    cmd += ["-f", "matroska", str(out)]
    return cmd


def _audio_codec_args(s, src_ch, out_idx):
    a = s["audio"]
    sel = "-c:a:%d" % out_idx
    if a == "opus71":
        ch = 8 if src_ch >= 8 else 6 if src_ch >= 6 else min(src_ch, 2)
        kb = {8: 768, 6: 512, 2: 192, 1: 96}.get(ch, 256)
        lay = {8: "7.1", 6: "5.1", 2: "stereo", 1: "mono"}[ch]
        return [sel, "libopus", "-b:a:%d" % out_idx, "%dk" % kb, "-mapping_family:a:%d" % out_idx, "1" if ch > 2 else "0",
                "-filter:a:%d" % out_idx, "aformat=channel_layouts=%s" % lay]
    if a == "eac351":
        ch = 6 if src_ch >= 6 else min(src_ch, 2)
        return [sel, "eac3", "-b:a:%d" % out_idx, "%dk" % (640 if ch == 6 else 256), "-ac:a:%d" % out_idx, str(ch)]
    if a == "aac20":
        return [sel, "aac", "-b:a:%d" % out_idx, "256k", "-ac:a:%d" % out_idx, "2"]
    return [sel, "copy"]


def _disposition_args(src, t, o):
    d = src["audio"][t].get("disp") or {}
    flags = [k for k in ("default", "forced", "comment", "original", "dub", "visual_impaired", "hearing_impaired")
             if d.get(k)]
    return ["-disposition:a:%d" % o, "+".join(flags) if flags else "0"]


def audio_cmd(src_path, src, s, out, start=None, dur=None):
    tracks = _audio_tracks(src, s)
    cmd = [_ff(), "-hide_banner", "-nostdin", "-y", "-loglevel", "error", "-progress", "pipe:1", "-nostats"]
    if start:
        cmd += ["-ss", "%.3f" % start]
    cmd += ["-i", str(src_path)]
    if dur:
        cmd += ["-t", "%.3f" % dur]
    cmd += ["-vn", "-sn", "-dn"]
    o = 0
    for t, act in track_plan(src, s):
        cmd += ["-map", "0:a:%d" % t]
        cmd += _audio_codec_args(s, src["audio"][t]["channels"], o) if act == "convert" else ["-c:a:%d" % o, "copy"]
        cmd += _disposition_args(src, t, o)
        o += 1
    if s["keepOriginalAudio"] and tracks and dict(track_plan(src, s)).get(src["primary"]) == "convert":
        cmd += ["-map", "0:a:%d" % src["primary"], "-c:a:%d" % o, "copy", "-disposition:a:%d" % o, "0",
                "-metadata:s:a:%d" % o, "title=%s (original)" % (src["audio"][src["primary"]]["title"] or "Original")]
    cmd += ["-f", "matroska", str(out)]
    return cmd


# ---------------------------------------------------------------- process running (modes, pause, cancel)
def _prefix(mode):
    if mode == "background":
        pre = ["taskpolicy", "-c", "background"] if _have_bin("taskpolicy") else []
        return pre + (["nice", "-n", "19"] if _have_bin("nice") else [])
    if mode == "balanced":
        return ["nice", "-n", "10"] if _have_bin("nice") else []
    return []


def _apply_mode_to_running(mode):
    p = _proc.get("p")
    if not p or p.poll() is not None:
        return
    try:
        prio = {"background": 19, "balanced": 10, "full": 0}[mode]
        try:
            os.setpriority(os.PRIO_PROCESS, p.pid, prio)
        except PermissionError:
            if prio >= os.getpriority(os.PRIO_PROCESS, p.pid):
                raise
        if _have_bin("taskpolicy"):
            subprocess.run(["taskpolicy", "-b" if mode == "background" else "-B", "-p", str(p.pid)],
                           capture_output=True, timeout=5)
    except Exception:
        pass


class Stop(Exception):
    """Raised inside the worker when a job is paused/cancelled/mode-reset mid-step."""


def _run(job, cmd, total_seconds=None, on_progress=None, timeout=None):
    """Run ffmpeg/rclone with the job's speed mode; parse -progress output; honour pause/cancel."""
    if job.get("_stop"):
        raise Stop(job["_stop"])
    full = _prefix(_q["mode"]) + cmd
    _log(job, "$ " + " ".join(full))
    p = subprocess.Popen(full, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, bufsize=1)
    with _lock:
        _proc.update(p=p, job=job["id"])
    err_lines = []

    def drain_err():
        for line in p.stderr:
            err_lines.append(line)
            if len(err_lines) > 200:
                del err_lines[:100]
    te = threading.Thread(target=drain_err, daemon=True)
    te.start()
    started = time.time()
    cur = {}
    try:
        for line in p.stdout:
            line = line.strip()
            if "=" in line:
                k, _, v = line.partition("=")
                cur[k] = v
                if k == "progress":
                    if on_progress:
                        t = None
                        try:
                            t = int(cur.get("out_time_us") or cur.get("out_time_ms") or 0) / 1e6
                        except Exception:
                            pass
                        fps = _frac(cur.get("fps")) or None
                        on_progress(t, fps)
            if job.get("_stop"):
                break
            if timeout and time.time() - started > timeout:
                break
    finally:
        if job.get("_stop") or (timeout and time.time() - started > timeout):
            try:
                p.terminate()
                p.wait(10)
            except Exception:
                p.kill()
        rc = p.wait()
        te.join(2)
        with _lock:
            _proc.update(p=None, job=None)
    if job.get("_stop"):
        raise Stop(job["_stop"])
    if rc != 0:
        msg = "".join(err_lines[-12:]).strip()
        _log(job, "exit %s: %s" % (rc, msg))
        raise RuntimeError(msg.splitlines()[-1][:300] if msg else "ffmpeg exited with %s" % rc)
    return "".join(err_lines)


# ---------------------------------------------------------------- estimates
def _est_key(f, s):
    st = f.stat()
    return hashlib.sha1(("%s|%d|%d|%s" % (f.resolve(), st.st_size, int(st.st_mtime), _settings_key(s))).encode()).hexdigest()[:16]


def _est_cache_file(key):
    d = _dir() / "estimates"
    d.mkdir(exist_ok=True)
    return d / (key + ".json")


def start_estimate(vid, preset=None, settings=None):
    preset, s = resolve_settings(preset, settings)
    f = _ctx["lib_path"](vid)
    if not _ctx["inside_lib"](f) or not f.is_file():
        raise ValueError("Unknown video")
    if not caps().get("available"):
        raise ValueError(caps().get("reason") or "Encoding isn't available")
    key = _est_key(f, s)
    with _lock:
        e = _est.get(key)
        if e and e["status"] in ("running", "done"):
            return dict(e, key=key)
        cf = _est_cache_file(key)
        if cf.exists():
            try:
                res = json.loads(cf.read_text("utf-8"))
                res["cached"] = True
                res["freeDiskAvailable"] = free_bytes()
                res["enoughDisk"] = res["freeDiskAvailable"] >= res.get("freeDiskNeeded", 0)
                _est[key] = {"status": "done", "progress": 100, "result": res}
                return dict(_est[key], key=key)
            except Exception:
                pass
        _est[key] = {"status": "running", "progress": 0}
    threading.Thread(target=_estimate_worker, args=(key, vid, f, preset, s), daemon=True, name="nimbus-estimate").start()
    return dict(_est[key], key=key)


def get_estimate(key):
    with _lock:
        e = _est.get(str(key or ""))
        if not e:
            raise ValueError("Unknown estimate")
        return dict(e, key=key)


def _estimate_worker(key, vid, f, preset, s):
    fake_job = {"id": "est" + key[:9], "_stop": None}
    tmp = work_root() / ("est-" + key)
    try:
        src = source_info(vid, f)
        sel = select_tracks(src, s)
        if not has_changes(src, s, sel):
            raise ValueError("Nothing to change — this file only has the tracks you're keeping")
        dur = src["duration"] or 1.0
        size = src["size"] or f.stat().st_size
        tmp.mkdir(parents=True, exist_ok=True)
        c = caps()
        # --- video
        mi = {}
        try:
            mi = _ctx["media_info"](vid) or {}
        except Exception:
            pass
        audio_src_bytes = sum(int(a.get("estBytes") or 0) for a in (mi.get("audio") or [])) or \
            sum(int(a.get("bytes") or 0) for a in src["audio"]) or \
            sum(int(a.get("bitrate") or 0) for a in src["audio"]) / 8.0 * dur
        subs_src_bytes = sum(int(x.get("bytes") or 0) for x in src.get("subList") or [])
        att_src_bytes = sum(int(x.get("bytes") or 0) for x in src.get("attachments") or [])
        video_src_bytes = int(mi.get("estVideoBytes") or 0) or max(size - audio_src_bytes - subs_src_bytes - att_src_bytes, size * 0.5)
        other_bytes = max(0, size - video_src_bytes - audio_src_bytes - subs_src_bytes - att_src_bytes)   # container overhead etc.
        other_bytes = min(other_bytes, size * 0.02)
        subs_bytes = sum(int((src.get("subList") or [])[i].get("bytes") or 0) for i in sel["subs"])
        att_bytes = sum(int((src.get("attachments") or [])[i].get("bytes") or 0) for i in sel["attach"])
        quality = None
        fps_full = None
        if s["video"] == "keep":
            video_bytes = video_src_bytes
            enc_seconds = 0.0
        else:
            n = SAMPLE_COUNT
            seg = min(SAMPLE_SECONDS, max(1.0, dur / (n * 3)))
            positions = [dur * p for p in (0.15, 0.38, 0.6, 0.82)][:n]
            bytes_per_sec, fps_vals, vmafs = [], [], []
            for i, pos in enumerate(positions):
                out = tmp / ("s%d.mkv" % i)
                frames = max(1, int(round(seg * src["fps"])))
                cmd = video_chunk_cmd(f, src, s, pos, frames, out, "full")
                t0 = time.time()
                p = subprocess.run(cmd, capture_output=True, text=True, timeout=1800)
                el = max(0.05, time.time() - t0)
                if p.returncode != 0 or not out.exists():
                    raise RuntimeError((p.stderr or "sample encode failed").strip().splitlines()[-1][:300])
                bytes_per_sec.append(out.stat().st_size / (frames / src["fps"]))
                fps_vals.append(frames / el)
                if c.get("vmaf"):
                    vm = _vmaf(out, f, pos, frames, src, s)
                    if vm is not None:
                        vmafs.append(vm)
                with _lock:
                    _est[key]["progress"] = int(10 + 75 * (i + 1) / n)
            video_bytes = sum(bytes_per_sec) / len(bytes_per_sec) * dur
            fps_full = sum(fps_vals) / len(fps_vals)
            enc_seconds = (dur * src["fps"]) / max(fps_full, 0.01)
            quality = round(sum(vmafs) / len(vmafs), 1) if vmafs else None
        # --- audio
        plan = sel["audio"]
        mi_audio = mi.get("audio") or []

        def src_track_bytes(t):
            b = float(src["audio"][t].get("bytes") or 0) or (src["audio"][t]["bitrate"] or 0) / 8.0 * dur
            if not b and t < len(mi_audio):
                b = float(mi_audio[t].get("estBytes") or 0)
            return b or audio_src_bytes / max(1, len(src["audio"]))
        a_bytes = 0.0
        for t, act in plan:
            if act == "keep":
                a_bytes += src_track_bytes(t)
            else:
                ch = src["audio"][t]["channels"]
                kb = {"opus71": {8: 768, 6: 512}.get(8 if ch >= 8 else 6 if ch >= 6 else 2, 192),
                      "eac351": 640 if ch >= 6 else 256, "aac20": 256}[s["audio"]]
                a_bytes += kb * 1000 / 8.0 * dur
        if s["keepOriginalAudio"] and dict(plan).get(src["primary"]) == "convert":
            a_bytes += src_track_bytes(src["primary"])
        new_size = int(video_bytes + a_bytes + subs_bytes + att_bytes + other_bytes)
        a_src_total = sum(src_track_bytes(t) for t in range(len(src["audio"])))
        dropped_audio = [{"label": "%s %s" % (lang_name(src["audio"][t]["lang"]), _alabel(src["audio"][t])),
                          "lang": norm_lang(src["audio"][t]["lang"]), "bytes": int(src_track_bytes(t))}
                         for t in range(len(src["audio"])) if t not in dict(plan)]
        split = {
            "video": {"before": int(video_src_bytes), "after": int(video_bytes), "saved": int(max(0, video_src_bytes - video_bytes))},
            "audio": {"before": int(a_src_total), "after": int(a_bytes), "saved": int(max(0, a_src_total - a_bytes)),
                      "dropped": dropped_audio},
            "subs": {"before": int(subs_src_bytes), "after": int(subs_bytes), "saved": int(max(0, subs_src_bytes - subs_bytes)),
                     "dropped": len(src.get("subList") or []) - len(sel["subs"]), "kept": len(sel["subs"])},
            "fonts": {"before": int(att_src_bytes), "after": int(att_bytes), "saved": int(max(0, att_src_bytes - att_bytes)),
                      "dropped": len(src.get("attachments") or []) - len(sel["attach"])},
        }
        # audio pass ~ 40x realtime, mux ~ 300 MB/s, verify ~ 20 s
        conv = any(a == "convert" for _, a in plan) or s["keepOriginalAudio"]
        overhead = (dur / 40.0 if conv else 0) + max(size, new_size) / 3e8 + 20
        time_by_mode = {m: int(round(enc_seconds / MODE_FACTOR[m] + overhead)) for m in MODES}
        remote = bool(_ctx["is_remote"](f))
        up_mbps = float(_cfg().get("upload_mbps") or 40)
        res = {"id": vid, "file": f.name, "size": size, "newSize": new_size, "saving": max(0, size - new_size),
               "savingPct": round(100.0 * max(0, size - new_size) / size, 1) if size else 0, "duration": dur,
               "videoBytes": int(video_bytes), "audioBytes": int(a_bytes), "otherBytes": int(other_bytes),
               "timeByMode": time_by_mode, "uploadSeconds": int(new_size * 8 / (up_mbps * 1e6)) if remote else None,
               "fps": {"full": round(fps_full, 2) if fps_full else None}, "quality": quality,
               "qualityLabel": _qlabel(quality), "notes": notes_for(src, s, c),
               "freeDiskNeeded": int(new_size * 2.1 + 1e9), "freeDiskAvailable": free_bytes(),
               "source": {"videoLabel": _video_label(src["width"], src["height"]) + " " + (src["vcodec"] or "").upper(),
                          "hdr": {"dv": "Dolby Vision", "hdr10": "HDR10", "hlg": "HLG"}.get(src.get("hdr")),
                          "audioLabel": _alabel(src["audio"][src["primary"]]) if src["audio"] else None,
                          "sizeLabel": _gb(size)},
               "target": {"videoLabel": ("Original video" if s["video"] == "keep" else
                                         _video_label(*_target_dims(src, s["video"])) + " HEVC 10-bit"),
                          "hdr": (None if s["hdr"] == "sdr" else {"dv": "Dolby Vision" if s["video"] == "keep" else "HDR10",
                                                                  "hdr10": "HDR10", "hlg": "HLG"}.get(src.get("hdr"))),
                          "audioLabel": AUDIO[s["audio"]]["label"] if conv or s["audio"] != "keep" else "Original audio (kept tracks)"},
               "split": split, "tracks": sel["info"], "lossless": s["video"] == "keep" and not conv,
               "settings": s, "preset": preset, "remote": remote,
               "sampled": SAMPLE_COUNT if s["video"] != "keep" else 0, "estimatedAt": int(time.time()), "cached": False}
        res["enoughDisk"] = res["freeDiskAvailable"] >= res["freeDiskNeeded"]
        _est_cache_file(key).write_text(json.dumps(res), "utf-8")
        with _lock:
            _est[key] = {"status": "done", "progress": 100, "result": res}
    except Exception as e:
        with _lock:
            _est[key] = {"status": "error", "progress": 100, "error": str(e)[:300]}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _vmaf(enc, src_path, pos, frames, src, s):
    try:
        w, h = _target_dims(src, s["video"])
        cmd = [_ff(), "-hide_banner", "-nostdin", "-loglevel", "error", "-i", str(enc), "-ss", "%.6f" % pos,
               "-i", str(src_path), "-frames:v", str(frames), "-lavfi",
               "[1:v]scale=%d:%d:flags=bicubic,format=yuv420p10le[r];[0:v]format=yuv420p10le[d];[d][r]libvmaf=n_threads=4" % (w, h),
               "-f", "null", "-"]
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=1800)
        m = re.search(r"VMAF score[:=]\s*([\d.]+)", r.stderr)
        return float(m.group(1)) if m else None
    except Exception:
        return None


def _qlabel(q):
    if q is None:
        return None
    return "Visually identical" if q >= 95 else "Excellent" if q >= 92 else "Very good" if q >= 88 else "Good"


def _alabel(a):
    names = {"truehd": "Dolby TrueHD", "eac3": "Dolby Digital Plus", "ac3": "Dolby Digital", "dts": "DTS",
             "aac": "AAC", "opus": "Opus", "flac": "FLAC"}
    ch = {1: "Mono", 2: "Stereo", 6: "5.1", 8: "7.1"}.get(a["channels"], "%dch" % a["channels"])
    lab = "%s %s" % (names.get(a["codec"], (a["codec"] or "").upper()), ch)
    if "atmos" in (a.get("profile", "") + a.get("title", "")).lower():
        lab += " + Atmos"
    return lab


def _gb(n):
    return "%.1f GB" % (n / 1e9)


# ---------------------------------------------------------------- queue API
def _public(j):
    out = {k: v for k, v in j.items() if not k.startswith("_") and k not in ("chunks", "src")}
    return out


def queue_state():
    with _lock:
        _load()
        active = [_public(j) for j in _q["jobs"] if j["state"] in STATES_ACTIVE]
        hist = [_public(j) for j in _q["jobs"] if j["state"] in STATES_DONE][-50:][::-1]
        running = next((j for j in active if j["state"] in ("running", "verifying", "uploading", "replacing")), None)
        return {"mode": _q["mode"], "paused": _q["paused"], "running": running, "jobs": active, "history": hist}


def add_jobs(ids, preset=None, settings=None, mode=None):
    return add_jobs_ex(ids, preset, settings, mode)["jobs"]


def add_jobs_ex(ids, preset=None, settings=None, mode=None):
    """Queue files. Files where the settings change nothing (e.g. "Tidy tracks only" on an episode that already has
    just English + Japanese) are skipped and listed in "skipped"."""
    preset, s = resolve_settings(preset, settings)
    if not caps().get("available"):
        raise ValueError(caps().get("reason") or "Encoding isn't available")
    srcs, skipped = {}, []
    for vid in ids:
        vid = str(vid or "")
        f = _ctx["lib_path"](vid)
        if not _ctx["inside_lib"](f) or not f.is_file():
            raise ValueError("Unknown video: %s" % vid)
        try:
            src = source_info(vid, f)
        except Exception as e:
            raise ValueError("Couldn't read %s: %s" % (f.name, str(e)[:120]))
        if not has_changes(src, s):
            skipped.append({"video": vid, "file": f.name, "reason": "nothing to change"})
            continue
        srcs[vid] = src
    if not srcs:
        raise ValueError("Those settings wouldn't change anything" if len(ids) == 1 else
                         "Those settings wouldn't change any of these files")
    out = []
    with _lock:
        _load()
        if mode in MODES:
            _q["mode"] = mode
        for vid in srcs:
            f = _ctx["lib_path"](vid)
            dup = next((j for j in _q["jobs"] if j["video"] == vid and j["state"] in STATES_ACTIVE), None)
            if dup:
                out.append(_public(dup))
                continue
            est = None
            try:
                cf = _est_cache_file(_est_key(f, s))
                if cf.exists():
                    est = json.loads(cf.read_text("utf-8")).get("newSize")
            except Exception:
                pass
            try:
                title = _ctx["title_of"](vid) or f.stem
            except Exception:
                title = f.stem
            j = {"id": uuid.uuid4().hex[:12], "video": vid, "title": title, "file": f.name, "preset": preset,
                 "settings": s, "state": "queued", "reason": None, "error": None, "progress": 0, "phase": None,
                 "chunk": {"done": 0, "total": 0}, "fps": None, "eta": None, "mode": _q["mode"],
                 "sizes": {"original": f.stat().st_size, "estimated": est, "final": None}, "saved": None,
                 "addedAt": int(time.time()), "startedAt": None, "finishedAt": None, "newVideo": None,
                 "remote": bool(_ctx["is_remote"](f)), "chunks": [], "src": srcs[vid]}
            _q["jobs"].append(j)
            _log(j, "queued %s preset=%s settings=%s" % (vid, preset, json.dumps(s)))
            out.append(_public(j))
        _save()
    _wake.set()
    _start_worker()
    return {"jobs": out, "skipped": skipped}


def tracks_for(vid, preset=None, settings=None):
    """Instant: every audio / subtitle / attachment track of one file with what the rules would keep, and sizes."""
    preset, s = resolve_settings(preset, settings)
    f = _ctx["lib_path"](vid)
    if not _ctx["inside_lib"](f) or not f.is_file():
        raise ValueError("Unknown video")
    src = source_info(vid, f)
    sel = select_tracks(src, s)
    inf = dict(sel["info"])
    inf.update(id=vid, file=f.name, size=src["size"], duration=src["duration"], changes=has_changes(src, s, sel),
               defaults=track_defaults(), settings={k: s.get(k) for k in ("audioRule", "audioLangs", "subRule", "subLangs",
                                                                          "keepCommentary", "keepForced")})
    return inf


def control(action, job_id=None, to=None, mode=None):
    with _lock:
        _load()
        j = next((x for x in _q["jobs"] if x["id"] == job_id), None) if job_id else None
        if action in ("pause", "resume", "cancel", "remove", "move") and not j:
            raise ValueError("Unknown job")
        if action == "pause":
            if j["state"] in STATES_ACTIVE and j["state"] != "paused":
                if _proc.get("job") == j["id"] or j["state"] != "queued":
                    j["_stop"] = "pause"
                j["state"], j["reason"] = "paused", "Paused"
        elif action == "resume":
            if j["state"] == "paused":
                j["state"], j["reason"], j["_stop"] = "queued", None, None
        elif action == "cancel":
            if j["state"] in STATES_ACTIVE:
                if _proc.get("job") == j["id"] or j["state"] in ("running", "verifying"):
                    j["_stop"] = "cancel"
                if j["state"] in ("uploading", "replacing"):
                    raise ValueError("It's already swapping the files — let it finish")
                j["state"], j["reason"], j["finishedAt"] = "cancelled", None, int(time.time())
                if _proc.get("job") != j["id"]:
                    shutil.rmtree(work_root() / j["id"], ignore_errors=True)
        elif action == "remove":
            if j["state"] not in STATES_DONE:
                raise ValueError("Only finished jobs can be removed")
            _q["jobs"].remove(j)
        elif action == "move":
            waiting = [x for x in _q["jobs"] if x["state"] in ("queued", "paused") and x is not j]
            try:
                idx = max(0, min(int(to or 0), len(waiting)))
            except (TypeError, ValueError):
                raise ValueError("Bad position")
            rest = [x for x in _q["jobs"] if x is not j]
            if idx < len(waiting):
                anchor = waiting[idx]
                rest.insert(rest.index(anchor), j)
            else:
                rest.append(j)
            _q["jobs"] = rest
        elif action == "mode":
            if mode not in MODES:
                raise ValueError("Unknown mode")
            _q["mode"] = mode
            for x in _q["jobs"]:
                if x["state"] in STATES_ACTIVE:
                    x["mode"] = mode
            _apply_mode_to_running(mode)
        elif action == "pauseAll":
            _q["paused"] = True
        elif action == "resumeAll":
            _q["paused"] = False
        else:
            raise ValueError("Unknown action")
        _save()
    _wake.set()
    return queue_state()


# ---------------------------------------------------------------- the worker
def _start_worker():
    with _lock:
        if _worker["t"] and _worker["t"].is_alive():
            return
        t = threading.Thread(target=_loop, daemon=True, name="nimbus-encode")
        _worker["t"] = t
        t.start()


def _next_job():
    with _lock:
        if _q["paused"]:
            return None
        for j in _q["jobs"]:
            if j["state"] == "queued" and not (j.get("retryAt") and j["retryAt"] > time.time()):
                j["state"], j["reason"], j["_stop"] = "running", None, None
                j["startedAt"] = j.get("startedAt") or int(time.time())
                _save()
                return j
    return None


def _loop():
    while True:
        try:
            j = _next_job()
        except Exception:
            j = None
        if not j:
            _wake.wait(15)
            _wake.clear()
            continue
        try:
            _process(j)
        except Stop as e:
            with _lock:
                if str(e) == "cancel":
                    shutil.rmtree(work_root() / j["id"], ignore_errors=True)
                    _log(j, "cancelled")
                elif str(e) == "pause":
                    _log(j, "paused")
                j["_stop"], j["fps"], j["eta"] = None, None, None
                _save()
        except DriveGone as e:
            with _lock:
                j["retries"] = int(j.get("retries") or 0) + 1
                wait = min(1800, 60 * (2 ** min(j["retries"] - 1, 5)))
                j["state"], j["retryAt"] = "queued", time.time() + wait
                j["reason"] = "Drive disconnected — retrying in %d min" % max(1, wait // 60)
                j["fps"] = j["eta"] = None
                _log(j, "drive problem: %s; retry in %ds" % (e, wait))
                _save()
        except Exception as e:
            with _lock:
                j["state"], j["error"], j["finishedAt"] = "failed", str(e)[:400], int(time.time())
                j["fps"] = j["eta"] = None
                _log(j, "FAILED: %s" % e)
                _save()


class DriveGone(Exception):
    pass


def _check_source(job, f):
    try:
        with open(f, "rb") as fh:
            fh.read(4096)
    except Exception as e:
        if job.get("remote"):
            raise DriveGone(str(e))
        raise ValueError("Can't read the original file any more: %s" % e)


def _set(job, **kw):
    with _lock:
        job.update(kw)
        _save()


def _process(job):
    f = _ctx["lib_path"](job["video"])
    _check_source(job, f)
    s = job["settings"]
    src = job.get("src")
    if not src:
        src = source_info(job["video"], f)
        _set(job, src=src)
    wd = work_root() / job["id"]
    wd.mkdir(parents=True, exist_ok=True)
    need = int((job["sizes"].get("estimated") or src["size"] * 0.5) * 2.1)
    if free_bytes(wd) < min(need, src["size"] * 2) and not job.get("chunks"):
        _set(job, state="paused", reason="Not enough free disk (need about %s)" % _gb(need))
        return
    dur, fps = src["duration"], src["fps"]
    total_frames = int(round(dur * fps)) if dur else 0
    # ---- 1) video chunks
    chunk_list = []
    if s["video"] != "keep":
        per = max(1, int(round(CHUNK_SECONDS * fps)))
        n = max(1, int(math.ceil(total_frames / float(per)))) if total_frames else 1
        done = set(job.get("chunks") or [])
        _set(job, phase="video", chunk={"done": len(done), "total": n})
        enc_start = time.time()
        enc_frames = 0
        for i in range(n):
            out = wd / ("chunk_%04d.mkv" % i)
            chunk_list.append(out)
            if i in done and out.exists():
                continue
            part = wd / ("chunk_%04d.part.mkv" % i)
            start = i * per / fps
            frames = per if i < n - 1 else 0     # last chunk: until the end
            _check_source(job, f)
            base_done = i * per

            def prog(t, fps_now, base_done=base_done):
                if t is None:
                    return
                done_frames = base_done + t * fps
                pct = min(99.0, 100.0 * done_frames / max(1, total_frames)) * (0.9 if s["audio"] != "keep" else 0.95)
                spd = fps_now or None
                remaining = (total_frames - done_frames) / spd if spd else None
                with _lock:
                    job["progress"] = round(pct, 1)
                    job["fps"] = round(spd, 2) if spd else None
                    job["eta"] = int(remaining + 60) if remaining is not None else None
            try:
                _run(job, video_chunk_cmd(f, src, s, start, frames, part, _q["mode"]), on_progress=prog)
            except RuntimeError:
                if job.get("remote") and not os.path.exists(str(f)):
                    raise DriveGone("source vanished")
                raise
            os.replace(part, out)
            with _lock:
                job.setdefault("chunks", []).append(i)
                job["chunk"] = {"done": len(job["chunks"]), "total": n}
                _save()
            _log(job, "chunk %d/%d done" % (i + 1, n))
            enc_frames += per
    # ---- 2) audio (one pass)
    audio_out = wd / "audio.mka"
    sel = select_tracks(src, s)
    needs_audio_pass = any(act == "convert" for _, act in sel["audio"]) or s["keepOriginalAudio"]
    if needs_audio_pass:
        if not audio_out.exists() and sel["audio"]:
            _set(job, phase="audio")
            part = wd / "audio.part.mka"
            _check_source(job, f)

            def aprog(t, _f):
                if t is not None and dur:
                    with _lock:
                        base = 90.0 if s["video"] != "keep" else 0.0
                        span = 5.0 if s["video"] != "keep" else 90.0
                        job["progress"] = round(base + span * min(1.0, t / dur), 1)
            _run(job, audio_cmd(f, src, s, part), on_progress=aprog)
            os.replace(part, audio_out)
    # ---- 3) mux
    _set(job, phase="mux")
    final_tmp = wd / "final.part.mkv"
    final = wd / "final.mkv"
    if not final.exists():
        cmd = [_ff(), "-hide_banner", "-nostdin", "-y", "-loglevel", "error"]
        if s["video"] != "keep":
            lst = wd / "chunks.txt"
            lst.write_text("".join("file '%s'\n" % p.name for p in chunk_list), "utf-8")
            cmd += ["-f", "concat", "-safe", "0", "-i", str(lst)]
        else:
            cmd += ["-i", str(f)]
        has_audio = audio_out.exists()
        if has_audio:
            cmd += ["-i", str(audio_out)]
        cmd += ["-i", str(f)]
        src_idx = 2 if has_audio else 1
        cmd += ["-map", "0:v:0"]
        if has_audio:
            cmd += ["-map", "1:a"]
        else:
            for t, _act in sel["audio"]:
                cmd += ["-map", "%d:%d" % (src_idx, src["audio"][t]["abs"])]
        subs = src.get("subList") or []
        for o, i in enumerate(sel["subs"]):
            cmd += ["-map", "%d:%d" % (src_idx, subs[i]["abs"])]
        atts = src.get("attachments") or []
        for i in sel["attach"]:
            cmd += ["-map", "%d:%d" % (src_idx, atts[i]["abs"])]
        cmd += ["-map_chapters", str(src_idx), "-map_metadata", str(src_idx), "-c", "copy"]
        for o, i in enumerate(sel["subs"]):     # keep forced / default / SDH flags exactly as they were
            d = subs[i].get("disp") or {}
            flags = [k for k in ("default", "forced", "hearing_impaired", "comment") if d.get(k)]
            if "forced" not in flags and _is_forced(subs[i]):
                flags.append("forced")
            cmd += ["-disposition:s:%d" % o, "+".join(flags) if flags else "0"]
        if not has_audio:
            for o, (t, _act) in enumerate(sel["audio"]):
                cmd += _disposition_args(src, t, o)
        cmd += ["-f", "matroska", str(final_tmp)]
        _check_source(job, f)
        _run(job, cmd)
        os.replace(final_tmp, final)
    # ---- 4) verify
    _set(job, state="verifying", phase="verify", progress=97)
    plan = sel["audio"]
    expect_audio = len(plan) + (1 if s["keepOriginalAudio"] and dict(plan).get(src["primary"]) == "convert" else 0)
    verify(job, final, src, expect_audio, s, sel)
    # ---- 5) replace
    new_size = final.stat().st_size
    if new_size >= src["size"] and s["video"] != "keep":
        _log(job, "new file isn't smaller (%d >= %d) - keeping the original" % (new_size, src["size"]))
    new_vid = replace(job, f, final)
    with _lock:
        job.update(state="done", phase=None, progress=100, fps=None, eta=None, finishedAt=int(time.time()),
                   newVideo=new_vid, reason=None)
        job["sizes"]["final"] = new_size
        job["saved"] = max(0, src["size"] - new_size)
        _save()
    shutil.rmtree(wd, ignore_errors=True)
    _log(job, "done: %s -> %s (%s -> %s)" % (job["video"], new_vid, _gb(src["size"]), _gb(new_size)))


def verify(job, out, src, expect_audio, s, sel=None):
    sel = sel or select_tracks(src, s)
    d = _probe_raw(out)
    streams = d["streams"]
    nv = sum(1 for x in streams if x.get("codec_type") == "video" and not (x.get("disposition") or {}).get("attached_pic"))
    na = sum(1 for x in streams if x.get("codec_type") == "audio")
    ns = sum(1 for x in streams if x.get("codec_type") == "subtitle")
    dur = float(d.get("format", {}).get("duration") or 0)
    problems = []
    if nv != 1:
        problems.append("expected 1 video stream, found %d" % nv)
    if na != expect_audio:
        problems.append("expected %d audio tracks, found %d" % (expect_audio, na))
    if ns != len(sel["subs"]):
        problems.append("expected %d subtitle tracks, found %d" % (len(sel["subs"]), ns))
    nt = sum(1 for x in streams if x.get("codec_type") == "attachment")
    if nt != len(sel["attach"]):
        problems.append("expected %d attachments, found %d" % (len(sel["attach"]), nt))
    kept_forced = [i for i in sel["subs"] if _is_forced((src.get("subList") or [])[i])]
    out_forced = sum(1 for x in streams if x.get("codec_type") == "subtitle" and (x.get("disposition") or {}).get("forced"))
    if out_forced < len(kept_forced):
        problems.append("forced subtitle flag lost")
    if src["duration"] and abs(dur - src["duration"]) > 0.5:
        problems.append("length differs: %.2fs vs %.2fs" % (dur, src["duration"]))
    for args in (["-t", "10"], ["-sseof", "-10"]):
        cmd = [_ff(), "-hide_banner", "-nostdin", "-v", "error"] + (args if args[0] == "-sseof" else []) + \
              ["-i", str(out)] + (args if args[0] == "-t" else []) + ["-map", "0:v:0", "-map", "0:a?", "-f", "null", "-"]
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
        # Timestamp warnings from the null muxer ("non monotonically increasing dts") aren't decode errors — MKV's 1 ms
        # timestamps trigger them on perfectly good files (the source too), so they're ignored.
        errs = [ln for ln in r.stderr.strip().splitlines()
                if ln.strip() and not re.search(r"monoton|Non-monotonous DTS|changing to \d+\. This may result", ln)]
        if r.returncode != 0 or errs:
            problems.append("decode errors near the %s: %s" % ("start" if args[0] == "-t" else "end",
                                                               ((errs or r.stderr.strip().splitlines() or ["?"])[-1])[:160]))
    if problems:
        _log(job, "verify failed: " + "; ".join(problems))
        raise ValueError("Check failed — the original was left untouched (" + "; ".join(problems) + ")")
    _log(job, "verified: %d video, %d audio, %d subs, %.2fs" % (nv, na, ns, dur))


# ---------------------------------------------------------------- replacing the original
def trash_dir():
    t = os.environ.get("NIMBUS_TRASH_DIR")
    return Path(t) if t else Path.home() / ".Trash"


def _unique(p):
    if not p.exists():
        return p
    i = 2
    while True:
        c = p.with_name("%s %d%s" % (p.stem, i, p.suffix))
        if not c.exists():
            return c
        i += 1


def _drive_remote_path(f):
    """Map a file under the rclone mount to 'gdrive:path' (config drive_mount / drive_remote)."""
    cfg = _cfg()
    mount = Path(os.path.expanduser(str(cfg.get("drive_mount") or os.environ.get("NIMBUS_DRIVE_MOUNT") or "~/NimbusDrive")))
    remote = str(cfg.get("drive_remote") or os.environ.get("NIMBUS_DRIVE_REMOTE") or "gdrive:")
    if not remote.endswith(":") and ":" not in remote:
        remote += ":"
    try:
        relp = Path(f).resolve().relative_to(mount.resolve())
    except ValueError:
        try:
            relp = Path(f).relative_to(mount)
        except ValueError:
            return None
    sep = "" if remote.endswith(":") or remote.endswith("/") else "/"
    return remote + sep + relp.as_posix()


def replace(job, orig, new_file):
    _set(job, state="replacing", phase="replace", progress=98)
    dest = orig.with_suffix(".mkv")
    remote = job.get("remote") and _drive_remote_path(orig)
    if remote:
        return _replace_drive(job, orig, new_file, dest)
    # local: original -> Trash, new file -> original's place (as .mkv)
    if dest != orig and dest.exists():
        dest = _unique(dest.with_name(dest.stem + " (Nimbus).mkv"))
    staged = orig.with_name(orig.stem + ".nimbus-new.mkv")
    size = new_file.stat().st_size
    if _cross_device(new_file, orig.parent):
        shutil.copy2(str(new_file), str(staged))
    else:
        os.replace(new_file, staged)
    if staged.stat().st_size != size:
        try:
            staged.unlink()
        except Exception:
            pass
        raise ValueError("Copying the new file into place failed — original untouched")
    td = trash_dir()
    td.mkdir(parents=True, exist_ok=True)
    tgt = _unique(td / orig.name)
    shutil.move(str(orig), str(tgt))
    _log(job, "original moved to Trash: %s" % tgt)
    os.replace(staged, dest)
    return _finish_ids(job, orig, dest)


def _cross_device(a, b_dir):
    try:
        return os.stat(str(a)).st_dev != os.stat(str(b_dir)).st_dev
    except Exception:
        return True


def _rclone(job, args, timeout=None):
    cmd = ["rclone"] + args
    _log(job, "$ " + " ".join(cmd))
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout or 6 * 3600)
    if r.returncode != 0:
        raise DriveGone((r.stderr or "rclone failed").strip().splitlines()[-1][:300] if r.stderr.strip() else "rclone failed")
    return r.stdout


def _replace_drive(job, orig, new_file, dest):
    if not _have_bin("rclone"):
        raise ValueError("rclone isn't installed — can't upload the new file to Google Drive")
    _set(job, state="uploading", phase="upload", progress=98)
    r_orig = _drive_remote_path(orig)
    r_dest = _drive_remote_path(dest)
    r_tmp = _drive_remote_path(orig.with_name(orig.stem + ".nimbus-new.mkv"))
    size = new_file.stat().st_size
    _rclone(job, ["copyto", str(new_file), r_tmp, "--checksum", "--retries", "5", "--low-level-retries", "20"])
    info = json.loads(_rclone(job, ["lsjson", r_tmp], timeout=300) or "[]")
    if not info or int(info[0].get("Size", -1)) != size:
        raise ValueError("Upload check failed (size mismatch) — the original on Drive is untouched")
    _set(job, state="replacing", phase="replace")
    # original -> Drive trash, then the uploaded file takes its name
    _rclone(job, ["deletefile", r_orig, "--drive-use-trash=true"], timeout=600)
    _log(job, "original moved to Google Drive trash: %s" % r_orig)
    if r_dest != r_orig:
        try:
            ex = json.loads(_rclone(job, ["lsjson", r_dest], timeout=300) or "[]")
        except DriveGone:
            ex = []
        if ex:
            dest = dest.with_name(dest.stem + " (Nimbus).mkv")
            r_dest = _drive_remote_path(dest)
    _rclone(job, ["moveto", r_tmp, r_dest], timeout=600)
    return _finish_ids(job, orig, dest)


def _finish_ids(job, orig, dest):
    try:
        new_vid = _ctx["rel"](dest)
    except Exception:
        new_vid = job["video"]
    if new_vid != job["video"]:
        try:
            _ctx["remap"](job["video"], new_vid)
            _log(job, "moved watch progress/markers %s -> %s" % (job["video"], new_vid))
        except Exception as e:
            _log(job, "remap failed: %s" % e)
    try:
        _ctx["invalidate"]()
    except Exception:
        pass
    return new_vid
