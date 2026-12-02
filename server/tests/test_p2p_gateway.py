"""Zero-setup remote access on the Python server, with a stand-in for the iroh helper (fake_p2p_gateway.py):
the helper starts by itself once an owner exists, its id reaches /api/auth/state and the pairing link, and requests
that come through it are treated as internet visitors (sign-in required, never "this computer", no setup / settings).
The real helper is tested end to end in server-rs/compat/suites/p2p_python.sh.  Run: python3 test_p2p_gateway.py"""
import http.client, json, os, shutil, socket, subprocess, sys, tempfile, time
HERE = os.path.dirname(os.path.abspath(__file__))
SRV = os.environ.get("NIMBUS_SERVER_DIR", os.path.dirname(HERE))
PY = os.environ.get("QA_PY", sys.executable)
def _free_port():
    import socket
    with socket.socket() as so:
        so.bind(("127.0.0.1", 0))
        return so.getsockname()[1]


PORT = int(os.environ.get("QA_PORT") or _free_port())   # a fixed port collided with test_catalog_tv
ok = bad = 0
def check(name, cond, extra=""):
    global ok, bad
    if cond: ok += 1; print("  PASS", name)
    else: bad += 1; print("  FAIL", name, str(extra)[:600])
def req(method, path, body=None, token=None, port=PORT, headers=None, raw=False):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
    hd = dict(headers or {})
    if token: hd["Authorization"] = "Bearer " + token
    data = None
    if body is not None: data = json.dumps(body).encode(); hd["Content-Type"] = "application/json"
    c.request(method, path, body=data, headers=hd); r = c.getresponse(); b = r.read(); c.close()
    if raw: return r.status, b, dict((k.lower(), v) for k, v in r.getheaders())
    try: return r.status, json.loads(b or b"null")
    except ValueError: return r.status, b
def wait(fn, secs=40):
    end = time.time() + secs
    while time.time() < end:
        v = fn()
        if v: return v
        time.sleep(0.4)
    return fn()
tmp = tempfile.mkdtemp(prefix="qa-p2p-"); data, lib = tmp + "/data", tmp + "/lib"
film_dir = os.path.join(lib, "movies", "Test Film (2020)"); os.makedirs(film_dir); os.makedirs(data)
film = os.urandom(200_000)
with open(os.path.join(film_dir, "Test Film (2020).mkv"), "wb") as f: f.write(film)
gwbin = os.path.join(tmp, "nimbus-p2p-gateway")
with open(gwbin, "w") as f:   # run the stand-in with the interpreter under test
    f.write("#!/bin/sh\nexec %s %s \"$@\"\n" % (PY, os.path.join(HERE, "fake_p2p_gateway.py")))
os.chmod(gwbin, 0o755)
env = dict(os.environ, PORT=str(PORT), NIMBUS_DATA_DIR=data, NIMBUS_LIBRARY=lib, TMDB_BASE="http://127.0.0.1:9/3",
           NIMBUS_P2P_GATEWAY=gwbin)
env.pop("NIMBUS_P2P", None)
log = open(tmp + "/server.log", "w")
proc = subprocess.Popen([PY, "server.py", "--no-browser"], cwd=SRV, env=env, stdout=log, stderr=subprocess.STDOUT)
def gwinfo():
    try:
        with open(os.path.join(data, "fakegw.json")) as f: return json.load(f)
    except (OSError, ValueError): return None
def alive(pid):
    try: os.kill(pid, 0); return True
    except OSError: return False
try:
    for _ in range(150):
        try:
            if req("GET", "/api/status")[0] == 200: break
        except OSError: time.sleep(0.2)
    print("== before an owner exists")
    st, j = req("GET", "/api/p2p/status")
    check("status: enabled by default, not running yet", st == 200 and j["enabled"] is True and j["running"] is False and j["available"] is True, j)
    st, a = req("GET", "/api/auth/state")
    check("no p2p id published without an owner", st == 200 and "p2p" not in a["server"], a)
    time.sleep(1.5)
    check("helper not started without an owner", gwinfo() is None)

    print("== owner created -> helper starts by itself")
    st, j = req("POST", "/api/auth/setup", {"name": "Jordan", "password": "correct horse battery"})
    check("owner created", st == 200 and j.get("token"), (st, j))
    owner = j.get("token")
    info = wait(lambda: req("GET", "/api/auth/state")[1]["server"].get("p2p"))
    check("auth state publishes {id, relays, alpn}", info and info.get("id") == "f" * 52 and info.get("relays") and info.get("alpn") == "nimbus/http/1", info)
    g = gwinfo()
    check("helper got the gateway listener, data dir and our pid", g and g["port"] > 0, g)
    st, j = req("POST", "/api/pair/start", {}, token=owner)
    check("pairing link carries n=<id>", st == 200 and ("&n=" + "f" * 52) in j.get("qr", ""), j)
    check("pairing link still fits the QR code", st == 200 and len(j.get("qr", "")) <= 331, len(j.get("qr", "")))
    st, j = req("GET", "/api/p2p/status", token=owner)
    check("owner status: running with the id", st == 200 and j["running"] is True and j["id"] == "f" * 52, j)

    print("== through the tunnel")
    TP = g["listen"]
    st, j = req("GET", "/api/ping", port=TP); st2, j2 = req("GET", "/api/ping")
    check("ping through the tunnel reaches this server", st == 200 and j == j2, (j, j2))
    st, j = req("GET", "/api/auth/state", port=TP)
    check("NOT 'this computer' through the tunnel", st == 200 and j["local"] is False and j["signedIn"] is False, j)
    st, j = req("GET", "/api/profiles", port=TP)
    check("no token -> 401", st == 401, (st, j))
    st, j = req("POST", "/api/auth/setup", {"name": "Evil", "password": "correct horse battery"}, port=TP)
    check("can't set up / take over", st in (403, 409), (st, j))
    st, j = req("POST", "/api/p2p/settings", {"enabled": False}, token=owner, port=TP)
    check("can't switch it off through the tunnel, even as the owner", st == 403, (st, j))
    st, j = req("POST", "/api/remote/settings", {"mode": "portforward"}, token=owner, port=TP)
    check("can't change remote access through the tunnel", st == 403, (st, j))
    st, j = req("GET", "/api/profiles", port=TP, headers={"X-Forwarded-For": "127.0.0.1", "Host": "127.0.0.1:%d" % PORT})
    check("spoofed loopback headers don't help", st == 401, (st, j))
    st, j = req("POST", "/api/auth/login", {"name": "Jordan", "password": "correct horse battery", "deviceName": "Phone", "platform": "android"}, port=TP)
    check("sign in through the tunnel", st == 200 and j.get("token"), (st, j))
    t2 = j.get("token")
    st, j = req("GET", "/api/profiles", token=t2, port=TP)
    check("signed in: API works", st == 200 and "profiles" in j, (st, j))
    st, a = req("GET", "/api/auth/state", token=t2, port=TP)
    check("signed-in device learns the p2p id through the tunnel too", a["server"].get("p2p", {}).get("id") == "f" * 52, a)
    st, b, hd = req("GET", "/media/movies/Test%20Film%20(2020)/Test%20Film%20(2020).mkv", token=t2, port=TP,
                    headers={"Range": "bytes=100-1123"}, raw=True)
    check("ranged video request -> 206 with the right bytes", st == 206 and b == film[100:1124], (st, len(b), hd))
    j = wait(lambda: (lambda r: r if r["clients"] else None)(req("GET", "/api/p2p/status", token=owner)[1]), 10)
    check("owner sees the device and its path", j and j["clients"][0]["path"] == "relay", j)

    print("== only the helper may use the gateway listener")
    s = socket.create_connection(("127.0.0.1", g["port"]), timeout=15)
    s.sendall(b"GET /api/ping HTTP/1.1\r\nHost: x\r\n\r\n")
    try: r = s.recv(100)
    except OSError: r = b""
    s.close()
    check("a connection without the preface is dropped", r == b"", r)
    s = socket.create_connection(("127.0.0.1", PORT), timeout=15)
    s.sendall(b"NIMBUS-P2P dev9\r\nGET /api/auth/state HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
    try: r = s.recv(400)
    except OSError: r = b""
    s.close()
    check("the preface means nothing on the normal port", b"200" not in r.split(b"\r\n")[0], r[:80])

    print("== settings")
    st, j = req("POST", "/api/remote/settings", {"lan": False}, token=owner)
    st, j = req("POST", "/api/p2p/settings", {"relays": ["ftp://x"]}, token=owner)
    check("bad relay address refused", st == 400, (st, j))
    pid = g["pid"]
    st, j = req("POST", "/api/p2p/settings", {"enabled": False}, token=owner)
    check("switched off from this computer", st == 200 and j["enabled"] is False and j["running"] is False, j)
    check("helper stopped", wait(lambda: not alive(pid), 10))
    st, a = req("GET", "/api/auth/state")
    check("id no longer published", "p2p" not in a["server"], a["server"])
    req("POST", "/api/remote/settings", {"lan": True}, token=owner)
    cfg = json.load(open(os.path.join(data, "config.json")))
    check("remote access card keeps the p2p switch", cfg.get("remote", {}).get("p2p") is False, cfg.get("remote"))
    os.remove(os.path.join(data, "fakegw.json"))
    st, j = req("POST", "/api/p2p/settings", {"enabled": True, "relays": ["https://relay.example.org"]}, token=owner)
    g = wait(gwinfo, 10)
    check("on again, with your own relay", st == 200 and g and g["relays"] == ["https://relay.example.org"], (j, g))

    print("== helper exits with the server")
    pid = g["pid"]
    proc.terminate(); proc.wait(10)
    check("helper quits when the server quits", wait(lambda: not alive(pid), 10))
finally:
    if proc.poll() is None: proc.kill()
    log.close()
    if bad:
        print(open(tmp + "/server.log").read()[-3000:])
    shutil.rmtree(tmp, ignore_errors=True)
print("\n%d passed, %d failed" % (ok, bad)); sys.exit(1 if bad else 0)
