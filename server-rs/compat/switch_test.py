"""Switching cores on the same data: Python -> Rust -> Python -> Rust on ONE data folder and ONE library.
Each phase checks that everything the previous core saved reads back the same, then changes more things. At the
end every JSON file in the data folder must still parse and nothing either core wrote may be lost.

    NIMBUS_SERVER_BIN=../target/release/nimbus-server python3 switch_test.py"""
import json, os, re, shutil, socket, subprocess, sys, time, urllib.request, urllib.error
from pathlib import Path
Q = Path(__file__).resolve().parent
W = Q / "env" / "switch"
SRV = Path(os.environ.get("NIMBUS_SERVER_DIR", str(Q.parent.parent / "server")))
BIN = os.environ.get("NIMBUS_SERVER_BIN", "")
PY = os.environ.get("QA_PY", sys.executable)
if not BIN:
    print("set NIMBUS_SERVER_BIN to the Rust server"); sys.exit(2)
if W.exists(): shutil.rmtree(W)
lib = W / "library"; data = W / "data"; cfg = W / "config.json"
(lib / "movies" / "Film (2020)").mkdir(parents=True)
with open(lib / "movies" / "Film (2020)" / "Film (2020).mkv", "wb") as f: f.truncate(1000)
(lib / "shows" / "Show" / "Season 1").mkdir(parents=True)
with open(lib / "shows" / "Show" / "Season 1" / "Show S01E01.mkv", "wb") as f: f.truncate(1000)
data.mkdir(); cfg.write_text("{}")

def free_port():
    k = socket.socket(); k.bind(("127.0.0.1", 0)); p = k.getsockname()[1]; k.close(); return p
PORT = free_port()
proc = None
def start(core):
    global proc
    env = dict(os.environ, PORT=str(PORT), NIMBUS_LIBRARY=str(lib), NIMBUS_DATA_DIR=str(data), NIMBUS_CONFIG=str(cfg),
               TMDB_BASE="http://127.0.0.1:1/3", NIMBUS_P2P="0", NIMBUS_NO_WARM="1")
    cmd = [str(Path(BIN).resolve())] if core == "rust" else [PY, str(SRV / "server.py"), "--no-browser"]
    proc = subprocess.Popen(cmd, cwd=str(W), env=env, stdout=open(W / ("%s.log" % core), "a"), stderr=subprocess.STDOUT)
    for _ in range(200):
        try:
            if req("GET", "/api/status")[0] == 200: return
        except Exception: pass
        time.sleep(0.15)
    raise SystemExit("%s didn't start" % core)
def stop():
    proc.terminate()
    try: proc.wait(10)
    except subprocess.TimeoutExpired: proc.kill(); proc.wait()
    time.sleep(0.3)

TOK = {}
def req(method, path, body=None, who=None, headers=None):
    h = dict(headers or {})
    data_ = None
    if body is not None: data_ = json.dumps(body).encode(); h["Content-Type"] = "application/json"
    if who: h["Authorization"] = "Bearer " + TOK[who]
    r = urllib.request.Request("http://127.0.0.1:%d%s" % (PORT, path), data=data_, headers=h, method=method)
    try:
        with urllib.request.urlopen(r, timeout=30) as resp:
            return resp.status, json.loads(resp.read() or b"null")
    except urllib.error.HTTPError as e:
        try: return e.code, json.loads(e.read() or b"null")
        except Exception: return e.code, None

VOLATILE = re.compile(r"(^|_)(at|ts|time|seen|lastSeen|updated|updatedAt|createdAt|created|expires|expiresAt|now|uptime|age)$|At$|Seen$", re.I)
def clean(v):
    if isinstance(v, dict): return {k: clean(x) for k, x in sorted(v.items()) if not VOLATILE.search(k)}
    if isinstance(v, list): return [clean(x) for x in v]
    return v

ok = bad = 0
def check(label, cond, info=""):
    global ok, bad
    if cond: ok += 1; print("  PASS", label)
    else: bad += 1; print("  FAIL", label, str(info)[:900])

def snapshot():
    s = {}
    for k, path in [("users", "/api/users"), ("profiles", "/api/profiles"), ("devices", "/api/devices"),
                    ("lists", "/api/lists?p=" + P0), ("state", "/api/state?p=" + P0), ("requests", "/api/requests?p=" + P0),
                    ("tidy", "/api/tidy/status")]:
        st, j = req("GET", path, who="owner")
        if k == "tidy" and isinstance(j, dict): j = j.get("settings")
        s[k] = (st, clean(j))
    st, j = req("GET", "/api/auth/state", who="owner")
    s["me"] = (st, clean({k: (j or {}).get(k) for k in ("accounts", "user", "role", "serverName")}))
    return s
def compare(label, a, b):
    for k in a:
        check("%s: %s" % (label, k), a[k] == b.get(k), "\n     before: %s\n     after:  %s" % (json.dumps(a[k], sort_keys=True)[:700], json.dumps(b.get(k), sort_keys=True)[:700]))

P0 = ""
try:
    # ---- phase 1: Python sets everything up
    print("== phase 1: python")
    start("python")
    st, j = req("POST", "/api/auth/setup", {"name": "Albert", "password": "correct horse", "serverName": "Test Mac"})
    check("owner created", st == 200 and j.get("token"), j)
    TOK["owner"] = j["token"]
    st, j = req("POST", "/api/profiles", {"action": "create", "name": "Albert"}, who="owner")
    P0 = (((j or {}).get("profile") or {}).get("id") or (((j or {}).get("profiles") or [{}])[-1]).get("id", ""))
    check("owner made a profile", st == 200 and bool(P0), j)
    req("POST", "/api/profiles", {"action": "create", "name": "Kid", "kids": True}, who="owner")
    st, j = req("POST", "/api/users", {"name": "Mum", "role": "member"}, who="owner")
    check("member invited", st == 200, j)
    req("POST", "/api/lists?p=" + P0, {"action": "create", "title": "Watch soon"}, who="owner")
    req("POST", "/api/lists?p=" + P0, {"action": "set", "key": "movie:10", "ids": ["mylist"]}, who="owner")
    req("POST", "/api/state?p=" + P0, {"progress": {"movies/Film (2020)/Film (2020).mkv": {"t": 42.5, "d": 100}}}, who="owner")
    req("POST", "/api/tidy/config", {"auto_rename": False, "match_threshold": "low"}, who="owner")
    req("POST", "/api/requests?p=" + P0, {"tmdbId": 501, "kind": "movie", "note": "please"}, who="owner")
    snap1 = snapshot()
    stop()

    # ---- phase 2: Rust reads Python's data, then changes things
    print("== phase 2: rust")
    start("rust")
    compare("rust reads python's data", snap1, snapshot())
    req("POST", "/api/profiles", {"action": "create", "name": "Guest"}, who="owner")
    req("POST", "/api/lists?p=" + P0, {"action": "create", "title": "From Rust"}, who="owner")
    req("POST", "/api/state?p=" + P0, {"progress": {"shows/Show/Season 1/Show S01E01.mkv": {"t": 10, "d": 1500}}}, who="owner")
    req("POST", "/api/tidy/config", {"match_threshold": "high"}, who="owner")
    st, j = req("POST", "/api/auth/login", {"name": "albert", "password": "correct horse", "deviceName": "Pixel", "platform": "android"})
    check("password login on rust (hash written by python)", st == 200 and j.get("token"), j)
    if st == 200: TOK["phone"] = j["token"]
    snap2 = snapshot()
    stop()

    # ---- phase 3: Python reads Rust's data
    print("== phase 3: python")
    start("python")
    compare("python reads rust's data", snap2, snapshot())
    if "phone" in TOK:
        st, _ = req("GET", "/api/library", who="phone")
        check("device signed in on rust still works on python", st == 200, st)
    st, j = req("POST", "/api/auth/password", {"current": "correct horse", "new": "battery staple"}, who="owner")
    pw_changed = st == 200
    check("password change on python", pw_changed, j)
    req("POST", "/api/lists?p=" + P0, {"action": "rename", "id": "mylist", "title": "Mine"}, who="owner")
    snap3 = snapshot()
    stop()

    # ---- phase 4: Rust again
    print("== phase 4: rust")
    start("rust")
    compare("rust reads python's changes", snap3, snapshot())
    if pw_changed:
        st, _ = req("POST", "/api/auth/login", {"name": "albert", "password": "battery staple"})
        check("password changed on python works on rust", st == 200, st)
    stop()

    print("== data folder")
    broken = []
    for f in data.rglob("*.json"):
        try: json.loads(f.read_text())
        except Exception as e: broken.append("%s: %s" % (f.relative_to(data), e))
    check("every JSON file still parses", not broken, broken)
    left = [str(f.relative_to(W)) for f in W.rglob("*.tmp")]
    check("no temporary files left behind", not left, left)
    try: json.loads(cfg.read_text()); check("config.json parses", True)
    except Exception as e: check("config.json parses", False, e)
finally:
    if proc and proc.poll() is None: proc.kill()
print("%d passed, %d failed" % (ok, bad))
sys.exit(1 if bad else 0)
