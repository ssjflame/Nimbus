"""Parental controls + activity over HTTP, for either server (no TMDB needed: the library titles here are unmatched,
so they are "unrated" and addressed by lib:<id> keys).
Run: python3 parental_http.py   or   NIMBUS_SERVER_BIN=../target/release/nimbus-server python3 parental_http.py"""
import socket, http.client, json, os, sys, urllib.parse
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import harness as H

SP = 8571
PASS = FAIL = 0
def ok(name, cond, extra=""):
    global PASS, FAIL
    if cond: PASS += 1; print("  PASS", name)
    else: FAIL += 1; print("  FAIL", name, str(extra)[:500])
REMOTE = {"Host": "192.168.1.50:%d" % SP}
def req(method, path, body=None, token=None, headers=None, raw=False):
    h = http.client.HTTPConnection("127.0.0.1", SP, timeout=60)
    hd = dict(headers or {}); data = None
    if body is not None: data = json.dumps(body).encode(); hd["Content-Type"] = "application/json"
    elif method == "POST": data = b""
    if token: hd["Authorization"] = "Bearer " + token
    h.request(method, path, body=data, headers=hd)
    r = h.getresponse(); b = r.read(); h.close()
    if raw: return r.status, b
    try: j = json.loads(b or b"null")
    except Exception: j = {"_raw": b[:200]}
    return r.status, j
def L(method, path, body=None, **k): return req(method, path, body, **k)
def R(method, path, body=None, token=None, **k):
    hd = dict(REMOTE); hd.update(k.pop("headers", {}) or {})
    return req(method, path, body, token=token, headers=hd, **k)
os.environ["QA_LAN"] = "1"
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
def X(method, path, body=None):
    """Really another address: before accounts, only this computer manages."""
    h = http.client.HTTPConnection(LAN, SP, timeout=60)
    hd = {}; data = None
    if body is not None: data = json.dumps(body).encode(); hd["Content-Type"] = "application/json"
    elif method == "POST": data = b""
    h.request(method, path, body=data, headers=hd)
    r = h.getresponse(); b = r.read(); h.close()
    try: return r.status, json.loads(b or b"null")
    except Exception: return r.status, {"_raw": b[:200]}
def ids(j): return sorted(t["id"] for t in (j or {}).get("titles", []))

def main():
    app, env = H.make_app("parentalhttp", 9571, extra_cfg={"auto_rename": False, "library_folders": []})
    H.start_server(app, env, SP)
    try:
        print("== no accounts: profile rules, set on the computer running the server")
        s, j = L("POST", "/api/profiles", {"action": "create", "name": "Grown", "color": 1, "face": 1})
        s, j = L("POST", "/api/profiles", {"action": "create", "name": "Kid", "color": 2, "face": 2, "kids": True})
        grown, kid = [p["id"] for p in j["profiles"]]
        hdr = {"X-Nimbus-Profile": kid}
        s, me = L("GET", "/api/parental/me")
        ok("me: unrestricted by default", s == 200 and me["restricted"] is False and me["locked"] is None and me["canControl"] is True and me["ladder"] == ["U", "PG", "12", "15", "18"], me)
        ok("kids switch turns Kids mode on (PG, hides unrated)", [p["rules"]["kids"] for p in me["profiles"]] == [False, True] and me["profiles"][1]["rules"]["limit"] == "PG" and me["profiles"][1]["rules"]["hidesUnrated"] is True, me)
        s, lib = L("GET", "/api/library")
        film = next(t for t in lib["titles"] if t["type"] == "movie"); show = next(t for t in lib["titles"] if t["type"] == "show")
        fvid = film["id"] + "/Test Film (2020).mkv"
        svid = show["id"] + "/Season 1/Test.Show.S01E01.Pilot.720p.mkv"
        q = urllib.parse.quote
        ok("fixture: one film, one show", len(lib["titles"]) == 2, ids(lib))
        s, j = L("GET", "/api/library?p=" + kid)
        ok("kid via ?p=: unrated titles hidden", s == 200 and ids(j) == [], ids(j))
        s, j = L("GET", "/api/library", headers=hdr)
        ok("kid via header: unrated titles hidden", s == 200 and ids(j) == [], ids(j))
        s, me = L("GET", "/api/parental/me", headers=hdr)
        ok("me as the kid: restricted, PG", me["restricted"] is True and me["limit"] == "PG" and me["hidesUnrated"] is True and me["profile"] == kid and me["locked"] is None, me)
        s, j = L("GET", "/api/library?p=" + grown)
        ok("the grown-up profile sees everything", ids(j) == ids(lib))
        s, j = L("GET", "/media/" + q(fvid), headers=hdr, raw=True)
        ok("kid: a hidden film's file -> 403", s == 403, s)
        s, j = L("GET", "/api/subs/list?video=" + q(fvid), headers=hdr)
        ok("kid: by-file endpoint -> 403 + restricted", s == 403 and j.get("restricted") is True, (s, j))
        s, j = L("GET", "/media/" + q(fvid), raw=True)
        ok("no profile: the file plays", s == 200, s)

        s, j = L("POST", "/api/parental/profile", {"profile": kid, "allow": [{"key": "lib:" + film["id"], "title": "Test <b>Film</b>", "year": "2020"}, "movie:603", {"key": "bogus"}]})
        ok("allow list saved and cleaned", s == 200 and j["profile"]["rules"]["allow"] == [{"key": "lib:" + film["id"], "title": "Test bFilm/b", "year": 2020}, {"key": "movie:603"}], j)
        s, j = L("GET", "/api/library", headers=hdr)
        ok("allow-listed film shows for the kid", ids(j) == [film["id"]], ids(j))
        s, b = L("GET", "/media/" + q(fvid), headers=hdr, raw=True)
        ok("...and plays", s == 200, s)
        s, b = L("GET", "/media/" + q(svid), headers=hdr, raw=True)
        ok("the show's episode is still refused", s == 403, s)
        s, j = L("POST", "/api/parental/profile", {"profile": kid, "maxRating": "12", "hideUnrated": False, "allow": []})
        ok("limit 12, unrated allowed", s == 200 and j["profile"]["rules"]["limit"] == "12" and j["profile"]["rules"]["hidesUnrated"] is False and j["profile"]["rules"]["kids"] is True, j)
        s, j = L("GET", "/api/library", headers=hdr)
        ok("unrated titles visible again", ids(j) == ids(lib), ids(j))
        s, j = L("POST", "/api/parental/profile", {"profile": kid, "block": ["lib:" + show["id"]], "allow": ["lib:" + show["id"], "lib:" + film["id"]]})
        ok("a title can't be on both lists (block wins)", s == 200 and [e["key"] for e in j["profile"]["rules"]["block"]] == ["lib:" + show["id"]] and [e["key"] for e in j["profile"]["rules"]["allow"]] == ["lib:" + film["id"]], j)
        s, j = L("GET", "/api/library", headers=hdr)
        ok("blocked show hidden", ids(j) == [film["id"]], ids(j))
        s, b = L("GET", "/media/" + q(svid), headers=hdr, raw=True)
        ok("blocked show's file -> 403", s == 403, s)
        for bad in ({"profile": kid, "maxRating": "X"}, {"profile": kid, "allow": "nope"}, {"profile": "p1"}, [1]):
            s, j = L("POST", "/api/parental/profile", bad)
            ok("bad input rejected %r" % (bad,), s == 400, (s, j))
        s, j = X("POST", "/api/parental/profile", {"profile": kid, "maxRating": None})
        ok("another device can't change controls", s == 403, (s, j))
        s, j = X("GET", "/api/parental")
        ok("...or read them", s == 403, (s, j))
        s, j = L("GET", "/api/parental")
        ok("host reads every profile's rules", s == 200 and j["user"] is None and j["canEditAccount"] is False and [p["id"] for p in j["profiles"]] == [grown, kid], j)
        L("POST", "/api/parental/profile", {"profile": kid, "block": [], "allow": [], "hideUnrated": None, "maxRating": None})

        print("== device lock + PIN")
        s, j = L("POST", "/api/parental/enter", {"profile": grown})
        ok("entering an unrestricted profile doesn't lock", s == 200 and j["locked"] is None and j["hasPin"] is False, j)
        s, j = L("POST", "/api/parental/enter", {"profile": kid})
        ok("entering the kids profile locks this device", s == 200 and j["locked"] == kid and j["limit"] == "PG", j)
        s, j = L("GET", "/api/library")
        ok("locked: no profile sent, still filtered", ids(j) == [], ids(j))
        s, j = L("GET", "/api/state?p=" + grown)
        ok("locked: another profile's state -> 403", s == 403 and j.get("locked") == kid, (s, j))
        s, j = L("POST", "/api/profiles", {"action": "create", "name": "Sneaky"})
        ok("locked: can't create profiles", s == 403, (s, j))
        s, j = L("POST", "/api/parental/profile", {"profile": kid, "kids": False})
        ok("locked: can't edit controls", s == 403, (s, j))
        s, j = L("GET", "/api/parental/me")
        ok("me while locked", j["locked"] == kid and j["restricted"] and j["limit"] == "PG" and j["lockedHasPin"] is False, j)
        s, j = L("POST", "/api/parental/leave", {})
        ok("no PIN set: leaving is free", s == 200 and j["locked"] is None, j)
        s, j = L("POST", "/api/parental/profile", {"profile": kid, "pin": "12"})
        ok("bad PIN rejected", s == 400, (s, j))
        s, j = L("POST", "/api/parental/profile", {"profile": kid, "pin": "2468", "maxRating": "15"})
        ok("set PIN + limit 15", s == 200 and j["profile"]["rules"]["hasPin"] and j["profile"]["rules"]["limit"] == "15" and "pin" not in json.dumps(j).replace("hasPin", ""), j)
        ok("PIN never stored in clear", "2468" not in (app / "data" / "parental.json").read_text())
        s, j = L("POST", "/api/parental/profile", {"profile": kid, "maxRating": "18"})
        ok("changing a PIN-protected profile needs the PIN", s == 403, (s, j))
        s, j = L("POST", "/api/parental/profile", {"profile": kid, "maxRating": "PG", "currentPin": "2468"})
        ok("...and works with it", s == 200 and j["profile"]["rules"]["limit"] == "PG", j)
        L("POST", "/api/parental/enter", {"profile": kid})
        s, j = L("POST", "/api/parental/leave", {"pin": "0000"})
        ok("wrong PIN can't leave", s == 403, (s, j))
        s, j = L("POST", "/api/parental/enter", {"profile": grown})
        ok("can't hop to another profile without the PIN", s == 403, (s, j))
        s, j = L("GET", "/api/parental/me")
        ok("me: locked profile has a PIN", j["lockedHasPin"] is True, j)
        s, j = L("POST", "/api/parental/leave", {"pin": "2468"})
        ok("right PIN leaves", s == 200 and j["locked"] is None, (s, j))
        s, j = R("POST", "/api/parental/enter", {"profile": kid})
        ok("another device locks independently", s == 200 and j["locked"] == kid and j["hasPin"] is True and L("GET", "/api/parental/me")[1]["locked"] is None, j)
        for _ in range(5): R("POST", "/api/parental/leave", {"pin": "0000"})
        s, j = R("POST", "/api/parental/leave", {"pin": "2468"})
        ok("5 wrong PINs -> 429 even with the right one", s == 429 and j.get("retryAfter"), (s, j))

        print("== activity")
        s, j = L("POST", "/api/activity/log", {"kind": "download", "id": "movie:603", "title": "The\x01 Matrix", "detail": "1080p", "profile": kid})
        ok("log an offline download", s == 200 and j["logged"] is True, (s, j))
        s, j = L("POST", "/api/activity/log", {"kind": "request", "id": "x"})
        ok("clients can't log request events", s == 400, (s, j))
        s, j = L("POST", "/api/activity/log", {"kind": "add", "id": "movie:604", "title": "Second"})
        s, j = L("GET", "/api/activity")
        ok("host sees the log, newest first", s == 200 and [e["kind"] for e in j["events"]] == ["add", "download"] and j["events"][1]["title"] == "The  Matrix" and j["events"][1]["profile"] == kid and j["profileNames"][kid] == "Kid", j)
        s, j = L("GET", "/api/activity?kind=download&limit=5")
        ok("filter by kind", s == 200 and len(j["events"]) == 1 and j["events"][0]["id"] == "movie:603", j)
        s, j = L("GET", "/api/activity?kind=bogus")
        ok("unknown kind -> 400", s == 400, (s, j))
        s, j = L("GET", "/api/activity?since=abc")
        ok("bad since -> 400", s == 400, (s, j))
        s, j = X("GET", "/api/activity")
        ok("another device can't read the log", s == 403, (s, j))
        s, j = L("GET", "/api/parental/nope")
        ok("unknown parental endpoint -> 404", s == 404, (s, j))

        print("== with accounts: account-level rules set by the owner")
        L("POST", "/api/parental/profile", {"profile": kid, "currentPin": "2468", "clearPin": True, "maxRating": None})
        s, j = L("POST", "/api/auth/setup", {"name": "Albert", "password": "correct horse battery", "serverName": "QA"})
        ok("owner set up", s == 200, j)
        s, j = L("POST", "/api/users", {"name": "Sis", "role": "member"}); code = j["invite"]["code"]; sis_id = j["user"]["id"]
        s, j = R("POST", "/api/auth/invite/accept", {"code": code, "name": "Sis", "password": "sisters password", "deviceName": "Phone", "platform": "android"})
        sis = j["token"]
        s, j = L("POST", "/api/users", {"name": "Co", "role": "coowner"}); code = j["invite"]["code"]; co_id = j["user"]["id"]
        s, j = R("POST", "/api/auth/invite/accept", {"code": code, "name": "Co", "password": "co-owner password", "deviceName": "PC", "platform": "web"})
        co = j["token"]
        s, j = R("GET", "/api/library", token=sis)
        ok("member sees the library before any rules", s == 200 and len(j["titles"]) == 2, (s, ids(j)))
        s, j = R("POST", "/api/parental/user", {"user": sis_id, "maxRating": "12", "hideUnrated": True}, token=sis)
        ok("a member can't set their own account's rules", s == 403, (s, j))
        s, j = R("POST", "/api/parental/user", {"user": co_id, "maxRating": "12"}, token=co)
        ok("a co-owner can't restrict themselves / equals", s == 403, (s, j))
        s, j = R("POST", "/api/parental/user", {"user": sis_id, "maxRating": "12", "hideUnrated": True, "pin": "1234"}, token=co)
        ok("co-owner restricts the member (no PIN on accounts)", s == 200 and j["rules"]["limit"] == "12" and j["rules"]["hidesUnrated"] is True and j["rules"]["hasPin"] is False, (s, j))
        s, j = R("POST", "/api/parental/user", {"user": "u_nope", "maxRating": "12"}, token=co)
        ok("unknown user -> 400", s == 400, (s, j))
        s, j = R("GET", "/api/library", token=sis)
        ok("member: unrated titles hidden now", s == 200 and ids(j) == [], ids(j))
        s, b = R("GET", "/media/" + q(fvid), token=sis, raw=True)
        ok("member: file refused", s == 403, s)
        s, j = R("GET", "/api/parental/me", token=sis)
        ok("member's me shows the account limit", j["restricted"] is True and j["limit"] == "12" and j["account"] == {"limit": "12", "active": True} and j["canControl"] is False, j)
        s, j = R("GET", "/api/parental", token=sis)
        ok("member can read their own rules, not edit the account", s == 200 and j["user"]["rules"]["limit"] == "12" and j["canEditAccount"] is False, j)
        s, j = R("GET", "/api/parental?user=" + co_id, token=sis)
        ok("member can't read someone else's", s == 403, (s, j))
        s, j = R("GET", "/api/parental?user=" + sis_id, token=co)
        ok("co-owner reads the member's, may edit", s == 200 and j["canEditAccount"] is True and j["user"]["name"] == "Sis", j)
        s, j = L("POST", "/api/parental/user", {"user": sis_id, "allow": ["lib:" + film["id"]]})
        ok("owner (this computer) adds an allowed title", s == 200 and j["rules"]["allow"] == [{"key": "lib:" + film["id"]}] and j["rules"]["limit"] == "12", j)
        s, j = R("GET", "/api/library", token=sis)
        ok("member sees just the allowed film", ids(j) == [film["id"]], ids(j))
        s, b = R("GET", "/media/" + q(fvid), token=sis, raw=True)
        ok("...and can play it", s == 200, s)
        s, j = R("POST", "/api/profiles", {"action": "create", "name": "SisKid", "color": 1, "face": 1, "kids": True}, token=sis)
        sk = j["profiles"][-1]["id"]
        s, j = R("GET", "/api/library?p=" + sk, token=sis)
        ok("two layers: the kids profile hides what the account allow-list let through", ids(j) == [], ids(j))
        s, j = R("POST", "/api/parental/profile", {"profile": sk, "allow": ["lib:" + film["id"]]}, token=sis)
        ok("account holder manages their own profile", s == 200, (s, j))
        s, j = R("GET", "/api/library?p=" + sk, token=sis)
        ok("allowed on both layers -> visible", ids(j) == [film["id"]], ids(j))
        s, j = R("POST", "/api/parental/profile", {"profile": sk, "maxRating": "U"}, token=co)
        ok("co-owner can manage a lower-ranked person's profile", s == 200 and j["profile"]["rules"]["limit"] == "U", (s, j))
        s, j = R("POST", "/api/parental/profile", {"profile": kid, "maxRating": "U"}, token=sis)
        ok("member can't touch the owner's profile", s == 403, (s, j))
        s, j = R("POST", "/api/activity/log", {"kind": "download", "id": "lib:" + film["id"], "title": "Test Film"}, token=sis)
        ok("member's download is logged", s == 200 and j["logged"] is True, (s, j))
        s, j = R("GET", "/api/activity", token=sis)
        ok("member can't see activity", s == 403, (s, j))
        s, j = R("GET", "/api/activity?user=" + sis_id, token=co)
        ok("co-owner sees the member's activity", s == 200 and len(j["events"]) == 1 and j["events"][0]["userName"] == "Sis" and {u["name"] for u in j["users"]} == {"Co", "Sis"}, j)
        s, j = L("GET", "/api/activity")
        ok("owner sees everyone's (and events from before accounts)", s == 200 and len(j["events"]) == 3, [e.get("user") for e in j.get("events", [])])
        s, j = L("POST", "/api/parental/user", {"user": sis_id, "maxRating": None, "hideUnrated": None, "allow": []})
        ok("clearing the rules removes the record", s == 200 and j["rules"]["active"] is False and sis_id not in json.loads((app / "data" / "parental.json").read_text())["users"], j)
        s, j = R("GET", "/api/library", token=sis)
        ok("member unrestricted again", len(j["titles"]) == 2, ids(j))
    finally:
        H.stop_all()
    print("\n%d passed, %d failed" % (PASS, FAIL))
    return 1 if FAIL else 0
if __name__ == "__main__":
    sys.exit(main())
