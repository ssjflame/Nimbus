import json, sys, time, hashlib, hmac, urllib.parse
import rig
from rig import get, post, req, wait
P = F = 0
def ok(name, cond, extra=""):
    global P, F
    if cond: P += 1; print("  PASS", name)
    else: F += 1; print("  FAIL", name, extra)
rig.build()
try:
    rig.start("A"); rig.start("B")
    idA = get("A", "/api/link/info")[1]["id"]; idB = get("B", "/api/link/info")[1]["id"]
    st, j = post("B", "/api/auth/setup", {"name": "albert", "password": "correct horse battery", "serverName": "NAS"})
    ok("owner account created on B", st == 200, str(j)[:200])
    code = post("B", "/api/link/code")[1]["code"]
    ok("link with accounts on", post("A", "/api/link/join", {"code": code})[0] == 200)
    ok("A gets B's titles although B needs sign-in", wait(lambda: any(t["title"] == "Beta" for t in get("A", "/api/library")[1]["titles"]), 20))
    secret = json.loads((rig.Q / "env/A/data/linked.json").read_text())["peers"][idB]["secret"]
    LAN = {"Host": "192.168.1.50:8642"}     # not this computer: the sign-in gate applies
    def signed(method, pathq, hd=None):
        ts = str(int(time.time())); nonce = "aabbccddeeff"
        sig = hmac.new(secret.encode(), ("req|%s|%s|%s|%s" % (method, pathq, ts, nonce)).encode(), hashlib.sha256).hexdigest()
        return req("B", method, pathq, headers=dict(LAN, **{"X-Nimbus-Link": "%s.%s.%s.%s" % (idA, ts, nonce, sig)}, **(hd or {})), raw=True)
    path = "/media/movies/Beta%20%282002%29/Beta%20%282002%29.mkv"
    ok("unsigned stranger on the network: 401", req("B", "GET", path, headers=LAN, raw=True)[0] == 401)
    ok("unsigned: library 401", req("B", "GET", "/api/library", headers=LAN, raw=True)[0] == 401)
    ok("signed linked device: media allowed (206)", signed("GET", path, {"Range": "bytes=0-9"})[0] == 206)
    ok("signed linked device: library still refused", signed("GET", "/api/library")[0] == 403)
    ok("signed linked device: users / state refused", signed("GET", "/api/users")[0] == 403 and signed("GET", "/api/state?p=x")[0] == 403)
    exp = int(time.time()) + 600; p = urllib.parse.unquote(path); uh = "abcdef0123"
    t = "%s.%s.%s.%s" % (idA, exp, uh, hmac.new(secret.encode(), ("ticket|%s|%s|%s" % (p, exp, uh)).encode(), hashlib.sha256).hexdigest()[:40])
    ok("ticket works for an app that isn't signed in to B", req("B", "GET", path + "?lt=" + t, headers=dict(LAN, Range="bytes=0-9"), raw=True)[0] == 206)
    ok("link handshake info is public, nothing else", req("B", "GET", "/api/link/info", headers=LAN, raw=True)[0] == 200 and req("B", "GET", "/api/link/status", headers=LAN, raw=True)[0] == 401)
    ok("a stranger can't make link codes", req("B", "POST", "/api/link/code", {}, headers=LAN, raw=True)[0] == 401)
    be = next(t for t in get("A", "/api/library")[1]["titles"] if t["title"] == "Beta")
    ok("B's own /linked/ passthrough also needs sign-in", req("B", "GET", "/linked/%s/media/movies/x.mkv" % idA, headers=LAN, raw=True)[0] == 401)
    ok("A streams it through itself", req("A", "GET", be["video"], headers={"Range": "bytes=0-9"}, raw=True)[0] == 206)
finally:
    rig.stop_all()
print("\n%d passed, %d failed" % (P, F)); sys.exit(1 if F else 0)
