"""Auto quality (adaptive bitrate) and the Settings choice, on either server. Needs ffmpeg + ffprobe.
    python3 abr_test.py                                                       # the Python server
    NIMBUS_SERVER_BIN=../target/release/nimbus-server python3 abr_test.py     # the Rust port
Checks: Auto is the default; the ladder runs Data saver (360p) .. the source and never above it; every step is cut at
the same 4 s keyframes (so a player can switch mid-film without a hiccup); Auto at home with {"direct": true} plays
the file itself with a fallback to the ladder; "highest"; the profile's prefs["playback.quality"] is used for
"default"."""
import json, os, re, shutil, subprocess, sys, time, urllib.request, urllib.error
from pathlib import Path
Q = Path(__file__).resolve().parent
BIN = os.environ.get("NIMBUS_SERVER_BIN", "")
SRV = Path(os.environ.get("NIMBUS_SERVER_DIR", str(Q.parent.parent / "server")))


def server_cmd():
    return [str(Path(BIN).resolve())] if BIN else [os.environ.get("QA_PY", sys.executable), str(SRV / "server.py"), "--no-browser"]


def _free_port():
    import socket
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


PORT = _free_port()
B = "http://127.0.0.1:%d" % PORT
W = Q / "env" / "abr"
ok = bad = 0


def check(name, cond, extra=""):
    global ok, bad
    if cond:
        ok += 1; print("  PASS", name)
    else:
        bad += 1; print("  FAIL", name, str(extra)[:400])


def req(method, path, body=None, raw=False, timeout=120):
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(B + path, data=data, method=method, headers={"Content-Type": "application/json"} if data else {})
    try:
        with urllib.request.urlopen(r, timeout=timeout) as x:
            d = x.read(); return x.status, (d if raw else json.loads(d or b"null"))
    except urllib.error.HTTPError as e:
        d = e.read()
        try:
            return e.code, json.loads(d)
        except Exception:
            return e.code, d


def first_key(f):
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "packet=pts_time,flags",
                        "-of", "csv=p=0", str(f)], capture_output=True, text=True)
    rows = sorted((float(a), b) for a, b in (l.split(",")[:2] for l in r.stdout.split() if l.count(",") >= 1) if a not in ("N/A", ""))
    return rows[0] if rows else None


def size_of(f):
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height", "-of", "csv=p=0", str(f)],
                       capture_output=True, text=True)
    return (r.stdout.split() or [""])[0]


def main():
    if W.exists():
        shutil.rmtree(W)
    lib = W / "library" / "movies" / "Ladder Film (2021)"; lib.mkdir(parents=True)
    clip = lib / "Ladder Film (2021).mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=1920x1080:r=24:d=26", "-f", "lavfi", "-i", "sine=f=440:d=26",
                    "-c:v", "libx264", "-preset", "ultrafast", "-g", "48", "-c:a", "aac", str(clip)], check=True)
    data = W / "data"; data.mkdir()
    cfg = W / "config.json"; cfg.write_text(json.dumps({"tmdb_api_key": ""}))
    env = dict(os.environ, PORT=str(PORT), NIMBUS_LIBRARY=str(W / "library"), NIMBUS_DATA_DIR=str(data), NIMBUS_CONFIG=str(cfg),
               TMDB_BASE="http://127.0.0.1:9/3", NIMBUS_P2P="0")
    log = open(W / "server.log", "w")
    p = subprocess.Popen(server_cmd(), cwd=str(W), env=env, stdout=log, stderr=subprocess.STDOUT)
    try:
        for _ in range(100):
            try:
                urllib.request.urlopen(B + "/api/status", timeout=2).read(); break
            except Exception:
                time.sleep(0.2)
        vid = "movies/Ladder Film (2021)/Ladder Film (2021).mp4"
        vq = urllib.request.quote(vid)
        for _ in range(60):
            if req("GET", "/api/stream/qualities?video=" + vq)[0] == 200:
                break
            time.sleep(0.5)
        print("== defaults")
        c, st = req("GET", "/api/stream/settings")
        check("Auto is the default at home and away", c == 200 and st.get("lanDefault") == "auto" and st.get("remoteDefault") == "auto", st)
        c, x = req("POST", "/api/stream/settings", {"lanDefault": "highest"})
        check("'highest' is a valid default", c == 200 and x.get("lanDefault") == "highest", x)
        req("POST", "/api/stream/settings", {"lanDefault": "auto", "maxConcurrent": 8})
        c, q = req("GET", "/api/stream/qualities?video=" + vq)
        sv = [o for o in q.get("options", []) if o["id"] == "saver"]
        check("Data saver is offered at about 0.7 Mbit/s", sv and sv[0]["kbps"] == 664, sv)

        print("== the ladder")
        c, s = req("POST", "/api/stream/start", {"video": vid, "quality": "auto", "client": "L"})
        ids = [r["id"] for r in s.get("renditions", [])] if c == 200 else []
        check("Auto = adaptive ladder saver..1080p for a 1080p file (no 4K)", c == 200 and s.get("adaptive") and ids == ["saver", "480p", "720p", "1080p"], s)
        hs = {r["id"]: r["height"] for r in s.get("renditions", [])}
        check("step heights 360/480/720/1080", hs == {"saver": 360, "480p": 480, "720p": 720, "1080p": 1080}, hs)
        sid = s["session"]
        c, m = req("GET", "/api/stream/%s/master.m3u8" % sid, raw=True)
        ml = m.decode() if c == 200 else ""
        infs = re.findall(r"#EXT-X-STREAM-INF:([^\n]+)\n(v-[a-z0-9]+\.m3u8)", ml)
        check("master lists 4 steps with BANDWIDTH, RESOLUTION and CODECS", len(infs) == 4 and all("BANDWIDTH=" in a and "RESOLUTION=" in a and "CODECS=\"avc1" in a for a, _ in infs), ml)
        check("master is marked independent segments", "#EXT-X-INDEPENDENT-SEGMENTS" in ml, ml)
        bw = {n[2:-5]: int(re.search(r"BANDWIDTH=(\d+)", a).group(1)) for a, n in infs}
        check("bandwidth rises with each step", bw.get("saver", 0) < bw.get("480p", 0) < bw.get("720p", 0) < bw.get("1080p", 0), bw)
        lists = {}
        for name in ("saver", "1080p"):
            c, pl = req("GET", "/api/stream/%s/v-%s.m3u8" % (sid, name), raw=True)
            lists[name] = [float(l[8:-1]) for l in pl.decode().splitlines() if l.startswith("#EXTINF:")] if c == 200 else []
        check("every step has the same segment boundaries", lists["saver"] and lists["saver"] == lists["1080p"], lists)
        # a mid-film switch: the 1080p seg 2 then the saver seg 3 must line up exactly (seek-aware: neither starts at 0)
        c1, d1 = req("GET", "/api/stream/%s/s-1080p-2.ts" % sid, raw=True); (W / "a.ts").write_bytes(d1 if c1 == 200 else b"")
        c2, d2 = req("GET", "/api/stream/%s/s-saver-3.ts" % sid, raw=True); (W / "b.ts").write_bytes(d2 if c2 == 200 else b"")
        ka, kb = first_key(W / "a.ts"), first_key(W / "b.ts")
        check("1080p seg 2 starts on a keyframe at 8 s", c1 == 200 and ka and abs(ka[0] - 8) < 0.2 and ka[1].startswith("K"), ka)
        check("saver seg 3 starts on a keyframe at 12 s (switch without a hiccup)", c2 == 200 and kb and abs(kb[0] - 12) < 0.2 and kb[1].startswith("K"), kb)
        check("saver segment is 640x360", size_of(W / "b.ts") == "640,360", size_of(W / "b.ts"))
        req("POST", "/api/stream/stop", {"session": sid})

        print("== Auto at home plays the file when it can")
        c, o = req("POST", "/api/stream/start", {"video": vid, "quality": "auto", "direct": True, "client": "D"})
        check("auto + direct:true at home -> the original file, flagged auto, with a fallback",
              c == 200 and o.get("direct") and o.get("auto") is True and o.get("fallback") == {"quality": "auto", "direct": False}, o)
        c, o = req("POST", "/api/stream/start", {"video": vid, "quality": "auto", "direct": True, "kbps": 50, "client": "D"})
        check("auto + direct:true on a line slower than the file -> the ladder", c == 200 and o.get("adaptive") and o.get("current") == "saver", o)
        c, o = req("POST", "/api/stream/start", {"video": vid, "quality": "auto", "direct": False, "client": "D"})
        check("auto + direct:false -> the ladder", c == 200 and o.get("adaptive") is True, o)

        print("== highest")
        c, o = req("POST", "/api/stream/start", {"video": vid, "quality": "highest", "client": "H"})
        check("highest -> the original file", c == 200 and o.get("direct") and o.get("quality") == "original", o)
        c, o = req("POST", "/api/stream/start", {"video": vid, "quality": "highest", "direct": False, "client": "H"})
        check("highest + direct:false -> the top step that fits the source (1080p)", c == 200 and o.get("quality") == "1080p", o)
        c, o = req("POST", "/api/stream/start", {"video": vid, "quality": "datasaver", "client": "H"})
        check("'datasaver' is accepted as Data saver", c == 200 and o.get("quality") == "saver" and o.get("height") == 360, o)

        print("== the profile's Settings choice")
        c, x = req("POST", "/api/profiles", {"action": "create", "name": "Tester"})
        c, pr = req("GET", "/api/profiles")
        lst = pr if isinstance(pr, list) else (pr.get("profiles", []) if isinstance(pr, dict) else [])
        pid = lst[0]["id"] if lst else None
        check("a profile to test with", bool(pid), pr)
        c, x = req("POST", "/api/state?p=%s" % pid, {"prefs": {"playback.quality": "720p"}})
        c, o = req("POST", "/api/stream/start", {"video": vid, "profile": pid, "client": "P"})
        check("no quality asked -> the profile's choice (720p)", c == 200 and o.get("quality") == "720p", (c, o, x))
        c, o = req("POST", "/api/stream/start", {"video": vid, "profile": pid, "quality": "480p", "client": "P"})
        check("an explicit pick beats the profile's choice", c == 200 and o.get("quality") == "480p", o)
        req("POST", "/api/state?p=%s" % pid, {"prefs": {"playback.quality": "nonsense"}})
        c, o = req("POST", "/api/stream/start", {"video": vid, "profile": pid, "client": "P"})
        check("an unknown choice falls back to the server default (Auto)", c == 200 and o.get("adaptive") is True, o)
        c, o = req("POST", "/api/stream/start", {"video": vid, "quality": "bogus", "client": "P"})
        check("unknown quality still -> 400", c == 400, (c, o))
    finally:
        p.terminate()
        try:
            p.wait(10)
        except Exception:
            p.kill()
        log.close()
    print("abr: %d passed, %d failed" % (ok, bad))
    if not bad:
        shutil.rmtree(W, ignore_errors=True)
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
