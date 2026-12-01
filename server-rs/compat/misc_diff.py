"""Differential test for the smaller library/admin routes (folders, fanart config, perf, epthumb, config, titles,
episodes, tmdb, reveal, upload, autothumb): the same requests go to both servers and the answers must match.

    NIMBUS_SERVER_BIN=../target/release/nimbus-server python3 misc_diff.py"""
import json, os, shutil, socket, subprocess, sys, time, urllib.request, urllib.parse, urllib.error
from pathlib import Path
Q = Path(__file__).resolve().parent
W = Q / "env" / "miscdiff"
SRV = Path(os.environ.get("NIMBUS_SERVER_DIR", str(Q.parent.parent / "server")))
BIN = os.environ.get("NIMBUS_SERVER_BIN", "")
PY = os.environ.get("QA_PY", sys.executable)
if not BIN:
    print("set NIMBUS_SERVER_BIN to the Rust server"); sys.exit(2)
def port():
    k = socket.socket(); k.bind(("127.0.0.1", 0)); p = k.getsockname()[1]; k.close(); return p
if W.exists(): shutil.rmtree(W)
GB = 1000 ** 3
VID = "/media/" + urllib.parse.quote("movies/Film (2020)/Film (2020).mkv")
servers = {}
for name in ("py", "rs"):
    d = W / name; lib = d / "library"
    m = lib / "movies" / "Film (2020)"; m.mkdir(parents=True)
    with open(m / "Film (2020).mkv", "wb") as f: f.truncate(1000)      # a stand-in video
    (d / "data").mkdir(parents=True); (d / "config.json").write_text("{}")
    p = port()
    env = dict(os.environ, PORT=str(p), NIMBUS_LIBRARY=str(lib), NIMBUS_DATA_DIR=str(d / "data"), NIMBUS_CONFIG=str(d / "config.json"),
               TMDB_BASE="http://127.0.0.1:1/3", NIMBUS_P2P="0", NIMBUS_NO_WARM="1")
    cmd = [str(Path(BIN).resolve())] if name == "rs" else [PY, str(SRV / "server.py"), "--no-browser"]
    servers[name] = (subprocess.Popen(cmd, cwd=str(d), env=env, stdout=open(d / "server.log", "w"), stderr=subprocess.STDOUT), p, d)
def call(name, method, path, body=None, headers=None, token=None, raw=False):
    data = json.dumps(body).encode() if body is not None else None
    h = dict(headers or {})
    if "Host" in h: h["Host"] = h["Host"] % servers[name][1]
    if data is not None: h["Content-Type"] = "application/json"
    if token: h["Authorization"] = "Bearer " + token[name]
    req = urllib.request.Request("http://127.0.0.1:%d%s" % (servers[name][1], path), data=data, headers=h, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            b = r.read()
            return (r.status, len(b)) if raw else (r.status, json.loads(b or b"null"))
    except urllib.error.HTTPError as e:
        try: return e.code, json.loads(e.read() or b"null")
        except Exception: return e.code, None
LAN = {"Host": "192.168.1.20:%d"}
ok = bad = 0
def keys(v): return sorted(v) if isinstance(v, dict) else v
def same(label, method, path, body=None, headers=None, shape=False, want=None):
    global ok, bad
    a, b = call("py", method, path, body, headers), call("rs", method, path, body, headers)
    a, b = json.loads(json.dumps(a).replace("/miscdiff/py/", "/miscdiff/X/")), json.loads(json.dumps(b).replace("/miscdiff/rs/", "/miscdiff/X/"))
    if shape: a, b = (a[0], keys(a[1])), (b[0], keys(b[1]))
    good = a == b and (want is None or want(a[0]))
    if good: ok += 1; print("  PASS", label)
    else:
        bad += 1; print("  FAIL", label, method, path, json.dumps(body))
        print("     python:", json.dumps(a, sort_keys=True)[:700]); print("     rust:  ", json.dumps(b, sort_keys=True)[:700])
try:
    for name in servers:
        for _ in range(150):
            try:
                if call(name, "GET", "/api/status")[0] == 200: break
            except Exception: pass
            time.sleep(0.2)
    print("== reads")
    same("folders", "GET", "/api/folders", want=lambda s: s == 200)
    same("folders from another device", "GET", "/api/folders", headers=LAN)
    same("fanart config", "GET", "/api/fanart/config", want=lambda s: s == 200)
    same("perf (shape)", "GET", "/api/perf", shape=True, want=lambda s: s == 200)
    same("perf from another device", "GET", "/api/perf", headers=LAN, want=lambda s: s == 403)
    same("epthumb bad name", "GET", "/api/epthumb?f=..%2Fconfig.json", want=lambda s: s == 404)
    same("epthumb missing", "GET", "/api/epthumb?f=0123456789abcdef0123.jpg", want=lambda s: s == 404)
    print("== writes with an empty body")
    for p in ("/api/config", "/api/titles", "/api/titles/update", "/api/episodes", "/api/episodes/tmdb", "/api/tmdb",
              "/api/reveal", "/api/upload", "/api/autothumb", "/api/fanart/config", "/api/folders"):
        same(p + " with an empty body, from another device (no accounts yet)", "POST", p, {}, headers=LAN)
    print("== writes on the host")
    same("config without the key", "POST", "/api/config", {"x": 1}, want=lambda s: s == 400)
    same("config not an object", "POST", "/api/config", [1], want=lambda s: s == 400)
finally:
    for pr, _, _ in servers.values(): pr.terminate()
print("%d passed, %d failed" % (ok, bad))
sys.exit(1 if bad else 0)
