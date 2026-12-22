"""Accounts / pairing compatibility tests (from the Python server's own suite). See harness.py for how to pick the server."""
import http.client, json, os, re, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import harness as H

MP, SP = 9461, 8461
PASS = FAIL = 0
def ok(name, cond, extra=""):
    global PASS, FAIL
    if cond: PASS += 1; print("  PASS", name)
    else: FAIL += 1; print("  FAIL", name, extra)

class Headers(dict):
    """Response headers, looked up without caring about case (HTTP header names are case-insensitive)."""
    def __init__(self, pairs): super().__init__((k.lower(), v) for k, v in pairs)
    def get(self, k, d=None): return super().get(k.lower(), d)
    def __getitem__(self, k): return super().__getitem__(k.lower())
    def __contains__(self, k): return super().__contains__(k.lower())

REMOTE = {"Host": "192.168.1.50:%d" % SP}   # loopback peer but a LAN Host header -> treated as another device

def req(method, path, body=None, token=None, headers=None, raw=False, cookie=None):
    h = http.client.HTTPConnection("127.0.0.1", SP, timeout=30)
    hd = dict(headers or {})
    data = None
    if body is not None:
        data = json.dumps(body).encode(); hd["Content-Type"] = "application/json"
    elif method in ("POST", "DELETE", "PATCH"):
        data = b""
    if token: hd["Authorization"] = "Bearer " + token
    if cookie: hd["Cookie"] = cookie
    h.request(method, path, body=data, headers=hd)
    r = h.getresponse(); b = r.read(); h.close()
    hdrs = Headers(r.getheaders())
    if raw: return r.status, b, hdrs
    try: j = json.loads(b or b"null")
    except Exception: j = {"_raw": b[:200]}
    return r.status, j, hdrs

def L(method, path, body=None, **k): return req(method, path, body, **k)                       # this computer
def R(method, path, body=None, token=None, **k):                                                # another device
    hd = dict(REMOTE); hd.update(k.pop("headers", {}) or {})
    return req(method, path, body, token=token, headers=hd, **k)

def main():
    H.start_mock(MP)
    app, env = H.make_app("acct", MP, extra_cfg={"auto_rename": False})
    H.start_server(app, env, SP)
    data = app / "data"
    try:
        print("== before setup: nothing changes")
        s, j, _ = L("GET", "/api/auth/state")
        ok("state: not set up, local", s == 200 and j["setup"] is False and j["signedIn"] is False and j["local"] is True, j)
        ok("state has server id/name/version", bool(j["server"].get("id")) and bool(j["server"].get("name")) and j["server"].get("version"), j)
        s, j, _ = R("GET", "/api/auth/state")
        ok("remote state before setup: local false", s == 200 and j["local"] is False and j["setup"] is False)
        s, j, _ = L("POST", "/api/profiles", {"action": "create", "name": "Capy", "color": 1, "face": 2})
        p0 = j["profiles"][0]["id"]
        ok("legacy: create profile works", s == 200 and len(j["profiles"]) == 1)
        s, j, _ = R("GET", "/api/profiles")
        ok("legacy: remote device sees profiles without signing in", s == 200 and len(j["profiles"]) == 1)
        s, j, _ = L("POST", "/api/state?p=" + p0, {"progress": {"movies/x": {"t": 5, "d": 100}}})
        ok("legacy: state saves", s == 200, j)
        s, j, _ = R("GET", "/api/library")
        ok("legacy: remote library open", s == 200)
        s, j, _ = R("POST", "/api/auth/login", {"name": "a", "password": "bbbbbbbb"})
        ok("login before setup -> 409", s == 409, (s, j))
        s, j, _ = R("POST", "/api/pair/claim", {"code": "123456"})
        ok("claim before setup -> 409", s == 409)
        s, j, _ = L("POST", "/api/pair/start")
        ok("pair start before setup -> 409", s == 409)
        s, j, _ = R("POST", "/api/auth/setup", {"name": "Jordan", "password": "correct horse"})
        ok("setup from another device refused", s == 403, (s, j))
        s, j, _ = L("POST", "/api/auth/setup", {"name": "Jordan", "password": "short"})
        ok("setup: short password refused", s == 400)
        s, j, _ = L("POST", "/api/auth/setup", {"name": "  ", "password": "correct horse"})
        ok("setup: empty name refused", s == 400)
        s, j, _ = L("POST", "/api/auth/setup", {"name": "Jordan", "password": "correct horse"},
                    headers={"Origin": "http://evil.example"})
        ok("setup with a cross-site Origin refused", s == 403, (s, j))

        print("== setup")
        s, j, hd = L("POST", "/api/auth/setup", {"name": "Jordan", "password": "correct horse", "serverName": "Jordan's Mac"})
        ok("setup ok", s == 200 and j["user"]["role"] == "owner" and len(j["token"]) > 30, j)
        owner_tok = j["token"]; owner_id = j["user"]["id"]
        ok("setup sets HttpOnly cookie", "nimbus_token=" in hd.get("Set-Cookie", "") and "HttpOnly" in hd.get("Set-Cookie", ""))
        s, j, _ = L("POST", "/api/auth/setup", {"name": "Eve", "password": "correct horse"})
        ok("second setup -> 409", s == 409)
        acc = json.loads((data / "accounts.json").read_text())
        ok("accounts.json is 0600", oct((data / "accounts.json").stat().st_mode & 0o777) == "0o600")
        ok("password stored as scrypt hash, not plain", acc["users"][0]["pw"]["alg"] in ("scrypt", "pbkdf2-sha256") and "correct horse" not in json.dumps(acc))
        ok("token not stored (only sha256)", owner_tok not in json.dumps(acc) and len(acc["devices"][0]["tokenHash"]) == 64)
        s, j, _ = L("GET", "/api/auth/state")
        ok("local state: set up, signed in as owner, local", j["setup"] and j["signedIn"] and j["local"] and j["user"]["role"] == "owner", j)
        ok("server name saved", j["server"]["name"] == "Jordan's Mac")
        s, j, _ = L("GET", "/api/profiles")
        ok("existing profile migrated to owner", len(j["profiles"]) == 1 and j["profiles"][0].get("owner") == owner_id, j)
        s, j, _ = L("GET", "/api/state?p=" + p0)
        ok("existing state kept", s == 200 and "movies/x" in j["progress"], j)

        print("== the gate")
        s, j, hd = R("GET", "/api/library")
        ok("remote without token -> 401", s == 401 and j.get("auth") == "required", (s, j))
        s, j, _ = R("GET", "/api/profiles")
        ok("remote profiles -> 401", s == 401)
        s, j, _ = R("POST", "/api/state?p=" + p0, {"progress": {}})
        ok("remote POST -> 401", s == 401)
        s, j, _ = R("POST", "/api/state?p=" + p0, {"progress": {"a": 1}})
        ok("connection usable after refused POST (2nd also 401)", s == 401)
        s, j, _ = R("GET", "/api/status")
        ok("remote /api/status open", s == 200)
        s, b, _ = R("GET", "/", raw=True)
        ok("remote web page open", s == 200 and b"<html" in b.lower())
        s, b, _ = R("GET", "/app.js", raw=True)
        ok("remote static js open", s == 200)
        s, j, _ = R("GET", "/media/movies/whatever.mkv")
        ok("remote /media -> 401", s == 401, s)
        s, j, _ = R("GET", "/subs/movies/whatever.srt")
        ok("remote /subs -> 401", s == 401, s)
        s, j, _ = req("GET", "/api/library", headers={"X-Forwarded-For": "8.8.8.8"})
        ok("proxied loopback (X-Forwarded-For) -> 401", s == 401)
        s, j, _ = req("GET", "/api/library", headers={"Tailscale-Funnel-Request": "?1"})
        ok("Tailscale Funnel -> 401", s == 401)
        s, j, _ = req("GET", "/api/library", headers={"Origin": "http://evil.example"})
        ok("cross-site Origin on loopback -> 401", s == 401)
        s, j, _ = L("GET", "/api/library")
        ok("this computer still open (acts as owner)", s == 200)
        s, j, _ = R("GET", "/api/library", token="nope")
        ok("bad token -> 401", s == 401)
        s, j, _ = R("GET", "/api/library", token=owner_tok)
        ok("Bearer token works", s == 200)
        s, j, _ = R("GET", "/api/library", cookie="nimbus_token=" + owner_tok)
        ok("cookie token works", s == 200)
        s, j, _ = R("GET", "/api/library?t=" + owner_tok)
        ok("?t= token works on GET", s == 200)
        s, j, _ = R("POST", "/api/state?p=%s&t=%s" % (p0, owner_tok), {"progress": {}})
        ok("?t= token ignored on POST", s == 401)
        lib = L("GET", "/api/library")[1]
        vid = None
        for t in lib.get("titles", []):
            for f in (t.get("files") or []):
                u = f.get("url") if isinstance(f, dict) else None
                if u: vid = u; break
            if not vid and t.get("video"): vid = t["video"]
            if vid: break
        if vid:
            s, b, _ = R("GET", vid, raw=True, headers={"Range": "bytes=0-99"})
            ok("stream without token -> 401", s == 401, s)
            sep = "&" if "?" in vid else "?"
            s, b, _ = R("GET", vid + sep + "t=" + owner_tok, raw=True, headers={"Range": "bytes=0-99"})
            ok("stream with ?t= -> 206", s == 206 and len(b) == 100, s)
            s, b, hd = R("HEAD", vid + sep + "t=" + owner_tok, raw=True)
            ok("HEAD stream with ?t= -> 200", s == 200, s)
        else:
            ok("found a video url to test streaming", False, list(lib)[:5])

        print("== login + rate limit")
        s, j, _ = R("POST", "/api/auth/login", {"name": "jordan", "password": "correct horse", "deviceName": "Pixel", "platform": "android"})
        ok("login (case-insensitive name)", s == 200 and j["device"]["name"] == "Pixel" and j["device"]["platform"] == "android", j)
        phone_tok = j["token"]; phone_dev = j["device"]["id"]
        s, j, _ = R("GET", "/api/auth/state", token=phone_tok)
        ok("remote state signed in, not local", j["signedIn"] and not j["local"] and j["device"]["current"], j)
        for i in range(5):
            s, j, hd = R("POST", "/api/auth/login", {"name": "Ghost", "password": "wrong wrong"})
        ok("5 bad logins each 401", s == 401, s)
        s, j, hd = R("POST", "/api/auth/login", {"name": "Ghost", "password": "wrong wrong"})
        ok("6th -> 429 with Retry-After", s == 429 and int(hd.get("Retry-After", 0)) > 0 and j.get("retryAfter"), (s, hd))
        s, j, hd = R("POST", "/api/auth/login", {"name": "Jordan", "password": "correct horse"})
        ok("IP is locked out even with the right password", s == 429)
        # the test shares one IP; wipe the limiter by restarting accounts state: use the debug-free way = wait is too slow,
        # so restart the server (limits are in memory; accounts persist)
        H.stop_all(); H.start_mock(MP); H.start_server(app, env, SP)
        s, j, _ = R("GET", "/api/library", token=phone_tok)
        ok("tokens survive a restart", s == 200)
        s, j, _ = R("GET", "/api/library")
        ok("gate still on after restart", s == 401)

        print("== users, invites, roles")
        s, j, _ = R("GET", "/api/users")
        ok("users list needs sign-in", s == 401, s)
        s, j, _ = R("POST", "/api/users", {"name": "Mum", "role": "member"}, token=phone_tok)
        ok("owner adds member -> invite code", s == 200 and j["user"]["pending"] and re.fullmatch(r"[A-Z2-9]{5}-[A-Z2-9]{5}", j["invite"]["code"]), j)
        mum_id, mum_code = j["user"]["id"], j["invite"]["code"]
        s, j, _ = R("POST", "/api/users", {"name": "mum"}, token=phone_tok)
        ok("duplicate name (any case) -> 409", s == 409)
        s, j, _ = R("POST", "/api/users", {"name": "X", "role": "owner"}, token=phone_tok)
        ok("can't invite a second owner", s == 400)
        s, j, _ = R("POST", "/api/auth/login", {"name": "Mum", "password": "whatever1"})
        ok("pending user can't log in", s == 401)
        s, j, _ = R("POST", "/api/auth/invite/accept", {"code": "AAAAA-AAAAA", "password": "mums password"})
        ok("wrong invite code -> 403", s == 403)
        s, j, _ = R("POST", "/api/auth/invite/accept", {"code": mum_code.lower(), "password": "short"})
        ok("invite: short password -> 400", s == 400)
        s, j, _ = R("POST", "/api/auth/invite/accept", {"code": mum_code.lower().replace("-", " "), "name": "Mum", "password": "mums password", "deviceName": "iPad", "platform": "ios"})
        ok("invite accepted (code case/spacing forgiving)", s == 200 and j["user"]["role"] == "member", j)
        mum_tok = j["token"]
        s, j, _ = R("POST", "/api/auth/invite/accept", {"code": mum_code, "password": "mums password"})
        ok("invite is single use", s == 403)
        # The Python server has three roles (owner / admin / member) and granular grants; "Sis" is a member with every
        # grant there (what the old "admin" became). The Rust port still runs the older model until it is ported.
        PY = True   # both servers run the three-role model (Rust: accounts.rs rolesV 2)
        s, j, _ = R("POST", "/api/users", {"name": "Sis", "role": "member", "perms": {"canAddToServer": True}} if PY else {"name": "Sis", "role": "admin"}, token=phone_tok)
        sis_id, sis_code = j["user"]["id"], j["invite"]["code"]
        s, j, _ = R("POST", "/api/users/%s/invite" % sis_id, token=phone_tok)
        ok("re-issue invite gives a new code", s == 200 and j["invite"]["code"] != sis_code, j)
        s2, j2, _ = R("POST", "/api/auth/invite/accept", {"code": sis_code, "password": "sis password"})
        ok("old invite code dead after re-issue", s2 == 403)
        s, j, _ = R("POST", "/api/auth/invite/accept", {"code": j["invite"]["code"], "name": "Jordan", "password": "sis password"})
        ok("invite can't take an existing name", s == 409, (s, j))
        code = R("POST", "/api/users/%s/invite" % sis_id, token=phone_tok)[1]["invite"]["code"]
        s, j, _ = R("POST", "/api/auth/invite/accept", {"code": code, "password": "sis password"})
        sis_tok = j["token"]
        ok("admin joined", s == 200 and j["user"]["role"] == ("member" if PY else "admin") and j["user"]["name"] == "Sis")
        s, j, _ = R("GET", "/api/users", token=mum_tok)
        ok("member can't list users", s == 403)
        s, j, _ = R("POST", "/api/users", {"name": "Friend"}, token=mum_tok)
        ok("member can't invite", s == 403)
        s, j, _ = R("GET", "/api/users", token=sis_tok)
        ok("admin can't list users (owner / co-owner only)", s == 403)
        s, j, _ = R("GET", "/api/users", token=phone_tok)
        ok("owner lists users, no secrets", s == 200 and len(j["users"]) == 3 and not any("pw" in u or "tokenHash" in json.dumps(u) for u in j["users"]), j)
        ok("users carry rank, perms, canEdit", all("perms" in u and "rank" in u for u in j["users"])
           and [u["canEdit"] for u in j["users"] if u["role"] == "owner"] == [False], j)
        s, j, _ = R("POST", "/api/users", {"name": "A2", "role": "admin"}, token=sis_tok)
        ok("admin can't create admins", s == 403)
        s, j, _ = R("PATCH", "/api/users/" + mum_id, {"role": "admin"}, token=sis_tok)
        ok("admin can't change roles", s == 403)
        s, j, _ = R("PATCH", "/api/users/" + mum_id, {"role": "admin"}, token=phone_tok)
        ok("owner promotes", s == 200 and j["user"]["role"] == "admin")
        s, j, _ = R("PATCH", "/api/users/" + mum_id, {"role": "member"}, token=phone_tok)
        ok("owner demotes", s == 200 and j["user"]["role"] == "member")
        s, j, _ = R("PATCH", "/api/users/" + owner_id, {"role": "member"}, token=phone_tok)
        ok("owner role can't be patched", s == 403)
        s, j, _ = R("DELETE", "/api/users/" + owner_id, token=sis_tok)
        ok("owner can't be removed", s == 403)
        s, j, _ = R("DELETE", "/api/users/u0000000000", token=phone_tok)
        ok("unknown user -> 404", s == 404)

        print("== manage rights")
        s, j, _ = R("GET", "/api/browse?path=/", token=mum_tok)
        ok("member can't browse server folders", s == 403, s)
        s, j, _ = R("GET", "/api/browse?path=/", token=sis_tok)
        ok("admin can't browse server folders either (server settings are owner / co-owner)", s == 403, (s, j))
        s, j, _ = R("GET", "/api/library/sizes", token=sis_tok)
        ok("admin can manage the library (sizes)", s == 200, (s, j))
        s, j, _ = R("GET", "/api/prowlarr/config", token=phone_tok)
        ok("signed-in owner can use prowlarr from another device", s == 200, (s, j))
        s, j, _ = R("GET", "/api/prowlarr/config", token=mum_tok)
        ok("member: prowlarr search is open to everyone signed in (python) / refused (rust)", s == (200 if PY else 403) and (not PY or j.get("canGrab") is False and j.get("url") == ""), (s, j))
        s, j, _ = R("GET", "/api/prowlarr/config", token=phone_tok, headers={"Origin": "http://evil.example"})
        ok("cross-site prowlarr request refused", s == 403)
        print("== ranks and permissions")
        st = R("GET", "/api/auth/state", token=mum_tok)[1]["user"]
        ok("member defaults: no add/delete/manage", (not any(st["perms"].values()) if PY else st["perms"] == {"canAddToServer": False, "canDeleteFromServer": False, "canManageUsers": False}) and st["rank"] == 0, st)
        st = R("GET", "/api/auth/state", token=sis_tok)[1]["user"]
        ok("admin defaults: add only", (all(st["perms"][k] for k in ("download", "upload", "editLibrary", "approveRequests", "convert", "canAddToServer")) and not any(st["perms"][k] for k in ("delete", "settings", "users", "canDeleteFromServer", "canManageUsers")) and st["rank"] == 0) if PY else (st["perms"] == {"canAddToServer": True, "canDeleteFromServer": False, "canManageUsers": False} and st["rank"] == 1), st)
        st = L("GET", "/api/auth/state")[1]["user"]
        ok("owner has everything", all(st["perms"].values()) and st["rank"] == 3)
        s, j, _ = R("PATCH", "/api/users/" + mum_id, {"perms": {"canAddToServer": True}}, token=phone_tok)
        ok("owner gives a member canAddToServer", s == 200 and j["user"]["perms"]["canAddToServer"] is True, j)
        ok("...member can now manage + use prowlarr", R("GET", "/api/library/sizes", token=mum_tok)[0] == 200 and R("GET", "/api/prowlarr/config", token=mum_tok)[0] == 200)
        R("PATCH", "/api/users/" + mum_id, {"perms": {"canAddToServer": False}}, token=phone_tok)
        ok("...and not after it's taken away", R("GET", "/api/browse?path=/", token=mum_tok)[0] == 403)
        s, j, _ = R("PATCH", "/api/users/" + sis_id, {"perms": {"canAddToServer": False}}, token=phone_tok)
        ok("owner takes canAddToServer from an admin", s == 200 and R("GET", "/api/browse?path=/", token=sis_tok)[0] == 403)
        R("PATCH", "/api/users/" + sis_id, {"perms": {"canAddToServer": True}}, token=phone_tok)
        s, j, _ = R("PATCH", "/api/users/" + mum_id, {"perms": {"canManageUsers": True}}, token=phone_tok)
        ok("canManageUsers never applies below co-owner", (s == 400 if PY else s == 200 and j["user"]["perms"]["canManageUsers"] is False) and R("GET", "/api/users", token=mum_tok)[0] == 403, j)
        s, j, _ = R("PATCH", "/api/users/" + mum_id, {"perms": {"canFly": True}}, token=phone_tok)
        ok("unknown permission -> 400", s == 400)
        s, j, _ = R("POST", "/api/users", {"name": "Co", "role": "coowner"}, token=phone_tok)
        co_id = j["user"]["id"]
        co_tok = R("POST", "/api/auth/invite/accept", {"code": j["invite"]["code"], "password": "co password"})[1]["token"]
        st = R("GET", "/api/auth/state", token=co_tok)[1]["user"]
        ok("co-owner: rank 2, all perms", st["rank"] == 2 and all(st["perms"].values()), st)
        ok("co-owner lists users", R("GET", "/api/users", token=co_tok)[0] == 200)
        s, j, _ = R("POST", "/api/users", {"name": "Co2", "role": "coowner"}, token=co_tok)
        ok("co-owner can't add another co-owner", s == 403)
        s, j, _ = R("POST", "/api/users", {"name": "Kid", "role": "member"}, token=co_tok)
        kid_id = j["user"]["id"]
        ok("co-owner adds a member", s == 200)
        s, j, _ = R("PATCH", "/api/users/" + sis_id, {"role": "coowner"}, token=co_tok)
        ok("co-owner can't promote to their own rank", s == 403)
        s, j, _ = R("PATCH", "/api/users/" + owner_id, {"perms": {"canAddToServer": False}}, token=co_tok)
        ok("co-owner can't touch the owner", s == 403)
        s, j, _ = R("PATCH", "/api/users/" + co_id, {"role": "member"}, token=co_tok)
        ok("nobody changes their own rank", s == 403)
        s, j, _ = R("PATCH", "/api/users/" + mum_id, {"role": "admin"}, token=co_tok)
        ok("co-owner promotes member to admin (rust) / an admin can't make another admin (python)", s == 403 if PY else s == 200 and j["user"]["role"] == "admin", (s, j))
        R("PATCH", "/api/users/" + mum_id, {"role": "member"}, token=co_tok)
        s, j, _ = R("DELETE", "/api/users/" + owner_id, token=co_tok)
        ok("co-owner can't remove the owner", s == 403)
        s, j, _ = R("DELETE", "/api/users/" + kid_id, token=co_tok)
        ok("co-owner removes a member", s == 200)
        s, j, _ = R("POST", "/api/auth/settings", {"serverName": "Renamed"}, token=co_tok)
        ok("co-owner changes server settings", s == 200 and j["server"]["name"] == "Renamed")
        s, j, _ = R("DELETE", "/api/users/" + co_id, token=phone_tok)
        ok("owner removes the co-owner", s == 200 and R("GET", "/api/users", token=co_tok)[0] == 401)
        s, j, _ = L("GET", "/api/prowlarr/config")
        ok("prowlarr works on this computer", s == 200, (s, j))

        print("== per-user profiles and state")
        s, j, _ = R("GET", "/api/profiles", token=mum_tok)
        ok("new member starts with no profiles", s == 200 and j["profiles"] == [])
        s, j, _ = R("POST", "/api/profiles", {"action": "create", "name": "Mum", "color": 0, "face": 0}, token=mum_tok)
        pm = j["profiles"][0]["id"]
        ok("member creates own profile", s == 200 and len(j["profiles"]) == 1 and j["profiles"][0]["owner"] == mum_id)
        s, j, _ = R("GET", "/api/profiles", token=phone_tok)
        ok("owner doesn't see member's profile", pm not in [p["id"] for p in j["profiles"]], j)   # owner's phone may be empty (new devices start with no profiles)
        s, j, _ = R("GET", "/api/state?p=" + p0, token=mum_tok)
        ok("member can't read owner's state", s == 403, (s, j))
        s, j, _ = R("POST", "/api/state?p=" + p0, {"progress": {"movies/x": {"t": 99, "d": 100}}}, token=mum_tok)
        ok("member can't write owner's state", s == 403)
        s, j, _ = R("POST", "/api/lists?p=" + p0, {"action": "create", "title": "hax"}, token=mum_tok)
        ok("member can't touch owner's lists", s == 403)
        s, j, _ = R("GET", "/api/recs?p=" + p0, token=mum_tok)
        ok("member can't read owner's recs", s == 403)
        s, j, _ = R("POST", "/api/profiles", {"action": "delete", "id": p0}, token=mum_tok)
        s2, j2, _ = L("GET", "/api/state?p=" + p0)
        ok("member can't delete owner's profile", len(L("GET", "/api/profiles")[1]["profiles"]) == 1 and "movies/x" in j2["progress"])
        s, j, _ = R("POST", "/api/profiles", {"action": "update", "id": p0, "name": "pwned"}, token=mum_tok)
        ok("member can't rename owner's profile", L("GET", "/api/profiles")[1]["profiles"][0]["name"] == "Capy")
        s, j, _ = R("POST", "/api/state?p=" + pm, {"ratings": {"movie:1": 9}}, token=mum_tok)
        s, j, _ = R("GET", "/api/state?p=" + pm, token=mum_tok)
        ok("member's own state works", s == 200, j)
        s, j, _ = L("GET", "/api/state?p=" + pm)
        ok("even this computer (owner) can't open a member's profile", s == 403)
        for i in range(10):
            s, j, _ = R("POST", "/api/profiles", {"action": "create", "name": "k%d" % i}, token=mum_tok)
        ok("profile cap is 10 per account", s == 400 and len(R("GET", "/api/profiles", token=mum_tok)[1]["profiles"]) == 10, (s, j))
        s, j, _ = L("POST", "/api/profiles", {"action": "create", "name": "Second"})
        ok("owner unaffected by member's cap", s == 200 and len(j["profiles"]) == 2)
        s, j, _ = R("POST", "/api/profiles", {"action": "delete", "id": pm}, token=mum_tok)
        ok("member deletes own profile from a remote device", s == 200 and len(j["profiles"]) == 9, (s, j))

        print("== pairing")
        s, j, _ = R("POST", "/api/pair/start")
        ok("pair start needs sign-in", s == 401)
        s, j, _ = R("POST", "/api/pair/start", token=mum_tok)
        ok("pair start: code + link", s == 200 and re.fullmatch(r"\d{3} \d{3}( \d{3})?", j["code"]) and j["qr"].startswith("nimbus://pair?"), j)   # 9 digits (Rust), 6 (Python)
        code = j["code"]; link = j["qr"]
        ok("link carries urls, code, server id", "c=" + code.replace(" ", "") in link and "s=" in link and "u=http" in link, link)
        ok("expires in ~5 min", 200 < j["expires"] - time.time() <= 301)
        s, b, hd = R("GET", "/api/pair/qr.svg?code=" + code.replace(" ", ""), token=mum_tok, raw=True)
        ok("qr.svg served", s == 200 and b.startswith(b"<svg") and hd.get("Content-Type") == "image/svg+xml", s)
        try:
            import cv2, numpy as np
            # rebuild the picture from the SVG the server sent (works for either server), then let OpenCV read it
            vb = int(re.search(rb'viewBox="0 0 (\d+) ', b).group(1))
            img = np.full((vb * 8, vb * 8), 255, np.uint8)
            for x, y, w in re.findall(rb"M(\d+) (\d+)h(\d+)v1", b):
                x, y, w = int(x), int(y), int(w)
                img[y * 8:(y + 1) * 8, x * 8:(x + w) * 8] = 0
            val = cv2.QRCodeDetector().detectAndDecode(img)[0]
            ok("QR decodes back to the pairing link (OpenCV)", val == link, val[:60])
            cells = len(re.findall(rb"M\d+ \d+h", b))
            ok("svg has modules", cells > 50)
        except ImportError:
            print("  (cv2 not available: QR decode check skipped)")
        s, b, _ = R("GET", "/api/pair/qr.svg?code=" + code.replace(" ", ""), token=phone_tok, raw=True)
        ok("someone else's code has no QR", s == 404)
        s, j, _ = R("POST", "/api/pair/claim", {"code": code, "deviceName": "Fold", "platform": "android"})
        ok("claim -> token for the code's owner", s == 200 and j["user"]["id"] == mum_id and j["device"]["name"] == "Fold" and j["server"]["id"], j)
        fold_tok = j["token"]
        ok("claimed token works", R("GET", "/api/profiles", token=fold_tok)[0] == 200)
        s, j, _ = R("POST", "/api/pair/claim", {"code": code})
        ok("code is single use", s == 403)
        c1 = R("POST", "/api/pair/start", token=mum_tok)[1]["code"]
        c2 = R("POST", "/api/pair/start", token=mum_tok)[1]["code"]
        s, j, _ = R("POST", "/api/pair/claim", {"code": c1}) if c1 != c2 else (403, {}, {})
        ok("a new code replaces the old one", s == 403)
        # c2 is live; 1 failure so far from this IP. Three more wrong guesses -> 4 strikes against c2, then it must still work;
        c3 = R("POST", "/api/pair/start", token=phone_tok)[1]["code"]
        wrong = "000000" if "000000" not in (c2.replace(" ", ""), c3.replace(" ", "")) else "111111"
        for i in range(3):
            s, j, _ = R("POST", "/api/pair/claim", {"code": wrong})
        ok("wrong codes -> 403", s == 403)
        s, j, hd = R("POST", "/api/pair/claim", {"code": c3})
        ok("then the IP is locked out: 429", s == 429 and hd.get("Retry-After"), (s, j))
        H.stop_all(); H.start_mock(MP); H.start_server(app, env, SP)   # clear the in-memory limiter
        s, j, _ = R("POST", "/api/pair/claim", {"code": c3})
        ok("codes don't survive a restart", s == 403)
        H.stop_all(); H.start_mock(MP); H.start_server(app, env, SP)
        c4 = R("POST", "/api/pair/start", token=phone_tok)[1]["code"].replace(" ", "")
        wrong = "000000" if c4 != "000000" else "111111"
        for i in range(4):
            R("POST", "/api/pair/claim", {"code": wrong})
        s, j, _ = R("POST", "/api/pair/claim", {"code": c4})
        ok("code survives 4 wrong guesses", s == 200, (s, j))
        H.stop_all(); H.start_mock(MP); H.start_server(app, env, SP)
        c5 = R("POST", "/api/pair/start", token=phone_tok)[1]["code"].replace(" ", "")
        wrong = "000000" if c5 != "000000" else "111111"
        for i in range(5):
            req("POST", "/api/pair/claim", {"code": wrong}, headers={"Host": "10.0.0.%d:1" % i})
        H.stop_all(); H.start_mock(MP); H.start_server(app, env, SP)
        s, j, _ = R("POST", "/api/pair/claim", {"code": c5})
        ok("(restart) dead code stays dead", s == 403)

        print("== devices")
        s, j, _ = R("GET", "/api/devices", token=mum_tok)
        names = sorted(d["name"] for d in j["devices"])
        ok("devices: only mine, current first", s == 200 and names == ["Fold", "iPad"] and j["devices"][0]["current"] and j["devices"][0]["name"] == "iPad", j)
        fold_id = [d["id"] for d in j["devices"] if d["name"] == "Fold"][0]
        s, j, _ = R("DELETE", "/api/devices/" + fold_id, token=sis_tok)
        ok("admin can't revoke someone else's device", s == 404)
        s, j, _ = R("DELETE", "/api/devices/" + fold_id, token=mum_tok)
        ok("revoke own device", s == 200)
        ok("revoked token dead", R("GET", "/api/profiles", token=fold_tok)[0] == 401)
        s, j, _ = L("GET", "/api/devices")
        ok("this computer lists the owner's devices", s == 200 and any(d["name"] == "Pixel" for d in j["devices"]), j)

        print("== password change, logout")
        s, j, _ = R("POST", "/api/auth/password", {"current": "nope nope", "new": "new password 1"}, token=mum_tok)
        ok("wrong current password -> 403", s == 403)
        mum2 = R("POST", "/api/auth/login", {"name": "Mum", "password": "mums password", "deviceName": "TV"})[1]["token"]
        s, j, _ = R("POST", "/api/auth/password", {"current": "mums password", "new": "short"}, token=mum_tok)
        ok("weak new password -> 400", s == 400)
        s, j, _ = R("POST", "/api/auth/password", {"current": "mums password", "new": "new password 1"}, token=mum_tok)
        ok("password changed", s == 200)
        ok("this device stays signed in", R("GET", "/api/profiles", token=mum_tok)[0] == 200)
        ok("other devices signed out", R("GET", "/api/profiles", token=mum2)[0] == 401)
        ok("old password dead", R("POST", "/api/auth/login", {"name": "Mum", "password": "mums password"})[0] == 401)
        s, j, _ = R("POST", "/api/auth/login", {"name": "Mum", "password": "new password 1"})
        ok("new password works", s == 200)
        t3 = j["token"]
        s, j, hd = R("POST", "/api/auth/logout", token=t3)
        ok("logout clears cookie", s == 200 and "Max-Age=0" in hd.get("Set-Cookie", ""))
        ok("logged-out token dead", R("GET", "/api/profiles", token=t3)[0] == 401)

        print("== requireLocalSignIn")
        s, j, _ = R("POST", "/api/auth/settings", {"requireLocalSignIn": True}, token=sis_tok)
        ok("only owner changes settings", s == 403)
        s, j, _ = L("POST", "/api/auth/settings", {"requireLocalSignIn": True})
        ok("owner turns on local sign-in", s == 200 and j["requireLocalSignIn"] is True)
        s, j, _ = L("GET", "/api/library")
        ok("now this computer needs a token too", s == 401)
        s, j, _ = L("GET", "/api/auth/state")
        ok("state: local false, not signed in", j["setup"] and not j["signedIn"] and not j["local"], j)
        s, j, _ = L("GET", "/api/library", token=owner_tok)
        ok("token from setup works locally", s == 200)
        s, j, _ = L("GET", "/api/browse?path=/", token=mum_tok)
        ok("a member at this computer can't manage", s == 403)
        s, j, _ = L("GET", "/api/prowlarr/config", token=mum_tok)
        ok("a member at this computer: prowlarr search open (python) / refused (rust)", s == (200 if PY else 403), (s, j))
        s, j, _ = L("POST", "/api/auth/settings", {"requireLocalSignIn": False}, token=owner_tok)
        ok("owner turns it off again", s == 200 and L("GET", "/api/library")[0] == 200)

        print("== removing people, deleting accounts")
        sp = R("POST", "/api/profiles", {"action": "create", "name": "SisP"}, token=sis_tok)[1]["profiles"][0]["id"]
        R("POST", "/api/state?p=" + sp, {"progress": {"movies/y": {"t": 1, "d": 2}}}, token=sis_tok)
        ok("sis state file exists", (data / "state" / (sp + ".json")).exists())
        s, j, _ = R("DELETE", "/api/users/" + sis_id, token=mum_tok)
        ok("member can't remove people", s == 403)
        s, j, _ = R("DELETE", "/api/users/" + sis_id, token=phone_tok)
        ok("owner removes admin", s == 200)
        ok("removed user's token dead", R("GET", "/api/profiles", token=sis_tok)[0] == 401)
        ok("removed user's profiles + state gone", not (data / "state" / (sp + ".json")).exists()
           and sp not in [p["id"] for p in json.loads((data / "profiles.json").read_text())["profiles"]])
        s, j, _ = R("DELETE", "/api/auth/account", {"password": "wrong pass", "confirm": "Mum"}, token=mum_tok)
        ok("delete account: wrong password -> 403", s == 403)
        s, j, _ = R("DELETE", "/api/auth/account", {"password": "new password 1", "confirm": "nope"}, token=mum_tok)
        ok("delete account: must type the name", s == 400)
        s, j, _ = R("DELETE", "/api/auth/account", {"password": "correct horse", "confirm": "Jordan"}, token=phone_tok)
        ok("owner can't leave while others exist", s == 409, (s, j))
        s, j, _ = R("DELETE", "/api/auth/account", {"password": "new password 1", "confirm": "mum"}, token=mum_tok)
        ok("member deletes own account", s == 200 and j["setup"] is True, j)
        ok("their token is dead, profiles gone", R("GET", "/api/profiles", token=mum_tok)[0] == 401
           and all(p.get("owner") == owner_id for p in json.loads((data / "profiles.json").read_text())["profiles"]))
        # transfer
        code = R("POST", "/api/users", {"name": "Heir"}, token=phone_tok)[1]
        heir_tok = R("POST", "/api/auth/invite/accept", {"code": code["invite"]["code"], "password": "heir password"})[1]["token"]
        s, j, _ = R("DELETE", "/api/auth/account", {"password": "correct horse", "confirm": "Jordan", "transferTo": code["user"]["id"]}, token=phone_tok)
        ok("owner leaves after handing over", s == 200 and j["setup"] is True, j)
        s, j, _ = R("GET", "/api/auth/state", token=heir_tok)
        ok("heir is now owner", j["user"]["role"] == "owner")
        s, j, _ = L("GET", "/api/auth/state")
        ok("this computer now acts as the new owner", j["user"]["name"] == "Heir")
        R("POST", "/api/profiles", {"action": "create", "name": "HP"}, token=heir_tok)
        s, j, _ = R("DELETE", "/api/auth/account", {"password": "heir password", "confirm": "Heir"}, token=heir_tok)
        ok("last account deleted -> server back to no accounts", s == 200 and j["setup"] is False, j)
        s, j, _ = R("GET", "/api/library")
        ok("gate is off again", s == 200)
        s, j, _ = L("GET", "/api/auth/state")
        ok("state: not set up", j["setup"] is False)
        s, j, _ = L("POST", "/api/auth/setup", {"name": "Again", "password": "another pass"})
        ok("can set up again", s == 200)

        print("== encoded params, damaged file")
        again = L("GET", "/api/auth/state")[1]["user"]["id"]
        mine = L("GET", "/api/profiles")[1]["profiles"]
        ok("profiles left by the deleted owner are adopted at the next setup", len(mine) == 1 and all(p["owner"] == again for p in mine), mine)
        p0 = mine[0]["id"]
        tok = R("POST", "/api/auth/login", {"name": "Again", "password": "another pass"})[1]["token"]
        code = R("POST", "/api/users", {"name": "Bob"}, token=tok)[1]["invite"]["code"]
        bob = R("POST", "/api/auth/invite/accept", {"code": code, "password": "bobs password"})[1]["token"]
        s, j, _ = R("GET", "/api/state?%70=" + p0, token=bob)
        ok("percent-encoded p= can't dodge the profile check", s == 403, (s, j))
        s, j, _ = R("GET", "/api/state?p=&p=" + p0, token=bob)
        ok("repeated p= can't dodge the profile check", s in (400, 403), (s, j))
        s, j, _ = R("GET", "/api/library?%74=" + bob)
        ok("percent-encoded t= still signs in", s == 200)
        H.stop_all()
        good = (data / "accounts.json").read_text()
        (data / "accounts.json").write_text("{broken")
        H.start_mock(MP); H.start_server(app, env, SP)
        ok("damaged file: falls back to the .bak copy, still gated", R("GET", "/api/library")[0] == 401 and R("GET", "/api/library", token=tok)[0] in (200, 401))
        H.stop_all()
        (data / "accounts.json").write_text("{broken"); (data / "accounts.json.bak").write_text("also broken")
        H.start_mock(MP); H.start_server(app, env, SP)
        s, j, _ = R("GET", "/api/library", token=tok)
        ok("damaged file + no backup: other devices get 503, never open access", s == 503, (s, j))
        ok("...static page still loads", R("GET", "/", raw=True)[0] == 200)
        s, j, _ = L("GET", "/api/auth/state")
        ok("...state says damaged, not set up", j.get("damaged") is True and j["setup"] is False, j)
        ok("...this computer still works", L("GET", "/api/library")[0] == 200)
        s, j, _ = L("POST", "/api/auth/setup", {"name": "Again", "password": "another pass"})
        ok("...setting up again needs an explicit start-fresh", s == 409 and not (data / "accounts.json.damaged").exists(), (s, j))
        s, j, _ = L("POST", "/api/auth/setup", {"name": "Again", "password": "another pass", "replaceDamaged": True})
        ok("...setting up again works and keeps the damaged file aside", s == 200 and (data / "accounts.json.damaged").exists())
        ok("...profiles come back to the new owner", len(L("GET", "/api/profiles")[1]["profiles"]) == 1)
        ok("...gate is on again", R("GET", "/api/library")[0] == 401 and not L("GET", "/api/auth/state")[1]["damaged"])

        print("== junk input")
        for path in ("/api/auth/login", "/api/auth/setup", "/api/pair/claim", "/api/auth/invite/accept", "/api/users", "/api/auth/password"):
            h = http.client.HTTPConnection("127.0.0.1", SP, timeout=10)
            h.request("POST", path, body=b"{not json", headers={"Content-Type": "application/json"})
            r = h.getresponse(); r.read(); h.close()
            if r.status >= 500: ok("junk JSON to %s no 500" % path, False, r.status)
        ok("junk JSON never 500s", True)
        s, j, _ = L("POST", "/api/auth/login", {"name": ["x"], "password": {"a": 1}})
        ok("wrong types -> 4xx", 400 <= s < 500, s)
        h = http.client.HTTPConnection("127.0.0.1", SP, timeout=10)
        h.request("POST", "/api/auth/login", body=b"x" * 10000, headers={"Content-Type": "application/json"})
        r = h.getresponse(); r.read(); h.close()
        ok("oversized body -> 400", r.status == 400)
        s, j, _ = L("GET", "/api/auth/nothing")
        ok("unknown auth endpoint -> 404", s == 404)
        s, j, _ = L("DELETE", "/api/library")
        ok("DELETE on other paths -> 404", s == 404)
        s, j, _ = L("PATCH", "/api/library")
        ok("PATCH on other paths -> 404", s == 404)
        log = (app / "qa_server.log").read_text()
        ok("no tracebacks in server log", "Traceback" not in log, log[-600:])
    finally:
        H.stop_all()
    print("\n%d passed, %d failed" % (PASS, FAIL))
    sys.exit(1 if FAIL else 0)

if __name__ == "__main__":
    main()
