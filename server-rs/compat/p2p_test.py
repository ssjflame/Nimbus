"""End-to-end test of zero-setup remote access (iroh):
    NIMBUS_SERVER_BIN=../target/release/nimbus-server NIMBUS_P2P_PROXY=../target/release/nimbus-p2p-proxy python3 p2p_test.py
    NIMBUS_P2P_GATEWAY=../target/release/nimbus-p2p-gateway NIMBUS_P2P_PROXY=… python3 p2p_test.py   # Python server + its helper
Starts the server with an owner account, starts the client proxy against its iroh id, and uses the normal HTTP API
through the tunnel (ping, sign-in gate, a ranged video request). Needs internet (iroh's relay servers)."""
import http.client, json, os, re, subprocess, sys, time
import harness as H
BIN = os.environ.get("NIMBUS_SERVER_BIN", ""); PROXY = os.environ.get("NIMBUS_P2P_PROXY", "")
GW = os.environ.get("NIMBUS_P2P_GATEWAY", "")
if not (BIN or GW) or not PROXY:
    print("set NIMBUS_P2P_PROXY and NIMBUS_SERVER_BIN (Rust) or NIMBUS_P2P_GATEWAY (Python)"); sys.exit(2)
if GW and not BIN:
    os.environ["NIMBUS_P2P_GATEWAY"] = os.path.abspath(GW)
print("server:", "Rust " + BIN if BIN else "Python + " + GW)
SP = 8395
PASS = FAIL = 0
def ok(n, c, x=""):
    global PASS, FAIL
    if c: PASS += 1; print("  PASS", n)
    else: FAIL += 1; print("  FAIL", n, str(x)[:800])
def req(port, method, path, body=None, token=None, headers=None, raw=False):
    h = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
    hd = dict(headers or {})
    data = None
    if body is not None: data = json.dumps(body).encode(); hd["Content-Type"] = "application/json"
    if token: hd["Authorization"] = "Bearer " + token
    h.request(method, path, body=data, headers=hd)
    r = h.getresponse(); b = r.read(); h.close()
    if raw: return r.status, b, dict((k.lower(), v) for k, v in r.getheaders())
    try: return r.status, json.loads(b or b"null"), None
    except ValueError: return r.status, {"_raw": b[:200]}, None
proxy = None
try:
    app, env = H.make_app("p2p", 9395)
    srv = H.start_server(app, env, SP, extra_env={"NIMBUS_P2P": "1"})
    s, j, _ = req(SP, "POST", "/api/auth/setup", {"name": "Jordan", "password": "correct horse", "serverName": "Test server"})
    ok("owner account created", s == 200 and j.get("token"), (s, j))
    token = j.get("token")
    info, end = None, time.time() + 90
    while time.time() < end:
        s, j, _ = req(SP, "GET", "/api/auth/state")
        info = (j.get("server") or {}).get("p2p")
        if info and info.get("id") and info.get("relays"): break
        time.sleep(1)
    ok("server shows its iroh id and relay in /api/auth/state", bool(info and info.get("id")), info)
    print("   server id", info and info.get("id"), "relays", info and info.get("relays"))
    s, j, _ = req(SP, "POST", "/api/pair/start", {}, token=token)
    ok("pairing link carries the id (n=)", s == 200 and ("&n=" + info["id"]) in j.get("qr", ""), j)
    s, j, _ = req(SP, "GET", "/api/p2p/status")
    ok("status for the owner: running", s == 200 and j.get("running") is True and j.get("id") == info["id"], j)
    cmd = [PROXY, info["id"]] + (["--relay", info["relays"][0]] if info.get("relays") else [])
    proxy = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    line = proxy.stdout.readline()
    m = re.search(r"127\.0\.0\.1:(\d+)", line)
    ok("client proxy connected", bool(m), line + (proxy.stdout.read() if proxy.poll() is not None else ""))
    PP = int(m.group(1))
    s, j, _ = req(PP, "GET", "/api/ping")
    s2, j2, _ = req(SP, "GET", "/api/ping")
    ok("ping through the tunnel reaches the same server", s == 200 and j.get("id") and j == j2, (j, j2))
    s, j, _ = req(PP, "GET", "/api/auth/state")
    ok("through the tunnel you are NOT 'this computer'", s == 200 and j.get("local") is False and j.get("signedIn") is False, j)
    s, j, _ = req(PP, "GET", "/api/profiles")
    ok("no token through the tunnel -> 401", s == 401, (s, j))
    s, j, _ = req(PP, "POST", "/api/auth/setup", {"name": "Evil", "password": "correct horse"})
    ok("can't set up / take over through the tunnel", s in (403, 409), (s, j))
    s, j, _ = req(PP, "POST", "/api/p2p/settings", {"enabled": False}, token=token)
    ok("can't switch it off through the tunnel", s == 403, (s, j))
    s, j, _ = req(PP, "POST", "/api/auth/login", {"name": "Jordan", "password": "correct horse", "deviceName": "Phone", "platform": "android"})
    ok("sign in through the tunnel", s == 200 and j.get("token"), (s, j))
    t2 = j.get("token")
    s, j, _ = req(PP, "GET", "/api/profiles", token=t2)
    ok("signed in: API works through the tunnel", s == 200 and "profiles" in j, (s, j))
    s, j, _ = req(PP, "GET", "/api/library", token=t2)
    names = [t.get("title") for t in (j.get("titles") or [])] if s == 200 else []
    ok("library loads through the tunnel, with titles (the phone off-LAN)", s == 200 and any(n and "Test Film" in n for n in names), (s, names[:5]))
    film = H.ENV / "library" / "movies" / "Test Film (2020)" / "Test Film (2020).mkv"
    data = film.read_bytes()
    s, b, hd = req(PP, "GET", "/media/movies/Test%20Film%20(2020)/Test%20Film%20(2020).mkv", token=t2, headers={"Range": "bytes=100-1123"}, raw=True)
    ok("ranged video request through the tunnel -> 206 with the right bytes", s == 206 and b == data[100:1124] and hd.get("content-range", "").startswith("bytes 100-1123/"), (s, len(b), hd))
    big = os.urandom(3_000_000); (film.parent / "big.mkv").write_bytes(big)
    t0 = time.time()
    s, b, hd = req(PP, "GET", "/media/movies/Test%20Film%20(2020)/big.mkv", token=t2, raw=True)
    ok("3 MB file arrives intact through the tunnel", s == 200 and b == big, (s, len(b)))
    print("   3 MB in %.2f s" % (time.time() - t0))
    for i in range(20):                                    # keep-alive + many streams
        s, j, _ = req(PP, "GET", "/api/ping")
        if s != 200: break
    ok("20 more requests in a row", s == 200)
    time.sleep(2)
    s, j, _ = req(SP, "GET", "/api/p2p/status")
    ok("owner sees the connected device and whether it is direct or relayed", s == 200 and len(j.get("clients", [])) == 1 and j["clients"][0]["path"] in ("direct", "relay", "connecting"), j)
    print("   path:", j.get("clients"))
    want = os.environ.get("NIMBUS_P2P_EXPECT", "")           # "relay" when CI blocks the client's UDP, so no direct path can exist
    if want:
        end = time.time() + 20
        while time.time() < end and (j.get("clients") or [{}])[0].get("path") != want:
            time.sleep(1); s, j, _ = req(SP, "GET", "/api/p2p/status")
        ok("the connection is %s (as this run forces)" % want, (j.get("clients") or [{}])[0].get("path") == want, j)
    if BIN:   # the Rust server publishes its pairing codes, so a device elsewhere needs nothing but the code
        s, j, _ = req(SP, "POST", "/api/pair/start", {}, token=token)
        code = (j.get("code") or "").replace(" ", "")
        ok("pairing code: 9 digits, findable from anywhere", s == 200 and re.fullmatch(r"\d{9}", code) and j.get("anywhere") is True, j)
        found, end = {}, time.time() + 60
        while time.time() < end:
            r = subprocess.run([PROXY, "--lookup", code], capture_output=True, text=True, timeout=40)
            try: found = json.loads(r.stdout.strip().splitlines()[-1])
            except Exception: found = {"error": r.stdout + r.stderr}
            if found.get("id"): break
            time.sleep(3)
        ok("the code alone finds the server's iroh id", found.get("id") == info["id"], found)
        s, j, _ = req(PP, "POST", "/api/pair/claim", {"code": code, "deviceName": "Girlfriend's laptop", "platform": "mac"})
        ok("claim the code through the tunnel -> signed in as the code's owner", s == 200 and j.get("token") and (j.get("user") or {}).get("name") == "Jordan", (s, j))
        t3 = j.get("token")
        s, j, _ = req(PP, "GET", "/api/library", token=t3)
        s2, j2, _ = req(SP, "GET", "/api/library", token=token)
        ids = lambda x: sorted(str(t.get("id") or t.get("title")) for t in (x.get("titles") or []))
        ok("that device sees the same library as the owner", s == 200 and ids(j) and ids(j) == ids(j2), (s, ids(j)[:5], ids(j2)[:5]))
        bad = subprocess.run([PROXY, "--lookup", "000000001"], capture_output=True, text=True, timeout=40)
        ok("an unknown code is reported, not guessed", bad.returncode != 0 and "error" in bad.stdout, bad.stdout)
    log = (app / "qa_server.log").read_text()
    ok("no panics in the server log", "panicked" not in log, log[-800:])
    if not BIN:   # Python + helper: the helper must never outlive its server (or it would run beside the Rust core)
        gw_pid = 0
        for f in app.rglob("p2p-status.json"):
            try: gw_pid = int(json.loads(f.read_text()).get("pid") or 0)
            except Exception: pass
        srv.kill(); srv.wait(5)
        gone, end = False, time.time() + 10
        while gw_pid and time.time() < end:
            try: os.kill(gw_pid, 0)
            except OSError: gone = True; break
            time.sleep(0.3)
        ok("helper quits when its server is killed (stdin pipe closes)", gw_pid and gone, gw_pid)
finally:
    if proxy: proxy.kill()
    H.stop_all()
print(f"\n{PASS} passed, {FAIL} failed"); sys.exit(1 if FAIL else 0)
