"""Differential test for API-key sharing (GET /api/keys, POST /api/keys/share): the same requests go to the Python
server and the Rust server and every answer, and the saved "shareKeys" setting, must match.

    NIMBUS_SERVER_BIN=../target/release/nimbus-server python3 keyshare_diff.py
    KEYSHARE_PY_ONLY=1 python3 keyshare_diff.py          # the Python server against itself (no Rust build at hand)"""
import json, os, shutil, socket, subprocess, sys, time, urllib.request, urllib.error
import oracle   # the 'py' side: the Python server, or its recorded answers (NIMBUS_ORACLE)
from pathlib import Path
Q = Path(__file__).resolve().parent
W = Q / "env" / "keysharediff"
SRV = Path(os.environ.get("NIMBUS_SERVER_DIR", str(Q.parent.parent / "server")))
BIN = os.environ.get("NIMBUS_SERVER_BIN", "")
PY = os.environ.get("QA_PY", sys.executable)
PY_ONLY = bool(os.environ.get("KEYSHARE_PY_ONLY"))
if not BIN and not PY_ONLY:
    print("set NIMBUS_SERVER_BIN to the Rust server"); sys.exit(2)
def port():
    k = socket.socket(); k.bind(("127.0.0.1", 0)); p = k.getsockname()[1]; k.close(); return p
if W.exists(): shutil.rmtree(W)
CFG = {"tmdb_api_key": "  tmdb-secret-1  ", "fanart_api_key": "fan-secret-2", "os_api_key": "os-secret-3", "os_username": "jo",
       "os_password": "never-leaves", "subdl_api_key": ""}
servers = {}
for name in ("py", "rs"):
    d = W / name
    (d / "library" / "movies").mkdir(parents=True); (d / "data").mkdir(parents=True); (d / "config.json").write_text(json.dumps(CFG))
    p = port()
    env = dict(os.environ, PORT=str(p), NIMBUS_LIBRARY=str(d / "library"), NIMBUS_DATA_DIR=str(d / "data"), NIMBUS_CONFIG=str(d / "config.json"),
               TMDB_BASE="http://127.0.0.1:1/3", NIMBUS_P2P="0", NIMBUS_NO_WARM="1")
    cmd = [str(Path(BIN).resolve())] if name == "rs" and not PY_ONLY else (oracle.py_cmd(SRV / "server.py", PY) if name == "py" else [PY, str(SRV / "server.py"), "--no-browser"])
    servers[name] = (subprocess.Popen(cmd, cwd=str(d), env=env, stdout=open(d / "server.log", "w"), stderr=subprocess.STDOUT), p, d)
def call(name, method, path, body=None, headers=None, token=None):
    data = json.dumps(body).encode() if body is not None else None
    h = dict(headers or {})
    if "Host" in h: h["Host"] = h["Host"] % servers[name][1]
    if data is not None: h["Content-Type"] = "application/json"
    if token: h["Authorization"] = "Bearer " + token[name]
    req = urllib.request.Request("http://127.0.0.1:%d%s" % (servers[name][1], path), data=data, headers=h, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.loads(r.read() or b"null"), dict(r.headers)
    except urllib.error.HTTPError as e:
        try: return e.code, json.loads(e.read() or b"null"), dict(e.headers)
        except Exception: return e.code, None, {}
LAN = {"Host": "192.168.1.20:%d"}
ok = bad = 0
def saved(name):
    try: return json.loads((servers[name][2] / "config.json").read_text()).get("shareKeys")
    except Exception: return "unreadable"
def same(label, method, path, body=None, headers=None, token=None, want=None):
    global ok, bad
    a, b = call(name="py", method=method, path=path, body=body, headers=headers, token=token), call("rs", method, path, body, headers, token)
    fa, fb = saved("py"), saved("rs")
    good = a[:2] == b[:2] and fa == fb and (want is None or want(a[0], a[1] or {}))
    if good and a[0] == 200 and path == "/api/keys":
        good = "no-store" in (a[2].get("Cache-Control", "") + a[2].get("cache-control", "")) and "no-store" in (b[2].get("Cache-Control", "") + b[2].get("cache-control", ""))
    if good: ok += 1; print("  PASS", label)
    else:
        bad += 1; print("  FAIL", label, method, path, json.dumps(body))
        print("     python:", json.dumps(a[:2], sort_keys=True)[:700], fa)
        print("     rust:  ", json.dumps(b[:2], sort_keys=True)[:700], fb)
    return a
def leaks(j):
    return "never-leaves" in json.dumps(j) or "os_username" in json.dumps(j)
try:
    for name in servers:
        for _ in range(150):
            try:
                if call(name, "GET", "/api/status")[0] == 200: break
            except Exception: pass
            time.sleep(0.2)
    print("== before accounts: nobody copies keys")
    same("this computer, no accounts yet", "GET", "/api/keys", want=lambda s, j: s == 403 and "keys" not in j)
    same("another device, no accounts yet", "GET", "/api/keys", headers=LAN, want=lambda s, j: s in (401, 403) and "keys" not in j)
    same("the setting can't be changed yet", "POST", "/api/keys/share", {"share": "admins"}, want=lambda s, j: s == 403)

    print("== accounts: owner, admin, member")
    tok, adm, mem, lim = {}, {}, {}, {}
    ids = {}
    for name in servers:
        s, j, _ = call(name, "POST", "/api/auth/setup", {"name": "Jordan", "password": "correct horse", "serverName": "QA"}); assert s == 200, (name, s, j)
        s, j, _ = call(name, "POST", "/api/pair/start", {})
        s, j, _ = call(name, "POST", "/api/pair/claim", {"code": j["code"], "deviceName": "Pixel", "platform": "android"}, headers=LAN); assert s == 200, (name, s, j)
        tok[name] = j["token"]
        for who, role, store in (("Adm", "admin", adm), ("Mem", "member", mem)):
            s, j, _ = call(name, "POST", "/api/users", {"name": who, "role": role}); assert s == 200, (name, s, j)
            ids[(name, who)] = j["user"]["id"]
            s, j, _ = call(name, "POST", "/api/auth/invite/accept", {"code": j["invite"]["code"], "name": who, "password": "password " + who, "deviceName": "d", "platform": "android"}, headers=LAN)
            assert s == 200, (name, s, j); store[name] = j["token"]
    OWNER_KEYS = {"tmdb_api_key": "tmdb-secret-1", "fanart_api_key": "fan-secret-2", "os_api_key": "os-secret-3"}
    same("the owner's phone gets the keys (default: owner's devices)", "GET", "/api/keys", headers=LAN, token=tok,
         want=lambda s, j: s == 200 and j["keys"] == OWNER_KEYS and j["share"] == "owner" and j["canChange"] is True and not leaks(j))
    same("this computer gets them too", "GET", "/api/keys", want=lambda s, j: s == 200 and j["keys"] == OWNER_KEYS)
    same("an admin does not, by default", "GET", "/api/keys", headers=LAN, token=adm, want=lambda s, j: s == 403 and "keys" not in j and j.get("share") is None)
    same("a member never", "GET", "/api/keys", headers=LAN, token=mem, want=lambda s, j: s == 403 and "keys" not in j)
    same("signed out", "GET", "/api/keys", headers=LAN, want=lambda s, j: s in (401, 403) and "keys" not in j)
    same("a made-up token", "GET", "/api/keys", headers=dict(LAN, Authorization="Bearer nope"), want=lambda s, j: s in (401, 403) and "keys" not in j)
    print("== the owner's choice")
    same("a member can't change it", "POST", "/api/keys/share", {"share": "admins"}, headers=LAN, token=mem, want=lambda s, j: s == 403)
    same("an admin can't change it", "POST", "/api/keys/share", {"share": "admins"}, headers=LAN, token=adm, want=lambda s, j: s == 403)
    same("a nonsense value", "POST", "/api/keys/share", {"share": "everyone"}, want=lambda s, j: s == 400)
    same("no value", "POST", "/api/keys/share", {}, want=lambda s, j: s == 400)
    same("a list", "POST", "/api/keys/share", [1], want=lambda s, j: s == 400)
    same("too large", "POST", "/api/keys/share", {"share": "admins", "pad": "x" * 6000}, want=lambda s, j: s >= 400)
    same("the owner shares with admins (from the phone)", "POST", "/api/keys/share", {"share": "admins"}, headers=LAN, token=tok, want=lambda s, j: s == 200 and j["share"] == "admins")
    same("now the admin gets them", "GET", "/api/keys", headers=LAN, token=adm, want=lambda s, j: s == 200 and j["keys"] == OWNER_KEYS and j["canChange"] is False and not leaks(j))
    same("a member still never", "GET", "/api/keys", headers=LAN, token=mem, want=lambda s, j: s == 403 and "keys" not in j)
    same("off", "POST", "/api/keys/share", {"share": "off"}, want=lambda s, j: s == 200)
    same("off: not even the owner's phone", "GET", "/api/keys", headers=LAN, token=tok, want=lambda s, j: s == 403 and "keys" not in j and j.get("share") == "off")
    same("off: nor the admin (its copy must go)", "GET", "/api/keys", headers=LAN, token=adm, want=lambda s, j: s == 403 and "keys" not in j)
    same("back to admins", "POST", "/api/keys/share", {"share": "admins"}, want=lambda s, j: s == 200)
    print("== losing the right")
    for name in servers:
        s, j, _ = call(name, "PATCH", "/api/users/" + ids[(name, "Adm")], {"role": "member"}); assert s == 200, (name, s, j)
    same("an admin made a member loses them", "GET", "/api/keys", headers=LAN, token=adm, want=lambda s, j: s == 403 and "keys" not in j)
    for name in servers:
        s, j, _ = call(name, "DELETE", "/api/users/" + ids[(name, "Mem")]); assert s == 200, (name, s, j)
    same("a removed person's device", "GET", "/api/keys", headers=LAN, token=mem, want=lambda s, j: s in (401, 403) and "keys" not in j)
    same("the owner's phone still has them", "GET", "/api/keys", headers=LAN, token=tok, want=lambda s, j: s == 200 and j["keys"] == OWNER_KEYS)
    for name in servers:
        log = (servers[name][2] / "server.log").read_text(errors="replace")
        if "Traceback" in log or "panicked" in log:
            bad += 1; print("  FAIL", name, "server log has a crash:", log[-600:])
        for secret in ("tmdb-secret-1", "fan-secret-2", "os-secret-3", "never-leaves"):
            if secret in log:
                bad += 1; print("  FAIL", name, "server log contains a key:", secret)
finally:
    for p, _, _ in servers.values():
        p.terminate()
print("%d passed, %d failed" % (ok, bad)); sys.exit(1 if bad else 0)
