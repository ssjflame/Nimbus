"""Disqus comments (Rust only; comments.rs): the setting, who may change it, who may open comments (parental limits),
and the sandboxed embed page with its own Content-Security-Policy. The web app's policy must not change.

    NIMBUS_SERVER_BIN=../target/release/nimbus-server python3 comments_test.py
"""
import http.client, json, os, re, sys, urllib.parse
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import harness as H

if not H.BIN:
    print("comments are Rust only: set NIMBUS_SERVER_BIN to the Rust server"); sys.exit(2)
MP, SP = 9967, 8967
PASS = FAIL = 0
FAILS = []
def ok(name, cond, extra=""):
    global PASS, FAIL
    if cond: PASS += 1; print("  ok  ", name)
    else: FAIL += 1; FAILS.append(name); print("  FAIL", name, extra)

LAN = {"Host": "192.168.1.50:%d" % SP}
def req(method, path, body=None, token=None, headers=None, raw=False):
    h = http.client.HTTPConnection("127.0.0.1", SP, timeout=60)
    hd = dict(LAN if headers is None else headers)
    data = None
    if method == "POST":
        data = json.dumps(body if body is not None else {}).encode(); hd["Content-Type"] = "application/json"
    if token: hd["Authorization"] = "Bearer " + token
    try:
        h.request(method, urllib.parse.quote(path, safe="/?&=%"), body=data, headers=hd)
        r = h.getresponse(); b = r.read(400000); st = r.status; hdrs = {k.lower(): v for k, v in r.getheaders()}
    finally:
        h.close()
    if raw: return st, b, hdrs
    try: j = json.loads(b or b"null")
    except Exception: j = {"_raw": b[:80]}
    return st, j
def local(method, path, body=None, raw=False):
    return req(method, path, body, headers={}, raw=raw)

def main():
    H.start_mock(MP)
    app, env = H.make_app("comments", MP, extra_cfg={"auto_rename": False})
    H.start_server(app, env, SP)
    try:
        print("== before any account")
        st, j = local("GET", "/api/comments")
        ok("off by default: no shortname", st == 200 and j["available"] is False and j["reason"] == "no-shortname" and j["shortname"] is None, (st, j))
        ok("this computer may change it", j.get("canChange") is True, j)
        st, j = req("POST", "/api/comments/config", {"shortname": "x"})
        ok("another device can't change it", st == 403, (st, j))
        for bad in ({"shortname": "has space"}, {"shortname": "<b>"}, {"shortname": 5}, {"enabled": "yes"}, [1]):
            st, j = local("POST", "/api/comments/config", bad)
            ok("bad input refused %r" % (bad,), st == 400, (st, j))
        st, j = local("POST", "/api/comments/config", {"shortname": "My-Nimbus.disqus.com"})
        ok("shortname saved (lower case, address trimmed)", st == 200 and j["shortname"] == "my-nimbus" and j["available"] is True, (st, j))
        cfg = json.loads((app / "config.json").read_text()) if (app / "config.json").exists() else {}
        ok("stored in config.json", (cfg.get("comments") or {}).get("shortname") == "my-nimbus", cfg.get("comments"))

        print("== embed page")
        st, b, hd = local("GET", "/embed/comments", raw=True)
        csp = hd.get("content-security-policy", "")
        ok("embed page served", st == 200 and b"disqus.com/embed.js" in b and "text/html" in hd.get("content-type", ""), (st, hd.get("content-type")))
        m = re.search(r"'nonce-([A-Za-z0-9_-]+)'", csp)
        ok("its policy: always sandboxed, never same-origin", csp.startswith("sandbox allow-scripts") and "allow-same-origin" not in csp, csp)
        ok("its policy: one nonce'd script + Disqus only", m is not None and ("nonce=\"%s\"" % m.group(1)).encode() in b and "'unsafe-inline'" not in csp.split("script-src", 1)[1].split(";", 1)[0], csp)
        ok("its policy: only inside Nimbus, no forms, no base", "frame-ancestors 'self'" in csp and "form-action 'none'" in csp and "base-uri 'none'" in csp, csp)
        ok("not cached", "no-store" in hd.get("cache-control", ""), hd.get("cache-control"))
        st2, b2, hd2 = local("GET", "/embed/comments", raw=True)
        ok("a fresh nonce every time", re.search(r"'nonce-([^']+)'", hd2.get("content-security-policy", "")).group(1) != m.group(1))
        st, b, hd = local("GET", "/", raw=True)
        app_csp = hd.get("content-security-policy", "")
        ok("the web app's own policy doesn't let Disqus in", "disqus" not in app_csp, app_csp)
        st, b, hd = req("GET", "/embed/comments.tmpl", raw=True)
        ok("the raw template is never served as a page", st != 200 or "text/html" not in hd.get("content-type", ""), (st, hd.get("content-type")))

        print("== with accounts")
        st, j = local("POST", "/api/auth/setup", {"name": "Owner", "password": "correct horse", "serverName": "QA"})
        assert st == 200, (st, j)
        local("POST", "/api/handoff/settings", {"newDevices": "all"})
        st, j = local("POST", "/api/pair/start", {})
        st, j = req("POST", "/api/pair/claim", {"code": j["code"], "deviceName": "owner-phone", "platform": "android"})
        O = j["token"]
        toks, pids = {}, {}
        def invite(key, name, role):
            st, j = local("POST", "/api/users", {"name": name, "role": role}); assert st == 200, (st, j)
            st, j = req("POST", "/api/auth/invite/accept", {"code": j["invite"]["code"], "name": name, "password": "password " + name, "deviceName": key + "-dev", "platform": "web"})
            assert st == 200, (st, j)
            toks[key] = j["token"]
            st, j = req("POST", "/api/profiles", {"action": "create", "name": name[:8], "color": 1, "face": 1}, token=toks[key]); assert st == 200, (st, j)
            pids[key] = j["profiles"][-1]["id"]
        invite("admin", "Adm", "admin"); invite("mem", "Mem", "member"); invite("kid", "Kid", "member")
        st, j = req("GET", "/api/comments?p=" + pids["mem"], token=toks["mem"])
        ok("member: comments available, shortname sent, can't change", st == 200 and j["available"] is True and j["shortname"] == "my-nimbus" and j["canChange"] is False, (st, j))
        st, j = req("POST", "/api/comments/config", {"shortname": "evil"}, token=toks["mem"])
        ok("member can't change the setting", st in (401, 403), (st, j))
        st, j = req("POST", "/api/comments/config", {"enabled": True}, token=toks["admin"])
        ok("admin can change the setting", st == 200 and j["shortname"] == "my-nimbus", (st, j))
        st, j = req("POST", "/api/parental/profile", {"profile": pids["kid"], "maxRating": "12"}, token=O)
        ok("(owner limits the kid's profile)", st == 200, (st, j))
        st, j = req("GET", "/api/comments?p=" + pids["kid"], token=toks["kid"])
        ok("limited profile: hidden, shortname not sent", st == 200 and j["available"] is False and j["reason"] == "restricted" and j["shortname"] is None, (st, j))
        req("POST", "/api/comments/config", {"hideRestricted": False}, token=O)
        st, j = req("GET", "/api/comments?p=" + pids["kid"], token=toks["kid"])
        ok("owner can let limited profiles see comments", st == 200 and j["available"] is True, (st, j))
        req("POST", "/api/comments/config", {"enabled": False}, token=O)
        st, j = req("GET", "/api/comments?p=" + pids["mem"], token=toks["mem"])
        ok("switched off: hidden for everyone, shortname not sent", j.get("available") is False and j.get("reason") == "off" and j.get("shortname") is None, j)
        st, j = req("GET", "/api/comments")
        ok("signed out: refused", st == 401, (st, j))
        st, b, hd = req("GET", "/embed/comments", raw=True)
        ok("embed page needs no sign-in (it carries no data)", st == 200, st)
    finally:
        H.stop_all()
    print("\n%d passed, %d failed" % (PASS, FAIL))
    for f in FAILS: print("  -", f)
    return 1 if FAIL else 0

if __name__ == "__main__":
    sys.exit(main())
