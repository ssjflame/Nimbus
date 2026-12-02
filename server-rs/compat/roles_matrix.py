"""Role matrix: every route in server.py x every kind of caller -> allowed or refused, as API_NOTES.md says.

    python3 roles_matrix.py                                                  # the Python server
    NIMBUS_SERVER_BIN=../target/release/nimbus-server python3 roles_matrix.py  # the Rust port

Against the Rust port a route that is not ported yet must still refuse the right people (src/unported.rs); it then
answers 404 {"unported": true}, which is counted and listed at the end. Two things are skipped for the Rust port and
said so in the output: the "from the internet" callers (they need remote.rs) and the open /api/link/info route."""
import http.client, json, os, re, subprocess, sys, time, urllib.parse
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import harness as H

MP, SP, TLSP = 9957, 8957, 8958
PASS = FAIL = 0
FAILS = []
def ok(name, cond, extra=""):
    global PASS, FAIL
    if cond: PASS += 1
    else: FAIL += 1; FAILS.append(name); print("  FAIL", name, extra)

LAN = {"Host": "192.168.1.50:%d" % SP}
NET = {"Host": "nimbus.example.org:%d" % TLSP, "X-QA-Peer": "93.184.216.34"}

def req(method, path, body=None, token=None, headers=None):
    h = http.client.HTTPConnection("127.0.0.1", SP, timeout=60)
    hd = dict(headers or {})
    data = None
    if method in ("POST", "DELETE", "PATCH"):
        data = json.dumps(body if body is not None else {}).encode(); hd["Content-Type"] = "application/json"
    if token: hd["Authorization"] = "Bearer " + token
    try:
        h.request(method, urllib.parse.quote(path, safe="/?&=%{}:"), body=data, headers=hd)
        r = h.getresponse(); b = r.read(200000)
        st = r.status
    except Exception as e:
        return 599, {"_err": str(e)}
    finally:
        h.close()
    try: j = json.loads(b or b"null")
    except Exception: j = {"_raw": b[:80]}
    return st, j

FILM = "movies/Test Film (2020)/Test Film (2020).mkv"
SRT = "movies/Test Film (2020)/Test Film (2020).en.srt"
RUST = bool(H.BIN)
UNPORTED = set()
RUST_SKIP = {("GET", "/api/link/info"), ("POST", "/api/vpn/settings"), ("POST", "/api/vpn/qbt/bind"), ("POST", "/api/vpn/connect"), ("POST", "/api/vpn/open")}   # open in the Python server (linked.py answers before the sign-in gate)
# level: open < user < add < delete/admin ; local = this computer only (and an owner)
G, P = "GET", "POST"
ROUTES = [
 # handoff.py: profiles on devices, hand-off codes, roaming profiles
 (G, "/api/handoff/me", None, "user"), (G, "/api/handoff/pending", None, "user"), (G, "/api/handoff/request?id=x", None, "user"),
 (G, "/api/handoff/devices", None, "admin"), (G, "/api/profiles/find?uuid=x", None, "user"), (G, "/api/profiles/export?p={P}", None, "user"),
 (P, "/api/handoff/request", {"profile": "p0"}, "user"), (P, "/api/handoff/approve", {}, "user"), (P, "/api/handoff/deny", {}, "user"),
 (P, "/api/handoff/settings", {}, "admin"), (P, "/api/handoff/devices/x", {}, "admin"), (P, "/api/profiles/import", {}, "user"),
 (G, "/api/link/info", None, "open"), (G, "/api/link/status", None, "admin"), (G, "/api/link/sharing", None, "admin"), (G, "/api/link/selftest", None, "admin"),
 (G, "/api/link/hidden", None, "user"), (G, "/api/link/targets", None, "user"), (G, "/api/link/play?video=x", None, "user"),
 (G, "/linked/nobody/media/x.mkv", None, "user"),
 (P, "/api/link/code", {}, "admin"), (P, "/api/link/join", {"code": "1"}, "admin"), (P, "/api/link/connect", {"id": "x"}, "admin"),
 (P, "/api/link/approve", {"id": "x"}, "admin"), (P, "/api/link/rekey", {"id": "x"}, "admin"), (P, "/api/link/remove", {"id": "x"}, "admin"), (P, "/api/link/settings", {}, "admin"),
 (P, "/api/link/sharing", {}, "admin"), (P, "/api/link/grant", {"id": "x"}, "admin"),
 (P, "/api/link/hide", {"id": "linked:x/y"}, "user"), (P, "/api/link/unhide", {"id": "linked:x/y"}, "user"), (P, "/api/link/send", {"target": "x"}, "user"),
 (G, "/", None, "open"), (G, "/api/status", None, "open"), (G, "/api/ping", None, "open"), (G, "/api/auth/state", None, "open"),
 (G, "/api/art?ids=movie:603", None, "user"), (G, "/api/art/candidates?id=movie:603", None, "user"), (G, "/api/bars?video=" + FILM, None, "user"),
 (G, "/api/catalog/rows?page=home", None, "user"), (G, "/api/epthumb?v=x", None, "user"), (G, "/api/fanart/config", None, "user"),
 (G, "/api/franchises", None, "user"), (G, "/api/franchises/search?q=star", None, "user"), (G, "/api/genres", None, "user"),
 (G, "/api/library", None, "user"), (G, "/api/library/filter", None, "user"), (G, "/api/lists?p={P}", None, "user"),
 (G, "/api/markers?v=" + FILM, None, "user"), (G, "/api/markers/prefetch?title=x", None, "user"), (G, "/api/markers/status", None, "user"),
 (G, "/api/media-info", None, "user"), (G, "/api/mediainfo?v=" + FILM, None, "user"), (G, "/api/play?v=" + FILM, None, "user"),
 (G, "/api/profiles", None, "user"), (G, "/api/ratings", None, "user"), (G, "/api/recs?p={P}", None, "user"), (G, "/api/recs/profile?p={P}", None, "user"),
 (G, "/api/shows/missing?id=x", None, "user"), (G, "/api/state?p={P}", None, "user"), (G, "/api/stream?v=nope", None, "user"),
 (G, "/api/subs/config", None, "user"), (G, "/api/subs/list?video=" + FILM, None, "user"), (G, "/api/subs/syncstatus?path=x", None, "user"),
 (G, "/api/subtrack?v=nope&i=0", None, "user"), (G, "/api/sync?p={P}", None, "user"), (G, "/api/thumb?v=nope", None, "user"),
 (G, "/api/tidy/status", None, "user"), (G, "/img?u=x", None, "open"), (G, "/media/" + FILM, None, "user"), (G, "/subs/" + SRT, None, "user"),
 (G, "/api/no-such-endpoint", None, "user"), (G, "/api/devices", None, "user"), (G, "/api/auth/2fa", None, "user"), (G, "/api/auth/notices", None, "open"),
 (G, "/api/library/sizes", None, "anygrant"), (G, "/api/folders", None, "user"), (G, "/api/prowlarr/config", None, "user"),
 (G, "/api/prowlarr/search?q=x&kind=movie", None, "user"), (G, "/api/prowlarr/indexers", None, "user"),
 (G, "/api/prowlarr/episode?id=x", None, "user"), (G, "/api/prowlarr/complete?id=x", None, "user"),   # search: everyone signed in (perm2)
 (G, "/api/subs/search?video=" + FILM, None, "editLibrary"), (G, "/api/tidy/search?q=dune&kind=movie", None, "editLibrary"),
 (G, "/api/browse", None, "admin"), (G, "/api/backup", None, "admin"), (G, "/api/backups", None, "admin"), (G, "/api/remote/status", None, "admin"), (G, "/api/presence", None, "admin"),
 (G, "/api/encode/caps", None, "convert"), (G, "/api/encode/queue", None, "convert"), (G, "/api/encode/defaults", None, "convert"),
 (G, "/api/encode/estimate?id=x", None, "convert"), (G, "/api/encode/log?id=x", None, "convert"), (G, "/api/encode/tracks?id=x", None, "convert"),
 (G, "/api/users", None, "admin"), (G, "/api/stream/status", None, "admin"), (G, "/api/perf", None, "local"), (G, "/api/awake", None, "local"),
 (G, "/api/activity", None, "admin"), (G, "/api/activity?kind=watch", None, "admin"), (G, "/api/parental", None, "user"),
 (G, "/api/avatars", None, "user"), (G, "/api/avatars/u/nope.png", None, "user"), (G, "/api/stream/qualities?video=" + FILM, None, "user"),
 (G, "/api/stream/settings", None, "user"), (G, "/api/stream/aaaaaaaaaaaaaaaaaaaa/master.m3u8", None, "user"),
 (P, "/api/stream/start", {"video": "nope"}, "user"), (P, "/api/stream/stop", {}, "user"), (P, "/api/stream/settings", {}, "admin"),
 (P, "/api/profiles/{P}/avatar", {"remove": True}, "user"),
 (P, "/api/bars/playing", {}, "user"), (P, "/api/lists?p={P}", {}, "user"), (P, "/api/profiles", {"action": "noop"}, "user"),
 (P, "/api/recs/rate?p={P}", {}, "user"), (P, "/api/recs/feedback?p={P}", {}, "user"), (P, "/api/recs/settings?p={P}", {}, "user"),
 (P, "/api/state?p={P}", {}, "user"), (P, "/api/subs/autosync", {}, "user"), (P, "/api/subs/offset", {}, "user"),
 (P, "/api/sync?p={P}", {"changes": []}, "user"), (P, "/api/pair/start", {}, "user"),
 (P, "/api/art/pin", {}, "editLibrary"), (P, "/api/autothumb", {}, "editLibrary"), (P, "/api/episodes", {}, "editLibrary"), (P, "/api/episodes/tmdb", {"id": "x"}, "editLibrary"),
 (P, "/api/markers", {}, "editLibrary"), (P, "/api/prowlarr/grab", {"id": "x"}, "download"), (P, "/api/subs/auto", {"video": "x"}, "editLibrary"),
 (P, "/api/subs/delete", {"path": "x"}, "editLibrary"), (P, "/api/subs/download", {"video": "x", "id": "x"}, "editLibrary"),
 (P, "/api/tidy", {}, "editLibrary"), (P, "/api/tidy/apply", {}, "editLibrary"), (P, "/api/tidy/undo", {}, "editLibrary"), (P, "/api/titles", {}, "upload"),
 (P, "/api/titles/update", {}, "editLibrary"), (P, "/api/tmdb", {"id": "x"}, "editLibrary"), (P, "/api/upload", {}, "upload"),
 (P, "/api/library/delete", {"items": []}, "delete"),
 (P, "/api/backup/import", {}, "admin"), (P, "/api/config", {}, "admin"), (P, "/api/encode/control", {}, "convert"),
 (P, "/api/encode/defaults", {}, "admin"), (P, "/api/encode/estimate", {}, "convert"), (P, "/api/encode/queue", {}, "convert"),
 (P, "/api/encode/tracks", {}, "convert"), (P, "/api/fanart/config", {}, "admin"), (P, "/api/folders", {}, "admin"),
 (P, "/api/prowlarr/config", {"url": "x"}, "admin"), (P, "/api/prowlarr/indexers", {"ids": []}, "admin"),
 (P, "/api/subs/config", {"sub_langs": "en"}, "admin"), (P, "/api/tidy/config", {}, "admin"),
 (P, "/api/users", {"name": ""}, "admin"),
 (P, "/api/remote/automap", {}, "local"), (P, "/api/remote/cert", {}, "local"), (P, "/api/remote/publicip", {}, "local"),
 (G, "/api/vpn/status", None, "user"), (G, "/api/vpn/qbt", None, "user"), (P, "/api/vpn/ensure", {}, "user"),
 (P, "/api/requests/r999999/download", {}, "approve+download"),
 (G, "/api/selfcheck", None, "local"), (P, "/api/profiles/import", {}, "user"), (G, "/api/profiles/p1/export", None, "user"),
 (G, "/api/profiles/attach", None, "user"), (G, "/api/devices?all=1", None, "admin"),
 (P, "/api/awake/settings", {}, "local"), (P, "/api/awake/release", {}, "local"), (P, "/api/vpn/settings", {}, "local"), (P, "/api/vpn/connect", {}, "local"), (P, "/api/vpn/qbt/bind", {}, "local"),
 (P, "/api/vpn/open", {}, "local"), (G, "/api/p2p/status", None, "admin"), (P, "/api/p2p/settings", {}, "admin"),
 (G, "/api/keys", None, "owner"), (P, "/api/keys/share", {}, "owner"),   # API keys for devices: the owner's by default (keyshare suite has the rest)
 (P, "/api/remote/test", {}, "local"), (P, "/api/reveal", {"path": "x"}, "local"), (P, "/api/remote/settings", {}, "local"),
]
# who may do what
# who may do what: three roles; a member holds only what was granted (perm2, ACCOUNTS_API.md "UPDATE 21:30")
G5 = ("download", "upload", "editLibrary", "approveRequests", "convert")
ALL = {"user", "delete", "admin", "anygrant", "approve+download"} | set(G5)
CAN = {"owner": ALL | {"owner"}, "admin": ALL, "member": {"user"}, "member-all": {"user", "anygrant", "approve+download"} | set(G5)}
for _g in G5:
    CAN["member-" + _g] = {"user", "anygrant", _g}

def coverage():
    """Every route literal in server.py's do_GET / do_POST must be in the table (new routes need a row)."""
    s = open(str(H.SERVER_DIR / "server.py")).read()
    i = s.index("    def do_GET(self):"); j = s.index("    def do_POST(self):"); k = s.index("\n    def ", j + 10)
    have = {(m, p.split("?")[0]) for m, p, _, _ in ROUTES}
    for meth, seg in ((G, s[i:j]), (P, s[j:k])):
        lits = set()
        for m in re.finditer(r'path (?:==|in) (\(?"[^\n]*?)(?::|\s+and|\s+or|\)\s*:)', seg):
            lits.update(re.findall(r'"(/[^"]*)"', m.group(0)))
        for lit in sorted(lits):
            ok("table covers %s %s" % (meth, lit), (meth, lit) in have or (G, lit) in have and meth == G)
        for m in re.finditer(r'path\.startswith\("(/[^"]*)"\)', seg):
            pre = m.group(1)
            ok("table covers %s %s*" % (meth, pre), any(mm == meth and p.startswith(pre) for mm, p in have))

def check(label, token, headers, can, denied, pid="", open_ok=True):
    for meth, path, body, level in ROUTES:
        path = path.replace("{P}", pid)
        if RUST and (meth, path.split("?")[0]) in RUST_SKIP:
            continue
        st, j = req(meth, path, body, token=token, headers=headers)
        if isinstance(j, dict) and j.get("unported"):
            UNPORTED.add((meth, path.split("?")[0]))
        name = "%-12s %s %s [%s]" % (label, meth, path.split("?")[0], level)
        if (level == "open" and open_ok) or level in can:
            ok(name + " allowed", st not in (401, 403, 599) and (st < 500 or (st == 502 and "/qbt/" in path)), (st, j))
        else:
            ok(name + " refused", st == denied or (st in denied if isinstance(denied, tuple) else False), (st, str(j)[:120]))

def main():
    coverage()
    H.start_mock(MP)
    app, env = H.make_app("matrix", MP, extra_cfg={"auto_rename": False, "remote": {"mode": "portforward", "port": TLSP, "autoMap": False, "lan": False}})
    srt = H.ENV / "library" / SRT
    if not srt.exists():
        srt.write_text("1\n00:00:01,000 --> 00:00:02,000\nHello\n")
    H.start_server(app, env, SP, extra_env={"PYTHONPATH": os.path.join(os.path.dirname(os.path.abspath(__file__)), "site"), "QA_FAKE_PEER": "1"})
    try:
        if not RUST:
            st, j = req(G, "/api/library", headers=NET)
            ok("sanity: fake internet peer is refused before setup", st == 403, (st, j))
        st, j = req(P, "/api/profiles", {"action": "create", "name": "Old", "color": 1, "face": 1})
        st, j = req(P, "/api/auth/setup", {"name": "Owner", "password": "correct horse", "serverName": "QA"})
        ok("setup", st == 200 and j.get("token"), (st, j))
        st, j = req(G, "/api/profiles"); p_local = j["profiles"][0]["id"]
        # this matrix is about roles: let freshly paired devices see their account's profiles (default is "ask" = none)
        req(P, "/api/handoff/settings", {"newDevices": "all"})
        toks, pids = {}, {}
        st, j = req(P, "/api/pair/start", {}); st, j = req(P, "/api/pair/claim", {"code": j["code"], "deviceName": "phone", "platform": "android"}, headers=LAN)
        toks["owner"] = j["token"]; pids["owner"] = p_local
        def invite(key, name, role, perms=None):
            st, j = req(P, "/api/users", {"name": name, "role": role})
            uid, code = j["user"]["id"], j["invite"]["code"]
            st, j = req(P, "/api/auth/invite/accept", {"code": code, "name": name, "password": "password " + name, "deviceName": "d", "platform": "web"}, headers=LAN)
            assert st == 200, (st, j)
            toks[key] = j["token"]
            if perms:
                st, j2 = req("PATCH", "/api/users/" + uid, {"perms": perms}); assert st == 200, (st, j2)
            st, j = req(P, "/api/profiles", {"action": "create", "name": name[:8], "color": 1, "face": 1}, token=toks[key], headers=LAN)
            assert st == 200, (st, j)
            pids[key] = j["profiles"][-1]["id"]
        invite("admin", "Adm", "coowner")   # the old name is still accepted and means admin
        invite("member", "Mem", "member"); invite("member-all", "MemAll", "member", {"canAddToServer": True})
        invite("gone", "Gone", "member")
        st, j2 = req("GET", "/api/users"); U = {u["name"]: u for u in j2["users"]}
        ok("'coowner' in -> admin out", U["Adm"]["role"] == "admin", U["Adm"])
        for g in G5:
            invite("member-" + g, "M" + g, "member")
            st, j2 = req("GET", "/api/users"); uid = next(u["id"] for u in j2["users"] if u["name"] == "M" + g)
            st, j2 = req("PATCH", "/api/users/" + uid, {"grants": {g: True}}); assert st == 200, (st, j2)
        for bad in ("delete", "settings", "users"):
            st, j2 = req("PATCH", "/api/users/" + U["Mem"]["id"], {"grants": {bad: True}})
            ok("%s can't be granted to a member" % bad, st == 400, (st, j2))

        print("== signed-in devices on the home network")
        for key in ["owner", "admin", "member", "member-all"] + ["member-" + g for g in G5]:
            check(key, toks[key], LAN, CAN[key], 403, pids[key])
        print("== nobody signed in")
        check("anon-lan", None, LAN, set(), 401)
        if RUST:
            print("  SKIPPED for the Rust port: callers from the internet (needs remote.rs)")
        else:
            check("anon-net-http", None, NET, set(), 403, open_ok=False)   # internet over plain http: nothing at all, even "open" routes
            tls = dict(NET, **{"X-QA-TLS": "1"})
            check("anon-net-tls", None, tls, set(), 401)
            check("member-net-tls", toks["member"], tls, CAN["member"], 403, pids["member"])
        print("== someone else's profile / a revoked device")
        for path in ("/api/state?p=", "/api/lists?p=", "/api/sync?p=", "/api/recs?p="):
            st, j = req(G, path + pids["owner"], token=toks["member"], headers=LAN)
            ok("member can't read the owner's profile via " + path, st == 403, (st, j))
        st, j = req(P, "/api/auth/logout", {}, token=toks["gone"], headers=LAN)
        st, j = req(G, "/api/library", token=toks["gone"], headers=LAN)
        ok("signed-out token is dead", st == 401, st)
        st, j = req(G, "/media/" + FILM + "?t=" + toks["member"], headers=LAN)
        ok("member streams with ?t=", st in (200, 206), st)
        st, j = req(G, "/media/" + FILM + "?t=" + toks["member"][:-2] + "zz", headers=LAN)
        ok("wrong ?t= -> 401", st == 401, st)
        st, j = req(P, "/api/state?p=" + pids["member"] + "&t=" + toks["member"], {}, headers=LAN)
        ok("?t= is not accepted on POST", st == 401, st)
        print("== this computer (acts as the owner) - last, it changes settings")
        check("local", None, None, ALL | {"local", "owner"}, 403, p_local)
        for meth, path, body, level in ROUTES:
            if level == "local":
                st, j = req(meth, path, body, token=toks["owner"], headers=LAN)
                ok("owner elsewhere can't %s" % path, st == 403, (st, j))
    finally:
        H.stop_all()
    if RUST:
        print("\n%d routes are not ported to the Rust server yet (who may call them is still enforced):" % len(UNPORTED))
        for m_, p_ in sorted(UNPORTED): print("   ", m_, p_)
    print("\n%d passed, %d failed" % (PASS, FAIL))
    for f in FAILS: print("  -", f)
    return 1 if FAIL else 0

if __name__ == "__main__":
    sys.exit(main())
