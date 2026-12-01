"""Two-factor sign-in, recovery codes and new-device notices over HTTP. Runs against either server:
    python3 sec_tests.py                                              # ../../server (Python)
    NIMBUS_SERVER_BIN=../target/release/nimbus-server python3 sec_tests.py"""
import base64, hashlib, hmac, http.client, json, os, stat, struct, sys, time
import harness as H
SP = 8396
PASS = FAIL = 0
def ok(n, c, x=""):
    global PASS, FAIL
    if c: PASS += 1; print("  PASS", n)
    else: FAIL += 1; print("  FAIL", n, str(x)[:700])
def totp(secret, step_offset=0):
    key = base64.b32decode(secret + "=" * (-len(secret) % 8))
    mac = hmac.new(key, struct.pack(">Q", int(time.time() // 30) + step_offset), "sha1").digest()
    o = mac[-1] & 15
    return str((struct.unpack(">I", mac[o:o + 4])[0] & 0x7FFFFFFF) % 10 ** 6).zfill(6)
REMOTE = {"Host": "192.168.1.50:%d" % SP}      # loopback peer but a LAN Host header -> treated as another device
def req(method, path, body=None, token=None, remote=False):
    h = http.client.HTTPConnection("127.0.0.1", SP, timeout=30)
    hd = dict(REMOTE) if remote else {}
    data = None
    if body is not None: data = json.dumps(body).encode(); hd["Content-Type"] = "application/json"
    elif method == "POST": data = b""
    if token: hd["Authorization"] = "Bearer " + token
    h.request(method, path, body=data, headers=hd)
    r = h.getresponse(); b = r.read(); h.close()
    try: return r.status, json.loads(b or b"null")
    except ValueError: return r.status, {"_raw": b[:200]}
def L(m, p, b=None, **k): return req(m, p, b, **k)
def R(m, p, b=None, **k): return req(m, p, b, remote=True, **k)
PW = "correct horse"
try:
    app, env = H.make_app("sec", 9396)
    H.start_server(app, env, SP)
    s, j = L("GET", "/api/auth/notices")
    ok("notices before any account: empty, not an error", s == 200 and j == {"notices": [], "unseen": 0}, (s, j))
    s, j = L("POST", "/api/auth/setup", {"name": "Albert", "password": PW})
    ok("setup", s == 200 and j.get("token"), (s, j))
    s, j = L("GET", "/api/auth/2fa")
    ok("two-factor starts off", s == 200 and j.get("enabled") is False and j.get("canRequire") is True and j.get("recoveryLeft") == 0, (s, j))
    s, j = R("GET", "/api/auth/2fa")
    ok("status needs sign-in from another device", s == 401, (s, j))
    s, j = R("POST", "/api/auth/login", {"name": "Albert", "password": PW, "deviceName": "Phone", "platform": "android"})
    ok("password sign-in works while two-factor is off", s == 200 and j.get("token"), (s, j))
    phone = j["token"]
    s, j = L("POST", "/api/auth/2fa/enable", {"code": "123456"})
    ok("enable before begin -> 409", s == 409, (s, j))
    s, j = L("POST", "/api/auth/2fa/begin", {"password": PW})
    ok("begin: secret, otpauth link and QR", s == 200 and len(j.get("secret", "")) == 32 and j.get("uri", "").startswith("otpauth://totp/Nimbus%3AAlbert?") and "secret=" + j["secret"] in j["uri"] and "<svg" in j.get("qrSvg", "") and j.get("secretPretty", "").replace(" ", "") == j["secret"], (s, j if s != 200 else {k: str(v)[:90] for k, v in j.items()}))
    secret = j["secret"]
    bad = "%06d" % ((int(totp(secret)) + 1) % 10 ** 6)
    s, j = L("POST", "/api/auth/2fa/enable", {"code": bad})
    ok("enable with a wrong code -> 400", s == 400, (s, j))
    s, j = L("POST", "/api/auth/2fa/enable", {"code": totp(secret)})
    ok("enable with the right code: on, 10 recovery codes", s == 200 and j.get("enabled") is True and len(j.get("recoveryCodes", [])) == 10 and j.get("recoveryLeft") == 10 and all(len(c) == 11 and c[5] == "-" for c in j["recoveryCodes"]), (s, j))
    codes = j["recoveryCodes"]
    s, j = L("POST", "/api/auth/2fa/begin", {"password": PW})
    ok("begin again while on -> 409", s == 409, (s, j))
    s, j = R("GET", "/api/profiles", token=phone)
    ok("a device that is already signed in is not asked again", s == 200, (s, j))
    s, j = R("POST", "/api/auth/login", {"name": "Albert", "password": PW})
    ok("password alone -> 401 twoFactor required", s == 401 and j.get("twoFactor") == "required", (s, j))
    s, j = R("POST", "/api/auth/login", {"name": "Albert", "password": PW, "code": bad})
    ok("wrong code -> 401", s == 401 and j.get("twoFactor") == "required", (s, j))
    nxt = totp(secret, 1)                                   # the step used to enable can't be replayed; the next one is accepted (clock drift window)
    s, j = R("POST", "/api/auth/login", {"name": "Albert", "password": PW, "code": totp(secret)})
    ok("the code that enabled it can't be used again", s == 401, (s, j))
    s, j = R("POST", "/api/auth/login", {"name": "Albert", "password": PW, "code": nxt, "deviceName": "Tablet", "platform": "android"})
    ok("password + fresh code signs in", s == 200 and j.get("token"), (s, j))
    tablet = j.get("token")
    s, j = R("POST", "/api/auth/login", {"name": "Albert", "password": PW, "recovery": codes[0].upper()})
    ok("a recovery code signs in (case and dash don't matter)", s == 200 and j.get("token"), (s, j))
    s, j = L("GET", "/api/auth/2fa")
    ok("that recovery code is used up", j.get("recoveryLeft") == 9, j)
    s, j = L("POST", "/api/auth/2fa/recovery", {"password": PW})
    ok("fresh recovery codes replace the old ones", s == 200 and len(j.get("recoveryCodes", [])) == 10 and not set(j["recoveryCodes"]) & set(codes), (s, j))
    codes2 = j["recoveryCodes"]
    s, j = R("POST", "/api/auth/login", {"name": "Albert", "password": PW, "recovery": codes[1]})
    ok("old recovery codes stop working", s == 401, (s, j))
    s, j = R("GET", "/api/auth/notices", token=phone)
    hows = [n.get("how") for n in j.get("notices", [])]
    ok("notices list the new sign-ins, newest first, with how and where from", s == 200 and len(hows) >= 3 and set(hows) == {"password"} and j["notices"][0]["t"] >= j["notices"][-1]["t"] and all(isinstance(n.get("via"), str) and n.get("active") is True for n in j["notices"]) and j.get("unseen", 0) >= 2, (s, j))
    mine = [n for n in j["notices"] if n.get("thisDevice")]
    ok("the phone's own sign-in is marked thisDevice and not new", len(mine) == 1 and mine[0]["new"] is False and mine[0]["name"] == "Phone", mine)
    s, j = R("POST", "/api/auth/notices/seen", {}, token=phone)
    s, j = R("GET", "/api/auth/notices", token=phone)
    ok("after marking seen nothing is new for this device", s == 200 and j.get("unseen") == 0, (s, j))
    s, j = R("GET", "/api/auth/notices", token=tablet)
    ok("another device still sees them as new", s == 200 and j.get("unseen", 0) >= 1, (s, j))
    s, j = R("GET", "/api/devices", token=phone)
    ok("devices carry lastIp and via", s == 200 and all("via" in d and "lastIp" in d for d in j.get("devices", [])), (s, j))
    s, j = R("POST", "/api/auth/2fa/policy", {"requireInternet": True}, token=phone)
    s2, j2 = L("GET", "/api/auth/2fa")
    ok("owner can require two-factor from the internet", s == 200 and j2.get("requireInternet") is True, (s, j, j2))
    # (not tried here: disable with a wrong password - it would be this address's 5th failure and trip the rate limit)
    s, j = L("POST", "/api/auth/2fa/disable", {"password": PW})
    ok("disable", s == 200 and j.get("enabled") is False, (s, j))
    s, j = R("POST", "/api/auth/login", {"name": "Albert", "password": PW})
    ok("after disabling, the password alone works again (this test's 'other device' is on the LAN)", s == 200, (s, j))
    f = app / "data" / "security.json"
    d = json.loads(f.read_text())
    ok("security.json: the Python server's shape, private file", {"v", "policy", "totp", "notices", "seen"} <= set(d) and stat.S_IMODE(os.stat(f).st_mode) == 0o600 and d["policy"].get("requireInternet2fa") is True, (list(d), oct(os.stat(f).st_mode)))
    ok("recovery codes are stored hashed", codes2[0] not in f.read_text() and codes2[0].replace("-", "") not in f.read_text())
    log = (app / "qa_server.log").read_text()
    ok("no tracebacks or panics in the server log", "Traceback" not in log and "panicked" not in log, log[-800:])
finally:
    H.stop_all()
print(f"\n{PASS} passed, {FAIL} failed"); sys.exit(1 if FAIL else 0)
