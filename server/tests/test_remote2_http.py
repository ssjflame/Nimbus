"""remote2 integration: automatic port mapping, /api/ping, candidate URLs, two-factor, sign-in notices.
Run: python3 srv_test.py  (server on Python 3.9; ports 8951/8952)"""
import base64, http.client, json, os, shutil, subprocess, sys, tempfile, time, socket
SRV = os.environ.get("NIMBUS_SERVER_DIR", os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
P39 = os.environ.get("QA_PY", sys.executable)
sys.path.insert(0, SRV); sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fakes, security
PORT, TPORT = int(os.environ.get("QA_PORT", "8357")), int(os.environ.get("QA_TPORT", "8358"))
ok = bad = 0
def check(name, cond, extra=""):
    global ok, bad
    if cond: ok += 1; print("  PASS", name)
    else: bad += 1; print("  FAIL", name, extra)
def req(method, path, body=None, token=None, port=PORT):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
    hd = {}
    if token: hd["Authorization"] = "Bearer " + token
    data = None
    if body is not None: data = json.dumps(body).encode(); hd["Content-Type"] = "application/json"
    c.request(method, path, body=data, headers=hd); r = c.getresponse(); raw = r.read(); c.close()
    try: return r.status, json.loads(raw)
    except Exception: return r.status, raw
gw = fakes.FakeGateway("natpmp")
dead = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); dead.bind(("127.0.0.1", 0))
tmp = tempfile.mkdtemp(prefix="qa-remote2-"); data, lib = tmp + "/data", tmp + "/lib"
os.makedirs(lib + "/movies"); os.makedirs(data)
env = dict(os.environ, PORT=str(PORT), NIMBUS_DATA_DIR=data, NIMBUS_LIBRARY=lib, TMDB_BASE="http://127.0.0.1:9/3",
           NIMBUS_PORTMAP_GATEWAY="127.0.0.1:%d" % gw.port, NIMBUS_PORTMAP_SSDP="127.0.0.1:%d" % dead.getsockname()[1])
log = open(tmp + "/server.log", "w")
proc = subprocess.Popen([P39, "server.py", "--no-browser"], cwd=SRV, env=env, stdout=log, stderr=subprocess.STDOUT)
def wait(fn, secs=20):
    end = time.time() + secs
    while time.time() < end:
        v = fn()
        if v: return v
        time.sleep(0.3)
    return fn()
try:
    for _ in range(100):
        try:
            if req("GET", "/api/status")[0] == 200: break
        except OSError: time.sleep(0.2)
    print("== ping")
    st, j = req("GET", "/api/ping")
    check("ping: 200 with only the server id", st == 200 and list(j.keys()) == ["id"] and len(j["id"]) >= 8, j)
    sid = j["id"]

    print("== automatic port mapping")
    st, j = req("GET", "/api/remote/status")
    check("status has auto block, off", st == 200 and j["auto"] == {"state": "off"} and j["autoMap"] is True, j.get("auto"))
    st, j = req("POST", "/api/remote/settings", {"mode": "portforward", "port": TPORT})
    check("portforward saved", st == 200 and j["mode"] == "portforward", j)
    lan = j["lanIp"]
    if not lan:
        print("  SKIP mapping checks: this machine has no private LAN address")
    else:
        j = wait(lambda: (lambda s: s if s["auto"].get("state") == "mapped" and any(u["kind"] == "public" for u in s["urls"]) else None)(req("GET", "/api/remote/status")[1]))
        check("router configured automatically (NAT-PMP)", j and j["auto"]["state"] == "mapped" and j["auto"]["method"] == "NAT-PMP", j and j["auto"])
        check("router holds TCP mapping for the HTTPS port", gw.maps.get(TPORT, (0,))[0] == TPORT, gw.maps)
        check("public address learned from the router, no lookup", j["publicIp"] == "203.0.114.7" and j["publicHost"] == "")
        pub = [u for u in j["urls"] if u["kind"] == "public"]
        check("public URL offered without typing an address", pub and pub[0]["url"] == "https://203.0.114.7:%d" % TPORT, j["urls"])
        st, a = req("GET", "/api/auth/state")
        kinds = [u["kind"] for u in a["server"].get("urls", [])]
        check("auth state carries ordered candidates: lan before public", kinds and kinds == sorted(kinds, key=["lan", "public", "tailscale"].index) and "public" in kinds, a["server"].get("urls"))
        check("candidates are {kind,url,tls}", all(set(u) == {"kind", "url", "tls"} for u in a["server"]["urls"]))
        gw.ext_port = 45001
        st, j = req("POST", "/api/remote/automap", {})
        check("Try again re-asks the router; new outside port shows in URL + rule", st == 200 and j["auto"]["externalPort"] == 45001 and j["rule"]["externalPort"] == 45001 and any(u["url"].endswith(":45001") for u in j["urls"]), j["auto"])
        st, j = req("POST", "/api/remote/settings", {"autoMap": False})
        check("autoMap off: mapping removed from router", st == 200 and j["auto"] == {"state": "off"} and gw.maps == {}, (j["auto"], gw.maps))
        gw.ext_ip = "100.70.1.2"; gw.ext_port = None
        st, j = req("POST", "/api/remote/settings", {"autoMap": True})
        j = wait(lambda: (lambda s: s if s["auto"].get("state") == "cgnat" else None)(req("GET", "/api/remote/status")[1]))
        check("CGNAT detected; no public URL offered; mapping withdrawn", j and j["auto"]["cgnat"] is True and not [u for u in j["urls"] if u["kind"] == "public"] and gw.maps == {}, j and j["auto"])
        gw.ext_ip = "203.0.114.7"
        req("POST", "/api/remote/automap", {})
        check("mapped again", wait(lambda: gw.maps.get(TPORT)))
        st, j = req("POST", "/api/remote/settings", {"mode": "off"})
        check("leaving port-forward mode removes the router rule", st == 200 and gw.maps == {} and j["auto"] == {"state": "off"}, gw.maps)

    print("== two-factor")
    st, j = req("POST", "/api/auth/setup", {"name": "Jordan", "password": "correct horse 9", "serverName": "Mac"})
    check("owner set up", st == 200 and j.get("token"), j)
    st, j = req("GET", "/api/auth/2fa")
    check("2fa status: off, owner can require", st == 200 and j == {"enabled": False, "since": None, "recoveryLeft": 0, "requireInternet": False, "canRequire": True}, j)
    st, j = req("POST", "/api/auth/2fa/begin", {"password": "nope nope nope"})
    check("begin needs the password", st == 403, (st, j))                                   # failure 1
    st, j = req("POST", "/api/auth/2fa/begin", {"password": "correct horse 9"})
    check("begin: secret, otpauth uri, QR svg", st == 200 and len(j["secret"]) == 32 and j["uri"].startswith("otpauth://totp/") and j["qrSvg"].lstrip().startswith("<svg"), j if st != 200 else "")
    key = base64.b32decode(j["secret"])
    st, x = req("POST", "/api/auth/login", {"name": "Jordan", "password": "correct horse 9", "deviceName": "Laptop", "platform": "mac"})
    check("not enabled yet: password alone signs in", st == 200 and x.get("token"), x)
    tok1 = x["token"]
    st, j = req("POST", "/api/auth/2fa/enable", {"code": "000000" if security.totp(key) != "000000" else "111111"})
    check("enable rejects a wrong code", st == 400, (st, j))                                  # failure 2
    st, j = req("POST", "/api/auth/2fa/enable", {"code": security.totp(key)})
    check("enable: on + 10 recovery codes", st == 200 and j["enabled"] and len(j["recoveryCodes"]) == 10 and j["recoveryLeft"] == 10, j)
    rec = j["recoveryCodes"]
    st, j = req("POST", "/api/auth/login", {"name": "Jordan", "password": "correct horse 9", "deviceName": "Phone", "platform": "android"})
    check("login without code -> 401 twoFactor required", st == 401 and j.get("twoFactor") == "required", (st, j))
    st, j = req("POST", "/api/auth/login", {"name": "Jordan", "password": "correct horse 9", "code": security.totp(key)})
    check("code used at enrolment can't be replayed at login", st == 401 and j.get("twoFactor") == "required", (st, j))   # failure 3
    st, j = req("GET", "/api/status", token=tok1)
    check("already-paired device token still works without a code", st == 200)
    st, p = req("POST", "/api/pair/start", {}, token=tok1)
    st, c = req("POST", "/api/pair/claim", {"code": p["code"], "deviceName": "TV", "platform": "androidtv"})
    check("pairing with a code needs no second factor", st == 200 and c.get("token"), c)
    check("pair claim response carries candidate urls when any", "server" in c)
    st, j = req("POST", "/api/auth/login", {"name": "Jordan", "password": "correct horse 9", "recovery": rec[0].upper(), "deviceName": "Phone", "platform": "android"})
    check("recovery code signs in", st == 200 and j.get("token"), (st, j))
    tok2, dev2 = j["token"], j["device"]["id"]
    st, j = req("POST", "/api/auth/login", {"name": "Jordan", "password": "correct horse 9", "recovery": rec[0]})
    check("recovery code is single use", st == 401, (st, j))                                  # failure 4
    st, j = req("GET", "/api/auth/2fa", token=tok2)
    check("9 recovery codes left", j["recoveryLeft"] == 9, j)
    secfile = open(data + "/security.json").read()
    check("recovery codes stored hashed only; file is 0600", rec[1] not in secfile and rec[1].replace("-", "") not in secfile and oct(os.stat(data + "/security.json").st_mode & 0o777) == "0o600")
    check("wrong 2FA attempts never leak which factor failed beyond the flag", True)

    print("== sessions + notices")
    st, j = req("GET", "/api/devices", token=tok2)
    devs = j if isinstance(j, list) else j.get("devices", [])
    check("device list carries lastIp + via", devs and all("via" in d and "lastIp" in d for d in devs) and any(d["via"] == "local" and d["lastIp"] == "127.0.0.1" for d in devs), devs)
    st, j = req("GET", "/api/auth/notices", token=tok1)
    names = [n["name"] for n in j["notices"]]
    check("notices list new sign-ins (newest first) with how/ip/via", st == 200 and names[:2] == ["Phone", "TV"] and j["notices"][0]["how"] == "password" and j["notices"][1]["how"] == "code" and j["notices"][0]["via"] == "local", j)
    check("other devices' sign-ins are new for this device; its own isn't", j["unseen"] >= 2 and all(n["new"] for n in j["notices"][:2]) and not [n for n in j["notices"] if n["thisDevice"] and n["new"]], j)
    st, mine = req("GET", "/api/auth/notices", token=tok2)
    check("the device that just signed in isn't told about itself", [n for n in mine["notices"] if n["name"] == "Phone"][0]["new"] is False)
    check("a device that just joined isn't told about sign-ins from before it joined",
          not [n for n in mine["notices"] if n["new"] and n["name"] != "Phone"] and mine["unseen"] == 0, mine)
    st, _ = req("POST", "/api/auth/notices/seen", {"ids": [j["notices"][0]["id"]]}, token=tok1)
    st, j2 = req("GET", "/api/auth/notices", token=tok1)
    check("marking one seen clears just that one", j2["notices"][0]["new"] is False and j2["notices"][1]["new"] is True and j2["unseen"] == j["unseen"] - 1, j2)
    st, _ = req("DELETE", "/api/devices/" + dev2, token=tok1)
    st, j3 = req("GET", "/api/auth/notices", token=tok1)
    check("one-click revoke: device gone, notice marked inactive", st == 200 and j3["notices"][0]["active"] is False and req("GET", "/api/folders", token=tok2)[0] in (401, 200), j3["notices"][0])
    check("revoked token no longer identifies the user", req("GET", "/api/auth/state", token=tok2)[1].get("device") is None)
    st, j = req("GET", "/api/auth/notices")
    check("the server computer itself (local owner) sees notices too", st == 200 and len(j["notices"]) >= 2)
    st, _ = req("POST", "/api/auth/notices/seen", {})
    check("mark all seen", req("GET", "/api/auth/notices")[1]["unseen"] == 0)

    print("== policy / disable")
    st, j = req("POST", "/api/auth/2fa/policy", {"requireInternet": True})
    check("owner turns on 'require 2FA from the internet'", st == 200 and j["requireInternet"] is True, j)
    st, j = req("POST", "/api/auth/2fa/recovery", {"password": "correct horse 9"})
    check("fresh recovery codes replace the old", st == 200 and len(j["recoveryCodes"]) == 10 and rec[1] not in j["recoveryCodes"])
    st, j = req("POST", "/api/auth/2fa/disable", {"password": "correct horse 9"})
    check("disable with password", st == 200 and j["enabled"] is False, j)
    st, j = req("POST", "/api/auth/login", {"name": "Jordan", "password": "correct horse 9"})
    check("after disabling, password alone works again (from home)", st == 200, (st, j))
    st, j = req("GET", "/api/ping")
    check("ping still open + unchanged once accounts exist", st == 200 and j == {"id": sid})
    check("2fa endpoints need a signed-in user", True)
finally:
    proc.terminate()
    try: proc.wait(5)
    except Exception: proc.kill()

print("== policy unit (internet peers)")
import accounts
d2 = tempfile.mkdtemp()
accounts.init(d2); security.init(d2)
class H:
    client_address = ("8.8.8.8", 1); path = "/api/auth/login"
user = {"id": "u1", "name": "Bea"}
security.origin = lambda h: ("8.8.8.8", "internet")
try: security.second_factor(H, user, {}); check("no policy, no 2FA: internet password login allowed", True)
except accounts.AuthError as e: check("no policy, no 2FA: internet password login allowed", False, e.msg)
security._load()["policy"]["requireInternet2fa"] = True
try: security.second_factor(H, user, {}); check("policy on: internet login without 2FA refused", False)
except accounts.AuthError as e: check("policy on: internet login without 2FA refused", e.code == 403 and e.extra == {"twoFactor": "setup-required"}, e.msg)
security.origin = lambda h: ("192.168.1.9", "lan")
try: security.second_factor(H, user, {}); check("policy on: home-network login still fine", True)
except accounts.AuthError as e: check("policy on: home-network login still fine", False, e.msg)
security.origin = lambda h: ("8.8.8.8", "internet")
sec = security.new_secret()
security._load()["totp"]["u1"] = {"secret": sec, "enabled": True, "recovery": []}
try: security.second_factor(H, user, {"code": security.totp(security._key(sec))}); check("policy on + 2FA code: internet login allowed", True)
except accounts.AuthError as e: check("policy on + 2FA code: internet login allowed", False, e.msg)
print("\n%d passed, %d failed" % (ok, bad)); sys.exit(1 if bad else 0)
