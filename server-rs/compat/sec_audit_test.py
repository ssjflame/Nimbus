"""Pre-1.0 security audit: probes that every server (Python and the Rust port) must pass.

Covers what the red-team and object-permission suites don't: path traversal in every spelling, SSRF through the
picture proxy, cross-site (CSRF) requests with a signed-in browser cookie, cookie flags, security headers on the
web app, anonymous access to the API once accounts exist, brute-force limits on sign-in / pair / invite codes
(without letting an attacker lock the owner out of this computer), oversized and malformed requests, and the
permissions of secret files on disk.

    python3 sec_audit_test.py                                                    # the Python server
    NIMBUS_SERVER_BIN=../target/release/nimbus-server python3 sec_audit_test.py  # the Rust port
"""
import http.client, json, os, socket, stat, sys, time, urllib.parse
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import harness as H

MP, SP = 9971, 8971
PASS = FAIL = 0
FAILS = []
VERBOSE = os.environ.get("V") == "1"


def ok(name, cond, extra=""):
    global PASS, FAIL
    if cond:
        PASS += 1
    else:
        FAIL += 1
        FAILS.append(name)
        print("  FAIL", name, str(extra)[:300])
    if VERBOSE and cond:
        print("  ok  ", name)


LAN = {"Host": "192.168.1.50:%d" % SP}


def raw(method, path, body=None, headers=None, timeout=30, addr="127.0.0.1"):
    """path is sent exactly as given (no quoting) so traversal spellings reach the server untouched."""
    c = http.client.HTTPConnection(addr, SP, timeout=timeout)
    hd = dict(LAN if headers is None else headers)
    data = None
    if body is not None:
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        hd.setdefault("Content-Type", "application/json")
    try:
        c.putrequest(method, path, skip_host="Host" in hd, skip_accept_encoding=True)
        if data is not None:
            hd["Content-Length"] = str(len(data))
        for k, v in hd.items():
            c.putheader(k, v)
        c.endheaders()
        if data is not None:
            c.send(data)
        r = c.getresponse()
        b = r.read(2_000_000)
        st, hdrs = r.status, {k.lower(): v for k, v in r.getheaders()}
    except Exception as e:
        return 599, {"_err": str(e)}, {}
    finally:
        c.close()
    try:
        j = json.loads(b or b"null")
    except Exception:
        j = {"_raw": b[:200].decode("latin-1")}
    return st, j, hdrs


def req(method, path, body=None, token=None, headers=None, cookie=None):
    hd = dict(LAN if headers is None else headers)
    if token:
        hd["Authorization"] = "Bearer " + token
    if cookie:
        hd["Cookie"] = cookie
    if body is None and method in ("POST", "DELETE", "PATCH"):
        body = {}
    return raw(method, urllib.parse.quote(path, safe="/?&=%{}:@,"), body, hd)


def local(method, path, body=None):
    return req(method, path, body, headers={})


DENY = (400, 401, 403, 404)
FILM = "movies/Test Film (2020)/Test Film (2020).mkv"
SECRET = "nimbus-secret-canary-7c1f"


def _lan_ip():
    try:
        u = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        u.connect(("192.0.2.1", 9))
        ip = u.getsockname()[0]
        u.close()
        return ip if not ip.startswith("127.") else "127.0.0.1"
    except OSError:
        return "127.0.0.1"


LANIP = _lan_ip()
os.environ["QA_LAN"] = "1"   # listen on the network too, so the slowloris probe comes from a non-loopback address


def main():
    H.start_mock(MP)
    app, env = H.make_app("secaudit", MP, extra_cfg={"auto_rename": False, "os_api_key": "OS-KEY-" + SECRET,
                                                      "subdl_api_key": "SUBDL-" + SECRET})
    # a secret file next to the library and a symlink inside the library that points at it
    outside = H.ENV / "outside-secaudit"
    outside.mkdir(exist_ok=True)
    (outside / "secret.mkv").write_text(SECRET)
    (outside / "secret.srt").write_text("1\n00:00:01,000 --> 00:00:02,000\n" + SECRET + "\n")
    link = H.ENV / "library" / "movies" / "Escape (2001)"
    if link.is_symlink() or link.exists():
        link.unlink()
    try:
        link.symlink_to(outside, target_is_directory=True)
    except OSError:
        pass
    film_dir = H.ENV / "library" / "movies" / "Test Film (2020)"
    (film_dir / "readme.html").write_text("<script>fetch('/api/users',{method:'POST'})</script>")
    (film_dir / "poster.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>')
    H.start_server(app, env, SP)
    try:
        run(app)
    finally:
        H.stop_all()
        try:
            link.unlink()
        except OSError:
            pass
    print("\nsec_audit: %d passed, %d failed" % (PASS, FAIL))
    for f in FAILS:
        print("  -", f)
    sys.exit(1 if FAIL else 0)


def run(app):
    print("== DNS rebinding before accounts exist")
    # a web page whose domain now resolves to 127.0.0.1: the browser sends Host: <that domain>, from loopback
    reb = {"Host": "rebind.evil.example:%d" % SP, "Origin": "http://rebind.evil.example:%d" % SP}
    for method, path, body in (("GET", "/api/browse", None), ("GET", "/api/library", None), ("GET", "/media/" + urllib.parse.quote(FILM), None),
                               ("POST", "/api/folders", {"action": "add", "path": "/"}), ("GET", "/api/backup", None),
                               ("POST", "/api/auth/setup", {"name": "Evil", "password": "evil password", "serverName": "x"})):
        st, j, _ = raw(method, urllib.parse.quote(path, safe="/?&=%"), body, headers=dict(reb))
        ok("a rebound domain can't use the server before setup: %s %s" % (method, path), st in (403, 421), (st, str(j)[:100]))
    st, j, _ = raw("GET", "/api/library", headers={"Host": "127.0.0.1:%d" % SP})
    ok("this computer still opens the library before setup", st == 200, st)
    st, j, _ = raw("GET", "/api/library", headers={"Host": "localhost:%d" % SP})
    ok("localhost still works before setup", st == 200, st)
    st, j, _ = local("POST", "/api/auth/setup", {"name": "Owner", "password": "correct horse", "serverName": "QA"})
    assert st == 200, (st, j)

    def invite(name, role, pw):
        st, j, _ = local("POST", "/api/users", {"name": name, "role": role})
        assert st == 200, (st, j)
        st, j, h = req("POST", "/api/auth/invite/accept", {"code": j["invite"]["code"], "name": name, "password": pw,
                                                           "deviceName": name + "-dev", "platform": "web"})
        assert st == 200, (st, j)
        return j["token"], j["user"]["id"], h.get("set-cookie", "")
    M, mid, mcookie = invite("Mal", "member", "password mal")
    A, aid, _ = invite("Adm", "admin", "password adm")

    print("== cookies")
    ok("sign-in sets a cookie", "=" in mcookie, mcookie)
    low = mcookie.lower()
    ok("session cookie is HttpOnly", "httponly" in low, mcookie)
    ok("session cookie is SameSite", "samesite=lax" in low or "samesite=strict" in low, mcookie)
    ck = mcookie.split(";")[0]

    print("== path traversal")
    probes = ["../../../../etc/passwd", "..%2f..%2f..%2f..%2fetc%2fpasswd", "%2e%2e/%2e%2e/%2e%2e/etc/passwd",
              "%252e%252e/%252e%252e/etc/passwd", "....//....//etc/passwd", "..\\..\\..\\etc\\passwd",
              "movies/../../outside-secaudit/secret.mkv", "movies/Escape (2001)/secret.mkv",
              "/etc/passwd", "%2fetc%2fpasswd", "movies/Test Film (2020)/Test Film (2020).mkv%00.srt",
              "．．/．．/etc/passwd", "@x/../../etc/passwd", "@../../etc/passwd"]
    tpl = ["/media/{p}", "/subs/{p}", "/api/thumb?path={p}", "/api/subtrack?path={p}&i=0", "/api/mediainfo?path={p}",
           "/api/media-info?path={p}", "/api/play?path={p}", "/api/stream?path={p}", "/api/subs/list?path={p}",
           "/api/epthumb?f={p}", "/api/markers?path={p}", "/api/encode/tracks?path={p}"]
    leaks = []
    for t in tpl:
        for p in probes:
            q = urllib.parse.quote(p, safe="/%@\\") if "?" in t else urllib.parse.quote(p, safe="/%@\\")
            path = t.replace("{p}", q)
            st, j, _ = raw("GET", path, headers=dict(LAN, Authorization="Bearer " + M))
            text = json.dumps(j)
            if st == 200 and (SECRET in text or "root:" in text):
                leaks.append((path, st, text[:80]))
            if st >= 500:
                leaks.append((path, st, "server error " + text[:80]))
    ok("no traversal spelling reads outside the library or crashes (%d probes)" % (len(tpl) * len(probes)), not leaks, leaks[:5])
    st, j, _ = raw("GET", "/media/movies/Escape%20(2001)/secret.mkv", headers=dict(LAN, Authorization="Bearer " + M))
    ok("a symlink inside the library can't reach files outside it", st in DENY, (st, str(j)[:80]))
    for p in ("/../../../../etc/passwd", "/%2e%2e/%2e%2e/%2e%2e/etc/passwd", "/static/../../config.json",
              "/..%2f..%2fconfig.json", "/%2e%2e%2fconfig.json", "/config.json", "/data/accounts.json", "/accounts.json",
              "/server.py", "/.git/config"):
        st, j, _ = raw("GET", p, headers=dict(LAN))
        text = json.dumps(j)
        ok("static files: %s is not served" % p, not (st == 200 and ("root:" in text or "tmdb_api_key" in text or "tokenHash" in text
                                                                      or "import " in text or "[core]" in text or SECRET in text)), (st, text[:80]))

    for name in ("readme.html", "poster.svg"):
        st, j, h = req("GET", "/media/movies/Test Film (2020)/" + name, token=M)
        ct = h.get("content-type", "")
        ok("an .%s file in the library is never rendered on this server's origin" % name.split(".")[1],
           st != 200 or ("html" not in ct and "svg" not in ct and "xml" not in ct), (st, ct))
        ok("  ... and is sandboxed", st != 200 or "sandbox" in h.get("content-security-policy", ""), h.get("content-security-policy"))
    st, j, h = req("GET", "/media/" + FILM, token=M, headers=dict(LAN, Range="bytes=0-99"))
    ok("videos still play from /media (206)", st in (200, 206) and h.get("content-type", "").startswith("video/"), (st, h.get("content-type")))

    print("== picture proxy (SSRF)")
    for src in ("http://127.0.0.1:%d/api/status" % SP, "http://localhost:%d/" % SP, "http://[::1]:%d/" % SP,
                "http://169.254.169.254/latest/meta-data/", "http://192.168.1.1/", "http://10.0.0.1/",
                "file:///etc/passwd", "gopher://127.0.0.1:%d/" % SP, "http://0.0.0.0:%d/" % SP, "http://2130706433:%d/" % SP,
                "http://image.tmdb.org@127.0.0.1:%d/" % SP, "http://127.0.0.1:%d#@image.tmdb.org/" % SP,
                "https://image.tmdb.org.evil.example/t/p/w500/x.jpg"):
        st, j, h = req("GET", "/img?src=" + urllib.parse.quote(src, safe=""), token=M)
        ok("img proxy refuses %s" % src, st != 200 or not str(h.get("content-type", "")).startswith(("application/json", "text/")), (st, h.get("content-type")))

    print("== cross-site requests with a signed-in browser cookie")
    evil = dict(LAN, Origin="http://evil.example", Cookie=ck)
    for path, body in (("/api/state", {"progress": {}}), ("/api/lists", {"action": "create", "title": "csrf"}),
                       ("/api/profiles", {"action": "create", "name": "csrf", "color": 1, "face": 1}),
                       ("/api/sync", {"device": "x", "changes": []}),
                       ("/api/requests", {"type": "movie", "tmdb": 603, "title": "csrf"})):
        st, j, _ = raw("POST", path, body, headers=evil)
        ok("cross-site POST %s with the cookie is refused" % path, st in (401, 403), (st, str(j)[:120]))
    other_port = dict(LAN, Origin="http://192.168.1.50:9999", Cookie=ck)    # same site, different app on this machine
    st, j, _ = raw("POST", "/api/lists", {"action": "create", "title": "csrf2"}, headers=other_port)
    ok("POST from another port on the same machine with the cookie is refused", st in (401, 403), (st, str(j)[:120]))
    sfs = dict(LAN, Cookie=ck, **{"Sec-Fetch-Site": "cross-site"})
    st, j, _ = raw("POST", "/api/lists", {"action": "create", "title": "csrf3"}, headers=sfs)
    ok("POST marked Sec-Fetch-Site: cross-site with the cookie is refused", st in (401, 403), (st, str(j)[:120]))
    same = dict(LAN, Origin="http://192.168.1.50:%d" % SP, Cookie=ck)
    st, j, _ = raw("POST", "/api/profiles", {"action": "create", "name": "Fine", "color": 1, "face": 1}, headers=same)
    ok("same-origin POST with the cookie still works", st == 200, (st, str(j)[:120]))
    st, j, _ = raw("POST", "/api/profiles", {"action": "create", "name": "Native", "color": 1, "face": 1}, headers=dict(LAN, Authorization="Bearer " + M))
    ok("native app (bearer token, no Origin) still works", st == 200, (st, str(j)[:120]))
    st, j, _ = raw("POST", "/api/lists", {"action": "create", "title": "csrf4"}, headers=dict(LAN, Cookie=ck, **{"Content-Type": "text/plain"}))
    ok("form-style text/plain POST with the cookie doesn't change anything", st != 200 or not any(
        l.get("title") == "csrf4" for l in (req("GET", "/api/lists", token=M)[1] or {}).get("lists", [])), (st, str(j)[:120]))

    print("== headers on the web app")
    st, j, h = raw("GET", "/", headers=dict(LAN))
    ok("index.html is served", st == 200, st)
    csp = h.get("content-security-policy", "")
    ok("index.html has a Content-Security-Policy", bool(csp), h)
    ok("index.html can't be framed by other sites", "frame-ancestors" in csp or h.get("x-frame-options", "").upper() in ("DENY", "SAMEORIGIN"), h)
    ok("index.html sends nosniff", h.get("x-content-type-options", "").lower() == "nosniff", h)
    ok("index.html sets a Referrer-Policy", bool(h.get("referrer-policy")), h)
    st, j, h = req("GET", "/api/library", token=M)
    ok("API answers send nosniff", h.get("x-content-type-options", "").lower() == "nosniff", h)
    ok("API answers aren't cached", "no-store" in h.get("cache-control", ""), h)

    print("== anonymous after setup")
    anon_ok = {"/api/status", "/api/ping", "/api/auth/state"}
    leaked = []
    for p in ("/api/library", "/api/state", "/api/profiles", "/api/lists", "/api/folders", "/api/presence", "/api/requests",
              "/api/encode/queue", "/api/backups", "/api/backup", "/api/subs/config", "/api/fanart/config", "/api/activity",
              "/api/devices", "/api/users", "/api/limits", "/api/handoff/devices", "/api/linked", "/api/remote/status",
              "/api/p2p/status", "/api/sync", "/api/recs", "/api/markers?path=" + FILM, "/api/play?path=" + FILM,
              "/media/" + FILM, "/api/thumb?path=" + FILM, "/api/prowlarr/search?q=x", "/api/catalog/rows?page=home",
              "/api/selfcheck", "/api/perf", "/api/browse", "/api/library/sizes", "/api/shows/missing", "/api/security"):
        st, j, _ = raw("GET", urllib.parse.quote(p, safe="/?&=%"), headers=dict(LAN))
        if st == 200 and p.split("?")[0] not in anon_ok:
            leaked.append((p, st))
    ok("no private API answers anonymous visitors from the network", not leaked, leaked)
    st, j, _ = raw("GET", "/api/auth/state", headers=dict(LAN))
    ok("auth state says nothing secret", SECRET not in json.dumps(j) and "tokenHash" not in json.dumps(j), str(j)[:200])

    print("== secrets in answers")
    for tok, who in ((M, "member"), (A, "admin")):
        for p in ("/api/subs/config", "/api/fanart/config", "/api/status", "/api/folders", "/api/presence", "/api/users",
                  "/api/devices", "/api/auth/state", "/api/p2p/status", "/api/remote/status", "/api/activity"):
            st, j, _ = req("GET", p, token=tok)
            text = json.dumps(j)
            ok("%s: %s never contains an API key or token hash" % (who, p), SECRET not in text and "tokenHash" not in text
               and '"pw"' not in text and "pinHash" not in text, text[:160])

    print("== tokens and sessions")
    st, j, _ = req("POST", "/api/auth/login", {"name": "Mal", "password": "password mal", "deviceName": "mal2", "platform": "web"},
                   headers=dict(LAN, **{"X-Forwarded-For": "10.9.9.9"}))
    tok2 = j.get("token") if isinstance(j, dict) else None
    ok("a second sign-in gives a second token", bool(tok2) and tok2 != M, (st, str(j)[:120]))
    if tok2:
        ok("tokens are long and random (>= 32 chars)", len(tok2) >= 32, len(tok2))
        st, j, _ = req("POST", "/api/auth/password", {"current": "password mal", "new": "new password mal"}, token=M)
        if st == 200:
            st3, _, _ = req("GET", "/api/library", token=tok2)
            ok("changing the password signs out the person's other devices", st3 in (401, 403), st3)
        st, j, _ = local("DELETE", "/api/users/%s" % mid, {})
        st4, _, _ = req("GET", "/api/library", token=M)
        st5, _, _ = req("GET", "/media/" + FILM + "?t=" + M, headers=dict(LAN))
        ok("a removed person is signed out everywhere (API and ?t= media)", st4 in (401, 403) and st5 in (401, 403), (st, st4, st5))

    st, j, _ = raw("POST", "/api/auth/logout", {}, headers=dict(LAN, Origin="http://evil.example", Cookie="nimbus_token=" + A))
    st2, _, _ = req("GET", "/api/library", token=A)
    ok("cross-site POST /api/auth/logout with the cookie doesn't sign anyone out", st2 == 200, (st, st2))
    M = A   # Mal was removed; the admin's token stands in for "a signed-in person" below

    print("== PIN guessing across many devices")
    local("POST", "/api/handoff/settings", {"newDevices": "all"})
    P, pid_u, _ = invite("Pinny", "member", "password pinny")
    st, j, _ = req("POST", "/api/profiles", {"action": "create", "name": "Pinny", "color": 1, "face": 1}, token=P)
    ppid = j["profiles"][-1]["id"] if st == 200 else None
    st, j, _ = req("POST", "/api/limits/pin", {"profile": ppid, "pin": "4826", "password": "password pinny"}, token=P)
    ok("member sets a PIN on their profile", st == 200, (st, j))
    got429, tries = False, 0
    for d in range(6):    # every new sign-in is a new device with its own five tries
        st, j, _ = req("POST", "/api/auth/login", {"name": "Pinny", "password": "password pinny", "deviceName": "pin%d" % d,
                                                    "platform": "web"})
        t = j.get("token") if isinstance(j, dict) else None
        if not t:
            break
        for g in range(5):
            st, j, _ = req("POST", "/api/limits/open", {"profile": ppid, "pin": "%04d" % (1000 + tries)}, token=t)
            tries += 1
            if st == 429:
                got429 = True
                break
        if got429:
            break
    ok("one profile's PIN can't be guessed endlessly by signing in again and again (limit across devices)", got429 and tries <= 26, (got429, tries))

    print("== brute force")
    lan_owner = not LANIP.startswith("127.")
    if lan_owner:   # the owner signs in from their own device (another address) before a stranger starts guessing
        st, j, _ = raw("POST", "/api/auth/login", {"name": "Owner", "password": "correct horse", "deviceName": "owner-laptop",
                                                    "platform": "web"}, addr=LANIP)
        ok("owner signs in from their laptop", st == 200, (st, str(j)[:120]))
    codes = []
    for i in range(14):
        st, j, h = req("POST", "/api/auth/login", {"name": "Owner", "password": "wrong %d" % i, "deviceName": "x", "platform": "web"},
                       headers=dict(LAN, **{"X-Probe": str(i)}))
        codes.append(st)
    ok("repeated wrong passwords get throttled (429)", 429 in codes, codes)
    st, j, _ = local("GET", "/api/auth/state")
    st2, j2, _ = local("POST", "/api/users", {"name": "Still", "role": "member"})
    ok("the owner on this computer isn't locked out by someone else's guessing", st2 == 200, (st2, j2))
    if lan_owner:
        st, j, _ = raw("POST", "/api/auth/login", {"name": "Owner", "password": "correct horse", "deviceName": "owner-laptop2",
                                                    "platform": "web"}, addr=LANIP)
        ok("the owner can still sign in from a device they used before while a stranger guesses", st == 200, (st, str(j)[:120]))
    codes = []
    for i in range(14):
        st, j, _ = req("POST", "/api/pair/claim", {"code": "%06d" % (100000 + i), "deviceName": "x", "platform": "web"})
        codes.append(st)
    ok("guessing pair codes gets throttled (429)", 429 in codes, codes)
    codes = []
    for i in range(14):
        st, j, _ = req("POST", "/api/auth/invite/accept", {"code": "ZZZZ%04d" % i, "name": "x%d" % i, "password": "password x",
                                                           "deviceName": "x", "platform": "web"})
        codes.append(st)
    ok("guessing invite codes gets throttled (429)", 429 in codes, codes)

    print("== malformed and oversized requests")
    deep = b"[" * 200000 + b"]" * 200000
    st, j, _ = raw("POST", "/api/state", deep, headers=dict(LAN, Authorization="Bearer " + M))
    ok("deeply nested JSON is refused without a crash", st in (400, 413, 422), (st, str(j)[:100]))
    st, j, _ = raw("POST", "/api/lists", b'{"action":"create","title":"' + b"x" * 9_000_000 + b'"}',
                   headers=dict(LAN, Authorization="Bearer " + M))
    ok("a 9 MB body from a member is refused", st in (400, 413, 599), (st, str(j)[:100]))
    big = dict(LAN, **{"X-Junk-%d" % i: "y" * 200 for i in range(300)})
    st, j, _ = raw("GET", "/api/status", headers=big)
    ok("300 big headers don't crash the server", st in (200, 400, 413, 431, 599), st)
    st, j, _ = raw("GET", "/api/status?" + "a=" + "b" * 70000, headers=dict(LAN))
    ok("a 70 KB request line is refused", st in (400, 414, 431, 599), st)
    st, j, _ = raw("POST", "/api/state", b"\xff\xfe\x00garbage", headers=dict(LAN, Authorization="Bearer " + M))
    ok("garbage body answers 400, not 500", st in (400, 413, 415, 422), (st, str(j)[:100]))
    st, j, _ = raw("GET", "/api/library", headers=dict(LAN, Authorization="Bearer " + "A" * 5000))
    ok("a 5 KB bearer token is just refused", st in (400, 401, 431), st)
    st, j, _ = raw("GET", "/media/" + urllib.parse.quote(FILM), headers=dict(LAN, Authorization="Bearer " + M, Range="bytes=999999999999999999999-"))
    ok("a nonsense Range doesn't crash", st in (200, 206, 400, 416), st)
    # slowloris: a client that never finishes its headers must be cut off (header deadline for network peers)
    s = socket.create_connection((LANIP, SP), timeout=40)
    s.sendall(b"GET /api/status HTTP/1.1\r\nHost: 192.168.1.50\r\n")
    t0 = time.time()
    closed = False
    try:
        while time.time() - t0 < 35:
            s.sendall(b"X-a: b\r\n")
            time.sleep(1)
            s.settimeout(0.01)
            try:
                if s.recv(1) == b"":
                    closed = True
                    break
            except socket.timeout:
                pass
            except OSError:
                closed = True
                break
            s.settimeout(40)
    except OSError:
        closed = True
    s.close()
    ok("a client dribbling headers forever is cut off within 35 s", closed or LANIP.startswith("127."), (LANIP, round(time.time() - t0, 1)))
    st, j, _ = local("GET", "/api/status")
    ok("the server is still up after all of that", st == 200, st)

    print("== backups")
    st, blob, h = raw("GET", "/api/backup", headers={})
    blob_bytes = None
    if st == 200:
        c = http.client.HTTPConnection("127.0.0.1", SP, timeout=30)
        c.request("GET", "/api/backup")
        blob_bytes = c.getresponse().read()
        c.close()
    ok("the owner can export a backup", st == 200 and blob_bytes and blob_bytes[:2] == b"PK", (st, str(blob)[:80]))
    if blob_bytes:
        st, j, _ = raw("POST", "/api/backup/import", blob_bytes, headers={"Content-Type": "application/zip"})
        ok("the owner can restore that backup", st == 200 and isinstance(j, dict) and j.get("ok"), (st, str(j)[:160]))
        import io, zipfile
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("nimbus-backup.json", json.dumps({"app": "Nimbus", "format": 1}))
            z.writestr("data/../../escaped.json", "{}")
            z.writestr("/tmp/abs-escaped.json", "{}")
            z.writestr("data/state/../../../escaped2.json", "{}")
        st, j, _ = raw("POST", "/api/backup/import", buf.getvalue(), headers={"Content-Type": "application/zip"})
        esc = [p for p in (app.parent / "escaped.json", app / "escaped.json", app.parent / "escaped2.json", app / "escaped2.json",
                           __import__("pathlib").Path("/tmp/abs-escaped.json")) if p.exists()]
        ok("a backup with ../ or absolute names writes nothing outside the data folder", not esc, (st, esc, str(j)[:120]))
        # an admin (M is the admin's token here): no password hashes / keys in their export, and a crafted backup
        # can't replace the accounts file (make themselves owner, sign the owner out) or open remote access
        c = http.client.HTTPConnection("127.0.0.1", SP, timeout=30)
        c.request("GET", "/api/backup?keys=1", headers=dict(LAN, Authorization="Bearer " + M))
        r = c.getresponse()
        ab = r.read()
        c.close()
        names = []
        try:
            names = zipfile.ZipFile(io.BytesIO(ab)).namelist()
            cfgj = json.loads(zipfile.ZipFile(io.BytesIO(ab)).read("config.json"))
        except Exception:
            cfgj = {}
        ok("an admin's backup export carries no accounts or API keys", r.status in (200, 403) and "data/accounts.json" not in names
           and SECRET not in json.dumps(cfgj), (r.status, names))
        acc_before = (app / "data" / "accounts.json").read_bytes()
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("nimbus-backup.json", json.dumps({"app": "Nimbus", "format": 1}))
            z.writestr("data/accounts.json", json.dumps({"users": [{"id": "uevil00000", "name": "Evil", "role": "owner"}], "devices": []}))
            z.writestr("config.json", json.dumps({"remote": {"mode": "portforward"}, "allow_remote_manage": True}))
        st, j, _ = raw("POST", "/api/backup/import", buf.getvalue(), headers=dict(LAN, Authorization="Bearer " + M, **{"Content-Type": "application/zip"}))
        acc_after = (app / "data" / "accounts.json").read_bytes()
        cfg_now = json.loads((app / "config.json").read_text())
        ok("an admin's restore can't replace the accounts file", acc_before == acc_after, (st, str(j)[:120]))
        ok("an admin's restore can't turn on remote access or legacy remote management",
           not cfg_now.get("allow_remote_manage") and (cfg_now.get("remote") or {}).get("mode") != "portforward", (st, cfg_now.get("remote")))

    print("== files on disk")
    data = app / "data"
    bad = []
    for name in ("accounts.json", "security.json", "linked.json", "handoff.json", "limits.json"):
        p = data / name
        if p.exists():
            mode = stat.S_IMODE(p.stat().st_mode)
            if mode & 0o077:
                bad.append((name, oct(mode)))
    p = app / "config.json"
    if p.exists() and stat.S_IMODE(p.stat().st_mode) & 0o077:
        # the harness writes config.json itself; check again after the server has saved it
        local("POST", "/api/subs/config", {"langs": ["en"]})
        if stat.S_IMODE(p.stat().st_mode) & 0o077:
            bad.append(("config.json", oct(stat.S_IMODE(p.stat().st_mode))))
    ok("secret files are readable by this user only (0600)", not bad, bad)
    logs = ""
    for name in ("qa_server.log",):
        try:
            logs += (app / name).read_text(errors="replace")
        except OSError:
            pass
    ok("no token or API key in the server log", M not in logs and SECRET not in logs, "found in log")


if __name__ == "__main__":
    main()
