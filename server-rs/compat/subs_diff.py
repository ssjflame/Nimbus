"""Differential test for subtitle timing fixes and removal: the same /api/subs/syncstatus, /api/subs/offset and
/api/subs/delete requests go to the Python server and the Rust server (separate copies of one library); every answer
and the saved sub_offsets.json / sub_scales.json must match.

    NIMBUS_SERVER_BIN=../target/release/nimbus-server python3 subs_diff.py"""
import json, os, shutil, socket, subprocess, sys, time, urllib.request, urllib.parse, urllib.error
import oracle   # the 'py' side: the Python server, or its recorded answers (NIMBUS_ORACLE)
from pathlib import Path
Q = Path(__file__).resolve().parent
W = Q / "env" / "subsdiff"
SRV = Path(os.environ.get("NIMBUS_SERVER_DIR", str(Q.parent.parent / "server")))
BIN = os.environ.get("NIMBUS_SERVER_BIN", "")
PY = os.environ.get("QA_PY", sys.executable)
if not BIN:
    print("set NIMBUS_SERVER_BIN to the Rust server"); sys.exit(2)
def port():
    k = socket.socket(); k.bind(("127.0.0.1", 0)); p = k.getsockname()[1]; k.close(); return p
if W.exists(): shutil.rmtree(W)
SRT = "1\n00:00:01,000 --> 00:00:04,000\nHello\n"
servers = {}
for name in ("py", "rs"):
    d = W / name; lib = d / "library"
    m = lib / "movies" / "Plain (2020)"; m.mkdir(parents=True)
    (m / "Plain (2020).mp4").write_bytes(b"\0" * 2048)          # never opened: only its name matters here
    for s in ("Plain (2020).en.srt", "Plain (2020).es.srt", "Plain (2020).fr.vtt"):
        (m / s).write_text(SRT if s.endswith("srt") else "WEBVTT\n\n00:00:01.000 --> 00:00:04.000\nSalut\n")
    (m / "notes.txt").write_text("x")
    (d / "data").mkdir(parents=True); (d / "config.json").write_text("{}")
    (d / "data" / "sub_scales.json").write_text(json.dumps({"movies/Plain (2020)/Plain (2020).es.srt": 1.001, "embedded/movies/Plain (2020)/Plain (2020).mp4#0": 0.999}))
    p = port()
    env = dict(os.environ, PORT=str(p), NIMBUS_LIBRARY=str(lib), NIMBUS_DATA_DIR=str(d / "data"), NIMBUS_CONFIG=str(d / "config.json"),
               TMDB_BASE="http://127.0.0.1:1/3", NIMBUS_P2P="0", PATH=os.environ.get("NIMBUS_NO_FFMPEG_PATH", os.environ["PATH"]))
    cmd = [str(Path(BIN).resolve())] if name == "rs" else (oracle.py_cmd(SRV / "server.py", PY) if name == "py" else [PY, str(SRV / "server.py"), "--no-browser"])
    servers[name] = (subprocess.Popen(cmd, cwd=str(d), env=env, stdout=open(d / "server.log", "w"), stderr=subprocess.STDOUT), p, d)
def call(name, method, path, body=None, headers=None):
    data = json.dumps(body).encode() if body is not None else None
    h = dict(headers or {}); 
    if data is not None: h["Content-Type"] = "application/json"
    req = urllib.request.Request("http://127.0.0.1:%d%s" % (servers[name][1], path), data=data, headers=h, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        try: return e.code, json.loads(e.read() or b"null")
        except Exception: return e.code, None
ok = bad = 0
def files(name):
    d = servers[name][2] / "data"
    out = {}
    for f in ("sub_offsets.json", "sub_scales.json"):
        out[f] = json.loads((d / f).read_text()) if (d / f).exists() else None
    out["subs on disk"] = sorted(x.name for x in (servers[name][2] / "library" / "movies" / "Plain (2020)").iterdir())
    return out
def same(label, method, path, body=None, headers=None, loose=False):
    global ok, bad
    a, b = call("py", method, path, body, headers), call("rs", method, path, body, headers)
    if loose and a[0] == b[0] and a[0] >= 400: b = a          # same refusal; a parse error's wording may differ
    fa, fb = files("py"), files("rs")
    if a == b and fa == fb: ok += 1; print("  PASS", label)
    else:
        bad += 1; print("  FAIL", label, method, path, json.dumps(body))
        print("     python:", json.dumps(a, sort_keys=True)[:900], json.dumps(fa, sort_keys=True)[:500])
        print("     rust:  ", json.dumps(b, sort_keys=True)[:900], json.dumps(fb, sort_keys=True)[:500])
try:
    q = urllib.parse.quote
    for name in servers:
        for _ in range(150):
            try:
                if call(name, "GET", "/api/status")[0] == 200: break
            except Exception: pass
            time.sleep(0.2)
    V = "movies/Plain (2020)/Plain (2020).mp4"
    EN, ES, FR = (V[:-4] + x for x in (".en.srt", ".es.srt", ".fr.vtt"))
    EMB = "embedded/" + V + "#0"
    visitor = {"X-Forwarded-For": "203.0.113.9"}
    O, D, S = "/api/subs/offset", "/api/subs/delete", "/api/subs/syncstatus?path="
    same("status of a subtitle with nothing saved", "GET", S + q(EN))
    same("status of one with a saved frame-rate fix", "GET", S + q(ES))
    same("status without a path", "GET", "/api/subs/syncstatus")
    same("offset +1.5 s", "POST", O, {"path": EN, "offset": 1.5})
    same("status now shows it", "GET", S + q(EN))
    same("offset is rounded to hundredths", "POST", O, {"path": ES, "offset": -2.3456})
    same("offset given as text", "POST", O, {"path": FR, "offset": "0.25"})
    same("offset is clamped at +600", "POST", O, {"path": FR, "offset": 99999})
    same("offset is clamped at -600", "POST", O, {"path": FR, "offset": -99999})
    same("offset 0 forgets the fix", "POST", O, {"path": EN, "offset": 0})
    same("offset missing = 0", "POST", O, {"path": ES})
    same("embedded track offset", "POST", O, {"path": EMB, "offset": -0.5})
    same("embedded track of an unknown video", "POST", O, {"path": "embedded/movies/nope.mkv#0", "offset": 1})
    same("embedded path without a track number", "POST", O, {"path": "embedded/" + V, "offset": 2})
    same("offset for a file that is not a subtitle", "POST", O, {"path": "movies/Plain (2020)/notes.txt", "offset": 1})
    same("offset for the video itself", "POST", O, {"path": V, "offset": 1})
    same("offset for a missing file", "POST", O, {"path": V[:-4] + ".de.srt", "offset": 1})
    same("offset traversal", "POST", O, {"path": "../../etc/passwd", "offset": 1})
    same("offset that is not a number", "POST", O, {"path": EN, "offset": "soon"}, loose=True)
    same("offset null path", "POST", O, {"offset": 1})
    same("offset from another device answers ok but is not saved (the shared timing is the host's)", "POST", O, {"path": EN, "offset": 3.21}, visitor)
    same("delete something that is not a subtitle", "POST", D, {"path": "movies/Plain (2020)/notes.txt", "video": V})
    same("delete traversal", "POST", D, {"path": "../../etc/passwd", "video": V})
    same("delete an embedded track is refused", "POST", D, {"path": EMB, "video": V})
    same("delete a subtitle (its offset goes too)", "POST", D, {"path": EN, "video": V})
    same("delete one with a frame-rate fix (the fix goes too)", "POST", D, {"path": ES, "video": V})
    same("delete it again", "POST", D, {"path": ES, "video": V})
    same("delete without naming the video", "POST", D, {"path": FR})
    same("the list afterwards", "GET", "/api/subs/list?video=" + q(V))
finally:
    for p, _, _ in servers.values():
        p.terminate()
        try: p.wait(5)
        except Exception: p.kill()
print("\n%d passed, %d failed" % (ok, bad)); sys.exit(1 if bad else 0)
