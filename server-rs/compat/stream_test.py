"""On-the-fly conversion tests (the Python server's own test). Needs ffmpeg + ffprobe.
    python3 stream_test.py                                                       # the Python server
    NIMBUS_SERVER_BIN=../target/release/nimbus-server python3 stream_test.py     # the Rust port"""
import json, os, shutil, subprocess, sys, time, urllib.request, urllib.error
from pathlib import Path
Q = Path(__file__).resolve().parent
BIN = os.environ.get("NIMBUS_SERVER_BIN", "")
SRV = Path(os.environ.get("NIMBUS_SERVER_DIR", str(Path(__file__).resolve().parent.parent.parent / "server")))
def server_cmd():
    """The Rust binary when NIMBUS_SERVER_BIN is set, else the Python server."""
    return [str(Path(BIN).resolve())] if BIN else [os.environ.get("QA_PY", sys.executable), str(SRV / "server.py"), "--no-browser"]

def _free_port():
    import socket
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p
PORT = _free_port()
B = "http://127.0.0.1:%d" % PORT
W = Q / "env" / "stream"
ok = bad = 0
def check(name, cond, extra=""):
    global ok, bad
    if cond: ok += 1; print("  PASS", name)
    else: bad += 1; print("  FAIL", name, extra)
def req(method, path, body=None, raw=False, timeout=90):
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(B + path, data=data, method=method, headers={"Content-Type": "application/json"} if data else {})
    try:
        with urllib.request.urlopen(r, timeout=timeout) as x:
            d = x.read(); return x.status, (d if raw else json.loads(d or b"null"))
    except urllib.error.HTTPError as e:
        d = e.read()
        try: return e.code, json.loads(d)
        except Exception: return e.code, d
def probe_times(f):
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "packet=pts_time,flags", "-of", "csv=p=0", str(f)], capture_output=True, text=True)
    rows = [l.split(",") for l in r.stdout.strip().splitlines() if l]
    return sorted((float(r[0]), r[1]) for r in rows if len(r) > 1 and r[0] not in ("N/A", ""))
def main():
    if W.exists(): shutil.rmtree(W)
    lib = W / "library" / "movies" / "Test Film (2020)"; lib.mkdir(parents=True)
    clip = lib / "Test Film (2020).mkv"
    srt = W / "s.srt"; srt.write_text("1\n00:00:01,000 --> 00:00:50,000\nHELLO SUBTITLE\n")
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=1920x1080:r=24:d=62", "-f", "lavfi", "-i", "sine=f=440:d=62",
                    "-i", str(srt), "-c:v", "libx264", "-preset", "ultrafast", "-g", "60", "-c:a", "aac", "-ac", "6", "-c:s", "srt", str(clip)], check=True)
    data = W / "data"; data.mkdir()
    cfg = W / "config.json"; cfg.write_text(json.dumps({"tmdb_api_key": ""}))
    env = dict(os.environ, PORT=str(PORT), NIMBUS_LIBRARY=str(W / "library"), NIMBUS_DATA_DIR=str(data), NIMBUS_CONFIG=str(cfg),
               TMDB_BASE="http://127.0.0.1:9/3")
    log = open(W / "server.log", "w")
    env["NIMBUS_P2P"] = "0"
    p = subprocess.Popen(server_cmd(), cwd=str(W), env=env, stdout=log, stderr=subprocess.STDOUT)
    try:
        for _ in range(100):
            try: urllib.request.urlopen(B + "/api/status", timeout=2).read(); break
            except Exception: time.sleep(0.2)
        vid = "movies/Test Film (2020)/Test Film (2020).mkv"
        vq = urllib.request.quote(vid)
        for _ in range(60):      # the library scan runs in the background right after start-up
            if req("GET", "/api/stream/qualities?video=" + vq)[0] == 200: break
            time.sleep(0.5)
        print("== qualities")
        c, q = req("GET", "/api/stream/qualities?video=" + vq)
        ids = [o["id"] for o in q.get("options", [])] if c == 200 else []
        check("qualities lists original/1080p/720p/480p/saver/auto, no 4K for a 1080p file", ids == ["original", "1080p", "720p", "480p", "saver", "auto"], str((c, q)))
        c, o = req("POST", "/api/stream/start", {"video": vid, "quality": "original"})
        check("original = direct play of the file", c == 200 and o["direct"] and o["url"].startswith("/media/"), str(o))
        c, o = req("POST", "/api/stream/start", {"video": vid, "quality": "default", "direct": True})
        check("default on this computer = Auto, which plays the file itself when the player can", c == 200 and o["direct"] and o.get("auto") is True, str(o))
        c, o = req("POST", "/api/stream/start", {"video": "movies/nope.mkv", "quality": "720p"})
        check("unknown video -> 400", c == 400, str((c, o)))
        c, o = req("POST", "/api/stream/start", {"video": "../../etc/passwd", "quality": "720p"})
        check("traversal -> 400", c == 400, str((c, o)))
        c, o = req("POST", "/api/stream/start", {"video": vid, "quality": "bogus"})
        check("unknown quality -> 400", c == 400, str((c, o)))
        print("== 720p session")
        c, s = req("POST", "/api/stream/start", {"video": vid, "quality": "720p", "client": "A"})
        check("start 720p", c == 200 and s["width"] == 1280 and s["height"] == 720 and not s["direct"], str(s))
        sid = s["session"]
        c, m = req("GET", "/api/stream/%s/master.m3u8" % sid, raw=True)
        check("master playlist", c == 200 and b"RESOLUTION=1280x720" in m and b"video.m3u8" in m, str(m))
        c, pl = req("GET", "/api/stream/%s/video.m3u8?t=tok123" % sid, raw=True)
        lines = pl.decode().splitlines()
        segs = [l for l in lines if l.startswith("seg-")]
        check("media playlist is VOD with 16 segments and an end tag", c == 200 and len(segs) == 16 and "#EXT-X-ENDLIST" in lines and "#EXT-X-PLAYLIST-TYPE:VOD" in lines, str(len(segs)))
        check("token carried onto segment URLs", all(l.endswith("?t=tok123") for l in segs))
        durs = [float(l[8:-1]) for l in lines if l.startswith("#EXTINF:")]
        check("durations add up to the film", abs(sum(durs) - 62) < 0.3, str(sum(durs)))
        t0 = time.time(); c, d0 = req("GET", "/api/stream/%s/seg-0.ts" % sid, raw=True)
        check("segment 0 arrives", c == 200 and len(d0) > 10000 and d0[:1] == b"G", str(c))
        print("   first segment in %.1fs" % (time.time() - t0))
        (W / "s0.ts").write_bytes(d0)
        c, d1 = req("GET", "/api/stream/%s/seg-1.ts" % sid, raw=True); (W / "s1.ts").write_bytes(d1)
        a, b = probe_times(W / "s0.ts"), probe_times(W / "s1.ts")
        check("seg 0 covers 0..4s and starts on a keyframe", a and abs(a[0][0]) < 0.2 and a[0][1].startswith("K") and 3.8 < max(x for x, _ in a) < 4.2, str(a[:1]))
        check("seg 1 covers 4..8s and starts on a keyframe", b and abs(min(x for x, _ in b) - 4) < 0.2 and b[0][1].startswith("K") and max(x for x, _ in b) < 8.2, str(b[:1]))
        r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_name,width,height,channels", "-of", "json", str(W / "s1.ts")], capture_output=True, text=True)
        st = json.loads(r.stdout)["streams"]
        check("h264 1280x720 + stereo aac", any(x.get("codec_name") == "h264" and x.get("width") == 1280 for x in st) and any(x.get("codec_name") == "aac" and x.get("channels") == 2 for x in st), str(st))
        print("== seek")
        c, d12 = req("GET", "/api/stream/%s/seg-12.ts" % sid, raw=True); (W / "s12.ts").write_bytes(d12)
        k = probe_times(W / "s12.ts")
        check("seek: seg 12 covers 48..52s, keyframe first", c == 200 and k and abs(min(x for x, _ in k) - 48) < 0.2 and k[0][1].startswith("K") and max(x for x, _ in k) < 52.2, str(k[:1]))
        c, d13 = req("GET", "/api/stream/%s/seg-13.ts" % sid, raw=True); (W / "s13.ts").write_bytes(d13)
        k2 = probe_times(W / "s13.ts")
        check("continuity after the seek (seg 13 starts where 12 ends)", k2 and abs(min(x for x, _ in k2) - 52) < 0.2 and abs(max(x for x, _ in k) + 1 / 24.0 - min(x for x, _ in k2)) < 0.06, str((max(x for x, _ in k), k2[:1])))
        c, d2 = req("GET", "/api/stream/%s/seg-2.ts" % sid, raw=True); (W / "s2.ts").write_bytes(d2)
        k3 = probe_times(W / "s2.ts")
        check("seek back: seg 2 covers 8..12s", c == 200 and k3 and abs(min(x for x, _ in k3) - 8) < 0.2, str(k3[:1]))
        c, d15 = req("GET", "/api/stream/%s/seg-15.ts" % sid, raw=True)
        check("last (short) segment", c == 200 and len(d15) > 1000, str(c))
        c, x = req("GET", "/api/stream/%s/seg-16.ts" % sid, raw=True)
        check("segment past the end -> 400", c == 400, str(c))
        c, x = req("GET", "/api/stream/%s/../../x" % sid, raw=True)
        check("odd stream file names refused", c in (400, 404), str(c))
        # whole-stream sanity: concatenated segments decode cleanly
        cat = b"".join((W / n).read_bytes() for n in ("s0.ts", "s1.ts")) + d2
        (W / "cat.ts").write_bytes(cat)
        r = subprocess.run(["ffmpeg", "-v", "error", "-i", str(W / "cat.ts"), "-f", "null", "-"], capture_output=True, text=True)
        check("segments 0-2 joined decode without errors", r.returncode == 0 and not r.stderr.strip(), r.stderr[:200])
        print("== quality switch")
        c, s2 = req("POST", "/api/stream/start", {"video": vid, "quality": "480p", "client": "A", "start": 21.5})
        check("switch to 480p keeps the position", c == 200 and s2["height"] == 480 and s2["start"] == 21.5, str(s2))
        c, x = req("GET", "/api/stream/%s/video.m3u8" % sid, raw=True)
        check("old session of the same player is gone", c == 404, str(c))
        c, d5 = req("GET", "/api/stream/%s/seg-5.ts" % s2["session"], raw=True); (W / "q5.ts").write_bytes(d5)
        k = probe_times(W / "q5.ts")
        r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height", "-of", "csv=p=0", str(W / "q5.ts")], capture_output=True, text=True)
        check("480p segment at the resume point", c == 200 and r.stdout.split()[0] == "852,480" and abs(min(x for x, _ in k) - 20) < 0.2, r.stdout + str(k[:1]))
        print("== saver / auto / 5.1 / burn-in")
        c, s3 = req("POST", "/api/stream/start", {"video": vid, "quality": "auto", "adaptive": False, "kbps": 2500, "client": "B"})
        check("auto at 2.5 Mbit/s -> 480p", c == 200 and s3["quality"] == "480p", str(s3.get("quality")))
        c, s3 = req("POST", "/api/stream/start", {"video": vid, "quality": "auto", "adaptive": False, "kbps": 900, "client": "B"})
        check("auto at 0.9 Mbit/s -> data saver (360p)", c == 200 and s3["quality"] == "saver" and s3["height"] == 360, str(s3.get("quality")))
        c, s3 = req("POST", "/api/stream/start", {"video": vid, "quality": "auto", "adaptive": False, "kbps": 50000, "client": "B"})
        check("auto on a fast line -> 1080p (never above the source)", c == 200 and s3["quality"] == "1080p", str(s3.get("quality")))
        c, s3 = req("POST", "/api/stream/start", {"video": vid, "quality": "2160p", "client": "B"})
        check("asking 4K for a 1080p file gives 1080p", c == 200 and s3["quality"] == "1080p" and s3["height"] == 1080, str(s3))
        c, s4 = req("POST", "/api/stream/start", {"video": vid, "quality": "480p", "client": "B", "channels": 6, "subs": {"burn": 0}})
        c, d = req("GET", "/api/stream/%s/seg-1.ts" % s4["session"], raw=True); (W / "b1.ts").write_bytes(d)
        r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries", "stream=channels", "-of", "csv=p=0", str(W / "b1.ts")], capture_output=True, text=True)
        check("5.1 kept when the player asks for it", c == 200 and r.stdout.split()[0] == "6", r.stdout)
        req("POST", "/api/stream/stop", {"session": s2["session"]})
        c, s5 = req("POST", "/api/stream/start", {"video": vid, "quality": "480p", "client": "C"})
        c, d = req("GET", "/api/stream/%s/seg-1.ts" % s5["session"], raw=True); (W / "n1.ts").write_bytes(d)
        def frame(f, out):
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(f), "-frames:v", "1", "-vf", "crop=iw:ih/4:0:ih*3/4,format=gray", "-f", "rawvideo", str(out)], check=True)
            return out.read_bytes()
        fa, fb = frame(W / "b1.ts", W / "b.raw"), frame(W / "n1.ts", W / "n.raw")
        diff = sum(abs(x - y) for x, y in zip(fa, fb)) / max(1, len(fa))
        check("burned-in subtitle visible at 4s after a restart-free start", diff > 1.0, "diff=%.2f" % diff)
        print("== limits")
        c, st = req("GET", "/api/stream/settings")
        check("settings readable", c == 200 and st["maxConcurrent"] == 2 and st["remoteDefault"] == "auto" and st["lanDefault"] == "auto", str(st))
        c, st = req("POST", "/api/stream/settings", {"maxConcurrent": 1, "remoteDefault": "saver"})
        check("settings saved", c == 200 and st["maxConcurrent"] == 1 and st["remoteDefault"] == "saver", str(st))
        c, x = req("POST", "/api/stream/settings", {"maxConcurrent": 99})
        check("bad settings -> 400", c == 400, str(c))
        c, x = req("POST", "/api/stream/settings", {"lanDefault": "8k"})
        check("bad default quality -> 400", c == 400, str(c))
        for cl in ("A", "B", "C"):
            req("POST", "/api/stream/start", {"video": vid, "quality": "original", "client": cl})
        c, u1 = req("POST", "/api/stream/start", {"video": vid, "quality": "1080p", "client": "U1"})
        req("GET", "/api/stream/%s/seg-0.ts" % u1["session"], raw=True)
        c, u2 = req("POST", "/api/stream/start", {"video": vid, "quality": "1080p", "client": "U2"})
        check("second conversion refused while the first is being watched (limit 1)", c == 503 and "converting" in str(u2), str((c, u2)))
        c, stt = req("GET", "/api/stream/status")
        check("status lists one session", c == 200 and len(stt["sessions"]) == 1, str(stt.get("sessions")))
        tmp = Path(__import__("tempfile").gettempdir()) / ("nimbus-stream-%d" % p.pid)
        check("temp folder holds the session", tmp.exists() and (tmp / u1["session"]).exists(), str(tmp))
        c, x = req("POST", "/api/stream/stop", {"session": u1["session"]})
        check("stop removes the session and its files", c == 200 and x["ok"] and not (tmp / u1["session"]).exists())
        time.sleep(0.5)
        r = subprocess.run(["pgrep", "-f", "nimbus-stream-%d/" % p.pid], capture_output=True, text=True)
        check("no ffmpeg left running after stop", not r.stdout.strip(), r.stdout)
        c, u3 = req("POST", "/api/stream/start", {"video": vid, "quality": "720p", "client": "U3"})
        check("a slot is free again", c == 200, str((c, u3)))
        p.kill(); p.wait(10)
        time.sleep(3.5)
        check("temp folder removed even when the server is force-killed", not tmp.exists(), str(list(tmp.glob("*")) if tmp.exists() else ""))
        r = subprocess.run(["pgrep", "-f", "nimbus-stream-%d/" % p.pid], capture_output=True, text=True)
        check("no ffmpeg left after a force-kill", not r.stdout.strip(), r.stdout)
    finally:
        if p.poll() is None: p.kill()
    print("\n%d passed, %d failed" % (ok, bad))
    sys.exit(1 if bad else 0)
main()
