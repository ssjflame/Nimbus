"""Differential test for skip-intro / credits markers: the same /api/markers, /api/markers/status,
/api/markers/prefetch and POST /api/markers requests go to the Python server and the Rust server (separate copies of
one library). Answers and DATA/markers/manual.json must match. The "videos" are not real files, so detection finds
nothing; "pending" / "queuePosition" (which depend on how fast a background job gives up) are left out until a
manual marker decides the answer.

    NIMBUS_SERVER_BIN=../target/release/nimbus-server python3 markers_diff.py"""
import json, os, shutil, socket, subprocess, sys, time, urllib.request, urllib.parse, urllib.error
import oracle   # the 'py' side: the Python server, or its recorded answers (NIMBUS_ORACLE)
from pathlib import Path
Q = Path(__file__).resolve().parent
W = Q / "env" / "markersdiff"
SRV = Path(os.environ.get("NIMBUS_SERVER_DIR", str(Q.parent.parent / "server")))
BIN = os.environ.get("NIMBUS_SERVER_BIN", "")
PY = os.environ.get("QA_PY", sys.executable)
if not BIN:
    print("set NIMBUS_SERVER_BIN to the Rust server"); sys.exit(2)
def port():
    k = socket.socket(); k.bind(("127.0.0.1", 0)); p = k.getsockname()[1]; k.close(); return p
if W.exists(): shutil.rmtree(W)
servers = {}
for name in ("py", "rs"):
    d = W / name; lib = d / "library"
    m = lib / "movies" / "Plain (2020)"; m.mkdir(parents=True)
    (m / "Plain (2020).mp4").write_bytes(b"\0" * 2048)
    s = lib / "shows" / "Demo Show" / "Season 1"; s.mkdir(parents=True)
    for e in (1, 2, 3):
        (s / ("Demo Show S01E%02d.mp4" % e)).write_bytes(b"\0" * 2048)
    (m / "notes.txt").write_text("x")
    (d / "data").mkdir(parents=True); (d / "config.json").write_text(json.dumps({"auto_rename": False}))
    p = port()
    env = dict(os.environ, PORT=str(p), NIMBUS_LIBRARY=str(lib), NIMBUS_DATA_DIR=str(d / "data"), NIMBUS_CONFIG=str(d / "config.json"),
               TMDB_BASE="http://127.0.0.1:1/3", NIMBUS_P2P="0")
    cmd = [str(Path(BIN).resolve())] if name == "rs" else (oracle.py_cmd(SRV / "server.py", PY) if name == "py" else [PY, str(SRV / "server.py"), "--no-browser"])
    servers[name] = (subprocess.Popen(cmd, cwd=str(d), env=env, stdout=open(d / "server.log", "w"), stderr=subprocess.STDOUT), p, d)
def call(name, method, path, body=None, headers=None):
    data = json.dumps(body).encode() if body is not None else None
    h = dict(headers or {})
    if data is not None: h["Content-Type"] = "application/json"
    req = urllib.request.Request("http://127.0.0.1:%d%s" % (servers[name][1], path), data=data, headers=h, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        try: return e.code, json.loads(e.read() or b"null")
        except Exception: return e.code, None
def manual(name):
    f = servers[name][2] / "data" / "markers" / "manual.json"
    return json.loads(f.read_text()) if f.exists() else None
ok = bad = 0
def same(label, method, path, body=None, headers=None, drop=(), loose=False):
    global ok, bad
    a, b = call("py", method, path, body, headers), call("rs", method, path, body, headers)
    for x in (a, b):
        if isinstance(x[1], dict):
            for k in drop: x[1].pop(k, None)
    if loose and a[0] == b[0] and a[0] >= 400: b = a          # same refusal; the wording of a parse error may differ
    fa, fb = manual("py"), manual("rs")
    if a == b and fa == fb: ok += 1; print("  PASS", label)
    else:
        bad += 1; print("  FAIL", label, method, path, json.dumps(body))
        print("     python:", json.dumps(a, sort_keys=True)[:900], json.dumps(fa, sort_keys=True)[:400])
        print("     rust:  ", json.dumps(b, sort_keys=True)[:900], json.dumps(fb, sort_keys=True)[:400])
try:
    q = urllib.parse.quote
    for name in servers:
        for _ in range(150):
            try:
                if call(name, "GET", "/api/status")[0] == 200: break
            except Exception: pass
            time.sleep(0.2)
    for name in servers:   # both scans settle before the first question
        call(name, "GET", "/api/library")
    V = "movies/Plain (2020)/Plain (2020).mp4"
    E1 = "shows/Demo Show/Season 1/Demo Show S01E01.mp4"
    G, P, ST, PF = "/api/markers?id=", "/api/markers", "/api/markers/status", "/api/markers/prefetch"
    visitor = {"X-Forwarded-For": "203.0.113.9"}
    VOL = ("pending", "queuePosition", "sources", "source")
    same("status keys", "GET", ST, drop=("queue", "running", "paused"))
    same("a film with nothing known yet", "GET", G + q(V), drop=VOL)
    same("an episode with nothing known yet", "GET", G + q(E1), drop=VOL)
    same("unknown video", "GET", G + q("movies/nope.mp4"))
    same("no id", "GET", "/api/markers")
    same("a path outside the library", "GET", G + q("../../etc/passwd"))
    same("a file that isn't a video", "GET", G + q("movies/Plain (2020)/notes.txt"))
    same("set an intro", "POST", P, {"id": V, "intro": {"start": 10, "end": 70.555}})
    same("the intro is manual now", "GET", G + q(V), drop=("pending", "queuePosition"))
    same("set the credits", "POST", P, {"id": V, "credits": {"start": 5000}})
    same("both manual", "GET", G + q(V), drop=("pending", "queuePosition"))
    same("intro that ends before it starts", "POST", P, {"id": V, "intro": {"start": 70, "end": 10}}, loose=True)
    same("negative time", "POST", P, {"id": V, "credits": {"start": -1}}, loose=True)
    same("time past a day", "POST", P, {"id": V, "credits": {"start": 90000}}, loose=True)
    same("clear the intro (null)", "POST", P, {"id": V, "intro": None})
    same("after clearing the intro", "GET", G + q(V), drop=("pending", "queuePosition"))
    same("episode intro", "POST", P, {"id": E1, "intro": {"start": 0, "end": 30}})
    same("reset the film", "POST", P, {"id": V, "reset": True}, drop=VOL)
    same("unknown video can't get markers", "POST", P, {"id": "movies/nope.mp4", "intro": {"start": 1, "end": 2}})
    # (no "proxied visitor" row: before accounts Python still counts a loopback request with X-Forwarded-For as this
    # computer; the Rust server treats any forwarded request as remote - stricter on purpose, see accounts.rs is_loopback)
    same("prefetch an unknown show", "GET", PF + "?title=nope")
    same("prefetch without a title", "GET", PF)
finally:
    for name, (proc, _p, _d) in servers.items():
        proc.terminate()
        try: proc.wait(timeout=10)
        except Exception: proc.kill()
print("\n%d passed, %d failed" % (ok, bad))
sys.exit(1 if bad else 0)
