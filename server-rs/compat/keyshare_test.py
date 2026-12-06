"""Check API key sharing over HTTP against either server core."""
import http.client, json, os, re, sys, urllib.parse
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import harness as H

MP, SP = 9968, 8968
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
    if method in ("POST", "PATCH"):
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
    app, env = H.make_app("keyshare", MP, extra_cfg={"auto_rename": False, "tmdb_api_key": " k1 ", "fanart_api_key": "", "os_api_key": "o", "os_password": "secret", "shareKeys": "admins"})
    H.start_server(app, env, SP)
    try:
        st, j = req("GET", "/api/keys")
        ok("no account yet: nobody", st in (401, 403) and "keys" not in (j or {}), (st, j))
        st, j = local("POST", "/api/auth/setup", {"name": "Owner", "password": "correct horse", "serverName": "QA"})
        assert st == 200, (st, j)
        local("POST", "/api/handoff/settings", {"newDevices": "all"})
        st, j = local("POST", "/api/pair/start", {})
        st, j = req("POST", "/api/pair/claim", {"code": j["code"], "deviceName": "owner-phone", "platform": "android"})
        O = j["token"]
        toks, users = {}, {}
        for key, name, role in (("admin", "Adm", "admin"), ("mem", "Mem", "member")):
            st, j = local("POST", "/api/users", {"name": name, "role": role}); assert st == 200, (st, j)
            users[key] = j["user"]["id"]
            st, j = req("POST", "/api/auth/invite/accept", {"code": j["invite"]["code"], "name": name, "password": "password " + name, "deviceName": key + "-dev", "platform": "web"})
            toks[key] = j["token"]
        st, j = req("GET", "/api/keys", token=O)
        ok("the owner's phone gets the keys", st == 200 and j.get("keys") == {"tmdb_api_key": "k1", "os_api_key": "o"}, (st, j))
        ok("never the password, no setting fields", "secret" not in json.dumps(j) and "share" not in j and "canChange" not in j, j)
        st, j = req("GET", "/api/keys", token=toks["admin"])
        ok("an admin gets no keys by default despite the old shareKeys setting", st == 403 and "keys" not in j, (st, j))
        st, j = req("GET", "/api/keys", token=toks["mem"])
        ok("a member gets no keys by default", st == 403 and "keys" not in j, (st, j))
        st, j = req("GET", "/api/keys")
        ok("a stranger never does", st in (401, 403) and "keys" not in (j or {}), (st, j))
        member_url = "/api/users/" + users["mem"]
        st, _ = req("PATCH", member_url, {"shareArtworkKeys": True}, token=toks["admin"])
        ok("admin cannot grant artwork keys", st == 403, st)
        st, j = req("PATCH", member_url, {"shareArtworkKeys": True}, token=O)
        ok("owner can grant artwork keys to a member", st == 200 and j.get("user", {}).get("shareArtworkKeys") is True, st)
        st, j = req("GET", "/api/keys", token=toks["mem"])
        ok("member gets artwork keys only", st == 200 and j.get("keys") == {"tmdb_api_key": "k1"}, (st, j))
        st, _ = req("PATCH", member_url, {"shareArtworkKeys": False}, token=O)
        ok("owner can revoke artwork key sharing", st == 200, st)
        st, j = req("GET", "/api/keys", token=toks["mem"])
        ok("revoked account gets no keys", st == 403 and "keys" not in j, (st, j))
        for who, tok in (("owner", O), ("admin", toks["admin"]), ("member", toks["mem"])):
            st, j = req("POST", "/api/keys/share", {"share": "admins"}, token=tok)
            ok("the old setting is gone (%s)" % who, (st == 200 and j.get("ok")) if who == "owner" else st in (401, 403), (st, j))
    finally:
        H.stop_all() if hasattr(H, "stop_all") else None
    print("\n%d passed, %d failed" % (PASS, FAIL))
    if FAILS: print("failed:", FAILS)
    sys.exit(1 if FAIL else 0)

main()
