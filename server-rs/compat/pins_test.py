"""Profile PINs, trusted devices, device limits (limits.py / src/limits.rs). Same contract on both servers:
    python3 pins_test.py                                                   # the Python server
    NIMBUS_SERVER_BIN=../target/release/nimbus-server python3 pins_test.py  # the Rust port"""
import http.client, json, os, sys, time
from pathlib import Path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import harness as H
MP, SP = 9967, 8967
PASS = FAIL = 0
def ok(name, cond, extra=""):
    global PASS, FAIL
    if cond: PASS += 1; print("  PASS", name) if os.environ.get("VERBOSE") else None
    else: FAIL += 1; print("  FAIL", name, extra)
REMOTE = {"Host": "192.168.1.50:%d" % SP}
def req(method, path, body=None, token=None, headers=None):
    h = http.client.HTTPConnection("127.0.0.1", SP, timeout=30)
    hd = dict(headers or {}); data = None
    if body is not None: data = json.dumps(body).encode(); hd["Content-Type"] = "application/json"
    elif method != "GET": data = b""
    if token: hd["Authorization"] = "Bearer " + token
    h.request(method, path, body=data, headers=hd); r = h.getresponse(); b = r.read(); h.close()
    try: j = json.loads(b or b"null")
    except Exception: j = {"_raw": b[:200]}
    return r.status, j
def L(m, p, b=None, **k): return req(m, p, b, **k)
def R(m, p, b=None, token=None, **k):
    hd = dict(REMOTE); hd["X-Nimbus-Caps"] = "pins"; hd.update(k.pop("headers", {}) or {}); return req(m, p, b, token=token, headers=hd)
PW = "correct horse"
def pair(name="Phone"):
    s, j = L("POST", "/api/pair/start"); code = j["code"].replace(" ", "")
    s, j = R("POST", "/api/pair/claim", {"code": code, "deviceName": name, "platform": "android"})
    assert s == 200, (s, j)
    # new devices start with no profiles (handoff default "ask"); these tests are about PINs/limits, so this computer
    # gives the device its account's profiles straight away
    s2, j2 = L("POST", "/api/handoff/devices/" + j["device"]["id"], {"mode": "all", "profiles": []})
    assert s2 == 200 or (H.BIN and isinstance(j2, dict) and j2.get("unported")), (s2, j2)   # Rust: no handoff yet = every profile
    return j["token"], j["device"]["id"]

def main():
    H.start_mock(MP)
    app, env = H.make_app("pins", MP, extra_cfg={"auto_rename": False})
    os.environ["NIMBUS_DEBUG_LIMITS"]="1"; H.start_server(app, env, SP)
    try:
        s, j = L("POST", "/api/profiles", {"action": "create", "name": "Albert", "color": 1, "face": 2}); p0 = j["profiles"][0]["id"]
        s, j = L("GET", "/api/limits/state"); ok("before accounts: limits API is inert (404/unknown)", s in (404, 200) and "profiles" not in (j or {}), (s, j))
        s, j = L("GET", "/api/state?p=" + p0); ok("before accounts: state open", s == 200)
        s, j = L("POST", "/api/auth/setup", {"name": "Albert", "password": PW, "serverName": "Mac"}); assert s == 200, j
        t1, d1 = pair("Phone"); t2, d2 = pair("Tablet"); t3, d3 = pair("TV")

        print("== owner profile needs a PIN by default")
        s, j = L("GET", "/api/state?p=" + p0); ok("this computer opens the owner profile without a PIN", s == 200, (s, j))
        s, j = R("GET", "/api/state?p=" + p0, token=t1); ok("new device: owner profile -> 403 setup-required", s == 403 and j.get("pin") == "setup-required" and j.get("profile") == p0, (s, j))
        s, j = R("GET", "/api/library", token=t1); ok("requests without a profile still work", s == 200)
        s, j = R("GET", "/api/state?p=" + p0, token=t1, headers={"X-Nimbus-Caps": ""}); ok("an older app (no pins capability) isn't locked out before a PIN exists", s == 200, (s, j))
        s, j = L("POST", "/api/limits/settings", {"strictPinSetup": True}); s2, j2 = R("GET", "/api/state?p=" + p0, token=t1, headers={"X-Nimbus-Caps": ""})
        ok("strictPinSetup blocks older apps too", s == 200 and s2 == 403 and j2.get("pin") == "setup-required", (s, s2, j2))
        s, j = L("POST", "/api/limits/settings", {"strictPinSetup": False}); ok("strict off again", s == 200)
        s, j = R("GET", "/api/limits/state", token=t1)
        pr = j["profiles"][0]
        ok("state: needsSetup, not open, not trusted", s == 200 and pr["needsSetup"] and not pr["open"] and pr["pinRequired"] and not j["device"]["trusted"] and j["device"]["id"] == d1, j)
        s, j = R("POST", "/api/limits/open", {"profile": p0}, token=t1); ok("open without a PIN set -> setup-required", s == 403 and j.get("pin") == "setup-required", (s, j))
        s, j = R("POST", "/api/limits/pin", {"profile": p0, "pin": "1234"}, token=t1); ok("set PIN needs proof", s == 403 and j.get("proof") == "required", (s, j))
        s, j = R("POST", "/api/limits/pin", {"profile": p0, "pin": "1234", "password": "nope nope"}, token=t1); ok("wrong password refused", s == 403 and j.get("proof") == "wrong", (s, j))
        s, j = R("POST", "/api/limits/pin", {"profile": p0, "pin": "12", "password": PW}, token=t1); ok("bad PIN shape -> 400", s == 400, (s, j))
        s, j = R("POST", "/api/limits/pin", {"profile": p0, "pin": "1234", "password": PW}, token=t1); ok("set PIN with the account password", s == 200 and j["hasPin"], (s, j))
        s, j = R("GET", "/api/state?p=" + p0, token=t1); ok("the device that set it has it open", s == 200, (s, j))

        print("== PIN gate on every profile-scoped endpoint")
        scoped = [("GET", "/api/state?p=" + p0, None), ("POST", "/api/state?p=" + p0, {"progress": {}}), ("GET", "/api/lists?p=" + p0, None),
                  ("GET", "/api/sync?p=" + p0 + "&since=", None), ("POST", "/api/sync?p=" + p0, {"changes": []}),
                  ("GET", "/api/recs?p=" + p0, None), ("GET", "/api/catalog/rows?page=home&p=" + p0, None)]
        for m, p, b in scoped:
            s, j = R(m, p, b, token=t2, headers={"X-Nimbus-Caps": ""}); ok("locked: %s %s -> 403 pin required (any client)" % (m, p.split("?")[0]), s == 403 and j.get("pin") == "required", (s, j))
            s, j = R(m, p, b, token=t1); ok("open:   %s %s not refused by the PIN gate" % (m, p.split("?")[0]), not (s == 403 and j and j.get("pin")), (s, j))
        s, j = R("GET", "/api/library", token=t2, headers={"X-Nimbus-Profile": p0}); ok("X-Nimbus-Profile header is gated too", s == 403 and j.get("pin") == "required", (s, j))
        s, j = R("POST", "/api/limits/open", {"profile": p0}, token=t2); ok("open with no pin -> required", s == 403 and j.get("pin") == "required")
        s, j = R("POST", "/api/limits/open", {"profile": p0, "pin": "1234"}, token=t2); ok("open with the PIN", s == 200 and j["expires"] > time.time(), (s, j))
        s, j = R("GET", "/api/state?p=" + p0, token=t2); ok("then the profile works", s == 200)
        s, j = R("POST", "/api/limits/close", {}, token=t2); s, j = R("GET", "/api/state?p=" + p0, token=t2); ok("close locks it again", s == 403 and j.get("pin") == "required")
        s, j = R("GET", "/api/state?p=p999999", token=t2); ok("someone else's / unknown profile still 403 Unknown profile", s == 403 and not j.get("pin"), (s, j))

        print("== lockout")
        left = []
        for i in range(5):
            s, j = R("POST", "/api/limits/open", {"profile": p0, "pin": "0000"}, token=t3); left.append((s, j.get("pin"), j.get("triesLeft")))
        ok("5 wrong PINs count down", [x[2] for x in left] == [4, 3, 2, 1, 0] and all(x[0] == 403 and x[1] == "wrong" for x in left), left)
        s, j = R("POST", "/api/limits/open", {"profile": p0, "pin": "1234"}, token=t3); ok("then even the right PIN waits (429)", s == 429 and j.get("retryAfter", 0) > 0, (s, j))
        s, j = R("POST", "/api/limits/open", {"profile": p0, "pin": "1234"}, token=t2); ok("lockout is per device", s == 200)

        print("== trust")
        s, j = R("POST", "/api/limits/trust", {"device": d3, "trusted": True}, token=t3); ok("an untrusted device can't trust itself", s == 403 and j.get("trust") == "untrusted", (s, j))
        s, j = L("POST", "/api/limits/trust", {"device": d3, "trusted": True}); ok("this computer trusts the TV", s == 200 and j["trusted"])
        s, j = R("GET", "/api/state?p=" + p0, token=t3); ok("trusted device: no PIN asked (even while locked out)", s == 200, (s, j))
        s, j = R("POST", "/api/limits/trust", {"device": d1, "trusted": True}, token=t3); ok("a trusted device can trust another of mine", s == 200)
        s, j = R("POST", "/api/limits/trust", {"device": d1, "trusted": False}, token=t3); ok("and untrust it", s == 200 and not j["trusted"])
        s, j = L("POST", "/api/limits/trust", {"trusted": False}); ok("this computer can stop trusting itself", s == 200)
        s, j = L("GET", "/api/state?p=" + p0); ok("then it needs the PIN too", s == 403 and j.get("pin") == "required", (s, j))
        s, j = L("POST", "/api/limits/open", {"profile": p0, "pin": "1234"}); s2, j2 = L("GET", "/api/state?p=" + p0); ok("PIN opens it on this computer", s == 200 and s2 == 200)
        s, j = L("POST", "/api/limits/trust", {"trusted": True}); ok("trust this computer again", s == 200)
        s, j = R("POST", "/api/limits/trust", {"device": "d99999", "trusted": True}, token=t3); ok("unknown device -> 404", s == 404)

        print("== change / remove / reset")
        s, j = R("POST", "/api/limits/pin", {"profile": p0, "pin": "5678", "currentPin": "0000"}, token=t1); ok("change with a wrong current PIN refused", s == 403 and j.get("proof") == "wrong")
        s, j = R("POST", "/api/limits/pin", {"profile": p0, "pin": "5678", "currentPin": "1234"}, token=t1); ok("change with the current PIN", s == 200)
        s, j = R("GET", "/api/state?p=" + p0, token=t2); ok("other devices must enter the new PIN", s == 403 and j.get("pin") == "required")
        s, j = R("POST", "/api/limits/open", {"profile": p0, "pin": "1234"}, token=t2); ok("old PIN no longer works", s == 403 and j.get("pin") == "wrong")
        s, j = R("POST", "/api/limits/pin", {"profile": p0, "pin": "", "password": PW}, token=t1); ok("owner can't remove while required", s == 409 and j.get("pin") == "required-for-admins", (s, j))
        s, j = R("POST", "/api/limits/settings", {"requirePinForAdmins": False, "password": PW}, token=t1); ok("turn off needs iUnderstand", s == 400 and j.get("confirm") == "required", (s, j))
        s, j = R("POST", "/api/limits/settings", {"requirePinForAdmins": False, "iUnderstand": True}, token=t1); ok("turn off needs the password", s == 403 and j.get("proof") == "required", (s, j))
        s, j = R("POST", "/api/limits/settings", {"requirePinForAdmins": False, "iUnderstand": True, "password": PW}, token=t1); ok("turn off with both", s == 200 and j["requirePinForAdmins"] is False, (s, j))
        s, j = L("GET", "/api/activity?kind=security"); ok("turning it off is in the activity log", s == 200 and any("TURNED OFF" in (e.get("detail") or "") for e in j.get("events", [])), (s, str(j)[:300]))
        s, j = R("POST", "/api/limits/pin", {"profile": p0, "pin": None, "currentPin": "5678"}, token=t1); ok("now the PIN can be removed", s == 200 and j["hasPin"] is False, (s, j))
        s, j = R("GET", "/api/state?p=" + p0, token=t2); ok("no PIN, not required -> open everywhere", s == 200)
        s, j = R("POST", "/api/limits/settings", {"requirePinForAdmins": True}, token=t1); ok("turning it back on needs no proof", s == 200)
        s, j = R("GET", "/api/state?p=" + p0, token=t2); ok("required again -> setup-required", s == 403 and j.get("pin") == "setup-required")
        s, j = L("POST", "/api/limits/pin", {"profile": p0, "pin": "4321"}); ok("this computer sets a first PIN without proof", s == 200, (s, j))
        s, j = R("POST", "/api/limits/pin/reset", {"profile": p0}, token=t1); ok("own reset needs the password", s == 403)
        s, j = R("POST", "/api/limits/pin/reset", {"profile": p0, "password": PW}, token=t1); ok("own reset with the password", s == 200 and not j["hasPin"])
        s, j = L("POST", "/api/limits/pin", {"profile": p0, "pin": "4321"}); assert s == 200

        print("== a member")
        s, j = L("POST", "/api/users", {"name": "Mum", "role": "member"}); mum_id, code = j["user"]["id"], j["invite"]["code"]
        s, j = R("POST", "/api/auth/invite/accept", {"code": code, "password": "mums password", "deviceName": "Mum's phone", "platform": "ios"}); tm, dm = j["token"], j["device"]["id"]
        s, j = R("POST", "/api/profiles", {"action": "create", "name": "Mum", "color": 2, "face": 1}, token=tm); pm = [p for p in j["profiles"] if p["name"] == "Mum"][0]["id"]
        s, j = R("POST", "/api/profiles", {"action": "create", "name": "Kid", "color": 3, "face": 1, "kids": True}, token=tm); pk = [p for p in j["profiles"] if p["name"] == "Kid"][0]["id"]
        s, j = R("GET", "/api/state?p=" + pm, token=tm); ok("member profile needs no PIN by default", s == 200, (s, j))
        s, j = R("GET", "/api/state?p=" + p0, token=tm); ok("member can't touch the owner's profile", s == 403 and not j.get("pin"))
        s, j = R("POST", "/api/limits/open", {"profile": p0, "pin": "4321"}, token=tm); ok("member can't open the owner's profile even with its PIN", s == 404, (s, j))
        s, j = R("POST", "/api/limits/pin", {"profile": pm, "pin": "2468", "password": "mums password"}, token=tm); ok("member sets a PIN on her profile", s == 200)
        tm2 = None
        s, j = R("POST", "/api/auth/login", {"name": "Mum", "password": "mums password", "deviceName": "Mum's iPad", "platform": "ios"}); tm2, dm2 = j["token"], j["device"]["id"]
        s, j = R("GET", "/api/state?p=" + pm, token=tm2); ok("a newly signed-in device starts with no profiles", s == 403 and j.get("limit") == "profile", (s, j))
        s, j = L("POST", "/api/handoff/devices/" + dm2, {"mode": "all", "profiles": []}); assert s == 200, (s, j)
        s, j = R("GET", "/api/state?p=" + pm, token=tm2); ok("her other device needs the PIN", s == 403 and j.get("pin") == "required", (s, j))
        s, j = R("POST", "/api/limits/pin/reset", {"profile": p0}, token=tm); ok("member can't reset the owner's PIN", s == 403)
        s, j = R("POST", "/api/limits/pin/reset", {"profile": pm}, token=t1); ok("owner resets a member's PIN", s == 200, (s, j))
        s, j = R("GET", "/api/state?p=" + pm, token=tm2); ok("then it opens", s == 200)
        s, j = R("POST", "/api/limits/settings", {"requirePinForAdmins": False, "iUnderstand": True, "password": "mums password"}, token=tm); ok("member can't change the rule", s == 403)
        s, j = R("GET", "/api/limits/devices", token=tm); ok("member sees only her own devices", s == 200 and {d["id"] for d in j["devices"]} == {dm, dm2}, j)
        s, j = R("GET", "/api/limits/devices", token=t1); ok("owner sees every device with a summary", s == 200 and len(j["devices"]) == 6 and all("limits" in d and "trusted" in d for d in j["devices"]), j)
        s, j = R("GET", "/api/devices", token=tm); ok("/api/devices carries trusted/limited too", s == 200 and all("limited" in d for d in (j if isinstance(j, list) else j.get("devices", []))), j)

        print("== device limits")
        s, j = R("POST", "/api/limits/device", {"device": dm2, "noUpdate": True}, token=tm); ok("member can't set limits", s == 403)
        s, j = L("POST", "/api/limits/device", {"device": dm2, "allowedProfiles": [p0]}); ok("allowedProfiles must belong to the device's account", s == 400, (s, j))
        s, j = L("POST", "/api/limits/device", {"device": dm2, "allowedProfiles": [pk]}); ok("owner limits Mum's iPad to the Kid profile", s == 200 and j["limited"] and j["limits"]["allowedProfiles"] == [pk], (s, j))
        s, j = R("GET", "/api/state?p=" + pm, token=tm2); ok("other profile refused: limit profile", s == 403 and j.get("limit") == "profile", (s, j))
        s, j = R("GET", "/api/profiles", token=tm2); ok("profile list shows only the allowed one", s == 200 and [p["id"] for p in j["profiles"]] == [pk], j)
        s, j = R("GET", "/api/limits/state", token=tm2); ok("limits state lists only allowed profiles", [p["id"] for p in j["profiles"]] == [pk] and j["device"]["limits"]["allowedProfiles"] == [pk], j)
        s, j = R("GET", "/api/catalog/rows?page=home", token=tm2); ok("limited device with no profile chosen -> choose", s == 403 and j.get("profile") == "choose", (s, j))
        s, j = R("POST", "/api/limits/open", {"profile": pm}, token=tm2); ok("can't open a profile outside the list", s == 403 and j.get("limit") == "profile")
        s, j = R("POST", "/api/limits/open", {"profile": pk}, token=tm2); ok("open the allowed profile", s == 200)
        s, j = R("GET", "/api/catalog/rows?page=home", token=tm2); ok("then requests without a profile run as it", s == 200, (s, str(j)[:200]))
        s, j = R("POST", "/api/profiles", {"action": "create", "name": "Sneaky", "color": 1, "face": 1}, token=tm2); ok("limited device can't create profiles", s == 403 and j.get("limit") == "profile", (s, j))
        s, j = L("POST", "/api/limits/device", {"device": dm2, "allowedProfiles": None, "kidsDevice": True}); ok("switch to kidsDevice", s == 200 and j["limits"]["kidsDevice"] and j["limits"]["allowedProfiles"] is None)
        s, j = R("GET", "/api/state?p=" + pm, token=tm2); ok("kids device: adult profile refused", s == 403 and j.get("limit") == "kids", (s, j))
        s, j = R("GET", "/api/state?p=" + pk, token=tm2); ok("kids device: kids profile fine", s == 200)
        s, j = R("GET", "/api/library", token=t2); ok("owner's tablet can manage before limits", s == 200 and j.get("canManage") is True, str(j)[:120])
        s, j = L("POST", "/api/limits/device", {"device": d2, "noUpdate": True, "noSettings": True}); ok("limit the owner's tablet", s == 200)
        s, j = R("GET", "/api/library", token=t2); ok("noUpdate: canManage false there", s == 200 and j.get("canManage") is False and not j.get("canDelete") and not j.get("canAdmin"), str({k: j.get(k) for k in ("canManage", "canDelete", "canAdmin")}))
        s, j = R("GET", "/api/library", token=t1); ok("other devices of the same account unaffected", s == 200 and j.get("canManage") is True)
        s, j = R("POST", "/api/users", {"name": "Eve", "role": "member"}, token=t2); ok("noSettings: can't add people", s == 403 and j.get("limit") == "settings", (s, j))
        s, j = R("POST", "/api/limits/device", {"device": d2, "noUpdate": False, "noSettings": False}, token=t2); ok("a limited device can't lift its own limits", s == 403, (s, j))
        s, j = R("POST", "/api/limits/settings", {"requirePinForAdmins": False, "iUnderstand": True, "password": PW}, token=t2); ok("nor change the PIN rule", s == 403)
        s, j = R("POST", "/api/limits/pin", {"profile": p0, "pin": "9999", "password": PW}, token=t2); ok("nor change PINs", s == 403 and j.get("limit") == "settings")
        s, j = R("POST", "/api/limits/device", {"device": d2, "noUpdate": False, "noSettings": False}, token=t1); ok("another owner device lifts them", s == 200 and not j["limited"])
        s, j = R("GET", "/api/library", token=t2); ok("rights are back", j.get("canManage") is True)
        s, j = R("POST", "/api/limits/device", {"device": "nope"}, token=t1); ok("unknown device -> 404", s == 404)
        s, j = R("POST", "/api/limits/device", {"device": d2, "noUpdate": "yes"}, token=t1); ok("bad value -> 400", s == 400)
        s, j = R("POST", "/api/limits/open", {"profile": p0, "pin": "4321"}, token=t1, headers={"Origin": "http://evil.example"}); ok("cross-site POST refused", s == 403)
        s, j = R("GET", "/api/limits/state"); ok("not signed in -> 401", s == 401, (s, j))
        s, j = R("POST", "/api/profiles", {"action": "delete", "id": pm}, token=tm); s, j = R("GET", "/api/limits/state", token=tm); ok("deleted profile gone from state", pm not in [p["id"] for p in j["profiles"]])
    finally:
        H.stop_all()
    print("\n%d passed, %d failed" % (PASS, FAIL)); sys.exit(1 if FAIL else 0)
if __name__ == "__main__": main()
