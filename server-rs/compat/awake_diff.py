"""Differential test for "who is connected" and "stay awake" (/api/presence, /api/awake, /api/awake/settings,
/api/awake/release): the same requests go to the Python server and the Rust server; every answer and the saved
"awake" rule in config.json must match (the clock fields `idle` and `at` are checked loosely).

    NIMBUS_SERVER_BIN=../target/release/nimbus-server python3 awake_diff.py"""
import json, os, shutil, socket, subprocess, sys, time, urllib.request, urllib.parse, urllib.error
import oracle   # the 'py' side: the Python server, or its recorded answers (NIMBUS_ORACLE)
from pathlib import Path
Q = Path(__file__).resolve().parent
W = Q / "env" / "awakediff"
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
    with open(m / "Film (2020).mkv", "wb") as f: f.truncate(3 * GB)      # sparse: 3 GB that take no disk space
    (d / "data").mkdir(parents=True); (d / "config.json").write_text("{}")
    p = port()
    env = dict(os.environ, PORT=str(p), NIMBUS_LIBRARY=str(lib), NIMBUS_DATA_DIR=str(d / "data"), NIMBUS_CONFIG=str(d / "config.json"),
               TMDB_BASE="http://127.0.0.1:1/3", NIMBUS_P2P="0", NIMBUS_NO_WARM="1")
    cmd = [str(Path(BIN).resolve())] if name == "rs" else (oracle.py_cmd(SRV / "server.py", PY) if name == "py" else [PY, str(SRV / "server.py"), "--no-browser"])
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
def clocks(v):
    """idle / at depend on the moment of the request: keep only that they are small whole numbers"""
    if isinstance(v, dict):
        return {k: ("<clock>" if k in ("idle", "at") and isinstance(x, int) and not isinstance(x, bool) and (k == "at" or 0 <= x < 30) else clocks(x)) for k, x in v.items()}
    if isinstance(v, list): return [clocks(x) for x in v]
    return v
def rule(name):
    try: return json.loads((servers[name][2] / "config.json").read_text()).get("awake")
    except Exception: return "unreadable"
def same(label, method, path, body=None, headers=None, token=None, raw=False, want=None):
    global ok, bad
    a, b = call("py", method, path, body, headers, token, raw), call("rs", method, path, body, headers, token, raw)
    a, b = (a[0], clocks(a[1])), (b[0], clocks(b[1]))
    fa, fb = rule("py"), rule("rs")
    good = a == b and fa == fb and (want is None or want(a[0], a[1]))
    if good: ok += 1; print("  PASS", label)
    else:
        bad += 1; print("  FAIL", label, method, path, json.dumps(body))
        print("     python:", json.dumps(a, sort_keys=True)[:900], json.dumps(fa, sort_keys=True))
        print("     rust:  ", json.dumps(b, sort_keys=True)[:900], json.dumps(fb, sort_keys=True))
    return a
try:
    for name in servers:
        for _ in range(150):
            try:
                if call(name, "GET", "/api/status")[0] == 200: break
            except Exception: pass
            time.sleep(0.2)
    print("== stay awake, before accounts")
    same("the rule as shipped", "GET", "/api/awake", want=lambda s, j: s == 200 and j["mode"] == "big" and j["thresholdGb"] == 30 and j["hold"] is False)
    same("another device may not read it", "GET", "/api/awake", headers=LAN, want=lambda s, j: s == 403)
    same("another device may not change it", "POST", "/api/awake/settings", {"mode": "active"}, headers=LAN, want=lambda s, j: s == 403)
    same("another device may not release it", "POST", "/api/awake/release", {}, headers=LAN, want=lambda s, j: s == 403)
    same("unknown mode", "POST", "/api/awake/settings", {"mode": "banana"}, want=lambda s, j: s == 400)
    same("mode of the wrong type", "POST", "/api/awake/settings", {"mode": 3}, want=lambda s, j: s == 400)
    same("limit too big", "POST", "/api/awake/settings", {"thresholdGb": 700}, want=lambda s, j: s == 400)
    same("limit zero", "POST", "/api/awake/settings", {"thresholdGb": 0}, want=lambda s, j: s == 400)
    same("limit as text", "POST", "/api/awake/settings", {"thresholdGb": "20"}, want=lambda s, j: s == 400)
    same("limit true", "POST", "/api/awake/settings", {"thresholdGb": True}, want=lambda s, j: s == 400)
    same("a list instead of settings", "POST", "/api/awake/settings", [1], want=lambda s, j: s == 400)
    same("an oversized body", "POST", "/api/awake/settings", {"mode": "big", "pad": "x" * 5000}, want=lambda s, j: s >= 400)
    same("2 GB limit saved", "POST", "/api/awake/settings", {"mode": "big", "thresholdGb": 2}, want=lambda s, j: s == 200 and j["thresholdGb"] == 2)
    same("a fractional limit", "POST", "/api/awake/settings", {"thresholdGb": 2.7})
    same("back to 2", "POST", "/api/awake/settings", {"thresholdGb": 2})
    same("nothing to hold for yet", "GET", "/api/awake", want=lambda s, j: j["hold"] is False and j["bytesRemaining"] == 0)
    same("a download from another device", "GET", VID, headers=dict(LAN, **{"X-Nimbus-Download": "1", "Range": "bytes=0-1023"}), raw=True, want=lambda s, j: s == 206 and j == 1024)
    same("3 GB over a 2 GB limit holds", "GET", "/api/awake", want=lambda s, j: j["hold"] and j["bytesRemaining"] == 3 * GB and j["line"].startswith("Staying awake: sending 3.0 GB") and j["transfers"] == 1)
    same("let it sleep", "POST", "/api/awake/release", {}, want=lambda s, j: j["hold"] is False and j["released"] is True)
    same("still released", "GET", "/api/awake", want=lambda s, j: j["released"] is True)
    same("30 GB limit: no hold", "POST", "/api/awake/settings", {"thresholdGb": 30}, want=lambda s, j: not j["hold"] and j["released"] is False)
    same("active mode holds for it", "POST", "/api/awake/settings", {"mode": "active"}, want=lambda s, j: j["hold"])
    same("the queue the device reports counts", "GET", VID, headers=dict(LAN, **{"X-Nimbus-Download": "1", "X-Nimbus-Download-Remaining": str(45 * GB), "Range": "bytes=%d-%d" % (GB, GB + 99)}), raw=True, want=lambda s, j: s == 206)
    same("45 GB to go", "GET", "/api/awake", want=lambda s, j: j["bytesRemaining"] == 45 * GB and "45 GB" in j["line"])
    same("a nonsense queue header is ignored", "GET", VID, headers=dict(LAN, **{"X-Nimbus-Download": "1", "X-Nimbus-Download-Remaining": "lots", "Range": "bytes=10-19"}), raw=True)
    same("3 GB minus ten bytes", "GET", "/api/awake", want=lambda s, j: j["bytesRemaining"] == 3 * GB - 10)
    same("never", "POST", "/api/awake/settings", {"mode": "never"}, want=lambda s, j: not j["hold"])
    same("always, sharing off", "POST", "/api/awake/settings", {"mode": "always"}, want=lambda s, j: not j["hold"])
    same("who is connected, before accounts", "GET", "/api/presence", want=lambda s, j: s == 200 and j["connected"] == 0 and j["summary"] == "Not shared with other devices")
    # (a loopback caller with a foreign Host header: Python answers, Rust refuses as it does for every settings route - not compared)

    print("== with accounts: the owner's phone")
    tok = {}
    for name in servers:
        s, j = call(name, "POST", "/api/auth/setup", {"name": "Jordan", "password": "correct horse", "serverName": "QA"})
        s, j = call(name, "POST", "/api/pair/start", {})
        s, j = call(name, "POST", "/api/pair/claim", {"code": j["code"], "deviceName": "Pixel", "platform": "android"}, headers=LAN)
        tok[name] = j["token"]
    for name in servers:
        call(name, "GET", "/api/library", headers=LAN, token=tok, raw=True)      # the phone asks for the library
    same("presence lists the phone", "GET", "/api/presence", want=lambda s, j: s == 200 and j["connected"] == 1 and j["devices"][0]["name"] == "Pixel" and j["devices"][0]["user"] == "Jordan"
         and j["devices"][0]["platform"] == "android" and j["streaming"] == 0 and j["busy"] is False and j["accounts"] is True)
    same("the owner's phone may read it too", "GET", "/api/presence", headers=LAN, token=tok, want=lambda s, j: s == 200)
    same("a signed-out caller may not", "GET", "/api/presence", headers=LAN, want=lambda s, j: s in (401, 403))
    same("the phone may not read the sleep rule", "GET", "/api/awake", headers=LAN, token=tok, want=lambda s, j: s == 403)
    same("...nor change it", "POST", "/api/awake/settings", {"mode": "never"}, headers=LAN, token=tok, want=lambda s, j: s == 403)
    same("the phone plays the film", "GET", VID, headers=dict(LAN, Range="bytes=0-99"), token=tok, raw=True, want=lambda s, j: s == 206)
    same("...and counts as streaming", "GET", "/api/presence", want=lambda s, j: j["streaming"] == 1 and j["busy"] is True and j["devices"][0]["activity"] == "stream")
    same("active mode: one device is watching", "POST", "/api/awake/settings", {"mode": "active"}, want=lambda s, j: s == 200 and j["watching"] == 1)
    same("the phone downloads it", "GET", VID, headers=dict(LAN, **{"X-Nimbus-Download": "1", "Range": "bytes=0-99"}), token=tok, raw=True)
    same("...and counts as downloading", "GET", "/api/presence", want=lambda s, j: j["devices"][0]["activity"] == "download")
    same("the hold names the phone", "GET", "/api/awake", want=lambda s, j: "Pixel" in j["line"])
    for name in servers:
        log = (servers[name][2] / "server.log").read_text(errors="replace")
        if "Traceback" in log or "panicked" in log:
            bad += 1; print("  FAIL", name, "server log has a crash:", log[-600:])
finally:
    for p, _, _ in servers.values():
        p.terminate()
print("%d passed, %d failed" % (ok, bad)); sys.exit(1 if bad else 0)
