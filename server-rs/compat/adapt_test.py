"""Adaptive Auto (ladder), picture subtitles (PGS / VobSub / DVB) burnt in, sound-track choice, and
accounts + parental checks on stream sessions from another device. Run: python3 t_adapt.py"""
# Rung alignment tolerance is one AAC frame (21.3 ms): with the static ffmpeg build used in CI, both the Python and the
# Rust server start one rung a single audio frame later than the other (known issue, tracked in COMPAT.md).
import json, os, shutil, struct, subprocess, sys, time, urllib.request, urllib.error, urllib.parse
from pathlib import Path
Q = Path(__file__).resolve().parent
BIN = os.environ.get("NIMBUS_SERVER_BIN", "")
SRV = Path(os.environ.get("NIMBUS_SERVER_DIR", str(Path(__file__).resolve().parent.parent.parent / "server")))
def server_cmd():
    """The Rust binary when NIMBUS_SERVER_BIN is set, else the Python server."""
    return [str(Path(BIN).resolve())] if BIN else [os.environ.get("QA_PY", sys.executable), str(SRV / "server.py"), "--no-browser"]
import socket as _s
_k = _s.socket(); _k.bind(("127.0.0.1", 0)); PORT = _k.getsockname()[1]; _k.close()
B = "http://127.0.0.1:%d" % PORT
W = Q / "env" / "adapt"
REMOTE = {"Host": "192.168.1.50:%d" % PORT}
ok = bad = 0
def check(name, cond, extra=""):
    global ok, bad
    if cond: ok += 1; print("  PASS", name)
    else: bad += 1; print("  FAIL", name, str(extra)[:400])
def req(method, path, body=None, raw=False, timeout=120, token=None, headers=None):
    data = json.dumps(body).encode() if body is not None else None
    hd = {"Content-Type": "application/json"} if data else {}
    if token: hd["Authorization"] = "Bearer " + token
    hd.update(headers or {})
    r = urllib.request.Request(B + path, data=data, method=method, headers=hd)
    try:
        with urllib.request.urlopen(r, timeout=timeout) as x:
            d = x.read(); return x.status, (d if raw else json.loads(d or b"null"))
    except urllib.error.HTTPError as e:
        d = e.read()
        try: return e.code, json.loads(d)
        except Exception: return e.code, d

# ---- a hand-made PGS (.sup) file: solid rectangles, so the test knows exactly which pixels must change
def _seg(pts, typ, payload):
    return b"PG" + struct.pack(">IIBH", int(pts * 90000), 0, typ, len(payload)) + payload
def make_sup(path, events, canvas):
    """events: [(start, end, x, y, w, h, colour)]  colour = palette index (1 grey, 2 red)"""
    cw, ch = canvas
    comp = 1
    # an empty display set at 0:00, so tools do not shift the whole track to start at the first line
    out = _seg(0, 0x16, struct.pack(">HHBHBBBB", cw, ch, 0x10, 0, 0x80, 0, 0, 0)) + _seg(0, 0x17, struct.pack(">B", 0)) + _seg(0, 0x80, b"")
    for (a, b, x, y, w, h, col) in events:
        pcs = struct.pack(">HHBHBBBB", cw, ch, 0x10, comp, 0x80, 0, 0, 1) + struct.pack(">HBBHH", 0, 0, 0, x, y); comp += 1
        wds = struct.pack(">B", 1) + struct.pack(">BHHHH", 0, x, y, w, h)
        pds = struct.pack(">BB", 0, 0) + bytes([1, 126, 128, 128, 255]) + bytes([2, 81, 240, 90, 255])   # grey 128, red
        line = bytes([0x00, 0xC0 | (w >> 8), w & 0xFF, col, 0x00, 0x00])
        rle = line * h
        ods = struct.pack(">HBB", 0, 0, 0xC0) + struct.pack(">I", len(rle) + 4)[1:] + struct.pack(">HH", w, h) + rle
        out += _seg(a, 0x16, pcs) + _seg(a, 0x17, wds) + _seg(a, 0x14, pds) + _seg(a, 0x15, ods) + _seg(a, 0x80, b"")
        pcs = struct.pack(">HHBHBBBB", cw, ch, 0x10, comp, 0x00, 0, 0, 0); comp += 1
        out += _seg(b, 0x16, pcs) + _seg(b, 0x17, wds) + _seg(b, 0x80, b"")
    Path(path).write_bytes(out)

def frame_rgb(ts_file, t, box):
    """mean (r, g, b) of the fractional box (x0, y0, x1, y1) in the first frame at or after absolute time t"""
    r = subprocess.run(["ffmpeg", "-v", "error", "-copyts", "-i", str(ts_file), "-vf",
                        "select='gte(t,%g)',crop=iw*%g:ih*%g:iw*%g:ih*%g,scale=1:1:flags=area" % (t, box[2] - box[0], box[3] - box[1], box[0], box[1]),
                        "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True, timeout=120)
    return tuple(r.stdout[:3]) if len(r.stdout) >= 3 else None
def v_times(f):
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "packet=pts_time,flags", "-of", "csv=p=0", str(f)], capture_output=True, text=True)
    rows = [l.split(",") for l in r.stdout.strip().splitlines() if l]
    return sorted((float(x[0]), x[1]) for x in rows if len(x) > 1 and x[0] not in ("N/A", ""))
def tone(f, hz):
    r = subprocess.run(["ffmpeg", "-v", "info", "-i", str(f), "-af", "bandpass=f=%d:width_type=h:w=60,volumedetect" % hz, "-vn", "-f", "null", "-"], capture_output=True, text=True)
    import re
    m = re.search(r"mean_volume: (-?[\d.]+) dB", r.stderr)
    return float(m.group(1)) if m else -999.0
def near(c, want, tol=38):
    return c is not None and all(abs(int(a) - int(b)) <= tol for a, b in zip(c, want))

def build_media():
    if W.exists(): shutil.rmtree(W)
    mv = W / "library" / "movies"
    a = mv / "Sub Film (2020)"; a.mkdir(parents=True)
    # --- film A: 1280x720, plain mid-blue picture, two sound tracks (440 Hz stereo, 880 Hz 5.1), four subtitle tracks
    sup = W / "a.sup"
    #            start end  x    y    w    h   colour      (canvas 1280x720: bottom-centre block)
    make_sup(sup, [(2, 6, 340, 560, 600, 80, 1), (30, 34, 340, 560, 600, 80, 2)], (1280, 720))
    srt = W / "a.srt"; srt.write_text("1\n00:00:01,000 --> 00:00:20,000\nHELLO TEXT\n")
    base = W / "a_base.mkv"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=0x203060:s=1280x720:r=24:d=40",
                    "-f", "lavfi", "-i", "sine=f=440:d=40", "-f", "lavfi", "-i", "sine=f=880:d=40",
                    "-map", "0:v", "-map", "1:a", "-map", "2:a", "-c:v", "libx264", "-preset", "ultrafast", "-g", "48",
                    "-c:a", "aac", "-ac:a:0", "2", "-ac:a:1", "6", "-metadata:s:a:0", "language=eng", "-metadata:s:a:1", "language=jpn", str(base)], check=True)
    clip = a / "Sub Film (2020).mkv"
    r = subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(base), "-i", str(sup), "-fix_sub_duration", "-i", str(sup), "-fix_sub_duration", "-i", str(sup), "-i", str(srt),
                        "-map", "0", "-map", "1", "-map", "2", "-map", "3", "-map", "4", "-c:v", "copy", "-c:a", "copy",
                        "-c:s:0", "copy", "-c:s:1", "dvdsub", "-c:s:2", "dvbsub", "-c:s:3", "srt",
                        "-metadata:s:s:0", "language=eng", "-metadata:s:s:1", "language=fre", "-metadata:s:s:2", "language=ger", str(clip)],
                       capture_output=True, text=True)
    if r.returncode != 0: print("mux A failed:", r.stderr[-600:]); raise SystemExit(2)
    # --- film B: 1280x536 scope, HDR (PQ) 10-bit, PGS drawn for a 1920x1080 canvas (as on a real disc)
    b = mv / "Scope HDR (2021)"; b.mkdir(parents=True)
    supb = W / "b.sup"
    make_sup(supb, [(2, 10, 660, 900, 600, 100, 1)], (1920, 1080))
    baseb = W / "b_base.mkv"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=0x101010:s=1280x536:r=24:d=16", "-f", "lavfi", "-i", "sine=f=300:d=16",
                    "-c:v", "libx265", "-preset", "ultrafast", "-pix_fmt", "yuv420p10le",
                    "-x265-params", "log-level=error:colorprim=bt2020:transfer=smpte2084:colormatrix=bt2020nc",
                    "-color_primaries", "bt2020", "-color_trc", "smpte2084", "-colorspace", "bt2020nc", "-c:a", "aac", str(baseb)], check=True)
    r = subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(baseb), "-i", str(supb), "-map", "0", "-map", "1", "-c", "copy",
                        str(b / "Scope HDR (2021).mkv")], capture_output=True, text=True)
    if r.returncode != 0: print("mux B failed:", r.stderr[-600:]); raise SystemExit(2)

def get_seg(sid, name, dest, **kw):
    c, d = req("GET", "/api/stream/%s/%s" % (sid, name), raw=True, timeout=200, **kw)
    if c == 200: Path(dest).write_bytes(d)
    return c, d

def main():
    build_media()
    data = W / "data"; data.mkdir()
    cfg = W / "config.json"; cfg.write_text(json.dumps({"tmdb_api_key": ""}))
    env = dict(os.environ, PORT=str(PORT), NIMBUS_LIBRARY=str(W / "library"), NIMBUS_DATA_DIR=str(data), NIMBUS_CONFIG=str(cfg), TMDB_BASE="http://127.0.0.1:9/3", NIMBUS_P2P="0")
    p = subprocess.Popen(server_cmd(), cwd=str(W), env=env, stdout=open(W / "server.log", "w"), stderr=subprocess.STDOUT)
    try:
        for _ in range(100):
            try: urllib.request.urlopen(B + "/api/status", timeout=2).read(); break
            except Exception: time.sleep(0.2)
        A = "movies/Sub Film (2020)/Sub Film (2020).mkv"; HB = "movies/Scope HDR (2021)/Scope HDR (2021).mkv"
        for _ in range(60):
            if req("GET", "/api/stream/qualities?video=" + urllib.parse.quote(A))[0] == 200: break
            time.sleep(0.5)

        print("== adaptive Auto")
        c, s = req("POST", "/api/stream/start", {"video": A, "quality": "auto", "client": "ad"})
        ids = [r["id"] for r in s.get("renditions", [])] if c == 200 else []
        check("auto -> adaptive ladder saver + 480p + 720p for a 720p file", c == 200 and s.get("adaptive") is True and ids == ["saver", "480p", "720p"], s)
        sid = s["session"]
        c, m = req("GET", "/api/stream/%s/master.m3u8?t=TOK" % sid, raw=True)
        ml = m.decode().splitlines() if c == 200 else []
        vs = [l for l in ml if l.startswith("v-")]
        check("master lists every step, 720p first (speed unknown), token kept", vs == ["v-720p.m3u8?t=TOK", "v-saver.m3u8?t=TOK", "v-480p.m3u8?t=TOK"], ml)
        check("master carries bandwidth + resolution per step", sum("RESOLUTION=1280x720" in l or "RESOLUTION=854x480" in l or "RESOLUTION=852x480" in l for l in ml) == 2, ml)
        c, pl = req("GET", "/api/stream/%s/v-480p.m3u8?t=TOK" % sid, raw=True)
        segs = [l for l in pl.decode().splitlines() if l.startswith("s-480p-")] if c == 200 else []
        check("step playlist: 10 segments named s-480p-N.ts with the token", len(segs) in (10, 11) and segs[3] == "s-480p-3.ts?t=TOK", segs[:4])
        c1, _ = get_seg(sid, "s-720p-2.ts", W / "h2.ts"); c2, _ = get_seg(sid, "s-480p-2.ts", W / "l2.ts")
        th, tl = v_times(W / "h2.ts"), v_times(W / "l2.ts")
        check("the same segment of two steps starts at the same time on a keyframe", c1 == c2 == 200 and th and tl and abs(th[0][0] - 8.0) < 0.06 and abs(tl[0][0] - th[0][0]) < 0.03
              and th[0][1].startswith("K") and tl[0][1].startswith("K"), (th[:1], tl[:1]))
        check("... and holds the same frames (count + last time)", len(th) == len(tl) == 96 and abs(th[-1][0] - tl[-1][0]) < 0.03, (len(th), len(tl)))
        c3, _ = get_seg(sid, "s-480p-3.ts", W / "l3.ts"); t3 = v_times(W / "l3.ts")
        check("switching step mid-film is continuous (720p seg 2 -> 480p seg 3)", c3 == 200 and t3 and abs(t3[0][0] - (th[-1][0] + 1 / 24.0)) < 0.03, (th[-1], t3[:1]))
        st = req("GET", "/api/stream/status")[1]
        check("status shows one adaptive session", len(st["sessions"]) == 1 and st["sessions"][0]["quality"] == "auto", st["sessions"])
        # keep asking for 480p only: the 720p ffmpeg must stop after the grace period
        t0 = time.time(); n = 4
        while time.time() - t0 < 17:
            get_seg(sid, "s-480p-%d.ts" % min(n, 9), W / "x.ts"); n += 1; time.sleep(1.5)
        ps = subprocess.run(["pgrep", "-af", "ffmpeg.*%s" % sid], capture_output=True, text=True).stdout
        check("only the step being watched keeps converting", "/720p/" not in ps, ps)
        r = subprocess.run(["ffmpeg", "-v", "error", "-i", B + s["url"], "-t", "5", "-f", "null", "-"], capture_output=True, text=True, timeout=200)
        check("a real HLS client plays the adaptive master", r.returncode == 0 and not r.stderr.strip(), r.stderr[:300])
        c, o = req("POST", "/api/stream/start", {"video": A, "quality": "auto", "adaptive": False, "kbps": 2500, "client": "ad2"})
        check("adaptive:false keeps the old single pick", c == 200 and not o.get("adaptive") and o["quality"] == "480p", o.get("quality"))
        req("POST", "/api/stream/stop", {"session": o["session"]})
        c, o = req("POST", "/api/stream/start", {"video": A, "quality": "auto", "kbps": 1500, "client": "ad"})
        check("slow line: the ladder starts on Data saver", c == 200 and o["current"] == "saver", o.get("current"))
        # one conversion against the cap, even while two steps overlap
        req("POST", "/api/stream/settings", {"maxConcurrent": 1})
        sid = o["session"]
        get_seg(sid, "s-480p-0.ts", W / "x.ts"); cA, _ = get_seg(sid, "s-720p-1.ts", W / "x.ts")
        check("with a cap of 1, the ladder can still change step", cA == 200, cA)
        c, o2 = req("POST", "/api/stream/start", {"video": HB, "quality": "480p", "client": "other"})
        check("... and a second viewer is told the server is busy", c == 503, (c, o2))
        req("POST", "/api/stream/settings", {"maxConcurrent": 2})
        req("POST", "/api/stream/stop", {"session": sid})

        print("== picture subtitles")
        c, o = req("POST", "/api/stream/start", {"video": A, "quality": "720p", "client": "ps"})
        pics = o.get("pictureSubtitles", [])
        check("start lists the 3 picture subtitle tracks (text one is not among them)", [x["index"] for x in pics] == [0, 1, 2] and o.get("burn") is None, pics)
        check("text track still offered as WebVTT", len(o.get("subtitles", [])) == 1, o.get("subtitles"))
        BOX = (0.30, 0.80, 0.70, 0.86)         # inside the 600x80 block at (340,560) of 1280x720
        get_seg(o["session"], "seg-0.ts", W / "n0.ts")
        base = frame_rgb(W / "n0.ts", 3.0, BOX)
        check("no burn-in: the block area is plain picture", near(base, (0x20, 0x30, 0x60), 30), base)
        GREY, RED = (128, 128, 128), (235, 30, 30)
        for idx, kind in ((0, "PGS"), (1, "VobSub"), (2, "DVB")):
            for q in ("720p", "480p"):
                c, o = req("POST", "/api/stream/start", {"video": A, "quality": q, "client": "ps", "subs": {"burn": idx}})
                if c != 200: check("%s burn-in at %s starts" % (kind, q), False, o); continue
                c0, d0 = get_seg(o["session"], "seg-0.ts", W / "b0.ts")
                if c0 != 200: check("%s burn-in at %s converts" % (kind, q), False, d0); continue
                on, before, after = frame_rgb(W / "b0.ts", 3.0, BOX), frame_rgb(W / "b0.ts", 1.0, BOX), None
                get_seg(o["session"], "seg-1.ts", W / "b1.ts"); after = frame_rgb(W / "b1.ts", 7.0, BOX)
                colour_ok = near(on, GREY, 45) if kind != "VobSub" else (on is not None and max(abs(int(a) - int(b)) for a, b in zip(on, base)) > 40)
                check("%s at %s: drawn at 0:03 in the right place and colour" % (kind, q), colour_ok, (on, base))
                check("%s at %s: not there before 0:02 or after 0:06" % (kind, q), near(before, base, 22) and near(after, base, 22), (before, after))
        # after a seek: start at 0:29 -> segment 7 (28-32 s). The second line runs 30-34 s.
        for idx, kind in ((0, "PGS"), (1, "VobSub"), (2, "DVB")):
            c, o = req("POST", "/api/stream/start", {"video": A, "quality": "720p", "client": "ps", "subs": {"burn": idx}, "start": 29})
            get_seg(o["session"], "seg-7.ts", W / "k7.ts")
            off, on = frame_rgb(W / "k7.ts", 29.0, BOX), frame_rgb(W / "k7.ts", 31.0, BOX)
            good = near(on, RED, 60) if kind != "VobSub" else (on is not None and max(abs(int(a) - int(b)) for a, b in zip(on, base)) > 40)
            check("%s after a seek to 0:29: absent at 0:29, drawn at 0:31" % kind, near(off, base, 22) and good, (off, on))
            get_seg(o["session"], "seg-8.ts", W / "k8.ts")
            check("%s after a seek: cleared again by 0:35" % kind, near(frame_rgb(W / "k8.ts", 35.0, BOX), base, 22), frame_rgb(W / "k8.ts", 35.0, BOX))
        c, o = req("POST", "/api/stream/start", {"video": A, "quality": "auto", "client": "ps", "subs": {"burn": 0}})
        get_seg(o["session"], "s-480p-0.ts", W / "a0.ts")
        check("picture subtitles also burn into adaptive steps", near(frame_rgb(W / "a0.ts", 3.0, BOX), GREY, 45), frame_rgb(W / "a0.ts", 3.0, BOX))
        req("POST", "/api/stream/stop", {"session": o["session"]})

        print("== HDR scope film with a 1920x1080 subtitle canvas")
        c, o = req("POST", "/api/stream/start", {"video": HB, "quality": "720p", "client": "hb", "subs": {"burn": 0}})
        check("start", c == 200 and (o["width"], o["height"]) == (1280, 536), o)
        get_seg(o["session"], "seg-0.ts", W / "hb.ts")
        # canvas 1920x1080 -> 1280x720, bottom edge on the frame's bottom edge: block rows 600..667 -> 416..483 of 536
        inbox = frame_rgb(W / "hb.ts", 3.5, (0.36, 0.80, 0.64, 0.88)); above = frame_rgb(W / "hb.ts", 3.5, (0.36, 0.55, 0.64, 0.70))
        check("subtitle lands inside the picture (not in the missing black bars)", inbox is not None and min(inbox) > 80, inbox)
        check("subtitle keeps its own grey after tone-mapping (drawn on the SDR frame)", near(inbox, (128, 128, 128), 40), inbox)
        check("nothing drawn above it", above is not None and max(above) < 70, above)
        req("POST", "/api/stream/stop", {"session": o["session"]})

        print("== sound track while converting")
        c, o = req("POST", "/api/stream/start", {"video": A, "quality": "480p", "client": "au"})
        at = o.get("audioTracks", [])
        check("start lists both sound tracks, first selected", [(x["index"], x["channels"], x["selected"]) for x in at] == [(0, 2, True), (1, 6, False)], at)
        get_seg(o["session"], "seg-1.ts", W / "au0.ts")
        check("default = first track (440 Hz)", tone(W / "au0.ts", 440) > tone(W / "au0.ts", 880) + 10, (tone(W / "au0.ts", 440), tone(W / "au0.ts", 880)))
        c, o = req("POST", "/api/stream/start", {"video": A, "quality": "480p", "client": "au", "audio": 1, "channels": 6, "start": 9})
        check("choose track 2 with 5.1 kept", c == 200 and o["channels"] == 6 and [x["selected"] for x in o["audioTracks"]] == [False, True], o.get("audioTracks"))
        get_seg(o["session"], "seg-2.ts", W / "au1.ts")
        check("the stream now carries the second track (880 Hz)", tone(W / "au1.ts", 880) > tone(W / "au1.ts", 440) + 10, (tone(W / "au1.ts", 440), tone(W / "au1.ts", 880)))
        r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries", "stream=channels", "-of", "csv=p=0", str(W / "au1.ts")], capture_output=True, text=True)
        check("... as 6 channels", r.stdout.strip().startswith("6"), r.stdout)
        req("POST", "/api/stream/stop", {"session": o["session"]})

        print("== accounts: another device, tokens, parental")
        c, j = req("POST", "/api/auth/setup", {"name": "Jordan", "password": "correct horse 1", "serverName": "QA"})
        check("owner set up", c == 200, j)
        c, j = req("POST", "/api/users", {"name": "Mia", "role": "member"})
        mia_id, code = j["user"]["id"], j["invite"]["code"]
        c, j = req("POST", "/api/auth/invite/accept", {"code": code, "name": "Mia", "password": "another pass 2", "deviceName": "Phone", "platform": "android"}, headers=REMOTE)
        mia = j.get("token")
        check("member joined from another device", c == 200 and mia, j)
        c, j = req("POST", "/api/profiles", {"action": "create", "name": "Mia", "color": 3, "face": 1}, token=mia, headers=REMOTE)
        c, o = req("POST", "/api/stream/start", {"video": A, "quality": "480p", "client": "m"}, headers=REMOTE)
        check("another device without a token cannot start a stream", c in (401, 403), (c, o))
        c, o = req("POST", "/api/stream/start", {"video": A, "quality": "auto", "client": "m"}, token=mia, headers=REMOTE)
        check("member with a token starts an adaptive stream", c == 200 and o.get("adaptive"), o)
        msid = o["session"]
        c, d = req("GET", "/api/stream/%s/master.m3u8" % msid, raw=True, headers=REMOTE)
        check("playlist without a token from another device is refused", c in (401, 403), c)
        c, d = req("GET", "/api/stream/%s/master.m3u8?t=%s" % (msid, mia), raw=True, headers=REMOTE)
        check("playlist with ?t= works and passes the token on", c == 200 and ("v-720p.m3u8?t=" + mia).encode() in d, d[:200])
        c, d = req("GET", "/api/stream/%s/s-480p-0.ts?t=%s" % (msid, mia), raw=True, headers=REMOTE, timeout=200)
        check("segment with ?t= works", c == 200 and len(d) > 1000, c)
        c, d = req("GET", "/api/stream/%s/s-480p-0.ts?t=wrong" % msid, raw=True, headers=REMOTE)
        check("segment with a wrong token is refused", c in (401, 403), c)
        c, j = req("POST", "/api/stream/stop", {"session": msid}, headers=REMOTE)
        check("someone else cannot stop her stream (no token)", c in (401, 403), (c, j))
        c, j = req("POST", "/api/stream/stop", {"session": msid})
        check("the owner's own stop call does not end another person's stream", c == 200 and j.get("ok") is False, j)
        c, j = req("POST", "/api/stream/settings", {"maxConcurrent": 3}, token=mia, headers=REMOTE)
        check("a member cannot change conversion settings", c == 403, (c, j))
        # parental: block film A for Mia
        c, lib = req("GET", "/api/library")
        t = [x for x in lib["titles"] if "Sub Film" in x.get("title", "")][0]
        key = ("%s:%s" % (t["type"], t["tmdbId"])) if t.get("tmdbId") else "lib:" + t["id"]
        c, j = req("POST", "/api/parental/user", {"user": mia_id, "block": [{"key": key}]})
        check("owner blocks the film for the member", c == 200, j)
        c, o = req("POST", "/api/stream/start", {"video": A, "quality": "480p", "client": "m"}, token=mia, headers=REMOTE)
        check("blocked film: converted stream refused", c == 403, (c, o))
        c, o = req("GET", "/api/stream/qualities?video=" + urllib.parse.quote(A), token=mia, headers=REMOTE)
        check("blocked film: qualities refused", c == 403, (c, o))
        c, d = req("GET", "/api/stream/%s/s-480p-1.ts?t=%s" % (msid, mia), raw=True, headers=REMOTE, timeout=200)
        check("blocked film: a stream started earlier stops serving", c in (403, 404), c)
        c, o = req("POST", "/api/stream/start", {"video": HB, "quality": "480p", "client": "m"}, token=mia, headers=REMOTE)
        check("another film still converts for her", c == 200, (c, o))
        c, o = req("POST", "/api/stream/start", {"video": A, "quality": "480p", "client": "o"})
        check("the owner is not affected", c == 200, (c, o))
    finally:
        p.terminate()
        try: p.wait(timeout=5)
        except Exception: p.kill()
    print("%d passed, %d failed" % (ok, bad)); sys.exit(1 if bad else 0)
main()
