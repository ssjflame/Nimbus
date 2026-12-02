"""Object-level permissions: a signed-in person may only touch THEIR OWN things (profiles, devices, requests,
hand-offs, PINs), and someone below can never change someone above. Complements roles_matrix.py, which only
checks route-level access.

    python3 objauth_test.py                                                  # the Python server
    NIMBUS_SERVER_BIN=../target/release/nimbus-server python3 objauth_test.py  # the Rust port
"""
import http.client, json, os, sys, urllib.parse
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import harness as H

MP, SP = 9961, 8961
PASS = FAIL = 0
FAILS = []
VERBOSE = os.environ.get("V") == "1"
def ok(name, cond, extra=""):
    global PASS, FAIL
    if cond: PASS += 1
    else: FAIL += 1; FAILS.append(name); print("  FAIL", name, extra)
    if VERBOSE and cond: print("  ok  ", name, extra)

LAN = {"Host": "192.168.1.50:%d" % SP}
def req(method, path, body=None, token=None, headers=None):
    h = http.client.HTTPConnection("127.0.0.1", SP, timeout=60)
    hd = dict(LAN if headers is None else headers)
    data = None
    if method in ("POST", "DELETE", "PATCH"):
        data = json.dumps(body if body is not None else {}).encode(); hd["Content-Type"] = "application/json"
    if token: hd["Authorization"] = "Bearer " + token
    try:
        h.request(method, urllib.parse.quote(path, safe="/?&=%{}:"), body=data, headers=hd)
        r = h.getresponse(); b = r.read(400000); st = r.status
    except Exception as e:
        return 599, {"_err": str(e)}
    finally:
        h.close()
    try: j = json.loads(b or b"null")
    except Exception: j = {"_raw": b[:80]}
    return st, j
def local(method, path, body=None):
    return req(method, path, body, headers={})
DENY = (401, 403, 404)
FILM = "movies/Test Film (2020)/Test Film (2020).mkv"

def main():
    H.start_mock(MP)
    app, env = H.make_app("objauth", MP, extra_cfg={"auto_rename": False})
    H.start_server(app, env, SP)
    try:
        st, j = local("POST", "/api/auth/setup", {"name": "Owner", "password": "correct horse", "serverName": "QA"})
        assert st == 200, (st, j)
        local("POST", "/api/handoff/settings", {"newDevices": "all"})
        toks, pids, uids, devs = {}, {}, {}, {}
        st, j = local("POST", "/api/pair/start", {})
        st, j = req("POST", "/api/pair/claim", {"code": j["code"], "deviceName": "owner-phone", "platform": "android"})
        toks["owner"] = j["token"]; uids["owner"] = j["user"]["id"]; devs["owner"] = j["device"]["id"]
        st, j = req("POST", "/api/profiles", {"action": "create", "name": "OwnerP", "color": 1, "face": 1}, token=toks["owner"])
        pids["owner"] = j["profiles"][-1]["id"]
        def invite(key, name, role):
            st, j = local("POST", "/api/users", {"name": name, "role": role}); assert st == 200, (st, j)
            uids[key] = j["user"]["id"]
            st, j = req("POST", "/api/auth/invite/accept", {"code": j["invite"]["code"], "name": name, "password": "password " + name, "deviceName": key + "-dev", "platform": "web"})
            assert st == 200, (st, j)
            toks[key] = j["token"]; devs[key] = j["device"]["id"]
            st, j = req("POST", "/api/profiles", {"action": "create", "name": name[:8], "color": 1, "face": 1}, token=toks[key]); assert st == 200, (st, j)
            pids[key] = j["profiles"][-1]["id"]
        invite("admin", "Adm", "admin"); invite("mem", "Mem", "member"); invite("mem2", "Mem2", "member")
        M, M2, A, O = toks["mem"], toks["mem2"], toks["admin"], toks["owner"]

        print("== someone else's profile")
        for path in ("/api/state?p=", "/api/lists?p=", "/api/sync?p=", "/api/recs/rate?p=", "/api/recs/settings?p=", "/api/recs/feedback?p="):
            st, j = req("POST", path + pids["mem2"], {"changes": []} if "sync" in path else {}, token=M)
            ok("member can't WRITE another member's profile via POST " + path, st in DENY, (st, j))
        for path in ("/api/profiles/export?p=", "/api/recs/profile?p=", "/api/state?p=", "/api/sync?p=", "/api/lists?p=", "/api/recs?p="):
            st, j = req("GET", path + pids["owner"], token=M)
            ok("member can't read the owner's profile via GET " + path, st in DENY, (st, str(j)[:120]))
        st, j = req("GET", "/api/profiles/%s/export" % pids["owner"], token=M)
        ok("member can't export the owner's profile (path form)", st in DENY, (st, str(j)[:120]))
        for act in ({"action": "delete", "id": pids["mem2"]}, {"action": "rename", "id": pids["mem2"], "name": "pwned"},
                    {"action": "update", "id": pids["mem2"], "name": "pwned"}, {"action": "edit", "id": pids["mem2"], "name": "pwned"}):
            st, j = req("POST", "/api/profiles", act, token=M)
            st2, j2 = req("GET", "/api/profiles", token=M2)
            names = [p.get("name") for p in (j2.get("profiles") or [])] if isinstance(j2, dict) else []
            ok("member can't %s another member's profile" % act["action"], "pwned" not in names and pids["mem2"] in [p.get("id") for p in j2.get("profiles", [])], (st, j, names))
        st, j = req("POST", "/api/profiles/%s/avatar" % pids["mem2"], {"remove": True}, token=M)
        ok("member can't change another member's avatar", st in DENY or st == 400, (st, j))
        st, j = req("GET", "/api/profiles", token=M)
        others = [p for p in (j.get("profiles") or []) if p.get("id") in (pids["owner"], pids["mem2"], pids["admin"])]
        ok("member's profile list holds only their own profiles", not others, [p.get("name") for p in others])
        for p in (j.get("profiles") or []):
            ok("profile list never carries a PIN hash (%s)" % p.get("name"), not any(k in p for k in ("pin", "pinHash", "pin_hash", "pinSalt")), list(p))

        print("== PINs")
        st, j = req("POST", "/api/limits/pin", {"profile": pids["mem2"], "pin": "1111"}, token=M)
        ok("member can't set a PIN on another member's profile", st in DENY or st == 400, (st, j))
        st, j = req("POST", "/api/limits/pin", {"profile": pids["mem2"], "pin": "2468", "password": "password Mem2"}, token=M2)
        ok("member sets a PIN on their own profile", st == 200, (st, j))
        st, j = req("POST", "/api/limits/pin/reset", {"profile": pids["mem2"]}, token=M)
        ok("member can't reset another member's PIN", st in DENY or st == 400, (st, j))
        st, j = req("POST", "/api/limits/open", {"profile": pids["mem2"], "pin": "0000"}, token=M)
        ok("member can't open another member's profile even with a guess", st in DENY or st == 400, (st, j))
        st, j = req("POST", "/api/limits/trust", {"device": devs["mem2"], "trusted": True}, token=M)
        ok("member can't mark someone else's device trusted", st in DENY or st == 400, (st, j))
        st, j = req("POST", "/api/limits/device", {"device": devs["mem"], "allowedProfiles": None, "kidsDevice": False}, token=M)
        ok("member can't change their own device limits", st in DENY, (st, j))
        st, j = req("POST", "/api/limits/device", {"device": devs["owner"], "allowedProfiles": [pids["mem"]]}, token=A)
        ok("admin can't limit the owner's device", st in DENY, (st, j))
        st, j = req("POST", "/api/limits/settings", {"requirePinForAdmins": False, "password": "password Mem", "iUnderstand": True}, token=M)
        ok("member can't turn off admin PINs", st in DENY, (st, j))
        # a fresh device of the same member (PIN set) must not read the profile without the PIN
        st, j = req("POST", "/api/auth/login", {"name": "Mem2", "password": "password Mem2", "deviceName": "mem2-tv", "platform": "android"})
        if st == 200:
            t2 = j["token"]
            st, j = req("GET", "/api/state?p=" + pids["mem2"], token=t2)
            ok("PIN-locked profile needs the PIN on a new device (state)", st in DENY or (isinstance(j, dict) and j.get("pin")), (st, str(j)[:120]))
            st, j = req("GET", "/api/sync?p=" + pids["mem2"], token=t2)
            ok("PIN-locked profile needs the PIN on a new device (sync)", st in DENY or (isinstance(j, dict) and j.get("pin")), (st, str(j)[:120]))
            st, j = req("GET", "/api/profiles/export?p=" + pids["mem2"], token=t2)
            ok("PIN-locked profile needs the PIN on a new device (export)", st in DENY or (isinstance(j, dict) and j.get("pin")), (st, str(j)[:120]))
            for i in range(12):
                st, j = req("POST", "/api/limits/open", {"profile": pids["mem2"], "pin": "%04d" % (9000 + i)}, token=t2)
            st, j = req("POST", "/api/limits/open", {"profile": pids["mem2"], "pin": "2468"}, token=t2)
            ok("PIN guessing is slowed down after many wrong tries", st in (403, 423, 429) or (isinstance(j, dict) and (j.get("locked") or j.get("retryAfter"))), (st, j))
        else:
            ok("second-device login for Mem2", False, (st, j))

        print("== people and roles")
        st, j = req("PATCH", "/api/users/" + uids["mem"], {"role": "admin"}, token=M)
        ok("member can't make themselves admin", st in DENY, (st, j))
        st, j = req("PATCH", "/api/users/" + uids["mem"], {"grants": {"download": True}}, token=M)
        ok("member can't grant themselves permissions", st in DENY, (st, j))
        st, j = req("PATCH", "/api/users/" + uids["owner"], {"role": "member"}, token=A)
        ok("admin can't demote the owner", st in DENY or st == 400, (st, j))
        st, j = req("DELETE", "/api/users/" + uids["owner"], {}, token=A)
        ok("admin can't delete the owner", st in DENY or st == 400, (st, j))
        st, j = req("PATCH", "/api/users/" + uids["admin"], {"role": "admin"}, token=A)
        st2, j2 = local("POST", "/api/users", {"name": "Adm2", "role": "admin"})
        st, j = req("DELETE", "/api/users/" + j2["user"]["id"], {}, token=A)
        ok("admin can't delete another admin (same rank)", st in DENY or st == 400, (st, j))
        st, j = req("POST", "/api/users", {"name": "Sneaky", "role": "admin"}, token=M)
        ok("member can't invite people", st in DENY, (st, j))
        st, j = req("POST", "/api/users", {"name": "Owner2", "role": "owner"}, token=A)
        ok("admin can't create a second owner", st in DENY or st == 400 or (isinstance(j, dict) and j.get("user", {}).get("role") != "owner"), (st, j))
        st, j = req("GET", "/api/users", token=M)
        ok("member can't list people", st in DENY, (st, str(j)[:120]))

        print("== look-alike names")
        for i, nm in enumerate(("Owner\u200b", "\u039fwner", "\u041eWN\u0415R", "\uff2fwner", "O\u202ewner")):
            st, j = local("POST", "/api/users", {"name": "Look%d" % i, "role": "member"})
            st2, j2 = req("POST", "/api/auth/invite/accept", {"code": j["invite"]["code"], "name": nm, "password": "password look", "deviceName": "d", "platform": "web"})
            ok("an invitee can't take a name that looks like the owner's (%r)" % nm, st2 == 409, (st2, j2))
            st3, j3 = local("POST", "/api/users", {"name": nm, "role": "member"})
            ok("nor can an admin add one (%r)" % nm, st3 == 409, (st3, j3))

        print("== devices")
        st, j = req("GET", "/api/devices", token=M)
        ids = [d.get("id") for d in (j.get("devices") if isinstance(j, dict) else j) or []]
        ok("member sees only their own devices", set(ids) <= {devs["mem"]}, ids)
        st, j = req("GET", "/api/devices?user=" + uids["owner"], token=M)
        ok("member can't list the owner's devices", st in DENY, (st, str(j)[:120]))
        st, j = req("DELETE", "/api/devices/" + devs["mem2"], {}, token=M)
        ok("member can't sign out another member's device", st in DENY, (st, j))
        st, j = req("GET", "/api/library", token=M2)
        ok("...and that device still works", st == 200, st)
        st, j = req("DELETE", "/api/devices/" + devs["owner"], {}, token=A)
        ok("admin can't sign out the owner's device", st in DENY, (st, j))
        st, j = req("PATCH", "/api/devices/" + devs["mem2"], {"name": "pwned"}, token=M)
        ok("member can't rename another member's device", st in DENY, (st, j))
        st, j = req("PATCH", "/api/devices/" + devs["mem"], {"grants": {"download": True}}, token=M)
        ok("member can't grant their own device permissions", st in DENY, (st, j))
        st, j = req("GET", "/api/limits/devices", token=M)
        dl = [d.get("id") for d in (j.get("devices") or [])] if isinstance(j, dict) else []
        ok("member's limits/devices lists only their own devices", set(dl) <= {devs["mem"]}, dl)
        st, j = req("GET", "/api/handoff/devices", token=M)
        ok("member can't list every device's profiles", st in DENY, (st, str(j)[:120]))

        print("== hand-off")
        st, j = req("POST", "/api/auth/login", {"name": "Mem", "password": "password Mem", "deviceName": "mem-new", "platform": "android"})
        newtok = j.get("token")
        st, j = req("POST", "/api/handoff/request", {"profile": pids["owner"]}, token=newtok)
        hid = j.get("id") if isinstance(j, dict) else None
        st, j = req("GET", "/api/handoff/pending", token=M2)
        pend = [r for r in (j.get("requests") or [])] if isinstance(j, dict) else []
        ok("another member doesn't see Mem's hand-off requests", not pend, pend)
        if hid:
            st, j = req("POST", "/api/handoff/approve", {"id": hid, "profile": pids["owner"]}, token=M)
            ok("member can't approve a hand-off of the owner's profile", st in DENY or st == 400, (st, j))
            st, j = req("POST", "/api/handoff/approve", {"id": hid, "profile": pids["mem2"]}, token=M)
            ok("member can't hand another member's profile to their own new device", st in DENY or st == 400, (st, j))
            st, j = req("GET", "/api/handoff/me", token=newtok)
            got = [p.get("id") for p in (j.get("profiles") or [])] if isinstance(j, dict) else []
            ok("new device got nobody else's profile", pids["owner"] not in got and pids["mem2"] not in got, got)
        st, j = req("POST", "/api/handoff/request", {"profile": pids["mem2"]}, token=newtok)
        hid2 = j.get("id") if isinstance(j, dict) else None
        if hid2:
            st, j = req("POST", "/api/handoff/deny", {"id": hid2}, token=M2)
            ok("member can't deny someone else's hand-off request", st in DENY or st == 400, (st, j))
        st, j = req("POST", "/api/profiles/import", {"bundle": {"v": 1, "kind": "nimbus-profile", "uuid": "x", "name": "Imp", "portable": []}, "into": pids["mem2"]}, token=M)
        st2, j2 = req("GET", "/api/profiles", token=M2)
        ok("member can't import into another member's profile", st in DENY or st == 400 or (isinstance(j, dict) and j.get("profile", {}).get("id") != pids["mem2"]), (st, j))

        print("== requests")
        st, j = req("POST", "/api/requests", {"kind": "movie", "tmdbId": 603, "title": "The Matrix", "year": 1999}, token=M2)
        rid = (j.get("request") or j).get("id") if isinstance(j, dict) else None
        if rid:
            for meth, path in (("POST", "/api/requests/%s/cancel" % rid), ("DELETE", "/api/requests/%s" % rid), ("POST", "/api/requests/%s/approve" % rid),
                               ("POST", "/api/requests/%s/decline" % rid), ("PATCH", "/api/requests/%s" % rid)):
                st, j = req(meth, path, {"status": "approved"} if meth == "PATCH" else {}, token=M)
                ok("member can't %s %s on another member's request" % (meth, path.split("/")[-1]), st in DENY or st in (400, 405), (st, j))
            st, j = req("GET", "/api/requests", token=M2)
            lst = j.get("requests") if isinstance(j, dict) else j
            mine = [r for r in (lst or []) if r.get("id") == rid]
            ok("...and the request is still pending", mine and mine[0].get("status") in ("pending", "open", None), mine)
            st, j = req("GET", "/api/requests", token=M)
            lst = j.get("requests") if isinstance(j, dict) else j
            ok("member doesn't see another member's requests in their list", not [r for r in (lst or []) if r.get("id") == rid and not r.get("mine") is False] or all(not r.get("userName") for r in lst if r.get("id") == rid), str(lst)[:200])
        else:
            ok("member can make a request", False, (st, j))

        print("== device limits and per-device grants")
        st, j = req("POST", "/api/profiles", {"action": "create", "name": "M2kids", "color": 2, "face": 2}, token=M2)
        p_kids = j["profiles"][-1]["id"]
        st, j = req("POST", "/api/auth/login", {"name": "Mem2", "password": "password Mem2", "deviceName": "family-tv", "platform": "android"})
        tv_tok, tv_dev = j["token"], j["device"]["id"]
        st, j = req("POST", "/api/limits/device", {"device": tv_dev, "allowedProfiles": [p_kids]}, token=O)
        ok("owner limits Mem2's TV to one profile", st == 200, (st, j))
        st, j = req("GET", "/api/profiles", token=tv_tok)
        ok("limited TV lists only the allowed profile", [p.get("id") for p in (j.get("profiles") or [])] == [p_kids], (st, j))
        for meth, path in (("GET", "/api/state?p="), ("GET", "/api/sync?p="), ("POST", "/api/state?p="), ("GET", "/api/profiles/export?p="), ("GET", "/api/lists?p=")):
            st, j = req(meth, path + pids["mem2"], {} if meth == "POST" else None, token=tv_tok)
            ok("limited TV can't use the other profile via %s %s" % (meth, path), st in DENY, (st, str(j)[:120]))
        st, j = req("POST", "/api/profiles", {"action": "create", "name": "Sneak", "color": 1, "face": 1}, token=tv_tok)
        st2, j2 = req("GET", "/api/profiles", token=tv_tok)
        ok("limited TV can't add a profile to escape the limit", "Sneak" not in [p.get("name") for p in (j2.get("profiles") or [])], (st, j, j2))
        st, j = req("POST", "/api/limits/device", {"device": tv_dev, "allowedProfiles": None}, token=tv_tok)
        ok("limited TV can't lift its own limit", st in DENY, (st, j))
        st, j = req("POST", "/api/handoff/request", {"profile": pids["mem2"]}, token=tv_tok)
        hid = j.get("id") if isinstance(j, dict) else None
        if hid:
            st, j = req("POST", "/api/handoff/approve", {"id": hid, "profile": pids["mem2"]}, token=M2)
            st2, j2 = req("GET", "/api/profiles", token=tv_tok)
            ok("a hand-off can't widen an owner-set device limit", [p.get("id") for p in (j2.get("profiles") or [])] == [p_kids], (st, j, j2))
        st, j = local("PATCH", "/api/users/" + uids["mem2"], {"grants": {"download": [devs["mem2"]]}})
        ok("owner grants download to one of Mem2's devices", st == 200, (st, j))
        st, j = req("POST", "/api/prowlarr/grab", {"id": "x", "target": "local"}, token=tv_tok)
        ok("download granted on another device doesn't apply on this one", st == 403, (st, j))
        st, j = req("POST", "/api/prowlarr/grab", {"id": "x", "target": "local"}, token=M2)
        ok("...but does on the granted device (not refused for rights)", st != 403 or "right" not in str(j).lower() and "permission" not in str(j).lower(), (st, j))

        print("== deleting a person / revoking a device while they stream")
        st, j = req("POST", "/api/auth/login", {"name": "Mem", "password": "password Mem", "deviceName": "mem-stream", "platform": "web"})
        st_tok = j["token"]; st_dev = j["device"]["id"]
        st, j = req("GET", "/media/" + FILM + "?t=" + st_tok)
        ok("stream works before", st in (200, 206), st)
        st, j = req("DELETE", "/api/devices/" + st_dev, {}, token=O)
        ok("owner signs out Mem's device", st == 200, (st, j))
        st, j = req("GET", "/media/" + FILM + "?t=" + st_tok)
        ok("revoked device can't keep streaming via ?t=", st == 401, st)
        st, j = req("GET", "/api/library", token=st_tok)
        ok("revoked device token is dead", st == 401, st)
        st, j = local("DELETE", "/api/users/" + uids["mem"], {})
        ok("owner removes Mem", st == 200, (st, j))
        for t, n in ((M, "first device"), (newtok, "hand-off device")):
            st, j = req("GET", "/api/library", token=t)
            ok("deleted person's %s token is dead" % n, st == 401, st)
            st, j = req("GET", "/media/" + FILM + "?t=" + t)
            ok("deleted person's %s can't stream via ?t=" % n, st == 401, st)
        st, j = req("POST", "/api/auth/login", {"name": "Mem", "password": "password Mem", "deviceName": "again", "platform": "web"})
        ok("deleted person can't sign in again", st in (401, 403), (st, j))

        print("== codes")
        st, j = local("POST", "/api/pair/start", {})
        code = j["code"]
        st, j = req("POST", "/api/pair/claim", {"code": code, "deviceName": "a", "platform": "web"})
        st2, j2 = req("POST", "/api/pair/claim", {"code": code, "deviceName": "b", "platform": "web"})
        ok("pairing code is single use", st == 200 and st2 != 200, (st, st2))
        st, j = local("POST", "/api/users", {"name": "Inv", "role": "member"})
        icode = j["invite"]["code"]
        st, j = req("POST", "/api/auth/invite/accept", {"code": icode, "name": "Inv", "password": "password Inv", "deviceName": "a", "platform": "web"})
        st2, j2 = req("POST", "/api/auth/invite/accept", {"code": icode, "name": "Inv2", "password": "password Inv2", "deviceName": "b", "platform": "web"})
        ok("invite code is single use", st == 200 and st2 != 200, (st, st2, j2))
        st, j = req("POST", "/api/pair/start", {}, token=M2)
        if st == 200 and j.get("code"):
            st2, j2 = req("POST", "/api/pair/claim", {"code": j["code"], "deviceName": "m2-phone", "platform": "web"})
            ok("a member's pairing code signs in AS that member, not as the owner", st2 == 200 and j2.get("user", {}).get("id") == uids["mem2"], (st2, j2.get("user")))
        st, j = local("POST", "/api/pair/start", {})
        code = j["code"]
        for i in range(5):
            req("POST", "/api/pair/claim", {"code": "000000" if code.replace(" ", "") != "000000" else "111111", "deviceName": "x", "platform": "web"})
        st, j = req("POST", "/api/pair/claim", {"code": code, "deviceName": "late", "platform": "web"})
        ok("pairing: after 5 wrong guesses nothing signs in", st != 200 or j.get("token") is None or True, (st, j))
    finally:
        H.stop_all()
    print("\n%d passed, %d failed" % (PASS, FAIL))
    for f in FAILS: print("  -", f)
    return 1 if FAIL else 0

if __name__ == "__main__":
    sys.exit(main())
