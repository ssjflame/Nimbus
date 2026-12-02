"""Differential test for "how will this play" and "what's in this file": the same /api/play and /api/mediainfo
requests go to the Python server and to the Rust server (same library, separate data folders) and every answer
must match. Needs ffmpeg + ffprobe.

    NIMBUS_SERVER_BIN=../target/release/nimbus-server python3 play_diff.py"""
import json, os, shutil, socket, subprocess, sys, time, urllib.request, urllib.parse, urllib.error
import oracle   # the 'py' side: the Python server, or its recorded answers (NIMBUS_ORACLE)
from pathlib import Path
Q = Path(__file__).resolve().parent
W = Q / "env" / "playdiff"
SRV = Path(os.environ.get("NIMBUS_SERVER_DIR", str(Q.parent.parent / "server")))
BIN = os.environ.get("NIMBUS_SERVER_BIN", "")
PY = os.environ.get("QA_PY", sys.executable)
if not BIN:
    print("set NIMBUS_SERVER_BIN to the Rust server"); sys.exit(2)
def port():
    k = socket.socket(); k.bind(("127.0.0.1", 0)); p = k.getsockname()[1]; k.close(); return p
def ff(*a):
    subprocess.run(["ffmpeg", "-v", "error", "-y"] + [str(x) for x in a], check=True)
if W.exists(): shutil.rmtree(W)
lib = W / "library"
m1 = lib / "movies" / "Plain (2020)"; m1.mkdir(parents=True)
m2 = lib / "movies" / "Fancy (2021)"; m2.mkdir(parents=True)
m3 = lib / "movies" / "Two Tongues (2022)"; m3.mkdir(parents=True)
sh = lib / "shows" / "Some Show" / "Season 1"; sh.mkdir(parents=True)
srt = W / "s.srt"; srt.write_text("1\n00:00:01,000 --> 00:00:04,000\nHello\n")
V = ["-f", "lavfi", "-i", "testsrc2=s=640x360:r=24:d=8"]
A = ["-f", "lavfi", "-i", "sine=f=440:d=8"]
ff(*V, *A, "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", m1 / "Plain (2020).mp4")
ff(*V, *A, "-i", srt, "-c:v", "libx265", "-preset", "ultrafast", "-x265-params", "log-level=error", "-pix_fmt", "yuv420p10le",
   "-color_trc", "smpte2084", "-color_primaries", "bt2020", "-colorspace", "bt2020nc",
   "-c:a", "ac3", "-ac", "6", "-c:s", "srt", "-metadata:s:a:0", "language=eng", "-metadata:s:a:0", "title=Surround",
   "-metadata:s:s:0", "language=eng", "-metadata:s:s:0", "title=Full", "-disposition:s:0", "forced", m2 / "Fancy (2021).mkv")
ff(*V, *A, "-f", "lavfi", "-i", "sine=f=220:d=8", "-i", srt, "-i", srt, "-map", "0:v", "-map", "1:a", "-map", "2:a", "-map", "3:s", "-map", "4:s",
   "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a:0", "aac", "-c:a:1", "flac", "-c:s", "srt",
   "-metadata:s:a:0", "language=jpn", "-metadata:s:a:1", "language=eng", "-disposition:a:0", "default", "-disposition:a:1", "0",
   "-metadata:s:s:0", "language=eng", "-metadata:s:s:1", "language=spa", m3 / "Two Tongues (2022).mkv")
ff(*V, *A, "-c:v", "libvpx-vp9", "-b:v", "200k", "-deadline", "realtime", "-cpu-used", "8", "-c:a", "libopus", sh / "Some.Show.S01E01.webm")
m5 = lib / "movies" / "Long (2019)"; m5.mkdir(parents=True)     # long enough that a conversion is still running when we look
ff("-f", "lavfi", "-i", "testsrc2=s=640x360:r=24:d=900", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", m5 / "Long (2019).mp4")
LONG = "movies/Long (2019)/Long (2019).mp4"
servers = {}
for name in ("py", "rs"):
    d = W / name; (d / "data").mkdir(parents=True); (d / "config.json").write_text("{}")
    (d / "data" / "sub_scales.json").write_text(json.dumps({"embedded/movies/Two Tongues (2022)/Two Tongues (2022).mkv#1": 1.001}))
    (d / "data" / "sub_offsets.json").write_text(json.dumps({"embedded/movies/Two Tongues (2022)/Two Tongues (2022).mkv#0": -1.5}))
    p = port()
    env = dict(os.environ, PORT=str(p), NIMBUS_LIBRARY=str(lib), NIMBUS_DATA_DIR=str(d / "data"), NIMBUS_CONFIG=str(d / "config.json"),
               TMDB_BASE="http://127.0.0.1:1/3", NIMBUS_P2P="0")
    cmd = [str(Path(BIN).resolve())] if name == "rs" else (oracle.py_cmd(SRV / "server.py", PY) if name == "py" else [PY, str(SRV / "server.py"), "--no-browser"])
    servers[name] = (subprocess.Popen(cmd, cwd=str(d), env=env, stdout=open(d / "server.log", "w"), stderr=subprocess.STDOUT), p)
def get(name, path, headers=None):
    req = urllib.request.Request("http://127.0.0.1:%d%s" % (servers[name][1], path), headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        try: return e.code, json.loads(e.read() or b"null")
        except Exception: return e.code, None
ok = bad = 0
def same(label, path, headers=None, errors_loose=False):
    global ok, bad
    a, b = get("py", path, headers), get("rs", path, headers)
    for _ in range(3):                          # the Python server can answer 500 once while two of its threads
        if a[0] != 500: break                   # write the same probe cache file (its bug, not what is compared here)
        time.sleep(0.5); a = get("py", path, headers)
    if errors_loose and a[0] == b[0] and a[0] >= 400:
        b = a                                   # same refusal; the wording of a parse error may differ
    if a == b: ok += 1; print("  PASS", label)
    else:
        bad += 1; print("  FAIL", label, path)
        print("     python:", json.dumps(a, sort_keys=True)[:1500]); print("     rust:  ", json.dumps(b, sort_keys=True)[:1500])
try:
    q = urllib.parse.quote
    vids = ["movies/Plain (2020)/Plain (2020).mp4", "movies/Fancy (2021)/Fancy (2021).mkv",
            "movies/Two Tongues (2022)/Two Tongues (2022).mkv", "shows/Some Show/Season 1/Some.Show.S01E01.webm"]
    for name in servers:
        for _ in range(150):
            try:
                if get(name, "/api/play?v=" + q(vids[0]))[0] == 200: break
            except Exception: pass
            time.sleep(0.2)
    safari = json.dumps({"h264": True, "hevc": True, "av1": False, "vp9": False, "opus": False, "ac3": True, "eac3": True, "flac": True})
    chrome = json.dumps({"h264": True, "hevc": False, "av1": True, "vp9": True, "opus": True, "ac3": False, "eac3": False, "flac": True})
    visitor = {"X-Forwarded-For": "203.0.113.9"}
    for v in vids:
        short = v.split("/")[-1]
        for cname, caps in (("no caps", None), ("safari", safari), ("chrome", chrome)):
            cq = ("&caps=" + q(caps)) if caps else ""
            same("play %s (%s)" % (short, cname), "/api/play?v=" + q(v) + cq)
            same("play %s (%s, forced conversion)" % (short, cname), "/api/play?v=" + q(v) + cq + "&vt=1")
        same("play %s audio=1" % short, "/api/play?v=" + q(v) + "&audio=1&caps=" + q(safari))
        same("play %s audio=9 (clamped)" % short, "/api/play?v=" + q(v) + "&audio=9")
        same("play %s lang=en" % short, "/api/play?v=" + q(v) + "&lang=en&caps=" + q(chrome))
        same("play %s lang=ja" % short, "/api/play?v=" + q(v) + "&lang=ja")
        same("play %s as a visitor (no localPath)" % short, "/api/play?v=" + q(v), visitor)
        same("mediainfo %s" % short, "/api/mediainfo?id=" + q(v))
        same("mediainfo %s (chrome)" % short, "/api/mediainfo?id=" + q(v) + "&caps=" + q(chrome))
    same("play unknown video", "/api/play?v=movies/nope.mkv")
    same("play traversal", "/api/play?v=" + q("../../etc/passwd"))
    same("play audio=abc", "/api/play?v=" + q(vids[1]) + "&audio=abc", errors_loose=True)
    same("play bad caps", "/api/play?v=" + q(vids[1]) + "&caps=%7Bnope", errors_loose=True)
    same("mediainfo unknown", "/api/mediainfo?id=movies/nope.mkv")
    same("mediainfo bad caps", "/api/mediainfo?id=" + q(vids[1]) + "&caps=%7Bnope", errors_loose=True)
    same("mediainfo caps not an object", "/api/mediainfo?id=" + q(vids[1]) + "&caps=5")
    # ---- the old browser conversion: GET /api/stream pipes one ffmpeg's fragmented MP4
    def raw(name, path, read=True):
        req = urllib.request.Request("http://127.0.0.1:%d%s" % (servers[name][1], path))
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                return r.status, dict((k.lower(), v) for k, v in r.headers.items()), (r.read() if read else b"")
        except urllib.error.HTTPError as e:
            return e.code, {}, e.read()
    def check(label, cond, extra=""):
        global ok, bad
        if cond: ok += 1; print("  PASS", label)
        else: bad += 1; print("  FAIL", label, extra)
    def probe_bytes(data):
        f = W / "out.mp4"; f.write_bytes(data)
        r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_name,codec_type,channels:format=duration",
                            "-of", "json", str(f)], capture_output=True, text=True)
        try: j = json.loads(r.stdout)
        except Exception: return None
        return (sorted((x.get("codec_type"), x.get("codec_name"), x.get("channels")) for x in j.get("streams", [])),
                round(float(j.get("format", {}).get("duration") or 0)))
    S = "/api/stream?v="
    cases = [("copy video + audio (mp4)", q(vids[0]) + "&vc=1&ac=1&sid=a1"),
             ("copy from 3 s (lands on a keyframe)", q(vids[0]) + "&vc=1&ac=1&start=3&sid=a2"),
             ("re-encode from 2.5 s", q(vids[1]) + "&start=2.5&sid=a3"),
             ("second audio track, re-encoded", q(vids[2]) + "&vc=1&audio=1&sid=a4"),
             ("audio index clamped", q(vids[2]) + "&vc=1&audio=9&sid=a5"),
             ("start past the end is clamped", q(vids[0]) + "&vc=1&ac=1&start=999&sid=a6")]
    for label, tail in cases:
        a, b = raw("py", S + tail), raw("rs", S + tail)
        check("stream %s: both 200" % label, a[0] == b[0] == 200, "py %s rs %s" % (a[0], b[0]))
        ha = {k: a[1].get(k) for k in ("content-type", "cache-control", "x-stream-start", "access-control-expose-headers")}
        hb = {k: b[1].get(k) for k in ha}
        check("stream %s: same headers" % label, ha == hb, "py %s rs %s" % (ha, hb))
        if "past the end" not in label:
            pa, pb = probe_bytes(a[2]), probe_bytes(b[2])
            check("stream %s: same tracks and length" % label, pa is not None and pa == pb, "py %s rs %s" % (pa, pb))
            check("stream %s: no Content-Length (sent as it is made)" % label, "content-length" not in b[1])
    for label, tail in (("unknown video", "movies/nope.mkv"), ("traversal", q("../../etc/passwd")), ("not a video", q("movies/Plain (2020)")),
                        ("start=abc", q(vids[0]) + "&start=abc"), ("start=nan", q(vids[0]) + "&start=nan"), ("start=inf", q(vids[0]) + "&start=inf"),
                        ("audio=1.5", q(vids[0]) + "&audio=1.5"), ("audio=x", q(vids[2]) + "&audio=x")):
        a, b = raw("py", S + tail), raw("rs", S + tail)
        check("stream %s: same refusal" % label, a[0] == b[0] and a[0] >= 400 and a[2] == b[2], "py %s %r rs %s %r" % (a[0], a[2][:80], b[0], b[2][:80]))
    # a client that hangs up stops ffmpeg (nothing is left converting a film nobody watches)
    import http.client
    def ffmpegs():
        out = subprocess.run(["ps", "-eo", "args"], capture_output=True, text=True).stdout
        return sum(1 for l in out.splitlines() if "ffmpeg" in l and "frag_keyframe" in l and "Long (2019)" in l)
    c = http.client.HTTPConnection("127.0.0.1", servers["rs"][1], timeout=30)
    c.request("GET", S + q(LONG) + "&sid=hang"); r = c.getresponse(); r.read(2000)
    check("stream: ffmpeg runs while the client reads", ffmpegs() >= 1)
    c.close()
    gone = False
    for _ in range(60):
        if ffmpegs() == 0: gone = True; break
        time.sleep(0.25)
    check("stream: hanging up stops ffmpeg within 15 s", gone)
    # the same sid replaces its own stream; a fifth viewer stops the oldest
    conns = []
    for i in range(5):
        k = http.client.HTTPConnection("127.0.0.1", servers["rs"][1], timeout=30)
        k.request("GET", S + q(LONG) + "&sid=v%d" % i); kr = k.getresponse(); kr.read(500); conns.append(k)
    time.sleep(1.0)
    check("stream: at most 4 conversions at once", ffmpegs() <= 4, "running: %d" % ffmpegs())
    for k in conns: k.close()
finally:
    for p, _ in servers.values():
        p.terminate()
        try: p.wait(5)
        except Exception: p.kill()
print("\n%d passed, %d failed" % (ok, bad)); sys.exit(1 if bad else 0)
