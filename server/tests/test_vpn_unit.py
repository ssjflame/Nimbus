"""vpnguard unit tests with fake scutil/route/ip/open on PATH. Run with python3.9."""
import json, os, shutil, sys, tempfile, time, threading, http.server, urllib.parse
HERE = os.path.dirname(os.path.abspath(__file__))
SERVER = os.environ.get("NIMBUS_SERVER_DIR", os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, SERVER)
F = tempfile.mkdtemp(prefix="vpnfake"); APPS = os.path.join(F, "Applications"); os.makedirs(APPS)
os.environ.update(VPNFAKE=F, PATH=os.path.join(HERE, "fakebin") + os.pathsep + os.environ["PATH"], NIMBUS_VPN_PLATFORM="mac", NIMBUS_APPS_DIRS=APPS)
import vpnguard as V
R = []
def rec(n, ok, info=""): R.append(bool(ok)); print(("PASS " if ok else "FAIL ") + n, "" if ok else info, flush=True)
CFG = {}
V.init({"load_config": lambda: json.loads(json.dumps(CFG)), "save_config": lambda c: (CFG.clear(), CFG.update(c))})
NC_PROTON = '* (Disconnected)   2A2B3C4D-1111-2222-3333-444455556666 VPN (com.protonvpn.mac) "ProtonVPN"                      [VPN:com.protonvpn.mac]\n'
NC_L2TP = '* (Disconnected)   9A9B9C9D-1111-2222-3333-444455556666 PPP (L2TP)                "Work VPN"                       [PPP:L2TP]\n'
NC_TS = '* (Connected)      7A7B7C7D-1111-2222-3333-444455556666 VPN (io.tailscale.ipn.macsys) "Tailscale"                 [VPN:io.tailscale.ipn.macsys]\n'
def reset(nc="", iface=None, apps=(), **flags):
    for n in os.listdir(F):
        p = os.path.join(F, n)
        if os.path.isfile(p): os.remove(p)
    shutil.rmtree(APPS); os.makedirs(APPS)
    open(os.path.join(F, "nc_list"), "w").write(nc)
    if iface: open(os.path.join(F, "iface"), "w").write(iface)
    for a in apps: os.makedirs(os.path.join(APPS, a + ".app"))
    for k, v in flags.items():
        if v: open(os.path.join(F, k), "w").write("1")
    CFG.clear()
def calls(): 
    try: return open(os.path.join(F, "calls")).read().splitlines()
    except OSError: return []

# ---- detection matrix (macOS)
reset(); d = V.detect(); rec("mac: nothing -> not active", d == {"active": False, "method": "none"}, d)
reset(iface="utun4"); d = V.detect(); rec("mac: internet over utun -> active via route", d["active"] and d["interface"] == "utun4" and d["method"] == "route", d)
for i in ("ipsec0", "ppp0", "wg0", "tun0"):
    reset(iface=i); rec(f"mac: {i} counts as VPN", V.detect()["active"])
reset(iface="en0"); rec("mac: en0 is not a VPN", not V.detect()["active"])
reset(iface="bridge100"); rec("mac: bridge100 is not a VPN", not V.detect()["active"])
reset(nc=NC_PROTON.replace("Disconnected", "Connected")); d = V.detect(); rec("mac: connected system service -> active + name", d["active"] and d["name"] == "ProtonVPN" and d["method"] == "service", d)
reset(nc=NC_PROTON.replace("Disconnected", "Connected"), iface="utun5"); d = V.detect(); rec("mac: service + interface both reported", d.get("interface") == "utun5" and d["name"] == "ProtonVPN", d)
reset(nc=NC_PROTON); rec("mac: disconnected service -> not active", not V.detect()["active"])
reset(nc=NC_TS); rec("mac: Tailscale connected is NOT a privacy VPN", not V.detect()["active"] and V.services() == [], V.services())
reset(nc=NC_PROTON + NC_L2TP + NC_TS); s = V.services(); rec("services parsed, Tailscale excluded", [x["name"] for x in s] == ["ProtonVPN", "Work VPN"], s)
reset(nc='* (Disconnected) 11111111-2222 VPN "--evil" [VPN]\n'); rec("service names starting with - ignored", V.services() == [])
reset(apps=("ProtonVPN", "Mullvad VPN", "Tailscale", "Safari")); rec("apps: only known VPN apps, no Tailscale", V.apps() == ["ProtonVPN", "Mullvad VPN"], V.apps())
reset(iface="utun3", apps=("ProtonVPN",)); d = V.detect(); rec("active interface + single app -> named after the app", d.get("name") == "ProtonVPN", d)
# linux
os.environ["NIMBUS_VPN_PLATFORM"] = "linux"
reset(); rec("linux: eth0 -> not active", not V.detect()["active"])
reset(iface="wg0"); d = V.detect(); rec("linux: wg0 -> active", d["active"] and d["interface"] == "wg0", d)
reset(iface="tailscale0"); rec("linux: tailscale0 not a privacy VPN", not V.detect()["active"])
reset(iface="proton0", nc=NC_PROTON); rec("linux: proton0 active, no scutil services", V.detect()["active"] and V.services() == [])
os.environ["NIMBUS_VPN_PLATFORM"] = "other"
reset(iface="utun4"); d = V.detect(); rec("other platform: unsupported, not active", d == {"active": False, "method": "unsupported"}, d)
os.environ["NIMBUS_VPN_PLATFORM"] = "mac"

# ---- default mode
reset(); rec("default mode with nothing found: ask", V.status()["mode"] == "ask" and V.status()["modeIsDefault"])
reset(nc=NC_PROTON); rec("default mode with a system service: require", V.status()["mode"] == "require")
reset(apps=("NordVPN",)); st = V.status(); rec("default mode with an app: require; target is the app", st["mode"] == "require" and st["target"] == {"kind": "app", "name": "NordVPN"}, st)
reset(nc=NC_PROTON, apps=("NordVPN",)); st = V.status(); rec("service preferred over app automatically", st["target"] == {"kind": "service", "name": "ProtonVPN"}, st)

# ---- settings
reset(nc=NC_PROTON + NC_L2TP, apps=("Mullvad VPN",))
st = V.set_settings({"mode": "off"}); rec("set mode off", st["mode"] == "off" and not st["modeIsDefault"])
st = V.set_settings({"mode": "auto"}); rec("mode auto -> back to default", st["mode"] == "require" and st["modeIsDefault"])
st = V.set_settings({"target": "service:Work VPN"}); rec("choose a service", st["service"] == "Work VPN" and st["target"]["name"] == "Work VPN", st)
st = V.set_settings({"target": "app:Mullvad VPN"}); rec("choose an app (replaces the service)", st["app"] == "Mullvad VPN" and st["service"] == "" and st["target"] == {"kind": "app", "name": "Mullvad VPN"}, st)
st = V.set_settings({"target": ""}); rec("automatic again", st["app"] == "" and st["target"]["name"] == "ProtonVPN")
for bad, n in (({"mode": "sometimes"}, "bad mode"), ({"target": "service:Nope"}, "unknown service"), ({"target": "app:Calculator"}, "unknown app"), ({"wait": "x"}, "bad wait"), ("x", "non-dict")):
    try: V.set_settings(bad); rec(f"settings reject {n}", False)
    except ValueError: rec(f"settings reject {n}", True)
rec("wait clamped 5..90", V.set_settings({"wait": 500})["wait"] == 90 and V.set_settings({"wait": 1})["wait"] == 5)
CFG["vpn"]["service"] = "Gone VPN"; rec("a chosen VPN that disappeared falls back to automatic", V.status()["target"]["name"] == "ProtonVPN")

# ---- switching on
reset(nc=NC_PROTON, start_connects=True); t = time.time(); st = V.connect(wait=8)
rec("service start -> Connected", st["active"] and st["started"] and st["tried"] == {"kind": "service", "name": "ProtonVPN"} and st["name"] == "ProtonVPN", st)
rec("service started with fixed args", "scutil --nc start ProtonVPN" in calls(), calls()[-6:])
rec("returned soon after it connected (not the whole wait)", time.time() - t < 6, time.time() - t)
reset(nc=NC_PROTON); t = time.time(); st = V.connect(wait=2)
rec("service start but never connects -> timeout, not active", not st["active"] and st["started"] and 1.5 < time.time() - t < 6, (st, time.time() - t))
reset(nc=NC_PROTON, start_fail=True); t = time.time(); st = V.connect(wait=8)
rec("service start fails -> no waiting", not st["active"] and not st["started"] and st["tried"] and time.time() - t < 2, st)
reset(apps=("ProtonVPN",), app_connects=True); st = V.connect(wait=8)
rec("app fallback: opened in background, route appears -> active", st["active"] and st["tried"] == {"kind": "app", "name": "ProtonVPN"} and st["interface"] == "utun9" and "open -g -a ProtonVPN" in calls(), (st, calls()[-4:]))
reset(apps=("ProtonVPN",)); st = V.connect(wait=2); rec("app opened but never connects -> timeout", not st["active"] and st["started"])
reset(apps=("ProtonVPN",), open_fail=True); st = V.connect(wait=5); rec("app can't be opened", not st["active"] and not st["started"])
reset(); st = V.connect(wait=5); rec("nothing to switch on -> tried None", not st["active"] and st["tried"] is None and not st["canConnect"], st)
reset(iface="utun4", nc=NC_PROTON); st = V.connect(wait=5); rec("already active -> nothing started", st["active"] and st["tried"] is None and not any("start" in c for c in calls()))
os.environ["NIMBUS_VPN_PLATFORM"] = "linux"
reset(); st = V.connect(wait=3); rec("linux: status only, never starts anything", not st["active"] and st["tried"] is None and not any(c.startswith("open") or "start" in c for c in calls()), calls())
os.environ["NIMBUS_VPN_PLATFORM"] = "mac"

# (A tunnel the ProtonVPN app brings up shows as its system entry turning Connected, which the fakes mimic.)
# ---- Jordan's Mac (fixtures/vpn-mac-protonvpn-off): ProtonVPN's system entry is owned by the app, which ignores
# `scutil --nc start` while it is "intentionally disconnected"; Tailscale is on but is not a privacy VPN.
FIX = os.path.join(HERE, "fixtures", "vpn-mac-protonvpn-off")
NC_REAL = "".join(l for l in open(os.path.join(FIX, "nc_list.txt")) if l.startswith("*"))
reset(nc=NC_REAL, apps=("ProtonVPN", "Tailscale")); st = V.status()
rec("fixture: VPN off even though Tailscale is connected", not st["active"] and st["meshOn"] == "Tailscale", st)
rec("fixture: target is the ProtonVPN entry, owned by the ProtonVPN app", st["target"] == {"kind": "service", "name": "ProtonVPN"} and st["targetApp"] == "ProtonVPN" and st["targetState"] == "Disconnected", st)
reset(nc=NC_REAL, iface="utun4"); rec("fixture: Tailscale exit node (utun default route) with ProtonVPN off is not a privacy VPN", not V.detect()["active"])
V._NO_EFFECT_AFTER, _ne = 1, V._NO_EFFECT_AFTER
reset(nc=NC_REAL, apps=("ProtonVPN", "Tailscale")); t = time.time(); st = V.connect(wait=6)
c = calls()
rec("fixture: start accepted but stays Disconnected -> outcome no-effect", not st["active"] and st["started"] and st["outcome"] == "no-effect", st)
rec("fixture: falls back to networksetup, then opens the ProtonVPN app", "scutil --nc start ProtonVPN" in c and "networksetup -connectpppoeservice ProtonVPN" in c and "open -g -a ProtonVPN" in c
    and c.index("scutil --nc start ProtonVPN") < c.index("networksetup -connectpppoeservice ProtonVPN") < c.index("open -g -a ProtonVPN"), c)
rec("fixture: steps reported in order", st["steps"] == ["scutil:ok", "networksetup:ok", "open:ok"], st["steps"])
rec("fixture: never opens Tailscale", not any("Tailscale" in x for x in c if x.startswith("open")), c)
reset(nc=NC_REAL, apps=("ProtonVPN",), app_connects=True); st = V.connect(wait=8)
rec("fixture: opening the app connects (auto-connect on) -> connected", st["active"] and st["outcome"] == "connected" and st["steps"][-1] == "open:ok", st)
reset(nc=NC_REAL, apps=("ProtonVPN",), start_connecting=True); st = V.connect(wait=3)
rec("fixture: 'Connecting' that never finishes -> timeout, no fallbacks", st["outcome"] == "timeout" and st["steps"] == ["scutil:ok"], st)
reset(nc=NC_REAL, apps=("ProtonVPN",), ns_connects=True); st = V.connect(wait=8)
rec("fixture: networksetup fallback connects -> connected", st["active"] and st["steps"][:2] == ["scutil:ok", "networksetup:ok"], st)
V._NO_EFFECT_AFTER = _ne
reset(nc=NC_REAL, apps=("ProtonVPN", "Tailscale")); r = V.open_app("ProtonVPN")
rec("open_app brings ProtonVPN to the front (foreground, no -g)", r == {"opened": "ProtonVPN"} and "open -a ProtonVPN" in calls(), calls())
reset(nc=NC_REAL, apps=("ProtonVPN",)); r = V.open_app("Calculator"); rec("open_app ignores names that aren't installed VPN apps", r["opened"] == "ProtonVPN" and not any("Calculator" in x for x in calls()))
reset(nc=NC_REAL, apps=("ProtonVPN",)); r = V.open_app("-a"); rec("open_app ignores option-like names", r["opened"] == "ProtonVPN")
reset(); 
try: V.open_app(); rec("open_app with no VPN app -> error", False)
except ValueError: rec("open_app with no VPN app -> error", True)
reset(nc=NC_REAL, apps=("ProtonVPN",), open_fail=True)
try: V.open_app(); rec("open_app failing -> error", False)
except ValueError: rec("open_app failing -> error", True)
os.environ["NIMBUS_VPN_PLATFORM"] = "linux"
try: V.open_app(); rec("linux: open_app refused", False)
except ValueError: rec("linux: open_app refused", True)
os.environ["NIMBUS_VPN_PLATFORM"] = "mac"

# ---- guard
reset(nc=NC_PROTON); CFG["vpn"] = {"mode": "off"}
e = V.ensure("grab", True); rec("off: ok, doesn't apply", e["ok"] and not e["applies"]); rec("off: grab allowed", V.allow_grab())
reset(nc=NC_PROTON, iface="utun4"); e = V.ensure("grab", True); rec("require + active: ok", e["ok"] and e["applies"] and e["active"])
reset(nc=NC_PROTON, start_connects=True); CFG["vpn"] = {"wait": 8}; e = V.ensure("magnet", True)
rec("require + off: switched on automatically -> ok", e["ok"] and e["active"] and e["started"], e); rec("then grab allowed", V.allow_grab())
reset(nc=NC_PROTON); CFG["vpn"] = {"wait": 5}; e = V.ensure("grab", True)
rec("require + can't connect: NOT ok, nothing handed off", not e["ok"] and e["applies"] and not e["active"] and e["started"], e)
rec("grab refused server-side", not V.allow_grab()); rec("grab allowed with 'anyway'", V.allow_grab(True))
reset(); e = V.ensure("grab", True); rec("ask mode + off: asks, doesn't try", not e["ok"] and e.get("ask") and e["mode"] == "ask" and "tried" not in e and not any("start" in c or c.startswith("open") for c in calls()), e)
reset(nc=NC_PROTON, start_connects=True); CFG["vpn"] = {"mode": "ask", "wait": 8}
e = V.ensure("grab", True); rec("ask mode never auto-connects", not e["ok"] and e.get("ask"))
e = V.ensure("grab", True, connect_now=True); rec("ask mode + 'Connect VPN & retry' connects", e["ok"] and e["active"], e)
reset(nc=NC_PROTON); e = V.ensure("magnet", False); rec("magnet clicked on another device: not this computer's business", e["ok"] and not e["applies"] and not any("start" in c for c in calls()))
reset(nc=NC_PROTON); CFG["vpn"] = {"wait": 5}; e = V.ensure("grab", False); rec("grab from another device still guarded (opens here)", e["applies"] and not e["ok"])
# concurrency: two ensures at once start the VPN once
reset(nc=NC_PROTON, start_connects=True); CFG["vpn"] = {"wait": 8}; out = []
ts = [threading.Thread(target=lambda: out.append(V.ensure("grab", True))) for _ in range(3)]; [t.start() for t in ts]; [t.join() for t in ts]
rec("three downloads at once: all ok, VPN started once", all(o["ok"] for o in out) and sum(1 for c in calls() if "--nc start" in c) == 1, [c for c in calls() if "start" in c])

# ---- qBittorrent (fake Web API on loopback)
QB = {"prefs": {"current_network_interface": ""}, "auth": ("admin", "pw"), "sid": None, "set": []}
class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def _ok(self, body=b"Ok.", code=200, hdr=None):
        self.send_response(code); [self.send_header(k, v) for k, v in (hdr or {}).items()]; self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
    def _authed(self): return QB["auth"] is None or "SID=good" in (self.headers.get("Cookie") or "")
    def do_GET(self):
        if self.path == "/api/v2/app/preferences":
            return self._ok(json.dumps(QB["prefs"]).encode()) if self._authed() else self._ok(b"Forbidden", 403)
        self._ok(b"", 404)
    def do_POST(self):
        data = urllib.parse.parse_qs(self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode())
        if self.path == "/api/v2/auth/login":
            if (data.get("username", [""])[0], data.get("password", [""])[0]) == QB["auth"]: return self._ok(hdr={"Set-Cookie": "SID=good; path=/"})
            return self._ok(b"Fails.")
        if self.path == "/api/v2/app/setPreferences":
            if not self._authed(): return self._ok(b"Forbidden", 403)
            j = json.loads(data["json"][0]); QB["prefs"].update(j); QB["set"].append(j); return self._ok(b"")
        self._ok(b"", 404)
srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H); threading.Thread(target=srv.serve_forever, daemon=True).start()
URL = f"http://127.0.0.1:{srv.server_address[1]}"
reset(nc=NC_PROTON, iface="utun4")
rec("qbt: not configured", V.qbt_status()["configured"] is False)
for bad in ("http://example.com:8080", "http://192.168.1.4:8080", "ftp://localhost", "http://user:pw@localhost:8080", "http://localhost:8080/?x=1", "", "http://localhost:99999"):
    try: V.set_settings({"qbt": {"url": bad}}); rec(f"qbt url rejected: {bad!r}", False)
    except ValueError: rec(f"qbt url rejected: {bad!r}", True)
st = V.set_settings({"qbt": {"url": URL + "/", "user": "admin", "pass": "pw"}})
rec("qbt saved; password never in status", st["qbt"] == {"configured": True, "url": URL, "user": "admin", "hasPassword": True, "keepBound": False} and "pw" not in json.dumps(st), st["qbt"])
rec("password stored as top-level qbt_password (redacted in backups)", CFG.get("qbt_password") == "pw" and "pass" not in CFG["vpn"]["qbt"], CFG)
q = V.qbt_status(); rec("qbt reachable, not bound", q["reachable"] and not q["bound"] and q["vpnInterface"] == "utun4", q)
q = V.qbt_bind(); rec("bind -> qBittorrent tied to utun4", q["bound"] and q["interface"] == "utun4" and QB["set"][-1]["current_network_interface"] == "utun4", (q, QB["set"]))
q = V.qbt_bind(unbind=True); rec("unbind -> any interface", not q["bound"] and QB["prefs"]["current_network_interface"] == "")
open(os.path.join(F, "iface"), "w").write("en0")
try: V.qbt_bind(); rec("bind refused while VPN is off", False)
except ValueError as e: rec("bind refused while VPN is off", "Connect your VPN" in str(e))
CFG["qbt_password"] = "wrong"
q = V.qbt_status(); rec("wrong password -> clear error, not reachable", not q["reachable"] and "sign-in" in q.get("error", ""), q)
try: V.qbt_bind(unbind=True); rec("bind with wrong password raises QbtError", False)
except V.QbtError: rec("bind with wrong password raises QbtError", True)
CFG["qbt_password"] = "pw"
V.set_settings({"qbt": {"url": "http://127.0.0.1:9"}}); q = V.qbt_status(); rec("qbt not running -> friendly error", not q["reachable"] and "reach qBittorrent" in q.get("error", ""), q)
# keepBound follows a changed interface name on the next download
V.set_settings({"qbt": {"url": URL, "keepBound": True}}); open(os.path.join(F, "iface"), "w").write("utun4"); V.qbt_bind()
open(os.path.join(F, "iface"), "w").write("utun6"); e = V.ensure("grab", True)
rec("keepBound: interface renamed -> re-bound on next download", e["ok"] and QB["prefs"]["current_network_interface"] == "utun6", QB["prefs"])
n = len(QB["set"]); V.ensure("grab", True); rec("keepBound: no rewrite when already right", len(QB["set"]) == n)
st = V.set_settings({"qbt": {"clear": True}}); rec("forget qBittorrent removes address and password", not st["qbt"]["configured"] and "qbt_password" not in CFG and "qbt" not in CFG["vpn"], CFG)
QB["auth"] = None; V.set_settings({"qbt": {"url": URL}}); rec("no-auth localhost qBittorrent works without credentials", V.qbt_status()["reachable"])
print(f"\n{sum(R)} passed, {len(R) - sum(R)} failed")
sys.exit(0 if all(R) else 1)
