"""VPN guard for downloads: is a VPN up on this computer, and can Nimbus switch one on before handing a
release to the torrent app?  Generic through the operating system - no per-vendor APIs.

macOS : `scutil --nc list` (system VPN configurations), `route -n get <public ip>` (which interface carries
        internet traffic), `scutil --nwi` as a fallback.  Switching on: `scutil --nc start <service>`, or
        `open -g -a <VPN app>` (just launching it - Nimbus never drives the app's own window).
Linux : `ip route get <public ip>`; switching on is not attempted (status only).

Every command is a fixed argument list (no shell).  Optional: bind qBittorrent to the VPN interface through its
local Web API so traffic stops if the VPN drops.  Python 3.9, stdlib only."""
import http.cookiejar
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

MODES = ("require", "ask", "off")
_PROBE_IPS = ("1.1.1.1", "129.134.0.1")   # two halves of the address space: WireGuard-style 0/1 + 128/1 routes
_VPN_IFACE = re.compile(r"^(utun|ipsec|ppp|tun|tap|wg|proton|nordlynx|mullvad|wgpia|vpn|tailscale)", re.I)
_NOT_PRIVACY = re.compile(r"tailscale|zerotier", re.I)   # mesh networks, not privacy VPNs
# Common VPN apps, recognised only by their bundle being installed. Tailscale is deliberately absent.
KNOWN_APPS = ("ProtonVPN", "Proton VPN", "Mullvad VPN", "NordVPN", "ExpressVPN", "Surfshark", "WireGuard", "Windscribe",
              "Private Internet Access", "CyberGhost VPN", "IVPN", "AirVPN", "Eddie", "Viscosity", "Tunnelblick",
              "OpenVPN Connect", "TunnelBear", "Hide.me VPN", "Mozilla VPN", "IPVanish VPN", "PureVPN", "AdGuard VPN")
_FALLBACK_DIRS = ("/usr/sbin", "/sbin", "/usr/bin", "/bin")

_ctx = {"load_config": lambda: {}, "save_config": lambda c: None}
_lock = threading.Lock()           # one switch-on attempt at a time
_cache = {"t": 0.0, "v": None}


def init(ctx):
    _ctx.update(ctx or {})


# ------------------------------------------------------------------ helpers
def _platform():
    return os.environ.get("NIMBUS_VPN_PLATFORM") or ("mac" if sys.platform == "darwin" else "linux" if sys.platform.startswith("linux") else "other")


def _bin(name):
    p = shutil.which(name)
    if p:
        return p
    for d in _FALLBACK_DIRS:
        c = os.path.join(d, name)
        if os.path.isfile(c) and os.access(c, os.X_OK):
            return c
    return None


def _run(args, timeout=6):
    """Run a fixed command; returns (exit code or None, stdout)."""
    exe = _bin(args[0])
    if not exe:
        return None, ""
    try:
        r = subprocess.run([exe] + list(args[1:]), capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL)
        return r.returncode, r.stdout or ""
    except (OSError, subprocess.SubprocessError, ValueError):
        return None, ""


def _settings():
    v = (_ctx["load_config"]() or {}).get("vpn")
    return v if isinstance(v, dict) else {}


def _qbt():
    """qBittorrent connection: address/user under vpn.qbt, the password as top-level qbt_password (redacted in backups)."""
    cfg = _ctx["load_config"]() or {}
    v = cfg.get("vpn") if isinstance(cfg.get("vpn"), dict) else {}
    q = dict(v.get("qbt")) if isinstance(v.get("qbt"), dict) else {}
    q.pop("pass", None)
    if isinstance(cfg.get("qbt_password"), str) and cfg["qbt_password"]:
        q["pass"] = cfg["qbt_password"]
    return q


def _clean_name(s):
    return isinstance(s, str) and 0 < len(s) <= 120 and not re.search(r"[\x00-\x1f\x7f]", s) and not s.startswith("-")


# ------------------------------------------------------------------ detection
_NC_LINE = re.compile(r'^\*?\s*\((?P<state>[^)]*)\)\s+(?P<id>[0-9A-Fa-f-]{8,})\s+(?P<kind>.*?)\s*"(?P<name>[^"]+)"\s*(?:\[(?P<tag>[^\]]*)\])?')


def _nc_rows():
    """Every `scutil --nc list` row, mesh networks included: [{name, state, connected, kind, bundle, mesh}]."""
    if _platform() != "mac":
        return []
    code, out = _run(["scutil", "--nc", "list"])
    rows = []
    for line in out.splitlines():
        m = _NC_LINE.match(line.strip())
        if not m:
            continue
        name, kind = m.group("name").strip(), ((m.group("tag") or "") + " " + (m.group("kind") or "")).strip()
        if not _clean_name(name):
            continue
        state = m.group("state").strip()
        b = re.search(r"VPN:([A-Za-z0-9._-]+)", kind) or re.search(r"\(([A-Za-z0-9._-]+\.[A-Za-z0-9._-]+)\)", kind)
        rows.append({"name": name, "state": state, "connected": state.lower() == "connected", "kind": kind,
                     "bundle": b.group(1) if b else "", "mesh": bool(_NOT_PRIVACY.search(name) or _NOT_PRIVACY.search(kind))})
    return rows


def services():
    """System VPN configurations (System Settings -> VPN): [{name, state, connected, kind, bundle}] - macOS only.
    Mesh networks (Tailscale, ZeroTier) are left out: they are not privacy VPNs."""
    return [r for r in _nc_rows() if not r["mesh"]]


def service_state(name):
    """First line of `scutil --nc status <name>`: Connected / Connecting / Disconnecting / Disconnected / ""."""
    if _platform() != "mac" or not _clean_name(name):
        return ""
    code, out = _run(["scutil", "--nc", "status", name])
    first = (out.strip().splitlines() or [""])[0].strip()
    return first if re.fullmatch(r"[A-Za-z ]{1,24}", first) else ""


def app_for(service, found=None):
    """The installed app a system VPN configuration belongs to (ProtonVPN's entry is made by the ProtonVPN app), or None.
    Such a VPN is run by its app: macOS lists it, but the app decides whether a start request really connects."""
    found = apps() if found is None else found
    if not service or not service.get("bundle"):
        return None
    key = re.sub(r"[^a-z0-9]", "", service["name"].lower())
    bundle = re.sub(r"[^a-z0-9]", "", service["bundle"].lower())
    for a in found:
        k = re.sub(r"[^a-z0-9]", "", a.lower())
        if k and (k == key or k in bundle or key and key in k):
            return a
    return None


def _app_dirs():
    env = os.environ.get("NIMBUS_APPS_DIRS")
    if env is not None:
        return [d for d in env.split(os.pathsep) if d]
    return ["/Applications", os.path.expanduser("~/Applications")]


def apps():
    """Installed VPN apps from the known list (by bundle presence only)."""
    if _platform() != "mac":
        return []
    found = []
    for name in KNOWN_APPS:
        if any(os.path.isdir(os.path.join(d, name + ".app")) for d in _app_dirs()) and name not in found:
            found.append(name)
    return found


def _route_iface(ip):
    plat = _platform()
    if plat == "mac":
        code, out = _run(["route", "-n", "get", ip])
        m = re.search(r"^\s*interface:\s*(\S+)", out, re.M)
        return m.group(1) if m else None
    if plat == "linux":
        code, out = _run(["ip", "route", "get", ip])
        m = re.search(r"\bdev\s+(\S+)", out)
        return m.group(1) if m else None
    return None


def _nwi_iface():
    code, out = _run(["scutil", "--nwi"])
    m = re.search(r"Network interfaces:\s*(.+)", out)
    if m:
        first = m.group(1).split()
        return first[0] if first else None
    return None


def _is_vpn_iface(name, allow_mesh=False):
    if not name or not _VPN_IFACE.match(name):
        return False
    return allow_mesh or not _NOT_PRIVACY.search(name)


def detect(fresh=True):
    """{active, name?, interface?, method} - is internet traffic on this computer going through a VPN?"""
    if not fresh and _cache["v"] is not None and time.time() - _cache["t"] < 3:
        return dict(_cache["v"])
    res = {"active": False, "method": "none"}
    plat = _platform()
    if plat == "other":
        res["method"] = "unsupported"
    else:
        rows = _nc_rows()
        svc = [s for s in rows if s["connected"] and not s["mesh"]]
        mesh_only = bool([s for s in rows if s["connected"] and s["mesh"]]) and not svc and bool([s for s in rows if not s["mesh"]])
        iface = None
        for ip in _PROBE_IPS:
            cand = _route_iface(ip)
            if _is_vpn_iface(cand):
                iface = cand
                break
        if iface and mesh_only and re.match(r"utun", iface, re.I):
            iface = None   # Tailscale exit node while the real VPN (listed, not connected) is off
        method = "route"
        if iface is None and plat == "mac" and _bin("route") is None:
            cand = _nwi_iface()
            if _is_vpn_iface(cand):
                iface, method = cand, "nwi"
        if svc:
            res = {"active": True, "name": svc[0]["name"], "method": "service"}
            if iface:
                res["interface"] = iface
        elif iface:
            res = {"active": True, "interface": iface, "method": method}
            s = _settings()
            guess = s.get("app") or s.get("service")
            if not guess:   # exactly one VPN on this computer: it is almost certainly that one
                both = [x["name"] for x in services()] + apps()
                guess = both[0] if len(set(both)) == 1 else None
            if guess:
                res["name"] = guess
    _cache.update(t=time.time(), v=dict(res))
    return res


# ------------------------------------------------------------------ settings + status
def mode(settings=None, have=None):
    s = _settings() if settings is None else settings
    m = s.get("mode")
    if m in MODES:
        return m
    if have is None:
        have = bool(services() or apps())
    return "require" if have else "ask"   # default: insist when there is something Nimbus can switch on


def _wait(s=None):
    s = _settings() if s is None else s
    try:
        return max(5, min(90, int(s.get("wait", 25))))
    except (TypeError, ValueError):
        return 25


def _target(s=None, svcs=None, found=None):
    """What "Connect VPN" would switch on: ("service"|"app", name) or (None, None)."""
    s = _settings() if s is None else s
    svcs = services() if svcs is None else svcs
    found = apps() if found is None else found
    names = [x["name"] for x in svcs]
    if s.get("service") in names:
        return "service", s["service"]
    if s.get("app") in found:
        return "app", s["app"]
    if s.get("service") or s.get("app"):   # the chosen one has gone: fall through to automatic
        pass
    if names:
        return "service", names[0]
    if found:
        return "app", found[0]
    return None, None


def status(fresh=True):
    s = _settings()
    svcs, found = services(), apps()
    d = detect(fresh)
    kind, name = _target(s, svcs, found)
    out = {"active": d["active"], "method": d.get("method", "none"), "platform": _platform(),
           "mode": mode(s, bool(svcs or found)), "modeIsDefault": s.get("mode") not in MODES,
           "services": [{"name": x["name"], "connected": x["connected"], "state": x["state"], "app": app_for(x, found) or ""} for x in svcs],
           "apps": found, "service": s.get("service") or "", "app": s.get("app") or "", "wait": _wait(s),
           "canConnect": bool(name), "target": ({"kind": kind, "name": name} if name else None)}
    if name:
        row = next((x for x in svcs if x["name"] == name), None) if kind == "service" else None
        owner = name if kind == "app" else app_for(row, found)
        if owner:   # the VPN is run by an app: Nimbus can ask, the app decides
            out["targetApp"] = owner
        if row:
            out["targetState"] = row["state"]
    mesh = [x["name"] for x in _nc_rows() if x["mesh"] and x["connected"]]
    if mesh and not d["active"]:
        out["meshOn"] = mesh[0]   # e.g. Tailscale is on, which is not a privacy VPN
    for k in ("name", "interface"):
        if d.get(k):
            out[k] = d[k]
    q = _qbt()
    out["qbt"] = {"configured": bool(q.get("url")), "url": q.get("url") or "", "user": q.get("user") or "",
                  "hasPassword": bool(q.get("pass")), "keepBound": bool(q.get("keepBound"))}
    return out


def set_settings(body):
    if not isinstance(body, dict):
        raise ValueError("Expected VPN settings.")
    cfg = _ctx["load_config"]() or {}
    s = dict(cfg.get("vpn")) if isinstance(cfg.get("vpn"), dict) else {}
    if "mode" in body:
        if body["mode"] in MODES:
            s["mode"] = body["mode"]
        elif body["mode"] in (None, "", "auto"):
            s.pop("mode", None)
        else:
            raise ValueError("Choose Require, Ask or Off.")
    if "target" in body:   # "" = automatic, "service:<name>" or "app:<name>"
        t = body["target"]
        s.pop("service", None)
        s.pop("app", None)
        if t:
            kind, _, name = str(t).partition(":")
            if kind == "service" and name in [x["name"] for x in services()]:
                s["service"] = name
            elif kind == "app" and name in apps():
                s["app"] = name
            else:
                raise ValueError("That VPN isn't on this computer any more.")
    if "wait" in body:
        try:
            s["wait"] = max(5, min(90, int(body["wait"])))
        except (TypeError, ValueError):
            raise ValueError("Wait time must be a number of seconds.") from None
    if "qbt" in body:
        q = body["qbt"]
        old = s.get("qbt") if isinstance(s.get("qbt"), dict) else {}
        if not q or not isinstance(q, dict) or q.get("clear") is True:
            s.pop("qbt", None)
            cfg.pop("qbt_password", None)
        else:
            new = {k: v for k, v in old.items() if k != "pass"}
            if "url" in q:
                new["url"] = _qbt_url(q["url"])
            if "user" in q:
                user = q["user"] if isinstance(q["user"], str) else ""
                if len(user) > 120:
                    raise ValueError("That user name is too long.")
                new["user"] = user
            if isinstance(q.get("pass"), str) and q["pass"]:
                if len(q["pass"]) > 256:
                    raise ValueError("That password is too long.")
                cfg["qbt_password"] = q["pass"]
            if "keepBound" in q:
                new["keepBound"] = bool(q["keepBound"])
            if not new.get("url"):
                raise ValueError("Enter qBittorrent's Web UI address, e.g. http://localhost:8080")
            s["qbt"] = new
    cfg["vpn"] = s
    _ctx["save_config"](cfg)
    return status()


# ------------------------------------------------------------------ switching on
def _start(kind, name):
    if not _clean_name(name):
        return False
    if kind == "service":
        code, _ = _run(["scutil", "--nc", "start", name], timeout=10)
        return code == 0
    if kind == "service2":   # the older way to ask macOS for the same thing
        code, _ = _run(["networksetup", "-connectpppoeservice", name], timeout=10)
        return code == 0
    if kind == "app":
        code, _ = _run(["open", "-g", "-a", name], timeout=10)
        return code == 0
    return False


def open_app(name=None):
    """Bring the VPN's own app to the front so the person can press Connect there. Never drives its window."""
    if _platform() != "mac":
        raise ValueError("Nimbus can only open a VPN app on a Mac.")
    st = status(fresh=False)
    owner = name if name in apps() else (st.get("targetApp") or (apps() or [None])[0])
    if not owner or not _clean_name(owner):
        raise ValueError("No VPN app found on this Mac.")
    code, _ = _run(["open", "-a", owner], timeout=10)
    if code != 0:
        raise ValueError(f"Couldn't open {owner}.")
    return {"opened": owner}


_NO_EFFECT_AFTER = 6   # seconds a system VPN may sit on "Disconnected" after a start request before trying another way


def connect(wait=None, sleep=time.sleep):
    """Try to switch the VPN on and wait for it. Returns status() plus {tried, started, outcome, steps}.
    outcome: connected | already | no-effect (macOS accepted the request, the VPN never left Disconnected)
             | timeout (it began connecting and didn't finish) | failed (the request was refused) | none"""
    with _lock:
        d = detect()
        tried = None
        started = False
        outcome = "already" if d["active"] else "none"
        steps = []
        if not d["active"] and _platform() == "mac":
            kind, name = _target()
            if name:
                tried = {"kind": kind, "name": name}
                row = next((x for x in services() if x["name"] == name), None) if kind == "service" else None
                owner = app_for(row) if row else None
                started = _start(kind, name)
                steps.append(("scutil" if kind == "service" else "open") + (":ok" if started else ":refused"))
                outcome = "failed"
                total = _wait() if wait is None else wait
                deadline = time.time() + total
                moved = kind != "service"          # an app has no state Nimbus can read
                began = time.time()
                fallbacks = ["service2"] + (["app"] if owner else []) if kind == "service" else []
                while time.time() < deadline:
                    if started or steps[-1].endswith(":ok"):
                        sleep(1.0)
                    if detect()["active"]:
                        outcome = "connected"
                        break
                    if kind == "service":
                        state = service_state(name).lower()
                        if state.startswith("connecting") or state.startswith("connected"):
                            moved = True
                        if not moved and fallbacks and (not started or time.time() - began >= _NO_EFFECT_AFTER):
                            fb = fallbacks.pop(0)
                            ok = _start(fb, owner if fb == "app" else name)
                            steps.append(("networksetup" if fb == "service2" else "open") + (":ok" if ok else ":refused"))
                            started = started or ok
                            began = time.time()
                            if not ok and not fallbacks and not started:
                                break
                    elif not started:
                        break
                if outcome != "connected":
                    outcome = "failed" if not started else ("timeout" if moved and kind == "service" else "no-effect" if kind == "service" else "timeout")
        out = status()
        out["tried"], out["started"], out["outcome"], out["steps"] = tried, started, outcome, steps
        if out["active"]:
            _keep_bound(out)
        return out


def ensure(kind="grab", local=True, connect_now=False, sleep=time.sleep):
    """Before a download is handed to the torrent app.
    kind "magnet" is opened by the device that clicked; kind "grab" opens the .torrent on this computer.
    -> {ok, applies, mode, active, ask?, canConnect, name?, ...}"""
    m = mode()
    if kind == "magnet" and not local:   # opens on someone else's device: their own VPN is theirs to check
        return {"ok": True, "applies": False, "mode": m, "active": False}
    if m == "off":
        return {"ok": True, "applies": False, "mode": m, "active": False}
    d = detect()
    if d["active"]:
        st = status(fresh=False)
        _keep_bound(st)
        st.update(ok=True, applies=True)
        return st
    if m == "require" or connect_now:
        st = connect(sleep=sleep)
        st.update(ok=bool(st["active"]), applies=True)
        return st
    st = status(fresh=False)
    st.update(ok=False, applies=True, ask=True)
    return st


def allow_grab(anyway=False):
    """Server-side gate for /api/prowlarr/grab (the .torrent opens on this computer). True = go ahead."""
    if anyway or mode() == "off":
        return True
    return bool(detect(fresh=False)["active"])


# ------------------------------------------------------------------ qBittorrent (optional, local Web API only)
class QbtError(Exception):
    pass


def _qbt_url(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Enter qBittorrent's Web UI address, e.g. http://localhost:8080")
    try:
        u = urllib.parse.urlsplit(value.strip())
        port = u.port
    except ValueError:
        raise ValueError("That isn't a valid address.") from None
    if u.scheme not in ("http", "https") or (u.hostname or "").lower() not in ("localhost", "127.0.0.1", "::1") \
            or u.username or u.password or u.query or u.fragment:
        raise ValueError("Use qBittorrent's address on this computer, e.g. http://localhost:8080")
    host = "[::1]" if u.hostname == "::1" else u.hostname.lower()
    return f"{u.scheme}://{host}{':' + str(port) if port else ''}{u.path.rstrip('/')}"


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _qbt_session(q):
    base = _qbt_url(q.get("url"))
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect(), urllib.request.HTTPCookieProcessor(jar))

    def call(path, data=None):
        req = urllib.request.Request(base + "/api/v2/" + path, data=(urllib.parse.urlencode(data).encode() if data is not None else None),
                                     headers={"Referer": base, "Origin": base})
        try:
            with opener.open(req, timeout=6) as r:
                return r.read(2 * 1024 * 1024)
        except urllib.error.HTTPError as e:
            if e.code in (401, 403):
                raise QbtError("qBittorrent refused the sign-in. Check the user name and password.") from None
            raise QbtError(f"qBittorrent answered HTTP {e.code}.") from None
        except (OSError, urllib.error.URLError, ValueError):
            raise QbtError("Couldn't reach qBittorrent. Is it open, with Web UI switched on?") from None

    if q.get("user") or q.get("pass"):
        ans = call("auth/login", {"username": q.get("user") or "", "password": q.get("pass") or ""})
        if ans.strip() != b"Ok.":
            raise QbtError("qBittorrent refused the sign-in. Check the user name and password.")
    return call


def qbt_status():
    """{configured, reachable, interface, bound, vpnInterface?, error?} - never raises."""
    q = _qbt()
    out = {"configured": bool(q.get("url")), "reachable": False, "interface": "", "bound": False}
    d = detect(fresh=False)
    if d.get("interface"):
        out["vpnInterface"] = d["interface"]
    if not out["configured"]:
        return out
    try:
        prefs = json.loads(_qbt_session(q)("app/preferences"))
        out["reachable"] = True
        out["interface"] = str(prefs.get("current_network_interface") or "")
        out["bound"] = bool(out["interface"]) and out["interface"] == d.get("interface")
    except QbtError as e:
        out["error"] = str(e)
    except (ValueError, AttributeError):
        out["error"] = "qBittorrent sent an answer Nimbus didn't understand."
    return out


def qbt_bind(unbind=False):
    """Point qBittorrent at the VPN's network interface (or back at "any" with unbind)."""
    q = _qbt()
    if not q.get("url"):
        raise ValueError("Add qBittorrent's Web UI address first.")
    iface = ""
    if not unbind:
        d = detect()
        iface = d.get("interface") or ""
        if not d["active"] or not iface:
            raise ValueError("Connect your VPN first, so Nimbus can see which network interface it uses.")
        if not re.fullmatch(r"[A-Za-z0-9_.:-]{1,32}", iface):
            raise ValueError("Unexpected interface name.")
    call = _qbt_session(q)
    call("app/setPreferences", {"json": json.dumps({"current_network_interface": iface, "current_interface_address": ""})})
    return qbt_status()


def _keep_bound(st):
    """macOS can give the VPN a different interface name after reconnecting: follow it when asked to."""
    try:
        q = _qbt()
        if not (q.get("url") and q.get("keepBound") and st.get("interface")):
            return
        cur = qbt_status()
        if cur.get("reachable") and cur.get("interface") != st["interface"]:
            qbt_bind()
    except (QbtError, ValueError):
        pass
