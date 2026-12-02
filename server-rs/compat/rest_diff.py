"""Differential test for the last routes no other suite compared: /api/media-info, /api/selfcheck, /api/tidy/config,
/api/tidy/search, /api/tmdb, /api/episodes/tmdb, /api/autothumb, /api/reveal and /api/profiles/<id>/avatar.
The same requests go to both servers (no accounts, no TMDB key) and the answers must match.

    NIMBUS_SERVER_BIN=../target/release/nimbus-server python3 rest_diff.py"""
import base64, json, os, shutil, socket, subprocess, sys, time, urllib.request, urllib.parse, urllib.error
import oracle   # the 'py' side: the Python server, or its recorded answers (NIMBUS_ORACLE)
from pathlib import Path
Q = Path(__file__).resolve().parent
W = Q / "env" / "restdiff"
SRV = Path(os.environ.get("NIMBUS_SERVER_DIR", str(Q.parent.parent / "server")))
BIN = os.environ.get("NIMBUS_SERVER_BIN", "")
PY = os.environ.get("QA_PY", sys.executable)
if not BIN:
    print("set NIMBUS_SERVER_BIN to the Rust server"); sys.exit(2)
def port():
    k = socket.socket(); k.bind(("127.0.0.1", 0)); p = k.getsockname()[1]; k.close(); return p
if W.exists(): shutil.rmtree(W)
MOVIE = "movies/Film (2020)/Film (2020).mkv"
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 64 + b"\xff\xd9"
PNG = bytes.fromhex("89504e470d0a1a0a0000000d4948445200000001000000010806000000"
                    "1f15c4890000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082")
servers = {}
for name in ("py", "rs"):
    d = W / name; lib = d / "library"
    m = lib / "movies" / "Film (2020)"; m.mkdir(parents=True)
    with open(m / "Film (2020).mkv", "wb") as f: f.truncate(1000)
    s = lib / "shows" / "Show" / "Season 1"; s.mkdir(parents=True)
    with open(s / "Show S01E01.mkv", "wb") as f: f.truncate(1000)
    (d / "data").mkdir(parents=True); (d / "config.json").write_text("{}")
    p = port()
    env = dict(os.environ, PORT=str(p), NIMBUS_LIBRARY=str(lib), NIMBUS_DATA_DIR=str(d / "data"), NIMBUS_CONFIG=str(d / "config.json"),
               TMDB_BASE="http://127.0.0.1:1/3", NIMBUS_P2P="0", NIMBUS_NO_WARM="1", PATH="/nonexistent-bin:" + os.environ.get("PATH", ""))
    cmd = [str(Path(BIN).resolve())] if name == "rs" else (oracle.py_cmd(SRV / "server.py", PY) if name == "py" else [PY, str(SRV / "server.py"), "--no-browser"])
    servers[name] = (subprocess.Popen(cmd, cwd=str(d), env=env, stdout=open(d / "server.log", "w"), stderr=subprocess.STDOUT), p, d)

def call(name, method, path, body=None, headers=None, raw_body=None):
    h = dict(headers or {})
    if "Host" in h: h["Host"] = h["Host"] % servers[name][1]
    data = raw_body
    if body is not None:
        data = json.dumps(body).encode(); h["Content-Type"] = "application/json"
    req = urllib.request.Request("http://127.0.0.1:%d%s" % (servers[name][1], path), data=data, headers=h, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            b = r.read(); return r.status, json.loads(b or b"null")
    except urllib.error.HTTPError as e:
        try: return e.code, json.loads(e.read() or b"null")
        except Exception: return e.code, None

LAN = {"Host": "192.168.1.20:%d"}
ok = bad = 0
PID = {}
def keys(v): return sorted(v) if isinstance(v, dict) else v
def norm(name, v):
    return json.loads(json.dumps(v).replace("/restdiff/%s/" % name, "/restdiff/X/"))
def same(label, method, path, body=None, headers=None, raw_body=None, shape=False, want=None, drop=(), status_only=False):
    global ok, bad
    pa, pb = path.replace("{pid}", PID.get("py", "")), path.replace("{pid}", PID.get("rs", ""))
    a, b = norm("py", call("py", method, pa, body, headers, raw_body)), norm("rs", call("rs", method, pb, body, headers, raw_body))
    for k in drop:
        for v in (a[1], b[1]):
            if isinstance(v, dict): v.pop(k, None)
    if shape: a, b = (a[0], keys(a[1])), (b[0], keys(b[1]))
    if status_only: a, b = (a[0],), (b[0],)
    good = a == b and (want is None or want(a[0]))
    if good: ok += 1; print("  PASS", label)
    else:
        bad += 1; print("  FAIL", label, method, path, json.dumps(body))
        print("     python:", json.dumps(a, sort_keys=True)[:700]); print("     rust:  ", json.dumps(b, sort_keys=True)[:700])
    return a
def files_same(label, rel):
    global ok, bad
    fa, fb = servers["py"][2] / rel, servers["rs"][2] / rel
    ea, eb = fa.exists(), fb.exists()
    good = ea == eb and (not ea or fa.read_bytes() == fb.read_bytes())
    if good: ok += 1; print("  PASS", label)
    else: bad += 1; print("  FAIL", label, rel, "python exists=%s rust exists=%s" % (ea, eb))

q = urllib.parse.quote
try:
    for name in servers:
        for _ in range(150):
            try:
                if call(name, "GET", "/api/status")[0] == 200: break
            except Exception: pass
            time.sleep(0.2)
    print("== media-info / selfcheck")
    same("media-info on the host", "GET", "/api/media-info", want=lambda s: s == 200)
    same("media-info from another device", "GET", "/api/media-info", headers=LAN, want=lambda s: s == 200)
    same("selfcheck (shape)", "GET", "/api/selfcheck", shape=True, want=lambda s: s == 200)
    same("selfcheck from another device", "GET", "/api/selfcheck", headers=LAN, want=lambda s: s == 403)
    print("== tidy settings / search")
    same("tidy config: auto rename off", "POST", "/api/tidy/config", {"auto_rename": False}, want=lambda s: s == 200)
    same("tidy config: threshold low", "POST", "/api/tidy/config", {"match_threshold": "low"}, want=lambda s: s == 200)
    same("tidy config: bad threshold ignored", "POST", "/api/tidy/config", {"match_threshold": "silly", "auto_rename": 1}, want=lambda s: s == 200)
    same("tidy config: empty", "POST", "/api/tidy/config", {}, want=lambda s: s == 200)
    same("tidy status after config", "GET", "/api/tidy/status", drop=("job",), want=lambda s: s == 200)
    same("tidy search without a TMDB key", "GET", "/api/tidy/search?q=" + q("Film 2020"), want=lambda s: s == 200)
    same("tidy search show kind", "GET", "/api/tidy/search?kind=show&q=Show", want=lambda s: s == 200)
    print("== TMDB fetches without a key")
    same("tmdb without id", "POST", "/api/tmdb", {}, want=lambda s: s == 400)
    same("tmdb without a key", "POST", "/api/tmdb", {"id": "movies/Film (2020)"}, want=lambda s: s == 400)
    same("episodes/tmdb without id", "POST", "/api/episodes/tmdb", {}, want=lambda s: s == 400)
    same("episodes/tmdb without a key", "POST", "/api/episodes/tmdb", {"id": "shows/Show"}, want=lambda s: s == 400)
    print("== autothumb")
    same("autothumb unknown video", "POST", "/api/autothumb?video=" + q("movies/Nope.mkv"), raw_body=JPEG, want=lambda s: s == 400)
    same("autothumb escape", "POST", "/api/autothumb?video=" + q("../config.json"), raw_body=JPEG, want=lambda s: s == 400)
    same("autothumb not a jpeg", "POST", "/api/autothumb?video=" + q(MOVIE), raw_body=b"GIF89a....", want=lambda s: s == 200)
    files_same("  no thumb written for a non-jpeg", "library/movies/Film (2020)/Film (2020).thumb.jpg")
    same("autothumb jpeg", "POST", "/api/autothumb?video=" + q(MOVIE), raw_body=JPEG, want=lambda s: s == 200)
    files_same("  thumb written", "library/movies/Film (2020)/Film (2020).thumb.jpg")
    same("autothumb never overwrites", "POST", "/api/autothumb?video=" + q(MOVIE), raw_body=JPEG + b"x", want=lambda s: s == 200)
    files_same("  thumb kept", "library/movies/Film (2020)/Film (2020).thumb.jpg")
    print("== reveal (host only)")
    same("reveal nothing", "POST", "/api/reveal", {}, want=lambda s: s == 200)
    same("reveal outside the library", "POST", "/api/reveal", {"path": "../config.json"}, want=lambda s: s == 200)
    same("reveal missing file", "POST", "/api/reveal", {"path": "movies/Gone/Gone.mkv"}, want=lambda s: s == 200)
    same("reveal episode id", "POST", "/api/reveal", {"id": "shows/Show/~show/x"}, want=lambda s: s == 200)
    # refused by both; the wording differs only because this stand-in "other device" is a loopback peer with a LAN
    # Host header, which Rust's stricter before-accounts check already refuses one step earlier (COMPAT.md,
    # "Deliberate differences"). A real LAN device gets the same answer from both.
    same("reveal from another device", "POST", "/api/reveal", {"path": MOVIE}, headers=LAN, want=lambda s: s == 403, status_only=True)
    print("== profile pictures")
    def first_pid(name):
        st, profs = call(name, "GET", "/api/profiles")
        lst = profs if isinstance(profs, list) else (profs or {}).get("profiles") or []
        return lst[0].get("id") if lst else None
    for name in servers:
        if not first_pid(name): call(name, "POST", "/api/profiles", {"action": "create", "name": "Kid"})
        PID[name] = first_pid(name) or "p1"
    av = "/api/profiles/{pid}/avatar"
    same("avatar: nothing sent", "POST", av, {}, want=lambda s: s == 400)
    same("avatar: not base64", "POST", av, {"data": "@@@not-base64@@@"}, want=lambda s: s == 400)
    same("avatar: not a picture", "POST", av, {"data": base64.b64encode(b"hello world").decode()}, want=lambda s: s >= 400)
    same("avatar: png", "POST", av, {"data": "data:image/png;base64," + base64.b64encode(PNG).decode()}, shape=True)
    same("avatar: unknown profile", "POST", "/api/profiles/p999999/avatar", {"data": base64.b64encode(PNG).decode()}, shape=True)
    same("avatar: bad id", "POST", "/api/profiles/zz/avatar", {"remove": True}, shape=True)
    same("avatar: remove", "POST", av, {"remove": True}, shape=True)
    same("avatar: delete", "DELETE", av, shape=True)
finally:
    for pr, _, _ in servers.values(): pr.terminate()
print("%d passed, %d failed" % (ok, bad))
sys.exit(1 if bad else 0)
