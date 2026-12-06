"""Remote access over HTTP: modes, the HTTPS listener and its certificate, who may come in from where, the limits
remote peers get. The integration half of the Python server's remote tests; runs against either server:
    python3 remote_tests.py                                              # ../../server (Python)
    NIMBUS_SERVER_BIN=../target/release/nimbus-server python3 remote_tests.py"""
import hashlib, http.client, json, os, socket, ssl, stat, sys, time
import harness as H
PORT, TPORT, TPORT2 = int(os.environ.get("RM_PORT", 8931)), int(os.environ.get("RM_TPORT", 8932)), int(os.environ.get("RM_TPORT2", 8933))
HEADER_TIMEOUT = 20
ok = bad = 0
def check(name, cond, extra=""):
    global ok, bad
    if cond: ok += 1; print("  PASS", name)
    else: bad += 1; print("  FAIL", name, str(extra)[:700])
def req(method, path, body=None, port=PORT, host="127.0.0.1", headers=None, tls_ctx=None, timeout=15):
    c = (http.client.HTTPSConnection(host, port, timeout=timeout, context=tls_ctx) if tls_ctx else http.client.HTTPConnection(host, port, timeout=timeout))
    hd = dict(headers or {})
    data_ = None
    if body is not None:
        data_ = json.dumps(body).encode(); hd["Content-Type"] = "application/json"
    elif method == "POST": data_ = b""
    c.request(method, path, body=data_, headers=hd)
    r = c.getresponse(); raw = r.read(); c.close()
    try: return r.status, json.loads(raw)
    except Exception: return r.status, raw
def port_open(p):
    s = socket.socket(); s.settimeout(1)
    try: s.connect(("127.0.0.1", p)); return True
    except OSError: return False
    finally: s.close()
try:
    app, env = H.make_app("remote", 9931)
    lib = app / "lib"; (lib / "movies").mkdir(parents=True)
    (lib / "movies" / "secret.txt").write_text("x")
    data = app / "data"
    proc = H.start_server(app, env, PORT, library=lib)
    st, j = req("GET", "/api/remote/status")
    check("status: off by default, nothing listening", st == 200 and j["mode"] == "off" and j["listeners"] == [] and j["fingerprint"] == "" and j["urls"] == [], j)
    check("status carries server id/name + router rule", len(j.get("serverId", "")) >= 8 and j.get("name") and j["rule"]["protocol"] == "TCP" and j["rule"]["externalPort"] == 8443, j)
    check("status never carries keys", "key" not in json.dumps(j).lower().replace("keyusage", ""))
    check("HTTPS port closed while off", not port_open(TPORT))
    st, j = req("POST", "/api/remote/settings", {"mode": "bogus"})
    check("bad mode -> 400", st == 400, (st, j))
    for badv in ({"port": 80}, {"port": "x"}, {"port": PORT}, {"publicHost": "http://me.example.org"}, {"publicHost": "a b"},
                 {"publicHost": "me.example.org:8443"}, {"ipLookupUrl": "http://plain.example"}, {"ipLookupUrl": "https://u:p@x.example"}):
        st, j = req("POST", "/api/remote/settings", badv)
        check("rejects %r" % (badv,), st == 400, (st, j))
    st, j = req("POST", "/api/remote/settings", {"mode": "portforward", "port": TPORT, "publicHost": "127.0.0.1"})
    check("portforward on: HTTPS listener up", st == 200 and j["mode"] == "portforward" and j["tls"] is True and {"host": "0.0.0.0", "port": TPORT, "tls": True} in j["listeners"], j)
    fp = j["fingerprint"]
    check("fingerprint is 64 hex", len(fp) == 64 and all(c in "0123456789abcdef" for c in fp), fp)
    check("public URL listed", any(u["kind"] == "public" and u["url"] == "https://127.0.0.1:%d" % TPORT for u in j["urls"]), j["urls"])
    check("authEnforced false while no owner account exists", j["authEnforced"] is False)
    c = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT); c.check_hostname = False; c.verify_mode = ssl.CERT_NONE
    with socket.create_connection(("127.0.0.1", TPORT), timeout=5) as raw:
        with c.wrap_socket(raw) as t:
            der = t.getpeercert(binary_form=True); ver = t.version()
    check("TLS handshake works (%s)" % ver, ver in ("TLSv1.2", "TLSv1.3"))
    check("served certificate matches the advertised fingerprint", hashlib.sha256(der).hexdigest() == fp)
    pem = (data / "tls" / "cert.pem").read_text()
    check("cert.pem on disk is the served certificate (same file the other server would use)", hashlib.sha256(ssl.PEM_cert_to_DER_cert(pem)).hexdigest() == fp)
    pin = ssl.create_default_context(cafile=str(data / "tls" / "cert.pem"))
    st, j2 = req("GET", "/api/status", port=TPORT, host="localhost", tls_ctx=pin)
    check("pinned client (cert as CA, SAN localhost) gets /api/status over HTTPS", st == 200 and "version" in j2, (st, j2))
    try:
        req("GET", "/api/status", port=TPORT, host="localhost", tls_ctx=ssl.create_default_context()); check("unpinned client rejects the self-signed cert", False)
    except ssl.SSLError: check("unpinned client rejects the self-signed cert", True)
    old = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT); old.check_hostname = False; old.verify_mode = ssl.CERT_NONE
    try:
        old.minimum_version = ssl.TLSVersion.TLSv1; old.maximum_version = ssl.TLSVersion.TLSv1_1
        with socket.create_connection(("127.0.0.1", TPORT), timeout=5) as raw:
            old.wrap_socket(raw).close()
        check("TLS 1.0/1.1 refused", False)
    except (ssl.SSLError, OSError, ValueError): check("TLS 1.0/1.1 refused", True)
    km = stat.S_IMODE(os.stat(data / "tls" / "key.pem").st_mode)
    check("private key is 0600", km == 0o600, oct(km))
    check("no temp/cnf files left in tls/", sorted(os.listdir(data / "tls")) == ["cert.pem", "key.pem"], os.listdir(data / "tls"))
    try:
        s = socket.create_connection(("127.0.0.1", TPORT), timeout=5); s.sendall(b"GET /api/status HTTP/1.1\r\nHost: x\r\n\r\n"); s.settimeout(12); got = s.recv(200); s.close()
        check("plain HTTP on the HTTPS port gets nothing useful", b"200" not in got, got)
    except OSError: check("plain HTTP on the HTTPS port gets nothing useful", True)
    silent = [socket.create_connection(("127.0.0.1", TPORT), timeout=5) for _ in range(5)]
    t0 = time.time(); st, _ = req("GET", "/api/status", port=TPORT, host="localhost", tls_ctx=pin)
    check("silent connections don't block new HTTPS clients", st == 200 and time.time() - t0 < 3, time.time() - t0)
    for s in silent: s.close()
    blob = os.urandom(300_000); (lib / "movies" / "Clip (2020).mp4").write_bytes(blob)
    cc = http.client.HTTPSConnection("localhost", TPORT, timeout=10, context=pin)
    cc.request("GET", "/media/movies/Clip%20(2020).mp4", headers={"Range": "bytes=1000-200999"}); r = cc.getresponse(); got = r.read(); cc.close()
    check("ranged file over HTTPS is byte-exact", r.status == 206 and got == blob[1000:201000], (r.status, len(got)))
    cc = http.client.HTTPSConnection("localhost", TPORT, timeout=10, context=pin)
    n_ok = 0
    for _ in range(3):
        cc.request("GET", "/api/ping"); r = cc.getresponse(); n_ok += (r.status == 200 and b"id" in r.read())
    cc.close()
    check("several requests on one HTTPS connection (keep-alive)", n_ok == 3, n_ok)
    st, j = req("POST", "/api/remote/test")
    check("reachability self-test succeeds against own listener", st == 200 and j["ok"] is True, j)
    st, j = req("POST", "/api/remote/cert", {"regenerate": True})
    check("regenerate: new fingerprint, listener back", st == 200 and len(j["fingerprint"]) == 64 and j["fingerprint"] != fp and len(j["listeners"]) >= 1, j)
    time.sleep(0.3)
    with socket.create_connection(("127.0.0.1", TPORT), timeout=5) as raw:
        with c.wrap_socket(raw) as t: der2 = t.getpeercert(binary_form=True)
    check("listener serves the regenerated certificate", hashlib.sha256(der2).hexdigest() == j["fingerprint"])
    st, j = req("POST", "/api/remote/cert", {})
    check("cert without regenerate keeps the fingerprint", st == 200 and hashlib.sha256(der2).hexdigest() == j["fingerprint"])
    st, j = req("POST", "/api/remote/settings", {"port": TPORT2})
    time.sleep(0.8)
    check("port change: new port up, old port closed", st == 200 and port_open(TPORT2) and not port_open(TPORT), j.get("listeners"))
    st, j = req("POST", "/api/remote/settings", {"port": PORT})
    check("can't put HTTPS on the main port", st == 400)
    st, j = req("POST", "/api/remote/publicip")
    check("public IP lookup refuses until a service is configured", st == 400, (st, j))
    lip = req("GET", "/api/remote/status")[1].get("lanIp") or ""   # the server's own idea of its home-network address
    if lip:
        s = socket.create_connection((lip, TPORT2), timeout=5)
        with c.wrap_socket(s) as t:
            t.sendall(b"GET /api/status HTTP/1.1\r\nHost: x\r\n"); t.settimeout(HEADER_TIMEOUT + 8); t0 = time.time()
            try: got = t.recv(100)
            except (socket.timeout, OSError): got = b"TIMEOUT"
        check("slow headers from a non-local peer are cut off (~%ds)" % HEADER_TIMEOUT, got != b"TIMEOUT" and HEADER_TIMEOUT - 3 < time.time() - t0 < HEADER_TIMEOUT + 6, (got, time.time() - t0))
        st, j = req("GET", "/api/remote/status", port=TPORT2, host=lip, tls_ctx=c)
        check("LAN peer can't read remote settings (host only)", st == 403, (st, j))
        st, j = req("POST", "/api/remote/settings", {"mode": "off"}, port=TPORT2, host=lip, tls_ctx=c)
        check("LAN peer can't change remote settings", st == 403, (st, j))
        st, j = req("GET", "/api/status", port=TPORT2, host=lip, tls_ctx=c)
        check("LAN peer is served over HTTPS", st == 200)
    else:
        print("  SKIP LAN-peer checks (no non-loopback address here)")
    for pth in ("/..%2f..%2fserver.py", "/%2e%2e/server.py", "/static/../server.py", "/../config.json"):
        st, body_ = req("GET", pth)
        check("static traversal %s -> app page, not the file" % pth, st == 200 and isinstance(body_, bytes) and b"<!doctype html" in body_[:200].lower() and b"def main" not in body_ and b"tmdb_api_key" not in body_, (st, body_[:60] if isinstance(body_, bytes) else body_))
    for pth in ("/media/../../../../etc/passwd", "/media/%2e%2e/%2e%2e/%2e%2e/etc/passwd", "/media/movies/../../config.json", "/subs/../../../etc/passwd"):
        st, body_ = req("GET", pth)
        check("library traversal %s refused" % pth, st in (400, 404) and b"root:" not in (body_ if isinstance(body_, bytes) else b""), (st,))
    st, body_ = req("GET", "/media/movies/")
    check("no directory listing", st in (400, 404), st)
    st, j = req("GET", "/api/status")
    check("loopback /api/status still fine", st == 200)
    st, j = req("POST", "/api/auth/setup", {"name": "owner", "password": "correct horse battery 9", "serverName": "QA box"})
    check("owner account created locally", st == 200 and j.get("token"), (st, j))
    st, j = req("GET", "/api/remote/status")
    check("authEnforced true once an owner exists", st == 200 and j["authEnforced"] is True and j["name"] == "QA box", j)
    st, j3 = req("GET", "/api/auth/state")
    check("auth state carries the HTTPS fingerprint for pairing", (j3.get("server") or {}).get("fingerprint") == j["fingerprint"] and len(j["fingerprint"]) == 64, j3)
    kinds = [u["kind"] for u in (j3.get("server") or {}).get("urls", [])]
    check("auth state lists the addresses to try, home network before the internet", "public" in kinds and kinds == sorted(kinds, key=["lan", "public", "tailscale"].index), j3.get("server"))
    st, p = req("POST", "/api/pair/start", {})
    link = p.get("qr") or p.get("link") or ""
    check("pairing link carries the https address and the fingerprint", st == 200 and "https://" in link and ("f=" + j["fingerprint"]) in link, p)
    st, svg = req("GET", "/api/pair/qr.svg?code=" + (p.get("code", "").replace(" ", "")))
    check("the pairing QR still fits with several addresses + fingerprint", st == 200 and isinstance(svg, bytes) and b"<svg" in svg[:300], (st, str(svg)[:100]))
    if lip:
        st, j = req("GET", "/api/library", port=TPORT2, host=lip, tls_ctx=c)
        check("non-local peer without a token must sign in (401)", st == 401, (st, j))
        st, j = req("GET", "/media/movies/secret.txt", port=TPORT2, host=lip, tls_ctx=c)
        check("non-local peer can't fetch library files without a token", st == 401, (st,))
        cc = http.client.HTTPSConnection(lip, TPORT2, timeout=10, context=c)
        cc.request("POST", "/api/auth/login", body=json.dumps({"name": "owner", "password": "correct horse battery 9", "deviceName": "Phone", "platform": "android"}), headers={"Content-Type": "application/json"})
        r = cc.getresponse(); r.read(); ck = r.getheader("Set-Cookie") or ""; cc.close()
        check("sign-in over HTTPS sets a Secure cookie", r.status == 200 and "Secure" in ck, (r.status, ck))
        # the Windows/Linux app's pinned-TLS proxy addresses the server as 127.0.0.1:<port> from the visitor's own
        # computer; that cookie lives on an http://127.0.0.1 origin there, which would refuse a Secure one
        cc = http.client.HTTPSConnection(lip, TPORT2, timeout=10, context=c)
        cc.request("POST", "/api/auth/login", body=json.dumps({"name": "owner", "password": "correct horse battery 9", "deviceName": "Desktop", "platform": "linux"}), headers={"Content-Type": "application/json", "Host": "127.0.0.1:48321"})
        r = cc.getresponse(); r.read(); ck = r.getheader("Set-Cookie") or ""; cc.close()
        check("sign-in through a local pinned proxy (Host 127.0.0.1) sets a cookie without Secure", r.status == 200 and ck and "Secure" not in ck, (r.status, ck))
    st, j = req("POST", "/api/remote/settings", {"mode": "off"})
    time.sleep(0.8)
    check("off: listeners closed", st == 200 and j["listeners"] == [] and not port_open(TPORT2), j)
    cfgj = json.loads((app / "config.json").read_text())
    check("settings saved in config.json, nothing secret", cfgj["remote"]["mode"] == "off" and "key" not in json.dumps(cfgj["remote"]).lower())
    # home network: HTTPS is on too unless switched off, and apps are told the https address first
    st, j = req("POST", "/api/remote/settings", {"lan": True})
    time.sleep(0.8)
    tl = [l for l in j.get("listeners", []) if l["tls"]]
    check("home network on: HTTPS listens as well", st == 200 and j["tls"] is True and len(tl) == 1 and port_open(tl[0]["port"]), j)
    if lip:
        st, a = req("GET", "/api/auth/state")
        us = (a.get("server") or {}).get("urls", [])
        check("home network: apps get the https address before the plain one", [(u["kind"], u["tls"]) for u in us[:2]] == [("lan", True), ("lan", False)] and (a.get("server") or {}).get("fingerprint") == j["fingerprint"], a.get("server"))
        st, p = req("POST", "/api/pair/start", {})
        link = p.get("qr") or p.get("link") or ""
        check("home network: the pairing link starts with the https address and carries the fingerprint", "u=https://" in link.replace("%3A", ":").replace("%2F", "/") and ("f=" + j["fingerprint"]) in link, link)
    st, j = req("POST", "/api/remote/settings", {"tls": False})
    time.sleep(0.8)
    check("home network with HTTPS switched off: plain only", st == 200 and j["tls"] is False and not any(l["tls"] for l in j["listeners"]) and not any(u["tls"] for u in j["urls"]), j)
    req("POST", "/api/remote/settings", {"lan": False, "tls": True})
    req("POST", "/api/remote/settings", {"mode": "portforward", "port": TPORT})
    H.stop_all()
    for _ in range(50):                      # the old process may need a moment to let go of its ports
        if not port_open(PORT) and not port_open(TPORT): break
        time.sleep(0.2)
    H.start_server(app, env, PORT, library=lib)
    for _ in range(100):
        if port_open(TPORT): break
        time.sleep(0.2)
    st, j = req("GET", "/api/remote/status")
    check("after restart: HTTPS listener comes back with the same certificate", port_open(TPORT) and j["fingerprint"] == hashlib.sha256(der2).hexdigest(), j)
    # a config written by an older version: "tls": false saved with any remote setting, never chosen on purpose
    H.stop_all()
    for _ in range(50):
        if not port_open(PORT) and not port_open(TPORT): break
        time.sleep(0.2)
    cfgj = json.loads((app / "config.json").read_text())
    cfgj["remote"] = {"mode": "off", "lan": True, "tls": False, "port": TPORT, "publicHost": "", "autoMap": True}
    (app / "config.json").write_text(json.dumps(cfgj))
    H.start_server(app, env, PORT, library=lib)
    for _ in range(100):
        if port_open(TPORT): break
        time.sleep(0.2)
    st, j = req("GET", "/api/remote/status")
    check("legacy tls:false (not chosen): home-network HTTPS still comes up", st == 200 and j["tls"] is True and port_open(TPORT) and any(l["tls"] for l in j["listeners"]), j)
    if lip:
        st, a = req("GET", "/api/auth/state")
        us = (a.get("server") or {}).get("urls", [])
        check("legacy config: apps are told the https address", any(u["tls"] for u in us), us)
    logtxt = (app / "qa_server.log").read_text(errors="replace")
    check("no tracebacks / panics in the server log", "Traceback" not in logtxt and "panicked" not in logtxt, logtxt[-800:])
finally:
    H.stop_all()
print("\n%d passed, %d failed" % (ok, bad))
sys.exit(1 if bad else 0)
