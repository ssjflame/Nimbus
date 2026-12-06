"""Remote access tests. Run: python3 test_remote.py   (server runs on Python 3.9; free ports picked at start, override with RM_PORT/RM_TPORT/RM_TPORT2)"""
import hashlib, http.client, json, os, shutil, socket, ssl, stat, subprocess, sys, tempfile, time, urllib.request
SRV = os.environ.get("NIMBUS_SERVER_DIR", os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
P39 = os.environ.get("QA_PY", sys.executable)
def _free_port():
    import socket as _s
    with _s.socket() as s:
        s.bind(("127.0.0.1", 0)); return s.getsockname()[1]
PORT, TPORT, TPORT2 = (int(os.environ.get(k) or _free_port()) for k in ("RM_PORT", "RM_TPORT", "RM_TPORT2"))
ok = bad = 0
def check(name, cond, extra=""):
    global ok, bad
    if cond: ok += 1; print("  PASS", name)
    else: bad += 1; print("  FAIL", name, extra)

# ---------------- unit: classify + gate (in-process, fake handlers)
sys.path.insert(0, SRV)
import remote
print("== unit")
for ip, want in [("127.0.0.1", "loopback"), ("::1", "loopback"), ("::ffff:127.0.0.1", "loopback"), ("192.168.1.20", "private"),
                 ("10.0.0.5", "private"), ("172.16.9.9", "private"), ("169.254.3.3", "private"), ("fe80::1", "private"),
                 ("100.101.102.103", "tailscale"), ("fd7a:115c:a1e0::1", "tailscale"), ("8.8.8.8", "public"),
                 ("203.0.113.9", "private"), ("2001:4860:4860::8888", "public"), ("::ffff:8.8.4.4", "public"), ("junk", "public"),
                 ("100.63.255.255", "public"), ("172.32.0.1", "public")]:
    check("classify %s -> %s" % (ip, want), remote.classify(ip) == want, remote.classify(ip))
class FakeConn:
    def settimeout(self, t): self.t = t
class FakeTLS(FakeConn): pass
remote.is_tls = lambda h: isinstance(h.connection, FakeTLS)
class H:
    def __init__(self, ip, tls=False, headers=None):
        self.client_address = (ip, 5555); self.connection = FakeTLS() if tls else FakeConn(); self.headers = headers or {}
cfg = {}
remote._ctx.clear()
remote.init({"data_dir": tempfile.mkdtemp(), "load_config": lambda: json.loads(json.dumps(cfg)), "save_config": lambda c: (cfg.clear(), cfg.update(c)), "port": 8080})
check("off: loopback allowed", remote.gate(H("127.0.0.1")) is None)
check("off: LAN allowed", remote.gate(H("192.168.1.5")) is None)
check("off: tailscale allowed", remote.gate(H("100.100.1.1")) is None)
d = remote.gate(H("8.8.8.8"))
check("off: public refused 403", d and d[0] == 403, d)
check("off: public over TLS still refused", (remote.gate(H("8.8.8.8", tls=True)) or [0])[0] == 403)
cfg["remote"] = {"mode": "tailscale"}
check("tailscale mode: public refused", (remote.gate(H("8.8.8.8", tls=True)) or [0])[0] == 403)
cfg["remote"] = {"mode": "portforward", "port": 8443}
check("portforward: settings force tls", remote.settings()["tls"] is True)
d = remote.gate(H("8.8.8.8"))
check("portforward: public plain HTTP refused", d and d[0] == 403 and "https" in d[1], d)
d = remote.gate(H("8.8.8.8", tls=True))
check("portforward + TLS but no accounts: refused", d and d[0] == 403 and "accounts" in d[1], d)
remote.set_auth_check(lambda: True)
check("portforward + TLS + accounts: allowed", remote.gate(H("8.8.8.8", tls=True)) is None)
check("portforward + accounts: plain still refused", (remote.gate(H("8.8.8.8")) or [0])[0] == 403)
check("public body over cap -> 413", (remote.gate(H("8.8.8.8", tls=True, headers={"Content-Length": str(9 * 1024 * 1024)})) or [0])[0] == 413)
check("public bad Content-Length -> 400", (remote.gate(H("8.8.8.8", tls=True, headers={"Content-Length": "abc"})) or [0])[0] == 400)
check("public negative Content-Length -> 413/400", (remote.gate(H("8.8.8.8", tls=True, headers={"Content-Length": "-5"})) or [0])[0] in (400, 413))
check("public chunked body -> 400", (remote.gate(H("8.8.8.8", tls=True, headers={"Transfer-Encoding": "chunked"})) or [0])[0] == 400)
h = H("8.8.8.8", tls=True); remote.gate(h)
check("public peer gets an I/O timeout", getattr(h.connection, "t", None) == remote.REMOTE_IO_TIMEOUT)
h = H("127.0.0.1"); remote.pre_request(h); remote.gate(h)
check("loopback never gets a timeout", not hasattr(h.connection, "t"))
# home-network HTTPS is on by default, so tokens and pairing codes never cross Wi-Fi in the clear
cfg["remote"] = {"mode": "off", "lan": True}
_lip = remote.lan_ip; remote.lan_ip = lambda: "192.168.1.10"
check("lan: HTTPS on unless switched off", remote.settings()["tls"] is True and ("0.0.0.0", 8443, True) in remote._wanted(), remote._wanted())
cfg["remote"] = {"mode": "off", "lan": True, "tls": False}
check("lan: an old saved tls:false (not chosen) keeps HTTPS on", remote.settings()["tls"] is True, remote._wanted())
cfg["remote"] = {"mode": "off", "lan": True, "tls": False, "tlsChosen": True}
check("lan: tls:false chosen on purpose turns HTTPS off", remote.settings()["tls"] is False and not any(k[2] for k in remote._wanted()), remote._wanted())
cfg["remote"] = {"mode": "off"}
check("this computer only: no HTTPS listener", not any(k[2] for k in remote._wanted()), remote._wanted())
remote._ctx["bound_host"] = "0.0.0.0"
check("--lan: HTTPS listener wanted too", ("0.0.0.0", 8443, True) in remote._wanted(), remote._wanted())
remote._tls_shift[0] = 2
check("busy port: home-network HTTPS moves up", ("0.0.0.0", 8445, True) in remote._wanted(), remote._wanted())
cfg["remote"] = {"mode": "portforward", "port": 8443}
check("port-forward mode never moves (the router rule names the port)", ("0.0.0.0", 8443, True) in remote._wanted(), remote._wanted())
remote._tls_shift[0] = 0; remote._ctx.pop("bound_host", None)
_bu = remote.base_urls
remote.base_urls = lambda: [{"kind": "lan", "url": "http://192.168.1.10:8080", "tls": False}, {"kind": "tailscale", "url": "http://100.64.0.1:8080", "tls": False},
                            {"kind": "lan", "url": "https://192.168.1.10:8443", "tls": True}, {"kind": "public", "url": "https://203.0.114.7:8443", "tls": True}]
check("apps are told https first on the home network", [u["url"][:5] + u["kind"] for u in remote.candidates()] == ["httpslan", "http:lan", "httpspublic", "http:tailscale"], remote.candidates())
check("pairing QR lists the https address first", remote.urls()[0] == "https://192.168.1.10:8443", remote.urls())
remote.base_urls = _bu; remote.lan_ip = _lip
h = H("192.168.1.9"); remote.pre_request(h)
check("LAN peer gets a header deadline", getattr(h.connection, "t", None) == remote.HEADER_TIMEOUT)
remote.set_auth_check(lambda: 1 / 0)
check("auth check that throws counts as not enforced", (remote.gate(H("8.8.8.8", tls=True)) or [0])[0] == 403)
remote.set_auth_check(None)
for badv in ({"mode": "wide-open"}, {"port": 80}, {"port": "x"}, {"port": 8080}, {"publicHost": "http://me.example.org"}, {"publicHost": "a b"},
             {"publicHost": "me.example.org:8443"}, {"ipLookupUrl": "http://plain.example"}, {"ipLookupUrl": "https://u:p@x.example"}, "nope"):
    try: remote.set_settings(badv); check("rejects %r" % (badv,), False)
    except ValueError: check("rejects %r" % (badv,), True)
check("clean host keeps names/IPs", remote._clean_host("Home.Example.org.") == "home.example.org" and remote._clean_host("203.0.113.7") == "203.0.113.7")
try: remote.lookup_public_ip(); check("public IP lookup is off until configured", False)
except ValueError: check("public IP lookup is off until configured", True)

# ---------------- integration: real server
print("== server")
tmp = tempfile.mkdtemp(prefix="qa-remote-")
data, lib = os.path.join(tmp, "data"), os.path.join(tmp, "lib")
os.makedirs(lib + "/movies"); os.makedirs(data)
open(os.path.join(lib, "movies", "secret.txt"), "w").write("x")
env = dict(os.environ, PORT=str(PORT), NIMBUS_DATA_DIR=data, NIMBUS_LIBRARY=lib, TMDB_BASE="http://127.0.0.1:9/3")
log = open(os.path.join(tmp, "server.log"), "w")
proc = subprocess.Popen([P39, "server.py", "--no-browser"], cwd=SRV, env=env, stdout=log, stderr=subprocess.STDOUT)
def req(method, path, body=None, port=PORT, host="127.0.0.1", headers=None, tls_ctx=None, timeout=15):
    c = (http.client.HTTPSConnection(host, port, timeout=timeout, context=tls_ctx) if tls_ctx else http.client.HTTPConnection(host, port, timeout=timeout))
    hd = dict(headers or {})
    data_ = None
    if body is not None:
        data_ = json.dumps(body).encode(); hd["Content-Type"] = "application/json"
    c.request(method, path, body=data_, headers=hd)
    r = c.getresponse(); raw = r.read(); c.close()
    try: return r.status, json.loads(raw)
    except Exception: return r.status, raw
try:
    for _ in range(100):
        try:
            if req("GET", "/api/status")[0] == 200: break
        except OSError: time.sleep(0.2)
    st, j = req("GET", "/api/remote/status")
    check("status: off by default, nothing listening", st == 200 and j["mode"] == "off" and j["listeners"] == [] and j["fingerprint"] == "" and j["urls"] == [], j)
    check("status carries server id/name + router rule", len(j.get("serverId", "")) >= 8 and j.get("name") and j["rule"]["protocol"] == "TCP" and j["rule"]["externalPort"] == 8443)
    check("status never carries keys", "key" not in json.dumps(j).lower().replace("keyusage", ""))
    def port_open(p):
        s = socket.socket(); s.settimeout(1)
        try: s.connect(("127.0.0.1", p)); return True
        except OSError: return False
        finally: s.close()
    check("HTTPS port closed while off", not port_open(TPORT))
    st, j = req("POST", "/api/remote/settings", {"mode": "bogus"})
    check("bad mode -> 400", st == 400, (st, j))
    st, j = req("POST", "/api/remote/settings", {"mode": "portforward", "port": TPORT, "publicHost": "127.0.0.1"})
    check("portforward on: HTTPS listener up", st == 200 and j["mode"] == "portforward" and j["tls"] is True and {"host": "0.0.0.0", "port": TPORT, "tls": True} in j["listeners"], j)
    fp = j["fingerprint"]
    check("fingerprint is 64 hex", len(fp) == 64 and all(c in "0123456789abcdef" for c in fp), fp)
    check("public URL listed", any(u["kind"] == "public" and u["url"] == "https://127.0.0.1:%d" % TPORT for u in j["urls"]), j["urls"])
    check("authEnforced false while no owner account exists", j["authEnforced"] is False)
    # handshake + fingerprint
    c = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT); c.check_hostname = False; c.verify_mode = ssl.CERT_NONE
    with socket.create_connection(("127.0.0.1", TPORT), timeout=5) as raw:
        with c.wrap_socket(raw) as t:
            der = t.getpeercert(binary_form=True); ver = t.version()
    check("TLS handshake works (%s)" % ver, ver in ("TLSv1.2", "TLSv1.3"))
    check("served certificate matches the advertised fingerprint", hashlib.sha256(der).hexdigest() == fp)
    pin = ssl.create_default_context(cafile=os.path.join(data, "tls", "cert.pem"))
    if "LibreSSL" in ssl.OPENSSL_VERSION:
        # LibreSSL (the Mac's own Python) won't take a non-CA self-signed certificate as a trust anchor. The apps pin
        # by fingerprint (checked just above), so on LibreSSL the test client does the same.
        pin = c
    st, j2 = req("GET", "/api/status", port=TPORT, host="localhost", tls_ctx=pin)
    check("pinned client (cert as CA, SAN localhost) gets /api/status over HTTPS", st == 200 and "version" in j2, (st, j2))
    try:
        req("GET", "/api/status", port=TPORT, host="localhost", tls_ctx=ssl.create_default_context()); check("unpinned client rejects the self-signed cert", False)
    except ssl.SSLError: check("unpinned client rejects the self-signed cert", True)
    old = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT); old.check_hostname = False; old.verify_mode = ssl.CERT_NONE
    try:
        try:
            old.minimum_version = ssl.TLSVersion.TLSv1; old.maximum_version = ssl.TLSVersion.TLSv1_1
        except AttributeError:   # LibreSSL builds: no min/max version, ask for TLS 1.0 by protocol constant
            old = ssl.SSLContext(ssl.PROTOCOL_TLSv1); old.check_hostname = False; old.verify_mode = ssl.CERT_NONE
        with socket.create_connection(("127.0.0.1", TPORT), timeout=5) as raw:
            old.wrap_socket(raw).close()
        check("TLS 1.0/1.1 refused", False)
    except (ssl.SSLError, OSError, ValueError): check("TLS 1.0/1.1 refused", True)
    km = stat.S_IMODE(os.stat(os.path.join(data, "tls", "key.pem")).st_mode)
    check("private key is 0600", km == 0o600, oct(km))
    check("no temp/cnf files left in tls/", sorted(os.listdir(os.path.join(data, "tls"))) == ["cert.pem", "key.pem"], os.listdir(os.path.join(data, "tls")))
    # plain HTTP sent to the TLS port is not answered
    try:
        s = socket.create_connection(("127.0.0.1", TPORT), timeout=5); s.sendall(b"GET /api/status HTTP/1.1\r\nHost: x\r\n\r\n"); s.settimeout(12); got = s.recv(200); s.close()
        check("plain HTTP on the HTTPS port gets nothing useful", b"200" not in got, got)
    except OSError: check("plain HTTP on the HTTPS port gets nothing useful", True)
    # a silent client must not stall accept(): open 5 silent sockets then do a real request
    silent = [socket.create_connection(("127.0.0.1", TPORT), timeout=5) for _ in range(5)]
    t0 = time.time(); st, _ = req("GET", "/api/status", port=TPORT, host="localhost", tls_ctx=pin)
    check("silent connections don't block new HTTPS clients", st == 200 and time.time() - t0 < 3, time.time() - t0)
    for s in silent: s.close()
    # video range over TLS (no sendfile)
    blob = os.urandom(300_000); open(os.path.join(lib, "movies", "Clip (2020).mp4"), "wb").write(blob)
    cc = http.client.HTTPSConnection("localhost", TPORT, timeout=10, context=pin)
    cc.request("GET", "/media/movies/Clip%20(2020).mp4", headers={"Range": "bytes=1000-200999"}); r = cc.getresponse(); got = r.read(); cc.close()
    check("ranged file over HTTPS is byte-exact", r.status == 206 and got == blob[1000:201000], (r.status, len(got)))
    # self test + regenerate
    st, j = req("POST", "/api/remote/test")
    check("reachability self-test succeeds against own listener", st == 200 and j["ok"] is True, j)
    st, j = req("POST", "/api/remote/cert", {"regenerate": True})
    check("regenerate: new fingerprint, listener back", st == 200 and len(j["fingerprint"]) == 64 and j["fingerprint"] != fp and len(j["listeners"]) >= 1, j)
    with socket.create_connection(("127.0.0.1", TPORT), timeout=5) as raw:
        with c.wrap_socket(raw) as t: der2 = t.getpeercert(binary_form=True)
    check("listener serves the regenerated certificate", hashlib.sha256(der2).hexdigest() == j["fingerprint"])
    st, j = req("POST", "/api/remote/cert", {})
    check("cert without regenerate keeps the fingerprint", st == 200 and hashlib.sha256(der2).hexdigest() == j["fingerprint"])
    # port change moves the listener
    st, j = req("POST", "/api/remote/settings", {"port": TPORT2})
    time.sleep(0.8)
    check("port change: new port up, old port closed", st == 200 and port_open(TPORT2) and not port_open(TPORT), j.get("listeners"))
    st, j = req("POST", "/api/remote/settings", {"port": PORT})
    check("can't put HTTPS on the main port", st == 400)
    st, j = req("POST", "/api/remote/publicip")
    check("public IP lookup refuses until a service is configured", st == 400, (st, j))
    # LAN peer: header deadline (slowloris) - needs a non-loopback local address
    lip = remote.lan_ip() or next((a[4][0] for a in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET) if not a[4][0].startswith("127.")), "")
    if lip:
        s = socket.create_connection((lip, TPORT2), timeout=5)
        with c.wrap_socket(s) as t:
            t.sendall(b"GET /api/status HTTP/1.1\r\nHost: x\r\n"); t.settimeout(remote.HEADER_TIMEOUT + 8); t0 = time.time()
            try: got = t.recv(100)
            except (socket.timeout, OSError): got = b"TIMEOUT"
        check("slow headers from a non-local peer are cut off (~%ds)" % remote.HEADER_TIMEOUT, got != b"TIMEOUT" and remote.HEADER_TIMEOUT - 3 < time.time() - t0 < remote.HEADER_TIMEOUT + 6, (got, time.time() - t0))
        st, j = req("GET", "/api/remote/status", port=TPORT2, host=lip, tls_ctx=c)
        check("LAN peer can't read remote settings (host only)", st == 403, (st, j))
        st, j = req("POST", "/api/remote/settings", {"mode": "off"}, port=TPORT2, host=lip, tls_ctx=c)
        check("LAN peer can't change remote settings", st == 403, (st, j))
        st, j = req("GET", "/api/status", port=TPORT2, host=lip, tls_ctx=c)
        check("LAN peer is served over HTTPS", st == 200)
    else:
        print("  SKIP LAN-peer checks (no non-loopback address here)")
    # traversal / listing
    for pth in ("/..%2f..%2fserver.py", "/%2e%2e/server.py", "/static/../server.py", "/../config.json"):
        st, body_ = req("GET", pth)
        check("static traversal %s -> app page, not the file" % pth, st == 200 and isinstance(body_, bytes) and b"<!doctype html" in body_[:200].lower() and b"def main" not in body_, (st, body_[:60] if isinstance(body_, bytes) else body_))
    for pth in ("/media/../../../../etc/passwd", "/media/%2e%2e/%2e%2e/%2e%2e/etc/passwd", "/media/movies/../../data/config.json", "/subs/../../../etc/passwd"):
        st, body_ = req("GET", pth)
        check("library traversal %s refused" % pth, st in (400, 404) and b"root:" not in (body_ if isinstance(body_, bytes) else b""), (st,))
    st, body_ = req("GET", "/media/movies/")
    check("no directory listing", st in (400, 404), st)
    st, j = req("GET", "/api/status")
    check("loopback /api/status still fine", st == 200)
    # accounts wired in: once an owner exists, internet peers may be let in (and must sign in)
    st, j = req("POST", "/api/auth/setup", {"name": "owner", "password": "correct horse battery 9", "serverName": "QA box"})
    check("owner account created locally", st == 200 and j.get("token"), (st, j))
    st, j = req("GET", "/api/remote/status")
    check("authEnforced true once an owner exists", st == 200 and j["authEnforced"] is True and j["name"] == "QA box", j)
    st, j3 = req("GET", "/api/auth/state")
    check("auth state carries the HTTPS fingerprint for pairing", (j3.get("server") or {}).get("fingerprint") == j["fingerprint"] and len(j["fingerprint"]) == 64, j3)
    if lip:
        st, j = req("GET", "/api/library", port=TPORT2, host=lip, tls_ctx=c)
        check("non-local peer without a token must sign in (401)", st == 401, (st, j))
        st, j = req("GET", "/media/movies/secret.txt", port=TPORT2, host=lip, tls_ctx=c)
        check("non-local peer can't fetch library files without a token", st == 401, (st,))
    # off again closes everything; setting survives restart
    st, j = req("POST", "/api/remote/settings", {"mode": "off"})
    time.sleep(0.8)
    check("off: listeners closed", st == 200 and j["listeners"] == [] and not port_open(TPORT2), j)
    cfgj = json.load(open(os.path.join(data, "config.json")))
    check("settings saved in config.json, nothing secret", cfgj["remote"]["mode"] == "off" and "key" not in json.dumps(cfgj["remote"]).lower())
    req("POST", "/api/remote/settings", {"mode": "portforward", "port": TPORT})
    proc.terminate(); proc.wait(10)
    proc = subprocess.Popen([P39, "server.py", "--no-browser"], cwd=SRV, env=env, stdout=log, stderr=subprocess.STDOUT)
    for _ in range(100):
        if port_open(TPORT): break
        time.sleep(0.2)
    st, j = req("GET", "/api/remote/status")
    check("after restart: HTTPS listener comes back with the same certificate", port_open(TPORT) and j["fingerprint"] == hashlib.sha256(der2).hexdigest(), j)
finally:
    proc.terminate()
    try: proc.wait(10)
    except Exception: proc.kill()
    logtxt = open(os.path.join(tmp, "server.log")).read()
    check("no tracebacks in the server log", "Traceback" not in logtxt, logtxt[-800:])
    shutil.rmtree(tmp, ignore_errors=True)
print("\n%d passed, %d failed" % (ok, bad))
sys.exit(1 if bad else 0)
