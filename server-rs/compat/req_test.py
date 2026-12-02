"""Title requests: the Python server's HTTP test (qa-requests/srv_test.py), runnable against either server.
Run: python3 req_test.py   or   NIMBUS_SERVER_BIN=../target/release/nimbus-server python3 req_test.py"""
import http.client, json, os, shutil, subprocess, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import harness as H
MP, SP = 9537, 8537
PASS = FAIL = 0
def ok(name, cond, extra=""):
    global PASS, FAIL
    if cond: PASS += 1; print("  PASS", name)
    else: FAIL += 1; print("  FAIL", name, extra)
REMOTE = {"Host": "192.168.1.50:%d" % SP}
import socket
def _lan_ip():
    k = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        k.connect(("192.0.2.1", 9))            # no packet is sent; works on Linux and macOS alike
        ip = k.getsockname()[0]
        return ip if ip and not ip.startswith("127.") else "127.0.0.1"
    except Exception:
        try:
            return os.popen("hostname -I 2>/dev/null").read().split()[0]
        except Exception:
            return "127.0.0.1"
    finally:
        k.close()
LAN = _lan_ip()
def req(method, path, body=None, token=None, headers=None, host="127.0.0.1"):
    h = http.client.HTTPConnection(host, SP, timeout=30)
    hd = dict(headers or {}); data = None
    if body is not None: data = json.dumps(body).encode(); hd["Content-Type"] = "application/json"
    elif method in ("POST", "DELETE", "PATCH"): data = b""
    if token: hd["Authorization"] = "Bearer " + token
    h.request(method, path, body=data, headers=hd)
    r = h.getresponse(); b = r.read(); h.close()
    try: j = json.loads(b or b"null")
    except Exception: j = {"_raw": b[:200]}
    return r.status, j
def L(m, p, b=None, **k): return req(m, p, b, **k)
def R(m, p, b=None, token=None): return req(m, p, b, token=token, headers=REMOTE, host=LAN)   # another device on the LAN

os.environ["QA_LAN"] = "1"
def main():
    mock = subprocess.Popen([sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "mini_tmdb.py")], env=dict(os.environ, MOCK_PORT=str(MP)))
    H.PROCS.append(mock); H.wait_url("http://127.0.0.1:%d/__stats" % MP)
    app, env = H.make_app("req", MP, extra_cfg={"auto_rename": False})
    lib = H.ENV / "reqlib"
    if lib.exists(): shutil.rmtree(lib)
    shutil.copytree(H.ENV / "library", lib)
    H.start_server(app, env, SP, library=lib)
    try:
        print("== legacy (no accounts): keyed by profile, this computer approves")
        s, j = L("POST", "/api/profiles", {"action": "create", "name": "Capy", "color": 1, "face": 2}); p0 = j["profiles"][0]["id"]
        s, j = L("POST", "/api/profiles", {"action": "create", "name": "Sis", "color": 2, "face": 3}); p1 = [p for p in j["profiles"] if p["name"] == "Sis"][0]["id"]
        s, j = L("GET", "/api/requests?p=" + p0)
        ok("empty listing, host can approve", s == 200 and j["requests"] == [] and j["canApprove"] is True and j["limit"] == 10, j)
        s, j = R("GET", "/api/requests?p=" + p1)
        ok("LAN visitor: can't approve", s == 200 and j["canApprove"] is False, j)
        s, j = R("GET", "/api/requests")
        ok("visitor without a profile -> 400", s == 400, (s, j))
        s, j = R("POST", "/api/requests?p=" + p1, {"tmdbId": 501, "kind": "movie", "note": "pls\x00 add"})
        ok("visitor requests a film", s == 200 and j["request"]["status"] == "pending" and j["request"]["title"] and j["merged"] is False, j)
        rid = j["request"]["id"]
        ok("title/year/poster come from TMDB, note cleaned", j["request"]["year"] and j["request"]["poster"] and j["request"]["by"][0]["note"] == "pls add", j)
        s, j = R("POST", "/api/requests?p=" + p1, {"tmdbId": 501, "kind": "movie"})
        ok("same person asking again merges (no duplicate)", s == 200 and j["merged"] is True and j["request"]["id"] == rid and j["request"]["wanted"] == 1, j)
        s, j = R("POST", "/api/requests?p=" + p0, {"tmdbId": 501, "kind": "movie", "note": "me too"})
        ok("second person: +1 also wanted", s == 200 and j["merged"] is True and j["request"]["wanted"] == 2, j)
        for bad in ({"tmdbId": "501", "kind": "movie"}, {"tmdbId": 5, "kind": "book"}, {"tmdbId": -1, "kind": "movie"}, {"tmdbId": True, "kind": "movie"}, [1], {"tmdbId": 9, "kind": "show", "seasons": ["x"]}):
            s, j = R("POST", "/api/requests?p=" + p1, bad)
            ok("bad request rejected %r" % (bad,), s == 400, (s, j))
        s, j = R("POST", "/api/requests?p=nope", {"tmdbId": 9, "kind": "movie"})
        ok("unknown profile -> 400", s == 400)
        s, j = R("GET", "/api/requests?p=" + p1)
        ok("requester sees own request, not the other person's note", len(j["requests"]) == 1 and len(j["requests"][0]["by"]) == 1 and j["requests"][0]["others"] == 1 and j["pending"] == 0, j)
        s, j = L("GET", "/api/requests?p=" + p0)
        ok("approver sees it with both requesters + pending count", j["pending"] == 1 and len(j["requests"][0]["by"]) == 2, j)
        s, j = R("PATCH", "/api/requests/%s?p=%s" % (rid, p1), {"status": "approved"})
        ok("visitor can't approve", s == 403, (s, j))
        s, j = L("PATCH", "/api/requests/%s?p=%s" % (rid, p0), {"status": "bogus"})
        ok("unknown status -> 400", s == 400)
        s, j = L("PATCH", "/api/requests/nope?p=" + p0, {"status": "approved"})
        ok("unknown id -> 404", s == 404)
        s, j = L("PATCH", "/api/requests/%s?p=%s" % (rid, p0), {"status": "declined", "reason": "Too scary"})
        ok("decline with reason", s == 200 and j["request"]["status"] == "declined" and j["request"]["reason"] == "Too scary", j)
        s, j = R("GET", "/api/requests?p=" + p1)
        ok("requester sees declined + reason", j["requests"][0]["status"] == "declined" and j["requests"][0]["reason"] == "Too scary")
        s, j = R("POST", "/api/requests?p=" + p1, {"tmdbId": 501, "kind": "movie"})
        ok("asking again after a decline reopens it", s == 200 and j["request"]["status"] == "pending" and "reason" not in j["request"], j)
        s, j = L("POST", "/api/requests/%s?p=%s" % (rid, p0), {"status": "approved"})
        ok("approve via POST too", s == 200 and j["request"]["status"] == "approved")

        print("== attached release + one-click download")
        MAG = "magnet:?xt=urn:btih:0123456789abcdef0123456789abcdef01234567&dn=Film"
        s, j = R("POST", "/api/requests?p=" + p1, {"tmdbId": 701, "kind": "movie",
                                                   "release": {"title": "Film.2020.1080p", "size": 123, "seeders": 9, "indexer": "Idx", "magnet": MAG}})
        rel_id = j["request"]["id"]
        ok("requester attaches a release; sees title but not the magnet", s == 200 and j["request"].get("release", {}).get("title") == "Film.2020.1080p" and "magnet" not in j["request"]["release"], j)
        s, j = L("GET", "/api/requests?p=" + p0)
        r = [x for x in j["requests"] if x["id"] == rel_id][0]
        ok("approver sees magnet + who attached it", r.get("release", {}).get("magnet") == MAG and r["release"]["hasFile"] is False and r["release"]["by"] == "Sis", r)
        s, j = R("POST", "/api/requests?p=" + p1, {"tmdbId": 702, "kind": "movie", "release": {"title": "x", "magnet": "javascript:alert(1)"}})
        ok("a release with no valid magnet / grab is dropped", s == 200 and "release" not in j["request"], j)
        s, j = R("POST", "/api/requests/%s/download?p=%s" % (rel_id, p1), {})
        ok("visitor can't download a request", s == 403, (s, j))
        s, j = L("POST", "/api/requests/%s/download?p=%s" % (rel_id, p0), {})
        ok("approver: one click approves and returns the magnet", s == 200 and j.get("magnet") == MAG and j["request"]["status"] == "approved" and j.get("ok") is True, (s, j))
        s, j = L("POST", "/api/requests/r999999/download?p=" + p0, {})
        ok("download: unknown id -> 404", s == 404, (s, j))
        s, j = L("GET", "/api/requests?p=" + p0)
        r702 = [x for x in j["requests"] if x["tmdbId"] == 702][0]["id"]
        s, j = L("POST", "/api/requests/%s/download?p=%s" % (r702, p0), {})
        ok("download: no release attached -> 409", s == 409, (s, j))
        L("PATCH", "/api/requests/%s?p=%s" % (r702, p0), {"status": "approved"})   # nothing pending left for the limit tests

        print("== shows + seasons")
        s, j = R("POST", "/api/requests?p=" + p1, {"tmdbId": 77, "kind": "show", "seasons": [2, 1, 2]})
        ok("show with seasons", s == 200 and j["request"]["seasons"] == [1, 2] and j["request"]["kind"] == "show", j)
        sid = j["request"]["id"]
        s, j = R("POST", "/api/requests?p=" + p1, {"tmdbId": 77, "kind": "show", "seasons": [3]})
        ok("more seasons merge", j["request"]["seasons"] == [1, 2, 3], j)
        s, j = R("POST", "/api/requests?p=" + p0, {"tmdbId": 77, "kind": "show"})
        ok("someone asking for everything wins", j["request"]["seasons"] is None and j["request"]["wanted"] == 2, j)

        print("== limits + settings")
        s, j = R("POST", "/api/requests/settings?p=" + p1, {"limit": 2})
        ok("visitor can't change the limit", s == 403)
        s, j = L("POST", "/api/requests/settings?p=" + p0, {"limit": 0})
        ok("bad limit -> 400", s == 400)
        s, j = L("POST", "/api/requests/settings?p=" + p0, {"limit": 2})
        ok("host sets limit", s == 200 and j["limit"] == 2)
        s, j = R("POST", "/api/requests?p=" + p1, {"tmdbId": 601, "kind": "movie"})
        ok("second pending ok (approved one doesn't count)", s == 200, j)
        s, j = R("POST", "/api/requests?p=" + p1, {"tmdbId": 602, "kind": "movie"})
        ok("over the limit -> 429", s == 429, (s, j))
        s, j = L("POST", "/api/requests?p=" + p0, {"tmdbId": 603, "kind": "movie"})
        s2, j2 = L("POST", "/api/requests?p=" + p0, {"tmdbId": 604, "kind": "movie"})
        s3, j3 = L("POST", "/api/requests?p=" + p0, {"tmdbId": 605, "kind": "movie"})
        ok("approvers aren't limited", s == s2 == s3 == 200)
        s, j = R("DELETE", "/api/requests/%s?p=%s" % (j3["request"]["id"], p1))
        ok("can't withdraw someone else's", s == 403, (s, j))
        s, j = R("GET", "/api/requests?p=" + p1); r601 = [r for r in j["requests"] if r["tmdbId"] == 601][0]["id"]
        s, j = R("DELETE", "/api/requests/%s?p=%s" % (r601, p1))
        ok("withdraw own request", s == 200)
        s, j = R("GET", "/api/requests?p=" + p1)
        ok("withdrawn one is gone", all(r["tmdbId"] != 601 for r in j["requests"]))
        s, j = R("POST", "/api/requests/%s?p=%s" % (sid, p1), {"withdraw": True})
        s, j = L("GET", "/api/requests?p=" + p0)
        show = [r for r in j["requests"] if r["tmdbId"] == 77][0]
        ok("withdrawing from a shared request only removes you", show["wanted"] == 1 and show["mine"], show)

        print("== already owned / arrives in the library")
        s, j = L("GET", "/api/library")
        own = [t for t in j["titles"] if t.get("tmdbId") and t["type"] == "movie"]
        if own:
            s, j = R("POST", "/api/requests?p=" + p1, {"tmdbId": int(own[0]["tmdbId"]), "kind": "movie"})
            ok("already in the library -> 409", s == 409, (s, j))
        src = next(p for p in (lib / "movies").rglob("*") if p.suffix.lower() in (".mkv", ".mp4"))
        d = lib / "movies" / "Arrived Film (2020)"; d.mkdir()
        shutil.copy(src, d / ("Arrived Film (2020)" + src.suffix))
        (d / "info.json").write_text(json.dumps({"title": "Arrived Film", "year": 2020, "tmdb_id": 501}))
        time.sleep(3.3)
        s, j = L("GET", "/api/library")
        ok("new title scanned with its tmdb id", any(str(t.get("tmdbId")) == "501" for t in j["titles"]), [t.get("tmdbId") for t in j["titles"]])
        s, j = R("GET", "/api/requests?p=" + p1)
        r = [x for x in j["requests"] if x["tmdbId"] == 501][0]
        ok("request flipped to available with fresh+unseen markers", r["status"] == "available" and r["fresh"] and r["unseen"], r)
        s, j = R("POST", "/api/requests/seen?p=" + p1, {"ids": [r["id"], "zzz"]})
        ok("mark seen", s == 200 and j["seen"] == 1, j)
        s, j = R("GET", "/api/requests?p=" + p1)
        r = [x for x in j["requests"] if x["tmdbId"] == 501][0]
        ok("seen for me, still fresh", r["unseen"] is False and r["fresh"])
        s, j = L("GET", "/api/requests?p=" + p0)
        r0 = [x for x in j["requests"] if x["tmdbId"] == 501][0]
        ok("still unseen for the other requester", r0["unseen"] is True)
        s, j = R("POST", "/api/requests?p=" + p1, {"tmdbId": 501, "kind": "movie"})
        ok("can't request it again once it's here", s == 409)
        s, j = L("POST", "/api/requests?p=" + p0, {"x": "y" * 9000})
        ok("oversized body refused", s == 413, s)
        s, j = L("GET", "/api/requests/unknown?p=" + p0)
        ok("unknown GET -> 404", s == 404)
        saved = json.loads((app / "data" / "requests.json").read_text())
        ok("stored on disk, no secrets", "requests" in saved and "token" not in json.dumps(saved).lower())

        print("== with accounts: users + roles")
        s, j = L("POST", "/api/auth/setup", {"name": "Jordan", "password": "correct horse battery", "serverName": "QA"})
        ok("owner set up", s == 200, j)
        s, j = L("POST", "/api/users", {"name": "Mum", "role": "member"}); code = j["invite"]["code"]
        s, j = R("POST", "/api/auth/invite/accept", {"code": code, "name": "Mum", "password": "mums password", "deviceName": "iPad", "platform": "ios"})
        mum = j["token"]
        s, j = L("POST", "/api/users", {"name": "Bro", "role": "admin"}); code = j["invite"]["code"]
        s, j = R("POST", "/api/auth/invite/accept", {"code": code, "name": "Bro", "password": "bros password", "deviceName": "PC", "platform": "web"})
        bro = j["token"]
        s, j = R("GET", "/api/requests")
        ok("signed out -> 401", s == 401, (s, j))
        s, j = R("GET", "/api/requests", token=mum)
        ok("member: own (none), can't approve; no profile needed", s == 200 and j["requests"] == [] and j["canApprove"] is False, j)
        s, j = R("POST", "/api/requests", {"tmdbId": 801, "kind": "movie", "note": "for film night"}, token=mum)
        ok("member requests", s == 200 and j["request"]["by"][0]["name"] == "Mum", j)
        mid = j["request"]["id"]
        s, j = R("PATCH", "/api/requests/" + mid, {"status": "approved"}, token=mum)
        ok("member can't approve", s == 403)
        s, j = R("GET", "/api/requests", token=bro)
        ok("admin sees everyone's + pending count", j["canApprove"] is True and any(r["id"] == mid for r in j["requests"]) and j["pending"] >= 1, j)
        s, j = R("PATCH", "/api/requests/" + mid, {"status": "approved"}, token=bro)
        ok("admin approves; decidedBy recorded", s == 200 and j["request"]["status"] == "approved" and j["request"]["decidedBy"] == "Bro", j)
        s, j = R("GET", "/api/requests", token=mum)
        ok("member sees approved, no decidedBy leak", j["requests"][0]["status"] == "approved" and "decidedBy" not in j["requests"][0], j)
        s, j = L("GET", "/api/requests")
        ok("this computer acts as the owner: approver, sees all", s == 200 and j["canApprove"] is True and len(j["requests"]) >= 5, j)
        s, j = L("GET", "/api/users"); mum_id = [u for u in j["users"] if u["name"] == "Mum"][0]["id"]
        s, j = L("PATCH", "/api/users/" + mum_id, {"perms": {"canAddToServer": True}})
        s2, j2 = R("GET", "/api/requests", token=mum)
        ok("member given canAddToServer becomes an approver", s == 200 and j2["canApprove"] is True, (s, j, j2.get("canApprove")))
        s, j = L("PATCH", "/api/users/" + mum_id, {"perms": {"canAddToServer": False}})
        s2, j2 = R("GET", "/api/requests", token=mum)
        ok("...and stops being one when it's switched off", j2["canApprove"] is False)
        s, j = R("DELETE", "/api/requests/" + mid, token=bro)
        ok("admin can remove a request", s == 200)
        s, j = R("GET", "/api/requests", token=mum)
        ok("removed for the member too", j["requests"] == [])

        print("== cancelling (the phone's Cancel request)")
        s, j = R("POST", "/api/requests", {"tmdbId": 811, "kind": "movie"}, token=mum); c1 = j["request"]["id"]
        s, j = R("POST", "/api/requests/%s/cancel" % c1, {"all": True}, token=bro)
        ok("someone else can't cancel a member's request", s in (403, 404) and any(r["id"] == c1 for r in R("GET", "/api/requests", token=mum)[1]["requests"]), (s, j))
        s, j = R("POST", "/api/requests/%s/cancel" % c1, {"all": True}, token=mum)
        ok("member cancels their own (everywhere)", s == 200 and "local" in (j.get("cancelled") or []), (s, j))
        s, j = R("GET", "/api/requests", token=mum)
        ok("gone from the member's list (no 'Unknown status')", all(r["id"] != c1 or r["status"] == "cancelled" for r in j["requests"]), j)
        s, j = R("POST", "/api/requests/%s/cancel" % c1, {"all": True}, token=mum)
        ok("cancelling twice is harmless", s in (200, 404), (s, j))
        s, j = L("POST", "/api/requests", {"tmdbId": 812, "kind": "movie"}); c2 = j["request"]["id"]
        s, j = L("POST", "/api/requests/%s/cancel" % c2, {"targets": ["local"]})
        ok("owner cancels on this server only", s == 200 and j.get("cancelled") == ["local"], (s, j))
        s, j = R("POST", "/api/requests", {"tmdbId": 813, "kind": "movie"}, token=mum); c3 = j["request"]["id"]
        s, j = R("DELETE", "/api/requests/" + c3, token=mum)
        ok("older apps: DELETE still withdraws (what the phone falls back to on an older server)", s == 200, (s, j))
        s, j = R("POST", "/api/requests/%s/cancel" % "r999999", {"all": True}, token=mum)
        ok("unknown request -> 404", s == 404, (s, j))
    finally:
        H.stop_all()
    print("\n%d passed, %d failed" % (PASS, FAIL))
    return 1 if FAIL else 0
if __name__ == "__main__":
    sys.exit(main())
