"""Differential test for the shrink-files queue (/api/encode/*): the same requests go to the Python server and the Rust
server (separate copies of one small library made with ffmpeg). Answers, finished files and what went to the Trash must
match. Run with a static ffmpeg on PATH (CI: "# needs: ffmpeg"):

    NIMBUS_SERVER_BIN=../target/release/nimbus-server python3 encode_diff.py"""
import json, os, shutil, socket, subprocess, sys, time, urllib.request, urllib.parse, urllib.error
import oracle   # the 'py' side: the Python server, or its recorded answers (NIMBUS_ORACLE)
from pathlib import Path
Q = Path(__file__).resolve().parent
W = Q / "env" / "encodediff"
SRV = Path(os.environ.get("NIMBUS_SERVER_DIR", str(Q.parent.parent / "server")))
BIN = os.environ.get("NIMBUS_SERVER_BIN", "")
PY = os.environ.get("QA_PY", sys.executable)
FF = shutil.which("ffmpeg")
FP = shutil.which("ffprobe")
if not BIN:
    print("set NIMBUS_SERVER_BIN to the Rust server"); sys.exit(2)
if not FF or not FP:
    print("needs ffmpeg + ffprobe on PATH"); sys.exit(2)


def port():
    k = socket.socket(); k.bind(("127.0.0.1", 0)); p = k.getsockname()[1]; k.close(); return p


def make_media(d):
    """A 3 s film (mkv: eng / jpn / fre commentary audio, eng + spa subtitles) and a 3 s episode (mp4, two audio tracks)."""
    d.mkdir(parents=True, exist_ok=True)
    (d / "en.srt").write_text("1\n00:00:00,500 --> 00:00:02,000\nHello\n", "utf-8")
    (d / "es.srt").write_text("1\n00:00:00,500 --> 00:00:02,000\nHola\n", "utf-8")
    film = d / "film.mkv"
    subprocess.run([FF, "-hide_banner", "-loglevel", "error", "-y",
                    "-f", "lavfi", "-i", "testsrc=size=96x64:rate=24:duration=3",
                    "-f", "lavfi", "-i", "sine=frequency=440:duration=3",
                    "-f", "lavfi", "-i", "sine=frequency=550:duration=3",
                    "-f", "lavfi", "-i", "sine=frequency=660:duration=3",
                    "-i", str(d / "en.srt"), "-i", str(d / "es.srt"),
                    "-map", "0:v", "-map", "1:a", "-map", "2:a", "-map", "3:a", "-map", "4:s", "-map", "5:s",
                    "-c:v", "libx264", "-preset", "ultrafast", "-g", "24", "-c:a", "aac", "-b:a", "64k", "-c:s", "srt",
                    "-metadata:s:a:0", "language=eng", "-metadata:s:a:1", "language=jpn",
                    "-metadata:s:a:2", "language=fre", "-metadata:s:a:2", "title=Director Commentary",
                    "-metadata:s:s:0", "language=eng", "-metadata:s:s:1", "language=spa",
                    "-disposition:a:0", "default", str(film)], check=True)
    ep = d / "ep.mp4"
    subprocess.run([FF, "-hide_banner", "-loglevel", "error", "-y",
                    "-f", "lavfi", "-i", "testsrc=size=96x64:rate=24:duration=3",
                    "-f", "lavfi", "-i", "sine=frequency=440:duration=3",
                    "-f", "lavfi", "-i", "sine=frequency=550:duration=3",
                    "-map", "0:v", "-map", "1:a", "-map", "2:a", "-c:v", "libx264", "-preset", "ultrafast", "-g", "24",
                    "-c:a", "aac", "-b:a", "64k", "-metadata:s:a:0", "language=eng", "-metadata:s:a:1", "language=ger",
                    str(ep)], check=True)
    return film, ep


if W.exists():
    shutil.rmtree(W)
film, ep = make_media(W / "media")
FILM = "movies/Test Film (2020)/Test Film (2020).mkv"
EP = "shows/Demo Show/Season 1/Demo Show S01E01.mp4"
servers = {}
for name in ("py", "rs"):
    d = W / name; lib = d / "library"
    (lib / "movies" / "Test Film (2020)").mkdir(parents=True)
    shutil.copy(film, lib / FILM)
    (lib / "shows" / "Demo Show" / "Season 1").mkdir(parents=True)
    shutil.copy(ep, lib / EP)
    (lib / "movies" / "Plain (2021)").mkdir(parents=True)
    (d / "data").mkdir(parents=True); (d / "trash").mkdir()
    (d / "config.json").write_text(json.dumps({"auto_rename": False}))
    p = port()
    env = dict(os.environ, PORT=str(p), NIMBUS_LIBRARY=str(lib), NIMBUS_DATA_DIR=str(d / "data"), NIMBUS_CONFIG=str(d / "config.json"),
               TMDB_BASE="http://127.0.0.1:1/3", NIMBUS_P2P="0", NIMBUS_ENCODE_CHUNK="1", NIMBUS_TRASH_DIR=str(d / "trash"))
    cmd = [str(Path(BIN).resolve())] if name == "rs" else (oracle.py_cmd(SRV / "server.py", PY) if name == "py" else [PY, str(SRV / "server.py"), "--no-browser"])
    servers[name] = (subprocess.Popen(cmd, cwd=str(d), env=env, stdout=open(d / "server.log", "w"), stderr=subprocess.STDOUT), p, d)


def call(name, method, path, body=None, raw=False):
    data = json.dumps(body).encode() if body is not None else None
    h = {"Content-Type": "application/json"} if data is not None else {}
    req = urllib.request.Request("http://127.0.0.1:%d%s" % (servers[name][1], path), data=data, headers=h, method=method)
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            b = r.read()
            return r.status, (b.decode("utf-8", "replace") if raw else json.loads(b or b"null"))
    except urllib.error.HTTPError as e:
        b = e.read()
        try:
            return e.code, json.loads(b or b"null")
        except Exception:
            return e.code, b.decode("utf-8", "replace")[:200]


def scrub(v, drop):
    if isinstance(v, dict):
        return {k: scrub(x, drop) for k, x in v.items() if k not in drop}
    if isinstance(v, (list, tuple)):
        return [scrub(x, drop) for x in v]
    if isinstance(v, float) and v == int(v):
        return int(v)
    return v


ok = bad = 0


def check(label, a, b):
    global ok, bad
    if a == b:
        ok += 1; print("  PASS", label)
    else:
        bad += 1; print("  FAIL", label)
        print("     python:", json.dumps(a, sort_keys=True, ensure_ascii=False)[:1500])
        print("     rust:  ", json.dumps(b, sort_keys=True, ensure_ascii=False)[:1500])


def same(label, method, path, body=None, drop=()):
    a, b = call("py", method, path, body), call("rs", method, path, body)
    check(label, scrub(a, set(drop)), scrub(b, set(drop)))
    return a, b


def wait_idle(name, secs=240):
    end = time.time() + secs
    while time.time() < end:
        st = call(name, "GET", "/api/encode/queue")[1]
        if isinstance(st, dict) and not st.get("jobs"):
            return st
        time.sleep(0.5)
    return call(name, "GET", "/api/encode/queue")[1]


def wait_est(name, key, secs=240):
    end = time.time() + secs
    while time.time() < end:
        st, e = call(name, "GET", "/api/encode/estimate?key=" + key)
        if st != 200 or e.get("status") != "running":
            return st, e
        time.sleep(0.5)
    return call(name, "GET", "/api/encode/estimate?key=" + key)


def layout(f):
    r = subprocess.run([FP, "-v", "error", "-print_format", "json", "-show_streams", "-show_format", str(f)], capture_output=True, text=True)
    d = json.loads(r.stdout or "{}")
    return [(s.get("codec_type"), s.get("codec_name"), (s.get("tags") or {}).get("language"), bool((s.get("disposition") or {}).get("default")))
            for s in d.get("streams", [])]


def files(name, sub):
    root = servers[name][2] / sub
    return sorted(str(p.relative_to(root)) for p in root.rglob("*") if p.is_file())


JOBVOL = {"id", "addedAt", "startedAt", "finishedAt", "eta", "fps", "estimated", "final", "saved"}
try:
    q = urllib.parse.quote
    for name in servers:
        for _ in range(150):
            try:
                if call(name, "GET", "/api/status")[0] == 200: break
            except Exception: pass
            time.sleep(0.2)
    for name in servers:
        call(name, "GET", "/api/library")
    caps = call("py", "GET", "/api/encode/caps")[1]
    same("caps", "GET", "/api/encode/caps", drop=("freeBytes", "workDir", "cores"))
    same("caps (cached)", "GET", "/api/encode/caps", drop=("freeBytes", "workDir", "cores"))
    same("defaults", "GET", "/api/encode/defaults")
    same("empty queue", "GET", "/api/encode/queue")
    T = "/api/encode/tracks"
    same("tracks: film, tidy (GET)", "GET", T + "?id=" + q(FILM))
    same("tracks: episode, tidy (GET)", "GET", T + "?id=" + q(EP))
    same("tracks: custom preset (GET)", "GET", T + "?id=" + q(FILM) + "&preset=custom")
    same("tracks: unknown video", "GET", T + "?id=" + q("movies/Nope/nope.mkv"))
    same("tracks: no id", "GET", T)
    same("tracks: loved", "GET", T + "?id=" + q(FILM) + "&preset=loved")
    same("tracks: bad preset", "GET", T + "?id=" + q(FILM) + "&preset=wat")
    same("tracks: keep all audio (POST)", "POST", T, {"id": FILM, "preset": "tidy", "settings": {"audioRule": "all"}})
    same("tracks: primary only", "POST", T, {"id": FILM, "preset": "fine", "settings": {"audioRule": "primary", "subRule": "none"}})
    same("tracks: languages", "POST", T, {"id": FILM, "settings": {"audioLangs": ["ja", "French"], "subLangs": ["es"], "keepCommentary": True}})
    same("tracks: per track", "POST", T, {"id": FILM, "preset": "fine", "settings": {"audioTracks": [{"index": 0, "action": "convert"}, {"index": 1, "action": "keep"}, {"index": 2, "action": "drop"}],
                                                                               "subTracks": [{"index": "1", "action": "keep"}, {"index": 0, "action": "drop"}]}})
    same("tracks: legacy audioTracks all", "POST", T, {"id": FILM, "settings": {"audioTracks": "all", "subs": "all"}})
    same("tracks: all audio dropped", "POST", T, {"id": FILM, "settings": {"audioTracks": [{"index": 0, "action": "drop"}]}})
    same("tracks: bad action", "POST", T, {"id": FILM, "settings": {"audioTracks": [{"index": 0, "action": "eat"}]}})
    same("tracks: bad index", "POST", T, {"id": FILM, "settings": {"audioTracks": [{"index": None, "action": "keep"}]}})
    same("tracks: empty languages", "POST", T, {"id": FILM, "settings": {"audioLangs": []}})
    same("tracks: languages not a list", "POST", T, {"id": FILM, "settings": {"subLangs": "en"}})
    same("tracks: bad video", "POST", T, {"id": FILM, "settings": {"video": "8k"}})
    same("tracks: bad audio", "POST", T, {"id": FILM, "settings": {"audio": "mp3"}})
    D = "/api/encode/defaults"
    same("defaults: bad rule", "POST", D, {"audioRule": "loud"})
    same("defaults: bad list", "POST", D, {"extraSubLangs": "fr"})
    same("defaults: not an object", "POST", D, [1])
    same("defaults: save", "POST", D, {"subRule": "smart", "extraAudioLangs": ["fr", "de", "xx-y"], "keepCommentary": 1})
    same("defaults: after save", "GET", D)
    same("tracks: with saved defaults", "GET", T + "?id=" + q(FILM))
    same("defaults: restore", "POST", D, {"subRule": "english", "extraAudioLangs": [], "keepCommentary": False})
    C = "/api/encode/control"
    same("control: unknown job", "POST", C, {"action": "pause", "jobId": "abcdefabcdef"})
    same("control: unknown action", "POST", C, {"action": "explode"})
    same("control: bad mode", "POST", C, {"action": "mode", "mode": "turbo"})
    same("control: mode full", "POST", C, {"action": "mode", "mode": "full"})
    same("control: pause all", "POST", C, {"action": "pauseAll"})
    same("control: resume all", "POST", C, {"action": "resumeAll"})
    same("log: bad job id", "GET", "/api/encode/log?job=../x")
    same("estimate: unknown key", "GET", "/api/encode/estimate?key=nope")
    Qp = "/api/encode/queue"
    same("queue: nothing", "POST", Qp, {})
    same("queue: loved", "POST", Qp, {"id": FILM, "preset": "loved"})
    same("queue: unknown video", "POST", Qp, {"ids": [FILM, "movies/Nope/x.mkv"], "preset": "tidy"})
    same("queue: nothing to change", "POST", Qp, {"id": FILM, "preset": "tidy", "settings": {"audioRule": "all", "subRule": "all", "keepCommentary": True}})
    if not caps.get("available"):
        print("  (this ffmpeg has no libx265: encode jobs are refused on both servers - checked above)")
        same("queue: refused without x265", "POST", Qp, {"id": FILM, "preset": "tidy"})
    else:
        # ---- estimate (tidy: no picture samples, so every number is deterministic)
        est = {}
        for name in servers:
            st, e = call(name, "POST", "/api/encode/estimate", {"id": FILM, "preset": "tidy"})
            est[name] = wait_est(name, e["key"]) if st == 200 else (st, e)
        EVOL = {"key", "estimatedAt", "freeDiskAvailable", "enoughDisk", "timeByMode", "freeDiskNeeded"}
        check("estimate: tidy film", scrub(est["py"], EVOL), scrub(est["rs"], EVOL))
        for name in servers:   # a second ask is answered from memory / the cache file
            st, e = call(name, "POST", "/api/encode/estimate", {"id": FILM, "preset": "tidy"})
            est[name] = (st, e)
        check("estimate: again", scrub(est["py"], EVOL), scrub(est["rs"], EVOL))
        # ---- a lossless tidy job on the film: English + Japanese stay, the commentary and Spanish subs go
        a, b = same("queue: tidy film", "POST", Qp, {"id": FILM, "preset": "tidy", "mode": "full"}, drop=JOBVOL)
        jid = {"py": a[1]["jobs"][0]["id"] if a[0] == 200 else None, "rs": b[1]["jobs"][0]["id"] if b[0] == 200 else None}
        res = {n: wait_idle(n) for n in servers}
        check("queue: tidy film finished", scrub(res["py"], JOBVOL), scrub(res["rs"], JOBVOL))
        check("tidy: finished file's tracks", layout(servers["py"][2] / "library" / FILM), layout(servers["rs"][2] / "library" / FILM))
        check("tidy: original in the Trash", files("py", "trash"), files("rs", "trash"))
        check("tidy: library files", files("py", "library"), files("rs", "library"))
        for n in servers:
            st, txt = call(n, "GET", "/api/encode/log?job=" + (jid[n] or ""), raw=True)
            check("log: %s has the job's lines" % n, (st, "verified:" in str(txt)), (200, True))
        # ---- a picture re-encode (720p x265, 1 s chunks) of the mp4 episode: it comes back as .mkv
        a, b = same("queue: 720p episode", "POST", Qp, {"ids": [EP], "preset": "archive", "settings": {"audio": "aac20"}}, drop=JOBVOL)
        res = {n: wait_idle(n, 600) for n in servers}
        check("queue: episode finished", scrub(res["py"], JOBVOL), scrub(res["rs"], JOBVOL))
        EPM = EP[:-4] + ".mkv"
        check("720p: new file's tracks", layout(servers["py"][2] / "library" / EPM), layout(servers["rs"][2] / "library" / EPM))
        check("720p: Trash", files("py", "trash"), files("rs", "trash"))
        check("720p: library files", files("py", "library"), files("rs", "library"))
        # ---- remove finished jobs / move / cancel
        for n in servers:
            for j in list(res[n].get("history") or []):
                call(n, "POST", C, {"action": "remove", "jobId": j["id"]})
        same("control: history cleared", "GET", "/api/encode/queue", drop=JOBVOL)
        same("control: pause all before queueing", "POST", C, {"action": "pauseAll"})
        a, b = same("queue: while paused", "POST", Qp, {"id": EPM, "preset": "tidy", "settings": {"audioRule": "primary"}}, drop=JOBVOL)
        ids = {"py": a[1]["jobs"][0]["id"] if a[0] == 200 else "", "rs": b[1]["jobs"][0]["id"] if b[0] == 200 else ""}
        check("control: remove an unfinished job", scrub(call("py", "POST", C, {"action": "remove", "jobId": ids["py"]}), JOBVOL),
              scrub(call("rs", "POST", C, {"action": "remove", "jobId": ids["rs"]}), JOBVOL))
        check("control: pause a waiting job", scrub(call("py", "POST", C, {"action": "pause", "jobId": ids["py"]}), JOBVOL),
              scrub(call("rs", "POST", C, {"action": "pause", "jobId": ids["rs"]}), JOBVOL))
        check("control: move", scrub(call("py", "POST", C, {"action": "move", "jobId": ids["py"], "to": "x"}), JOBVOL),
              scrub(call("rs", "POST", C, {"action": "move", "jobId": ids["rs"], "to": "x"}), JOBVOL))
        check("control: resume", scrub(call("py", "POST", C, {"action": "resume", "jobId": ids["py"]}), JOBVOL),
              scrub(call("rs", "POST", C, {"action": "resume", "jobId": ids["rs"]}), JOBVOL))
        check("control: cancel", scrub(call("py", "POST", C, {"action": "cancel", "jobId": ids["py"]}), JOBVOL),
              scrub(call("rs", "POST", C, {"action": "cancel", "jobId": ids["rs"]}), JOBVOL))
        same("control: resume all", "POST", C, {"action": "resumeAll"}, drop=JOBVOL)
        check("queue file: same jobs on disk", sorted(scrub([{k: v for k, v in j.items() if k not in ("src",)} for j in json.loads((servers["py"][2] / "data" / "encode" / "queue.json").read_text())["jobs"]], JOBVOL | {"_stop", "chunks"}), key=json.dumps),
              sorted(scrub([{k: v for k, v in j.items() if k not in ("src",)} for j in json.loads((servers["rs"][2] / "data" / "encode" / "queue.json").read_text())["jobs"]], JOBVOL | {"_stop", "chunks"}), key=json.dumps))
finally:
    for name, (p, _, d) in servers.items():
        p.terminate()
        try: p.wait(10)
        except Exception: p.kill()
    if bad:
        for name, (_, _, d) in servers.items():
            print("---- %s server log (tail)" % name)
            print("".join(open(d / "server.log", errors="replace").readlines()[-30:]))
print("encode diff: %d passed, %d failed" % (ok, bad))
sys.exit(1 if bad else 0)
