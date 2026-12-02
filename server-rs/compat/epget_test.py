"""Rust-core test for the episode list's "Get" helpers (episodes-ux): free space where new episodes land, and the torrent
app's progress for "Downloading 42%".

    NIMBUS_SERVER_BIN=../target/release/nimbus-server python3 epget_test.py"""
import json, os, shutil, socket, subprocess, sys, threading, time, urllib.request, urllib.error
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
Q = Path(__file__).resolve().parent
W = Q / "env" / "epget"
BIN = os.environ.get("NIMBUS_SERVER_BIN", "")
if not BIN:
    print("set NIMBUS_SERVER_BIN to the Rust server"); sys.exit(2)
def port():
    k = socket.socket(); k.bind(("127.0.0.1", 0)); p = k.getsockname()[1]; k.close(); return p

# a stand-in qBittorrent Web API (no sign-in): torrents/info only
class Q8(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        if self.path.startswith("/api/v2/torrents/info"):
            body = json.dumps([{"name": "Show.S02E05.1080p.WEB-DL.x264-GRP", "progress": 0.42, "state": "downloading", "size": 1400000000, "hash": "x"},
                               {"name": "Show.S01.1080p.BluRay", "progress": 1.0, "state": "uploading", "size": 9000000000}]).encode()
            self.send_response(200); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
        else:
            self.send_response(404); self.end_headers()
qport = port()
qs = HTTPServer(("127.0.0.1", qport), Q8); threading.Thread(target=qs.serve_forever, daemon=True).start()

if W.exists(): shutil.rmtree(W)
d = W / "rs"
(d / "library" / "shows").mkdir(parents=True); (d / "data").mkdir(parents=True)
(d / "config.json").write_text(json.dumps({}))
p = port()
env = dict(os.environ, PORT=str(p), NIMBUS_LIBRARY=str(d / "library"), NIMBUS_DATA_DIR=str(d / "data"), NIMBUS_CONFIG=str(d / "config.json"),
           TMDB_BASE="http://127.0.0.1:1/3", NIMBUS_P2P="0", NIMBUS_NO_WARM="1")
srv = subprocess.Popen([str(Path(BIN).resolve())], cwd=str(d), env=env, stdout=open(d / "server.log", "w"), stderr=subprocess.STDOUT)
def call(method, path, headers=None):
    req = urllib.request.Request("http://127.0.0.1:%d%s" % (p, path), headers=headers or {}, method=method, data=b"" if method == "POST" else None)
    try:
        with urllib.request.urlopen(req, timeout=20) as r: return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        try: return e.code, json.loads(e.read() or b"null")
        except Exception: return e.code, None
for _ in range(100):
    try: call("GET", "/api/status"); break
    except Exception: time.sleep(0.1)
ok = bad = 0
def check(label, cond, got=None):
    global ok, bad
    if cond: ok += 1; print("  PASS", label)
    else: bad += 1; print("  FAIL", label, json.dumps(got)[:400])
try:
    st, j = call("GET", "/api/epget/space")
    check("space answers with free bytes and a place", st == 200 and isinstance(j.get("freeBytes"), int) and j["freeBytes"] > 0 and isinstance(j.get("where"), str) and j["where"], (st, j))
    check("space names no path", "/" not in (j or {}).get("where", "/") , j)
    st, j = call("GET", "/api/epget/progress")
    check("progress without qBittorrent set up", st == 200 and j == {"configured": False, "torrents": []}, (st, j))
    cfg = json.loads((d / "config.json").read_text()); cfg["vpn"] = {"qbt": {"url": "http://127.0.0.1:%d" % qport}}
    (d / "config.json").write_text(json.dumps(cfg))
    time.sleep(2.2)   # config reads are cached for a moment
    st, j = call("GET", "/api/epget/progress")
    names = [t.get("name") for t in (j or {}).get("torrents", [])]
    check("progress lists qBittorrent's torrents", st == 200 and j.get("configured") is True and "Show.S02E05.1080p.WEB-DL.x264-GRP" in names, (st, j))
    t = next((t for t in (j or {}).get("torrents", []) if t.get("name", "").startswith("Show.S02E05")), {})
    check("progress carries progress, state and size", abs(float(t.get("progress", 0)) - 0.42) < 1e-9 and t.get("state") == "downloading" and t.get("size") == 1400000000, t)
    check("progress hides qBittorrent's other fields", "hash" not in t, t)
    st, j = call("POST", "/api/epget/space")
    check("space is GET only", st in (403, 405), (st, j))
    st, j = call("GET", "/api/epget/nothing")
    check("unknown epget path is a 404", st == 404, (st, j))
    st, j = call("GET", "/api/epget/space", {"Host": "192.168.1.20:%d" % p})
    check("another device with no accounts yet can't ask", st == 403, (st, j))
finally:
    srv.terminate()
    try: srv.wait(5)
    except Exception: srv.kill()
    qs.shutdown()
print("epget: %d passed, %d failed" % (ok, bad))
sys.exit(1 if bad else 0)
