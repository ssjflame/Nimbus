"""Differential test for the picture proxy (/img?u=...): the same requests go to the Python and Rust servers and
status, content type, body, ETag, caching headers and 304 revalidation must match.

    NIMBUS_SERVER_BIN=../target/release/nimbus-server python3 img_diff.py

A tiny local picture host stands in for image.tmdb.org (TMDB_IMG points at it, which makes its host allowed)."""
import http.server, json, os, shutil, socket, subprocess, sys, threading, time, urllib.error, urllib.parse, urllib.request
import oracle   # the 'py' side: the Python server, or its recorded answers (NIMBUS_ORACLE)
from pathlib import Path
Q = Path(__file__).resolve().parent
W = Q / "env" / "imgdiff"
SRV = Path(os.environ.get("NIMBUS_SERVER_DIR", str(Q.parent.parent / "server")))
BIN = os.environ.get("NIMBUS_SERVER_BIN", "")
PY = os.environ.get("QA_PY", sys.executable)
if not BIN:
    print("set NIMBUS_SERVER_BIN to the Rust server"); sys.exit(2)
def port():
    k = socket.socket(); k.bind(("127.0.0.1", 0)); p = k.getsockname()[1]; k.close(); return p

PNG = b"\x89PNG\r\n\x1a\n" + bytes(range(256)) * 4
JPG = b"\xff\xd8\xff\xe0" + b"nimbus-jpeg" * 50
HITS = {}
class Pics(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        HITS[self.path] = HITS.get(self.path, 0) + 1
        name = self.path.rsplit("/", 1)[-1]
        if name == "boom.jpg": self.send_response(500); self.send_header("Content-Length", "0"); self.end_headers(); return
        body = {"a.png": PNG, "b.jpg": JPG}.get(name)
        if body is None: self.send_response(404); self.send_header("Content-Length", "0"); self.end_headers(); return
        self.send_response(200); self.send_header("Content-Type", "application/octet-stream")   # make the servers sniff
        self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
# a fixed port when it's free: the picture URL (and so the ETag both servers derive from it) then matches a recording
try:
    PIC_PORT = 47313; pic = http.server.ThreadingHTTPServer(("127.0.0.1", PIC_PORT), Pics)
except OSError:
    PIC_PORT = port(); pic = http.server.ThreadingHTTPServer(("127.0.0.1", PIC_PORT), Pics)
threading.Thread(target=pic.serve_forever, daemon=True).start()
IMGBASE = "http://127.0.0.1:%d/t/p/" % PIC_PORT

if W.exists(): shutil.rmtree(W)
servers = {}
for name in ("py", "rs"):
    d = W / name; lib = d / "library"; (lib / "movies").mkdir(parents=True)
    (d / "data").mkdir(parents=True); (d / "config.json").write_text(json.dumps({"tmdb_api_key": "qa-key"}))
    p = port()
    env = dict(os.environ, PORT=str(p), NIMBUS_LIBRARY=str(lib), NIMBUS_DATA_DIR=str(d / "data"), NIMBUS_CONFIG=str(d / "config.json"),
               TMDB_BASE="http://127.0.0.1:1/3", TMDB_IMG=IMGBASE, NIMBUS_P2P="0", NIMBUS_NO_WARM="1")
    cmd = [str(Path(BIN).resolve())] if name == "rs" else (oracle.py_cmd(SRV / "server.py", PY) if name == "py" else [PY, str(SRV / "server.py"), "--no-browser"])
    servers[name] = (subprocess.Popen(cmd, cwd=str(d), env=env, stdout=open(d / "server.log", "w"), stderr=subprocess.STDOUT), p)

KEEP = ("content-type", "etag", "cache-control", "access-control-allow-origin")
def call(name, path, headers=None, method="GET"):
    req = urllib.request.Request("http://127.0.0.1:%d%s" % (servers[name][1], path), headers=headers or {}, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, {k: r.headers.get(k) for k in KEEP}, r.read()
    except urllib.error.HTTPError as e:
        b = e.read()
        try: b = json.loads(b or b"null")
        except Exception: pass
        return e.code, {k: e.headers.get(k) for k in KEEP if k in ("etag", "cache-control")}, b
ok = bad = 0
def same(label, path, headers=None, method="GET", want=None):
    global ok, bad
    a, b = call("py", path, headers, method), call("rs", path, headers, method)
    good = a == b and (want is None or want(a))
    if good: ok += 1; print("  PASS", label)
    else:
        bad += 1; print("  FAIL", label, path)
        print("     python:", str(a)[:400]); print("     rust:  ", str(b)[:400])
def u(x): return "/img?u=" + urllib.parse.quote(x, safe="")
try:
    for name in servers:
        for _ in range(150):
            try: urllib.request.urlopen("http://127.0.0.1:%d/api/status" % servers[name][1], timeout=2).read(); break
            except Exception: time.sleep(0.2)
    same("no u", "/img", want=lambda r: r[0] == 400)
    same("empty u", "/img?u=", want=lambda r: r[0] == 400)
    same("host not allowed", u("https://evil.example/t/p/w342/a.png"), want=lambda r: r[0] == 400)
    same("file scheme", u("file:///etc/passwd"), want=lambda r: r[0] == 400)
    same("no host", u("https:///x.png"), want=lambda r: r[0] == 400)
    same("png through the proxy", u(IMGBASE + "w342/a.png"), want=lambda r: r[0] == 200 and r[2] == PNG)
    same("png again (from the cache)", u(IMGBASE + "w342/a.png"), want=lambda r: r[0] == 200 and r[2] == PNG)
    same("jpeg sniffed", u(IMGBASE + "w780/b.jpg"), want=lambda r: r[0] == 200 and r[2] == JPG)
    st, h, _ = call("py", u(IMGBASE + "w342/a.png"))
    same("If-None-Match with the ETag", u(IMGBASE + "w342/a.png"), {"If-None-Match": h.get("etag") or ""})
    same("stale If-None-Match", u(IMGBASE + "w342/a.png"), {"If-None-Match": '"nope"'}, want=lambda r: r[0] == 200)
    same("missing upstream picture", u(IMGBASE + "w342/gone.png"), want=lambda r: r[0] == 404)
    same("upstream error", u(IMGBASE + "w342/boom.jpg"), want=lambda r: r[0] == 502)
    same("HEAD", u(IMGBASE + "w780/b.jpg"), method="HEAD", want=lambda r: r[0] == 200)
finally:
    for pr, _ in servers.values():
        pr.terminate()
        try: pr.wait(5)
        except Exception: pr.kill()
    pic.shutdown()
print("%d passed, %d failed" % (ok, bad))
sys.exit(1 if bad else 0)
