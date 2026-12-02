"""On-the-fly conversion while streaming (HLS).

A session is one viewer watching one file at one quality. ffmpeg writes ~4 s MPEG-TS segments into a temp
folder; the playlist is written up front for the whole film (segment N always covers N*4 .. N*4+4 s), so a
player can seek anywhere: asking for a segment that isn't there restarts ffmpeg at that boundary.

  POST /api/stream/start   {video, quality, audio, channels, subs: {burn: idx}, start, kbps, client}
  GET  /api/stream/<id>/master.m3u8 | video.m3u8 | seg-<n>.ts
  Auto (adaptive): the master lists a ladder; each step has v-<name>.m3u8 and s-<name>-<n>.ts and is converted
  only while a player is asking for it (all steps cut at the same 4 s boundaries, so players switch cleanly).
  Auto is the default (settings lanDefault/remoteDefault = "auto"). The ladder runs from Data saver (360p) up to
  the step that fits the source; with {"direct": true} (the player can decode the file itself) Auto on the home
  network plays the original file untouched when the connection can carry it, and the answer carries
  "auto": true + "fallback" so the player moves to the ladder by itself if it starts to stall.
  "highest" = the original file (or, with {"direct": false}, the top step that fits the source).
  "default" (or no quality) = the profile's Settings choice prefs["playback.quality"] (server.py passes it in),
  else the server default for where the viewer is.
  POST /api/stream/stop    {session}
  GET  /api/stream/qualities?video=   GET|POST /api/stream/settings

Python 3.9, standard library only. server.py supplies paths/probing through init()."""
import json
import math
import os
import re
import secrets
import shutil
import signal
import subprocess
import tempfile
import threading
import time
from pathlib import Path

SEG = 4.0
# name -> (max height, video kbit/s, audio kbit/s stereo)
LADDER = {
    "2160p": (2160, 16000, 192),
    "1080p": (1080, 6000, 160),
    "720p": (720, 3000, 128),
    "480p": (480, 1200, 96),
    "saver": (360, 600, 64),      # "Data saver": 360p at about 0.7 Mbit/s all in
}
ORDER = ["2160p", "1080p", "720p", "480p", "saver"]
LABELS = {"original": "Original", "2160p": "4K", "1080p": "1080p", "720p": "720p", "480p": "480p",
          "saver": "Data saver", "auto": "Auto", "highest": "Highest"}
DEFAULTS = {"lanDefault": "auto", "remoteDefault": "auto", "maxConcurrent": 2, "hardware": True,
            "maxTempMB": 4096}
IDLE_KILL = 45          # seconds without a request -> stop ffmpeg (the segments stay)
IDLE_DROP = 600         # seconds without a request -> forget the session and delete its files
AHEAD = 40              # segments ffmpeg may run ahead of the viewer before it is paused (~2.5 min)
BEHIND = 15             # segments kept behind the viewer
WAIT = 40               # seconds a segment request waits for ffmpeg
GRACE = 8               # adaptive: seconds a step nobody asks for any more keeps converting
AUTO_STEPS = ["saver", "480p", "720p", "1080p", "2160p"]
PREF_CHOICES = ("auto", "highest", "1080p", "720p", "480p", "saver", "datasaver", "original", "2160p")

_ctx = {}
_lock = threading.RLock()
_sessions = {}
_caps = {}
_hdr_mem = {}
_canvas_mem = {}
_checks = []            # fn(handler, video_rel) -> None or an error string (parental controls hook)
_started = [False]


def init(ctx):
    """ctx: ffmpeg, ffprobe, lib_path, inside_lib, is_video, rel, probe, load_config, save_config, classify (ip -> kind)"""
    _ctx.update(ctx)
    if not _started[0]:
        _started[0] = True
        threading.Thread(target=_reaper, daemon=True).start()
        import atexit
        atexit.register(shutdown)
    root = _root(create=False)
    if root.exists():          # leftovers from a crash
        shutil.rmtree(str(root), ignore_errors=True)


def add_video_check(fn):
    """fn(handler, video_rel) -> error text to refuse, or None. Used by parental controls."""
    _checks.append(fn)


def _root(create=True):
    base = _ctx.get("temp_dir") or os.path.join(tempfile.gettempdir(), "nimbus-stream-%d" % os.getpid())
    p = Path(base)
    if create:
        p.mkdir(parents=True, exist_ok=True)
    return p


def settings():
    cfg = (_ctx["load_config"]() or {}).get("stream") or {}
    out = dict(DEFAULTS)
    for k in out:
        if k in cfg:
            out[k] = cfg[k]
    return out


def set_settings(body):
    if not isinstance(body, dict):
        raise ValueError("Expected settings")
    cur = settings()
    for k in ("lanDefault", "remoteDefault"):
        if k in body:
            if body[k] not in ("original", "auto", "highest") + tuple(ORDER):
                raise ValueError("Unknown quality")
            cur[k] = body[k]
    if "maxConcurrent" in body:
        n = body["maxConcurrent"]
        if type(n) is not int or not 1 <= n <= 8:
            raise ValueError("Conversions at once must be 1 to 8")
        cur["maxConcurrent"] = n
    if "hardware" in body:
        cur["hardware"] = bool(body["hardware"])
    if "maxTempMB" in body:
        n = body["maxTempMB"]
        if type(n) is not int or not 256 <= n <= 200000:
            raise ValueError("Temporary space must be 256 MB or more")
        cur["maxTempMB"] = n
    cfg = _ctx["load_config"]() or {}
    cfg["stream"] = cur
    _ctx["save_config"](cfg)
    return cur


def caps(force=False):
    """What this machine's ffmpeg can do."""
    if _caps and not force:
        return _caps
    ff = _ctx.get("ffmpeg")
    out = {"ffmpeg": bool(ff), "h264_videotoolbox": False, "libx264": False, "zscale": False, "tonemap": False}
    if ff:
        try:
            enc = subprocess.run([ff, "-hide_banner", "-encoders"], capture_output=True, text=True, timeout=15).stdout
            fil = subprocess.run([ff, "-hide_banner", "-filters"], capture_output=True, text=True, timeout=15).stdout
            out["h264_videotoolbox"] = "h264_videotoolbox" in enc
            out["libx264"] = "libx264" in enc
            out["zscale"] = bool(re.search(r"\bzscale\b", fil))
            out["tonemap"] = bool(re.search(r"\btonemap\b", fil))
        except Exception:
            pass
    _caps.clear()
    _caps.update(out)
    return _caps


def _is_hdr(f):
    """PQ / HLG source? (asks ffprobe once per file)"""
    key = str(f)
    if key in _hdr_mem:
        return _hdr_mem[key]
    hdr = False
    fp = _ctx.get("ffprobe")
    if fp:
        try:
            # the stream's tag and the first frame's: FFmpeg 8.1 reports the stream as "unknown" when only the
            # bitstream (not the container) says PQ, which would skip tone-mapping and wash the picture out
            r = subprocess.run([fp, "-v", "error", "-select_streams", "v:0", "-read_intervals", "%+#1",
                                "-show_entries", "stream=color_transfer:frame=color_transfer",
                                "-of", "default=nw=1:nk=1", str(f)], capture_output=True, text=True, timeout=120)
            hdr = any(t.strip().lower() in ("smpte2084", "arib-std-b67") for t in r.stdout.splitlines())
        except Exception:
            pass
    _hdr_mem[key] = hdr
    return hdr


def _sub_canvas(f, idx):
    """(width, height) the picture-subtitle stream idx was drawn for, or (0, 0) when the file doesn't say."""
    key = (str(f), idx)
    if key in _canvas_mem:
        return _canvas_mem[key]
    wh = (0, 0)
    fp = _ctx.get("ffprobe")
    if fp:
        try:
            r = subprocess.run([fp, "-v", "error", "-select_streams", "s:%d" % idx, "-show_entries", "stream=width,height",
                                "-of", "csv=p=0", str(f)], capture_output=True, text=True, timeout=120)
            m = re.match(r"\s*(\d+),(\d+)", r.stdout)
            if m:
                wh = (int(m.group(1)), int(m.group(2)))
        except Exception:
            pass
    _canvas_mem[key] = wh
    return wh


def _even(n):
    n = int(round(n))
    return n - (n % 2)


def resolve_quality(quality, src_h, kind="private", kbps=None):
    """-> one of 'original' or a LADDER name. 'default' follows the settings for where the viewer is;
    'auto' picks the best step the viewer's measured speed (kbit/s) can carry."""
    s = settings()
    q = quality or "default"
    if q == "default":
        q = s["lanDefault"] if kind in ("loopback", "private") else s["remoteDefault"]
    if q == "auto":
        q = "1080p"
        if kbps:
            q = "saver"
            for name in ("2160p", "1080p", "720p", "480p", "saver"):
                h, vb, ab = LADDER[name]
                if (vb + ab) <= 0.7 * float(kbps):
                    q = name
                    break
    if q == "highest":
        q = "original"
    if q != "original" and q not in LADDER:
        raise ValueError("Unknown quality")
    if q in ("2160p", "1080p", "720p", "480p") and src_h:      # never upscale: fall to the step that fits the source
        for name in ("2160p", "1080p", "720p", "480p"):
            if ORDER.index(name) >= ORDER.index(q) and (LADDER[name][0] <= max(src_h, 480) * 1.12 or name == "480p"):
                q = name
                break
    return q


def qualities(video_rel):
    f = _file(video_rel)
    p = _ctx["probe"](f) or {}
    v = p.get("video") or {}
    h = int(v.get("height") or 0)
    w = int(v.get("width") or 0)
    eff = max(h, int(w * 9 / 16)) if w else h          # 3840x1600 scope films still count as 4K
    opts = [{"id": "original", "label": "Original", "detail": ("%dp" % h) if h else "", "direct": True}]
    if caps()["ffmpeg"]:
        for name in ORDER:
            mh, vb, ab = LADDER[name]
            if name != "saver" and name != "480p" and eff and mh > eff * 1.12:
                continue
            opts.append({"id": name, "label": LABELS[name], "detail": "%.1f Mbit/s" % ((vb + ab) / 1000.0),
                         "kbps": vb + ab})
        opts.append({"id": "auto", "label": "Auto", "detail": "fits your connection"})
    out = {"video": video_rel, "height": h, "width": w, "options": opts, "settings": settings(),
           "canConvert": bool(caps()["ffmpeg"])}
    out.update(_tracks(p))        # picture subtitles only show in a converted stream: players offer them here
    return out


def _file(video_rel):
    f = _ctx["lib_path"](video_rel)
    if not _ctx["inside_lib"](f) or not _ctx["is_video"](f) or not f.is_file():
        raise ValueError("Unknown video")
    return f


def _tracks(probe, ai=None, burn=None):
    """Sound tracks, and picture subtitles (PGS / VobSub / DVB) that can be drawn into a converted picture."""
    au = probe.get("audio") or []
    if not (isinstance(ai, int) and 0 <= ai < len(au)):
        ai = 0
    audio = []
    for i, a in enumerate(au):
        lang = a.get("lang") or "und"
        chn = int(a.get("channels") or 2)
        label = (lang.upper() if lang != "und" else "Unknown") + " · " + ("5.1" if chn == 6 else "7.1" if chn == 8
                                                                          else "Stereo" if chn == 2 else "%d ch" % chn)
        title = a.get("title") or ""
        if title and len(title) < 30:
            label += " · " + title
        audio.append({"index": i, "lang": lang, "label": label, "channels": chn, "selected": i == ai})
    pics = []
    for i, sb in enumerate(probe.get("subs") or []):
        if not sb.get("text"):
            lang = sb.get("lang") or "und"
            pics.append({"index": i, "lang": lang, "forced": bool(sb.get("forced")),
                         "label": (lang.upper() if lang != "und" else "Unknown") + (" (Forced)" if sb.get("forced") else ""),
                         "selected": burn == i})
    return {"audioTracks": audio, "pictureSubtitles": pics, "burn": burn if isinstance(burn, int) else None}


class Busy(Exception):
    pass


class Session(object):
    def __init__(self, sid, f, video_rel, quality, opts, probe, owner, client, group=None):
        self.group = group          # adaptive: the Ladder this step belongs to
        self.id = sid
        self.f = f
        self.rel = video_rel
        self.quality = quality
        self.opts = opts
        self.duration = float(probe.get("duration") or 0)
        self.src_start = float(probe.get("start") or 0)
        self.probe = probe
        self.owner = owner
        self.client = client
        self.count = max(1, int(math.ceil(self.duration / SEG))) if self.duration > 0 else 1
        self.dir = (_root() / sid / quality) if group is not None else (_root() / sid)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.seg_prefix = ("s-%s-" % quality) if group is not None else "seg-"
        self.proc = None
        self.run_start = 0          # first segment of the current ffmpeg run
        self.want = 0               # last segment the viewer asked for
        self.paused = False
        self._prod = -1
        self.last = time.time()
        self.created = time.time()
        self.lock = threading.RLock()
        self.error = None
        self.log = self.dir / "ffmpeg.log"
        v = probe.get("video") or {}
        sw, sh = int(v.get("width") or 1920), int(v.get("height") or 1080)
        mh, vb, ab = LADDER[quality]
        # fit inside (mh*16/9) x mh, keeping the film's shape; never upscale
        scale = min(1.0, mh / float(sh), (mh * 16.0 / 9.0) / float(sw))
        self.w, self.h = _even(sw * scale), _even(sh * scale)
        self.vb = vb
        self.ch = 6 if (opts.get("channels") == 6 and self._src_channels() >= 6) else 2
        self.ab = 384 if self.ch == 6 else ab
        if group is not None:       # the same sound on every step, so a switch is never heard
            self.ab = 384 if self.ch == 6 else 128
        self.fps = float(v.get("fps") or 0) or 24.0

    def _src_channels(self):
        au = self.probe.get("audio") or []
        i = self.opts.get("audio")
        if au and isinstance(i, int) and 0 <= i < len(au):
            return int(au[i].get("channels") or 2)
        return int(au[0].get("channels") or 2) if au else 0

    # ---- ffmpeg
    def _encoder(self):
        c = caps()
        if settings()["hardware"] and c["h264_videotoolbox"]:
            return "h264_videotoolbox"
        return "libx264"

    def _vf(self, start):
        chain = []
        burn = (self.opts.get("subs") or {}).get("burn") if isinstance(self.opts.get("subs"), dict) else None
        subs = self.probe.get("subs") or []
        text_burn = isinstance(burn, int) and 0 <= burn < len(subs) and subs[burn].get("text")
        if text_burn:
            # the subtitles filter reads the file from zero: give frames their real time, draw, then rebase
            esc = _filter_path(self.f)
            chain.append("setpts=PTS+%.3f/TB" % start)
            chain.append("subtitles=filename='%s':si=%d" % (esc, burn))
            chain.append("setpts=PTS-STARTPTS")
        # shrink first: tone-mapping a 4K frame in floating point is far slower than doing it at the target size
        chain.append("scale=%d:%d:flags=bicubic" % (self.w, self.h))
        if _is_hdr(self.f):
            c = caps()
            if c["zscale"] and c["tonemap"]:
                chain.append("zscale=t=linear:npl=100,format=gbrpf32le,zscale=p=bt709,"
                             "tonemap=tonemap=hable:desat=0,zscale=t=bt709:m=bt709:r=tv")
            # else: no zscale in this ffmpeg -> colours come out flat (documented fallback)
        chain.append("format=yuv420p")
        return ",".join(chain)

    def _image_graph(self, burn, start):
        """Filter graph that draws picture subtitles (PGS / VobSub / DVB) onto the finished SDR frame.
        The video is shrunk and tone-mapped FIRST, so the subtitle keeps its own colours; the subtitle canvas is
        fitted to the frame's width and sits on its bottom edge (a 1920x1080 canvas over a 1920x800 scope film
        would otherwise put the text in the missing black bars)."""
        v = self.probe.get("video") or {}
        sw, sh = int(v.get("width") or 0), int(v.get("height") or 0)
        cw, ch = _sub_canvas(self.f, burn)
        if cw <= 0 or ch <= 0 or (cw, ch) == (sw, sh):
            tw, th = self.w, self.h
        else:
            tw, th = self.w, max(2, _even(self.w * ch / float(cw)))
        return ("[0:v:0]%s[v0];[0:s:%d]scale=%d:%d:flags=bilinear[sb];"
                "[v0][sb]overlay=x=(W-w)/2:y=H-h:eof_action=pass:format=auto,format=yuv420p[v]"
                % (self._vf(start), burn, tw, th))

    def command(self, n):
        ff = _ctx["ffmpeg"]
        start = n * SEG
        enc = self._encoder()
        au = self.probe.get("audio") or []
        ai = self.opts.get("audio")
        if not (isinstance(ai, int) and 0 <= ai < len(au)):
            ai = 0
        subs = self.probe.get("subs") or []
        burn = (self.opts.get("subs") or {}).get("burn") if isinstance(self.opts.get("subs"), dict) else None
        image_burn = isinstance(burn, int) and 0 <= burn < len(subs) and not subs[burn].get("text")
        cmd = [ff, "-hide_banner", "-loglevel", "error", "-nostdin", "-y"]
        if enc == "h264_videotoolbox":        # on a Mac, let the video chip decode too (4K HEVC is heavy in software)
            cmd += ["-hwaccel", "videotoolbox"]
        # always seek, even to 0: that makes every run (and every step of an adaptive ladder) count time the same way
        cmd += ["-ss", "%.3f" % start]
        cmd += ["-i", str(self.f)]
        if image_burn:
            cmd += ["-filter_complex", self._image_graph(burn, start), "-map", "[v]"]
        else:
            cmd += ["-map", "0:v:0", "-vf", self._vf(start)]
        if au:
            cmd += ["-map", "0:a:%d" % ai]
        gop = max(1, int(round(self.fps * SEG)))
        cmd += ["-c:v", enc, "-b:v", "%dk" % self.vb, "-maxrate", "%dk" % int(self.vb * 1.25),
                "-bufsize", "%dk" % (self.vb * 2), "-profile:v", "high", "-bf", "0",       # no B-frames: nothing is shifted at the start, so steps line up exactly
                "-force_key_frames", "expr:gte(t,n_forced*%g)" % SEG, "-g", str(gop * 2)]
        if enc == "libx264":
            cmd += ["-preset", "veryfast", "-sc_threshold", "0", "-threads", "0"]
        else:
            cmd += ["-allow_sw", "1", "-realtime", "1"]
        if _is_hdr(self.f):
            # the frames are SDR now: say so, or players treat them as PQ/HLG (FFmpeg 8.1 copies the source's tags)
            cmd += ["-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709"]
        if au:
            cmd += ["-c:a", "aac", "-ac", str(self.ch), "-b:a", "%dk" % self.ab, "-ar", "48000"]
        cmd += ["-sn", "-dn", "-map_metadata", "-1", "-map_chapters", "-1",
                "-max_muxing_queue_size", "2048", "-muxdelay", "0", "-muxpreload", "0",
                "-output_ts_offset", "%.3f" % start,
                "-f", "hls", "-hls_time", "%g" % (SEG - 0.5),      # cut at every forced keyframe even if the film starts a few frames late
 "-hls_list_size", "0", "-hls_segment_type", "mpegts",
                "-hls_flags", "temp_file+independent_segments", "-start_number", str(n),
                "-hls_segment_filename", str(self.dir / "seg-%d.ts"), str(self.dir / ("run-%d.m3u8" % n))]
        return cmd

    def stop_proc(self):
        with self.lock:
            p, self.proc = self.proc, None
            self.paused = False
        if p and p.poll() is None:
            try:
                p.send_signal(signal.SIGCONT)
            except Exception:
                pass
            try:
                p.terminate()
                p.wait(timeout=3)
            except Exception:
                try:
                    p.kill()
                except Exception:
                    pass

    def running(self):
        p = self.proc
        return bool(p and p.poll() is None)

    def start_at(self, n):
        self.stop_proc()
        _make_room(self.group or self)
        _ensure_watchdog()
        for t in self.dir.glob("*.tmp"):
            try:
                t.unlink()
            except OSError:
                pass
        with self.lock:
            self.run_start = n
            self._prod = n - 1
            self.error = None
            logf = open(str(self.log), "ab")
            try:
                self.proc = subprocess.Popen(self.command(n), stdout=subprocess.DEVNULL, stderr=logf,
                                             stdin=subprocess.DEVNULL)
            finally:
                logf.close()

    def seg_path(self, n):
        return self.dir / ("seg-%d.ts" % n)

    def produced(self):
        """Highest finished segment of the current run, or run_start-1."""
        n = max(self._prod, self.run_start - 1)
        while (self.dir / ("seg-%d.ts" % (n + 1))).exists():
            n += 1
        self._prod = n
        return n

    def _throttle(self):
        p = self.proc
        if not p or p.poll() is not None:
            return
        ahead = self.produced() - self.want
        try:
            if not self.paused and ahead > AHEAD:
                p.send_signal(signal.SIGSTOP)
                self.paused = True
            elif self.paused and ahead < AHEAD // 2:
                p.send_signal(signal.SIGCONT)
                self.paused = False
        except Exception:
            pass

    def _trim(self):
        for t in self.dir.glob("seg-*.ts"):
            try:
                k = int(t.stem.split("-")[1])
            except ValueError:
                continue
            if k < self.want - BEHIND:
                try:
                    t.unlink()
                except OSError:
                    pass

    def segment(self, n):
        """Path of finished segment n (starting / restarting ffmpeg as needed). Raises ValueError."""
        if n < 0 or n >= self.count:
            raise ValueError("No such segment")
        self.last = time.time()
        with self.lock:
            self.want = n
            f = self.seg_path(n)
            if not f.exists():
                reachable = self.running() and self.run_start <= n <= self.produced() + 4
                if not reachable:
                    self.start_at(n)
            if self.paused:
                self._throttle()
        deadline = time.time() + WAIT
        f = self.seg_path(n)
        while not f.exists():
            p = self.proc
            if p is None or p.poll() is not None:
                if f.exists():
                    break
                # ffmpeg ended: the tail of a film can be shorter than the playlist promised
                if p is not None and p.returncode == 0 and n >= self.run_start:
                    return None
                self.error = self._last_error()
                raise ValueError(self.error or "Conversion stopped unexpectedly")
            if time.time() > deadline:
                raise ValueError("Conversion is taking too long")
            time.sleep(0.08)
            self.last = time.time()
        self._throttle()
        if n % 8 == 0:
            self._trim()
        return f

    def _last_error(self):
        try:
            t = self.log.read_text("utf-8", errors="replace").strip().splitlines()
            return ("Conversion failed: " + t[-1][:200]) if t else None
        except OSError:
            return None

    def playlist(self, query=""):
        q = ("?" + query) if query else ""
        out = ["#EXTM3U", "#EXT-X-VERSION:3", "#EXT-X-TARGETDURATION:%d" % int(math.ceil(SEG) + 1),
               "#EXT-X-MEDIA-SEQUENCE:0", "#EXT-X-PLAYLIST-TYPE:VOD", "#EXT-X-INDEPENDENT-SEGMENTS"]
        for i in range(self.count):
            d = SEG if i < self.count - 1 else max(0.1, self.duration - SEG * (self.count - 1))
            out.append("#EXTINF:%.3f," % d)
            out.append("%s%d.ts%s" % (self.seg_prefix, i, q))
        out.append("#EXT-X-ENDLIST")
        return "\n".join(out) + "\n"

    def master(self, query=""):
        q = ("?" + query) if query else ""
        bw = int((self.vb * 1.25 + self.ab) * 1000)
        codecs = "avc1.640028,mp4a.40.2" if (self.probe.get("audio") or []) else "avc1.640028"
        return ("#EXTM3U\n#EXT-X-VERSION:3\n#EXT-X-INDEPENDENT-SEGMENTS\n"
                "#EXT-X-STREAM-INF:BANDWIDTH=%d,AVERAGE-BANDWIDTH=%d,RESOLUTION=%dx%d,CODECS=\"%s\"\nvideo.m3u8%s\n"
                % (bw, int((self.vb + self.ab) * 1000), self.w, self.h, codecs, q))

    def close(self):
        self.stop_proc()
        shutil.rmtree(str(self.dir), ignore_errors=True)

    def text_subs(self):
        out = []
        import urllib.parse
        for sb in self.probe.get("subs") or []:
            if sb.get("text"):
                lang = (sb.get("lang") or "und")
                title = sb.get("title") or ""
                label = (lang.upper() if lang != "und" else "Unknown") + (" (Forced)" if sb.get("forced") else "") \
                    + ((" · " + title) if title and len(title) < 30 else "")
                out.append({"index": sb.get("index"), "lang": lang, "label": label, "forced": bool(sb.get("forced")),
                            "url": "/api/subtrack?v=%s&i=%d" % (urllib.parse.quote(self.rel), int(sb.get("index") or 0))})
        return out

    def tracks(self):
        """What the viewer can change while converting: sound tracks, and picture subtitles to draw into the picture."""
        burn = (self.opts.get("subs") or {}).get("burn") if isinstance(self.opts.get("subs"), dict) else None
        return _tracks(self.probe, self.opts.get("audio"), burn)

    def public(self):
        return {"session": self.id, "url": "/api/stream/%s/master.m3u8" % self.id, "quality": self.quality,
                "label": LABELS.get(self.quality, self.quality), "width": self.w, "height": self.h,
                "kbps": self.vb + self.ab, "duration": self.duration, "segment": SEG, "direct": False,
                "channels": self.ch, "encoder": self._encoder(), "video": self.rel}


class Ladder(object):
    """Auto: one viewer, several steps of the same film. Only the step a player is asking for is converted;
    a step nobody asks for any more is stopped after GRACE seconds. Counts as one conversion."""

    def __init__(self, sid, f, video_rel, names, first, opts, probe, owner, client):
        self.id = sid
        self.rel = video_rel
        self.owner = owner
        self.client = client
        self.quality = "auto"
        self.created = time.time()
        self.last = time.time()
        self.dir = _root() / sid
        self.dir.mkdir(parents=True, exist_ok=True)
        self.steps = {}
        for name in names:
            self.steps[name] = Session(sid, f, video_rel, name, opts, probe, owner, client, group=self)
        self.names = list(names)
        self.first = first if first in self.steps else self.names[0]
        self.current = self.first
        self.seen = {}

    # the reaper and the concurrency cap treat this like one Session
    def running(self):
        return any(s.running() for s in self.steps.values())

    def stop_proc(self):
        for s in self.steps.values():
            s.stop_proc()

    def _throttle(self):
        now = time.time()
        for name, s in self.steps.items():
            if s.running():
                if name != self.current and now - self.seen.get(name, 0) > GRACE:
                    s.stop_proc()
                else:
                    s._throttle()

    def _trim(self):
        for s in self.steps.values():
            s._trim()

    def close(self):
        self.stop_proc()
        shutil.rmtree(str(self.dir), ignore_errors=True)

    def start_at(self, n):
        self.steps[self.first].want = n
        self.steps[self.first].start_at(n)
        self.seen[self.first] = time.time()

    def segment(self, name, n):
        s = self.steps.get(name)
        if s is None:
            raise ValueError("Unknown stream file")
        now = time.time()
        self.last = now
        self.seen[name] = now
        self.current = name
        out = s.segment(n)
        self.last = time.time()
        for other, o in self.steps.items():        # the step the player left: let it finish its thought, then stop
            if other != name and o.running() and time.time() - self.seen.get(other, 0) > GRACE:
                o.stop_proc()
        return out

    def master(self, query=""):
        q = ("?" + query) if query else ""
        out = ["#EXTM3U", "#EXT-X-VERSION:3", "#EXT-X-INDEPENDENT-SEGMENTS"]
        order = [self.first] + [n for n in self.names if n != self.first]      # players start on the first one listed
        for name in order:
            s = self.steps[name]
            codecs = "avc1.640028,mp4a.40.2" if (s.probe.get("audio") or []) else "avc1.640028"
            out.append("#EXT-X-STREAM-INF:BANDWIDTH=%d,AVERAGE-BANDWIDTH=%d,RESOLUTION=%dx%d,CODECS=\"%s\""
                       % (int((s.vb * 1.25 + s.ab) * 1000), int((s.vb + s.ab) * 1000), s.w, s.h, codecs))
            out.append("v-%s.m3u8%s" % (name, q))
        return "\n".join(out) + "\n"

    def text_subs(self):
        return self.steps[self.first].text_subs()

    def tracks(self):
        return self.steps[self.first].tracks()

    def public(self):
        f = self.steps[self.first]
        return {"session": self.id, "url": "/api/stream/%s/master.m3u8" % self.id, "quality": "auto", "label": "Auto",
                "adaptive": True, "current": self.current, "width": f.w, "height": f.h, "kbps": f.vb + f.ab,
                "duration": f.duration, "segment": SEG, "direct": False, "channels": f.ch, "encoder": f._encoder(),
                "video": self.rel,
                "renditions": [{"id": n, "label": LABELS.get(n, n), "width": self.steps[n].w, "height": self.steps[n].h,
                                "kbps": self.steps[n].vb + self.steps[n].ab,
                                "url": "/api/stream/%s/v-%s.m3u8" % (self.id, n)} for n in self.names]}


def norm_pref(v):
    """A profile's Settings choice -> a quality id start() understands, or None."""
    if not isinstance(v, str) or v not in PREF_CHOICES:
        return None
    return "saver" if v == "datasaver" else v


def _file_kbps(f, probe):
    try:
        dur = float(probe.get("duration") or 0)
        return (os.path.getsize(str(f)) * 8 / 1000.0 / dur) if dur > 0 else 0
    except (OSError, ValueError, TypeError):
        return 0


def auto_steps(eff):
    """Ladder steps that make sense for a source of this (effective) height, smallest first."""
    out = []
    for name in AUTO_STEPS:
        if name in ("saver", "480p") or not eff or LADDER[name][0] <= eff * 1.12:
            out.append(name)
    return out


_WATCHDOG = (
    "import os,sys,time,shutil,subprocess\n"
    "pp=int(sys.argv[1]); root=sys.argv[2]\n"
    "while os.getppid()==pp: time.sleep(1)\n"
    "for sig in ('-CONT','-KILL'):\n"
    "    subprocess.run(['pkill',sig,'-f',root+os.sep],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)\n"
    "shutil.rmtree(root,ignore_errors=True)\n")
_watch = [None]


def _ensure_watchdog():
    """A tiny helper that outlives a crash / force-quit of the server and removes its ffmpegs and temp files."""
    w = _watch[0]
    if w is not None and w.poll() is None:
        return
    try:
        import sys
        _watch[0] = subprocess.Popen([sys.executable, "-c", _WATCHDOG, str(os.getpid()), str(_root())],
                                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                     start_new_session=True)
    except Exception:
        pass


def _active():
    return [s for s in list(_sessions.values()) if s.running()]


def _filter_path(p):
    """A file path as the value of a quoted ffmpeg filter option (subtitles=filename='…'). Two parsers read it: the
    filter graph (inside quotes everything is literal, so an apostrophe must leave the quotes: '\\'') and then the
    option (which wants \\ before : ' , [ ] ; and itself). Without the apostrophe step a name like "It's…" broke the
    burn-in, and whoever named the file could add filter options of their own."""
    return (str(p).replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'\\''").replace(",", "\\,")
            .replace("[", "\\[").replace("]", "\\]").replace(";", "\\;"))


def _make_room(me):
    """Keep at most maxConcurrent ffmpegs: stop one nobody is watching, else refuse."""
    limit = settings()["maxConcurrent"]
    with _lock:
        others = [s for s in _active() if s is not me]
        while len(others) >= limit:
            idle = sorted(others, key=lambda s: s.last)[0]
            if time.time() - idle.last < 12:
                # fairness: one person must not hold every slot. If somebody else owns more than one running
                # conversion, their least recently used one makes room for this viewer.
                mine = getattr(me, "owner", None)
                held = {}
                for o in others:
                    held.setdefault(o.owner, []).append(o)
                greedy = [v for k, v in held.items() if k != mine and len(v) > 1]
                if greedy:
                    victim = sorted(max(greedy, key=len), key=lambda s: s.last)[0]
                    victim.stop_proc()
                    others = [s for s in _active() if s is not me and s is not victim]
                    continue
                raise Busy("The server is already converting %d other stream%s. Try Original quality, or wait a moment."
                           % (len(others), "" if len(others) == 1 else "s"))
            idle.stop_proc()
            others.remove(idle)


def _temp_bytes():
    total = 0
    root = _root(create=False)
    if root.exists():
        for p in list(root.glob("*/seg-*.ts")) + list(root.glob("*/*/seg-*.ts")):
            try:
                total += p.stat().st_size
            except OSError:
                pass
    return total


def _reaper():
    while True:
        time.sleep(5)
        try:
            now = time.time()
            for s in list(_sessions.values()):
                idle = now - s.last
                if idle > IDLE_DROP:
                    with _lock:
                        _sessions.pop(s.id, None)
                    s.close()
                elif idle > IDLE_KILL and s.running():
                    s.stop_proc()
                elif s.running():
                    s._throttle()
            cap = settings()["maxTempMB"] * 1024 * 1024
            if _temp_bytes() > cap:
                for s in sorted(list(_sessions.values()), key=lambda x: x.last):
                    if _temp_bytes() <= cap * 0.8:
                        break
                    if s.running() and now - s.last < IDLE_KILL:
                        s._trim()
                        continue
                    with _lock:
                        _sessions.pop(s.id, None)
                    s.close()
        except Exception:
            pass


def shutdown():
    for s in list(_sessions.values()):
        try:
            s.close()
        except Exception:
            pass
    _sessions.clear()
    try:
        shutil.rmtree(str(_root(create=False)), ignore_errors=True)
    except Exception:
        pass


def check_video(handler, video_rel):
    for fn in _checks:
        msg = fn(handler, video_rel)
        if msg:
            raise PermissionError(msg)


def start(body, owner="", kind="private", handler=None):
    """Begin (or re-begin) a stream. Returns the public description; 'original' means play the file itself."""
    if not isinstance(body, dict):
        raise ValueError("Expected a stream request")
    video_rel = body.get("video")
    if not isinstance(video_rel, str) or not video_rel:
        raise ValueError("Unknown video")
    f = _file(video_rel)
    if handler is not None:
        check_video(handler, video_rel)
    probe = _ctx["probe"](f) or {}
    v = probe.get("video") or {}
    if not v:
        raise ValueError("That file has no video Nimbus can read")
    src_h = int(v.get("height") or 0)
    src_w = int(v.get("width") or 0)
    eff = max(src_h, int(src_w * 9 / 16)) if src_w else src_h
    kbps = body.get("kbps")
    kbps = float(kbps) if isinstance(kbps, (int, float)) and kbps > 0 else None
    asked = body.get("quality") or "default"
    if asked == "default":
        asked = norm_pref(body.get("profileQuality")) or ""
    if asked in ("default", ""):
        s0 = settings()
        asked = s0["lanDefault"] if kind in ("loopback", "private") else s0["remoteDefault"]
    if asked == "datasaver":
        asked = "saver"
    direct_ok = body.get("direct")
    if asked == "highest":
        asked = "original" if direct_ok is not False else "2160p"
    auto_direct = False
    if asked == "auto" and direct_ok is True and kind in ("loopback", "private"):
        file_kbps = _file_kbps(f, probe)            # Auto at home: the file itself when the line can carry it
        auto_direct = not kbps or not file_kbps or kbps >= 1.5 * file_kbps
    adaptive = asked == "auto" and body.get("adaptive") is not False and bool(caps()["ffmpeg"])
    q = resolve_quality(asked, eff, kind, kbps)
    client = str(body.get("client") or "")[:80]
    if client:                                    # one stream per player: switching quality replaces the old one
        for s in list(_sessions.values()):
            if s.client == client and s.owner == owner:
                with _lock:
                    _sessions.pop(s.id, None)
                s.close()
    start_at = body.get("start")
    start_at = float(start_at) if isinstance(start_at, (int, float)) and start_at > 0 else 0.0
    if q == "original" or auto_direct:
        out = {"session": None, "url": _ctx["media_url"](f), "quality": "original", "label": "Original",
               "width": src_w, "height": src_h, "duration": float(probe.get("duration") or 0), "direct": True,
               "video": video_rel, "start": start_at}
        if auto_direct:
            out["auto"] = True
            out["label"] = "Auto · Original"
            out["fallback"] = {"quality": "auto", "direct": False}
        return out
    if not caps()["ffmpeg"]:
        raise ValueError("Converting needs ffmpeg on the server (brew install ffmpeg)")
    opts = {"audio": body.get("audio") if isinstance(body.get("audio"), int) else None,
            "channels": 6 if body.get("channels") == 6 else 2,
            "subs": body.get("subs") if isinstance(body.get("subs"), dict) else None}
    sid = secrets.token_urlsafe(18)
    if adaptive:
        names = auto_steps(eff)
        first = q if q in names else names[-1]
        if not kbps and "720p" in names:
            first = "720p"                    # speed unknown: start in the middle and let the player move
        s = Ladder(sid, f, video_rel, names, first, opts, probe, owner, client)
        count = s.steps[first].count
    else:
        s = Session(sid, f, video_rel, q, opts, probe, owner, client)
        count = s.count
    with _lock:
        _sessions[sid] = s
    n = min(count - 1, int(start_at // SEG))
    try:
        if not adaptive:
            s.want = n
        s.start_at(n)                              # warm up so the first segment is ready sooner
    except Busy:
        with _lock:
            _sessions.pop(sid, None)
        s.close()
        raise
    out = s.public()
    out["start"] = start_at
    out["subtitles"] = s.text_subs()        # the converted stream carries no subtitle tracks: add these (WebVTT) beside it
    out.update(s.tracks())                  # sound tracks / picture subtitles: change one by starting again at the position
    return out


def stop(sid, owner=None):
    with _lock:
        s = _sessions.get(sid)
        if not s or (owner is not None and s.owner != owner):
            return False
        _sessions.pop(sid, None)
    s.close()
    return True


def get(sid):
    return _sessions.get(sid)


def status():
    return {"sessions": [dict(s.public(), running=s.running(), idle=int(time.time() - s.last), owner=s.owner)
                         for s in list(_sessions.values())],
            "tempMB": int(_temp_bytes() / 1048576), "caps": dict(caps()), "settings": settings()}


def serve(handler, sid, name, query=""):
    """-> (bytes | Path | None, content-type). None = segment past the real end (answer 404)."""
    s = _sessions.get(sid)
    if not s:
        raise KeyError("That stream has ended. Press play again.")
    s.last = time.time()
    if handler is not None:
        check_video(handler, s.rel)     # limits can change while a film plays
    keep = ""
    m = re.search(r"(?:^|&)(t=[^&]+)", query or "")
    if m:
        keep = m.group(1)
    if isinstance(s, Ladder):
        if name == "master.m3u8":
            return s.master(keep).encode("utf-8"), "application/vnd.apple.mpegurl"
        m = re.fullmatch(r"v-([0-9a-z]{2,6})\.m3u8", name)
        if m and m.group(1) in s.steps:
            return s.steps[m.group(1)].playlist(keep).encode("utf-8"), "application/vnd.apple.mpegurl"
        m = re.fullmatch(r"s-([0-9a-z]{2,6})-(\d{1,7})\.ts", name)
        if not m:
            raise ValueError("Unknown stream file")
        return s.segment(m.group(1), int(m.group(2))), "video/mp2t"
    if name == "master.m3u8":
        return s.master(keep).encode("utf-8"), "application/vnd.apple.mpegurl"
    if name == "video.m3u8":
        return s.playlist(keep).encode("utf-8"), "application/vnd.apple.mpegurl"
    m = re.fullmatch(r"seg-(\d{1,7})\.ts", name)
    if not m:
        raise ValueError("Unknown stream file")
    return s.segment(int(m.group(1))), "video/mp2t"
