"""Three Nimbus servers on loopback (A, B, C) with different libraries, for the linked-devices tests.

Which server each node runs is set by NIMBUS_LINK_KINDS, one letter per node: R = the Rust binary
(NIMBUS_SERVER_BIN), P = the Python server (../../../server). Default: RRR when NIMBUS_SERVER_BIN is set, else PPP.
So "RPR" checks a Rust home server linked to a Python peer, both ways. Only touches what it starts."""
import json, os, random, shutil, subprocess, sys, time, urllib.request, urllib.error
from pathlib import Path
Q = Path(__file__).resolve().parent
SERVER = Path(os.environ.get("NIMBUS_SERVER_DIR", str(Q.parent.parent.parent / "server")))
BIN = os.environ.get("NIMBUS_SERVER_BIN", "")
PY = os.environ.get("QA_PY", sys.executable)
KINDS = dict(zip("ABC", (os.environ.get("NIMBUS_LINK_KINDS") or ("RRR" if BIN else "PPP")).upper()))
base = int(os.environ.get("NIMBUS_LINK_PORT", "8641"))
PORTS = {"A": base, "B": base + 1, "C": base + 2}
PROCS = {}
_rnd = random.Random(7)
BLOB = bytes(_rnd.getrandbits(8) for _ in range(1500000))   # stands in for a film: these tests only move bytes

def vid(dst, size=None):
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_bytes(BLOB[:size] if size else BLOB)

def movie(lib, folder, tmdb=None, title=None, fname=None, size=None):
    d = lib / "movies" / folder
    vid(d / (fname or (folder + ".mkv")), size)
    if tmdb:
        (d / "info.json").write_text(json.dumps({"tmdb_id": tmdb, "title": title or folder.split(" (")[0], "maturity": "15"}))
    (d / (Path(fname or folder + ".mkv").stem + ".en.srt")).write_text("1\n00:00:01,000 --> 00:00:02,000\nHello from %s\n" % folder)

def show(lib, name, eps, tmdb=None):
    d = lib / "shows" / name
    for s, e in eps:
        vid(d / ("Season %d" % s) / ("%s S%02dE%02d.mkv" % (name, s, e)), 300000)
    if tmdb:
        (d / "info.json").write_text(json.dumps({"tmdb_id": tmdb, "title": name}))

def build():
    root = Q / "env"
    if root.exists():
        shutil.rmtree(root)
    A, B, C = root / "A/lib", root / "B/lib", root / "C/lib"
    movie(A, "Alpha (2001)", 101)
    movie(A, "Shared Film (2010)", 500, fname="Shared Film (2010) 720p.mkv", size=900000)
    show(A, "Split Show", [(1, 1), (1, 2)], 900)
    movie(B, "Beta (2002)", 102)
    movie(B, "Shared Film (2010)", 500, fname="Shared.Film.2010.2160p.mkv")
    movie(B, "No Id Film (1999)")
    show(B, "Split Show", [(1, 2), (2, 1), (2, 2)], 900)
    show(B, "Peer Show", [(1, 1)], 901)
    movie(C, "Gamma (2003)", 103, fname="Gamma.2003.720p.mkv", size=700000)
    movie(A, "Gamma (2003)", 103, fname="Gamma.2003.1080p.mkv")
    movie(C, "No Id Film (1999)")
    for n in "ABC":
        (root / n / "data").mkdir(parents=True, exist_ok=True)
        (root / n / "config.json").write_text(json.dumps({"tmdb_api_key": ""}))
    return root

def start(n, extra=None):
    root = Q / "env" / n
    port = PORTS[n]
    others = ",".join("http://127.0.0.1:%d" % p for k, p in PORTS.items() if k != n)
    env = dict(os.environ, PORT=str(port), NIMBUS_LIBRARY=str(root / "lib"), NIMBUS_DATA_DIR=str(root / "data"),
               NIMBUS_CONFIG=str(root / "config.json"), NIMBUS_OFFLINE="1", NIMBUS_NO_WARM="1", NIMBUS_LINK_POLL="1",
               NIMBUS_LINK_DISCOVER=others, NIMBUS_LINK_URLS="http://127.0.0.1:%d" % port)
    env.update(extra or {})
    log = open(root / "server.log", "a")
    if KINDS[n] == "R":
        if not BIN: raise RuntimeError("node %s wants the Rust server: set NIMBUS_SERVER_BIN" % n)
        env.setdefault("NIMBUS_P2P", "0")
        env["NIMBUS_STATIC"] = str(SERVER / "static")
        cmd, cwd = [str(Path(BIN).resolve())], str(root)
    else:
        cmd, cwd = [PY, "server.py", "--no-browser"], str(SERVER)
    p = subprocess.Popen(cmd, cwd=cwd, env=env, stdout=log, stderr=subprocess.STDOUT)
    PROCS[n] = p
    time.sleep(0.5)
    if p.poll() is not None: raise RuntimeError("server %s exited (port busy?) - see %s" % (n, root / "server.log"))
    end = time.time() + 30
    while time.time() < end:
        try:
            urllib.request.urlopen("http://127.0.0.1:%d/api/status" % port, timeout=2).read(); return p
        except Exception:
            time.sleep(0.2)
    raise RuntimeError("server %s never came up" % n)

def stop(n):
    p = PROCS.pop(n, None)
    if p:
        p.terminate()
        try: p.wait(8)
        except Exception: p.kill()

def stop_all():
    for n in list(PROCS): stop(n)

class Headers(dict):
    """Response headers, looked up case-insensitively (the Rust server sends them in lower case)."""
    def __init__(self, msg):
        super().__init__((k.lower(), v) for k, v in msg.items())
    def get(self, k, d=None): return super().get(k.lower(), d)
    def __getitem__(self, k): return super().__getitem__(k.lower())
    def __contains__(self, k): return super().__contains__(str(k).lower())

def req(n, method, path, body=None, headers=None, raw=False, timeout=30):
    data = None if body is None else json.dumps(body).encode()
    hd = dict(headers or {})
    if data is not None: hd["Content-Type"] = "application/json"
    r = urllib.request.Request("http://127.0.0.1:%d%s" % (PORTS[n], path), data=data, headers=hd, method=method)
    try:
        with urllib.request.urlopen(r, timeout=timeout) as f:
            b = f.read(); st = f.status; h = Headers(f.headers)
    except urllib.error.HTTPError as e:
        b = e.read(); st = e.code; h = Headers(e.headers)
    if raw: return st, b, h
    try: return st, json.loads(b.decode() or "{}")
    except ValueError: return st, {"_raw": b[:200]}

def get(n, path, **k): return req(n, "GET", path, **k)
def post(n, path, body=None, **k): return req(n, "POST", path, body if body is not None else {}, **k)
def wait(fn, t=15, step=0.3):
    end = time.time() + t
    while time.time() < end:
        try:
            v = fn()
            if v: return v
        except Exception:
            pass
        time.sleep(step)
    return None

def link_headers(frm, secret, method, pathq, body=None, ts=None, v1_only=False):
    """What a linked server sends: X-Nimbus-Link (old peers) and X-Nimbus-Link2 (also signs the body), one fresh nonce."""
    import hashlib, hmac, secrets as _s
    ts = str(ts or int(time.time())); nonce = _s.token_hex(8)
    data = b"" if body is None else json.dumps(body).encode()
    s1 = hmac.new(secret.encode(), ("req|%s|%s|%s|%s" % (method, pathq, ts, nonce)).encode(), hashlib.sha256).hexdigest()
    out = {"X-Nimbus-Link": "%s.%s.%s.%s" % (frm, ts, nonce, s1)}
    if not v1_only:
        bh = hashlib.sha256(data).hexdigest()
        s2 = hmac.new(secret.encode(), ("req2|%s|%s|%s|%s|%s" % (method, pathq, ts, nonce, bh)).encode(), hashlib.sha256).hexdigest()
        out["X-Nimbus-Link2"] = "%s.%s.%s.%s" % (frm, ts, nonce, s2)
    return out
