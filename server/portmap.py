"""Ask the home router to forward a port to this computer, so "port forwarding" needs no manual router setup.

Tries, in order: NAT-PMP (RFC 6886), PCP (RFC 6887), UPnP IGD (SSDP discovery + SOAP). Whichever answers gives us the
router's outside address too, so nothing on the internet has to be asked "what is my IP". Mappings are leases:
tick() renews them and release() removes them (mode change / quit).

Only ever talks to the default gateway / devices on the local network. Stdlib only, Python 3.9.
"""
import ipaddress
import os
import re
import secrets
import socket
import struct
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

LEASE = 3600                 # seconds we ask for; renewed at half-life
RETRY_FAILED = 300           # s between attempts when the router said no / didn't answer
RETRY_CGNAT = 1800
NATPMP_PORT = 5351
SSDP_ADDR = ("239.255.255.250", 1900)
SSDP_WAIT = 2.0
DESCRIPTION = "Nimbus"
_CGN = ipaddress.ip_network("100.64.0.0/10")
_ST = ("urn:schemas-upnp-org:device:InternetGatewayDevice:1", "urn:schemas-upnp-org:device:InternetGatewayDevice:2",
       "urn:schemas-upnp-org:service:WANIPConnection:1", "urn:schemas-upnp-org:service:WANIPConnection:2",
       "urn:schemas-upnp-org:service:WANPPPConnection:1")
_WAN_SERVICES = ("urn:schemas-upnp-org:service:WANIPConnection:2", "urn:schemas-upnp-org:service:WANIPConnection:1",
                 "urn:schemas-upnp-org:service:WANPPPConnection:1")

# test hooks (also settable through the environment so a whole server can be pointed at fake routers on loopback)
GATEWAY_OVERRIDE = None      # ("127.0.0.1", port) -> NAT-PMP / PCP go here
SSDP_OVERRIDE = None         # ("127.0.0.1", port) -> M-SEARCH goes here (unicast)
ALLOW_LOOPBACK = False       # accept a UPnP description served from loopback


def _env_hooks():
    global GATEWAY_OVERRIDE, SSDP_OVERRIDE, ALLOW_LOOPBACK
    for name in ("NIMBUS_PORTMAP_GATEWAY", "NIMBUS_PORTMAP_SSDP"):
        v = os.environ.get(name, "")
        m = re.fullmatch(r"(127\.0\.0\.1):(\d{2,5})", v)
        if m:
            if name.endswith("GATEWAY"):
                GATEWAY_OVERRIDE = (m.group(1), int(m.group(2)))
            else:
                SSDP_OVERRIDE = (m.group(1), int(m.group(2)))
            ALLOW_LOOPBACK = True


_env_hooks()

_lock = threading.RLock()
_state = {"state": "off"}
_next_try = [0.0]
_upnp_cache = {}             # control url / service type of the router we last mapped through


class MapError(Exception):
    pass


# ---------------------------------------------------------------- addresses
def kind_of(ip):
    """public | cgnat | private | none  (what the router's outside address tells us)."""
    try:
        a = ipaddress.ip_address(str(ip))
    except ValueError:
        return "none"
    if a.is_unspecified:
        return "none"
    if a.version == 4 and a in _CGN:
        return "cgnat"
    if a.is_private or a.is_loopback or a.is_link_local or a.is_reserved or a.is_multicast:
        return "private"
    return "public"


def gateway(lan_ip=""):
    """The default gateway's address ("" when it can't be worked out)."""
    if GATEWAY_OVERRIDE:
        return GATEWAY_OVERRIDE[0]
    try:   # Linux
        with open("/proc/net/route", "r") as fh:
            for line in fh.read().splitlines()[1:]:
                p = line.split()
                if len(p) > 3 and p[1] == "00000000" and int(p[3], 16) & 2:
                    return socket.inet_ntoa(struct.pack("<L", int(p[2], 16)))
    except (OSError, ValueError):
        pass
    try:   # macOS / BSD
        r = subprocess.run(["route", "-n", "get", "default"], capture_output=True, text=True, timeout=3)
        m = re.search(r"gateway:\s*(\d+\.\d+\.\d+\.\d+)", r.stdout or "")
        if m:
            return m.group(1)
    except (OSError, subprocess.SubprocessError):
        pass
    if lan_ip and lan_ip.count(".") == 3:   # last resort: the usual .1
        return lan_ip.rsplit(".", 1)[0] + ".1"
    return ""


# ---------------------------------------------------------------- NAT-PMP / PCP
def _udp_ask(addr, packet, want, tries=3, first=0.25):
    """Send packet to the gateway and return the first reply `want(reply)` accepts (None if nothing came)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        wait = first
        for _ in range(tries):
            try:
                s.sendto(packet, addr)
            except OSError:
                return None
            end = time.time() + wait
            while True:
                left = end - time.time()
                if left <= 0:
                    break
                s.settimeout(left)
                try:
                    data, src = s.recvfrom(1100)
                except socket.timeout:
                    break
                except OSError:      # ICMP port unreachable: nothing listens there
                    return None
                if src[0] == addr[0] and want(data):
                    return data
            wait *= 2
        return None
    finally:
        s.close()


def _gw_addr(lan_ip):
    if GATEWAY_OVERRIDE:
        return GATEWAY_OVERRIDE
    gw = gateway(lan_ip)
    return (gw, NATPMP_PORT) if gw else None


def natpmp_map(lan_ip, internal, external, lifetime=LEASE):
    """-> {externalIp, externalPort, lease}. lifetime 0 removes the mapping."""
    addr = _gw_addr(lan_ip)
    if not addr:
        raise MapError("no gateway")
    req = struct.pack("!BBHHHI", 0, 2, 0, internal, external if lifetime else 0, lifetime)
    rep = _udp_ask(addr, req, lambda d: len(d) >= 16 and d[0] == 0 and d[1] == 130)
    if rep is None:
        raise MapError("no answer")
    _v, _op, result, _epoch, _int, ext, life = struct.unpack("!BBHIHHI", rep[:16])
    if result != 0:
        raise MapError("refused (%d)" % result)
    out = {"externalPort": ext, "lease": life, "externalIp": ""}
    if lifetime:
        rep = _udp_ask(addr, b"\x00\x00", lambda d: len(d) >= 12 and d[0] == 0 and d[1] == 128, tries=2)
        if rep is not None and struct.unpack("!H", rep[2:4])[0] == 0:
            out["externalIp"] = socket.inet_ntoa(rep[8:12])
    return out


def _v4mapped(ip):
    return b"\x00" * 10 + b"\xff\xff" + socket.inet_aton(ip)


def pcp_map(lan_ip, internal, external, lifetime=LEASE, nonce=None):
    addr = _gw_addr(lan_ip)
    if not addr or not lan_ip:
        raise MapError("no gateway")
    nonce = nonce or secrets.token_bytes(12)
    req = (struct.pack("!BBHI", 2, 1, 0, lifetime) + _v4mapped(lan_ip) + nonce +
           struct.pack("!B3xHH", 6, internal, external if lifetime else 0) + _v4mapped("0.0.0.0"))
    rep = _udp_ask(addr, req, lambda d: len(d) >= 60 and d[0] == 2 and d[1] == 0x81 and d[24:36] == nonce)
    if rep is None:
        raise MapError("no answer")
    if rep[3] != 0:
        raise MapError("refused (%d)" % rep[3])
    life = struct.unpack("!I", rep[4:8])[0]
    ext = struct.unpack("!H", rep[42:44])[0]
    ip16 = rep[44:60]
    ext_ip = socket.inet_ntoa(ip16[12:]) if ip16[:12] == b"\x00" * 10 + b"\xff\xff" else ""
    return {"externalPort": ext, "lease": life, "externalIp": ext_ip, "nonce": nonce}


# ---------------------------------------------------------------- UPnP IGD
def _local_ok(host):
    try:
        a = ipaddress.ip_address(host)
    except ValueError:
        return False
    if a.is_loopback:
        return ALLOW_LOOPBACK
    return a.version == 4 and (a.is_private or a.is_link_local)


def _ssdp_locations(lan_ip):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    found = []
    try:
        target = SSDP_OVERRIDE or SSDP_ADDR
        if not SSDP_OVERRIDE:
            try:
                s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
                if lan_ip:
                    s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(lan_ip))
            except OSError:
                pass
        for st in _ST:
            msg = ("M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\nMAN: \"ssdp:discover\"\r\nMX: 1\r\nST: %s\r\n\r\n" % st)
            try:
                s.sendto(msg.encode("ascii"), target)
            except OSError:
                pass
        end = time.time() + SSDP_WAIT
        while len(found) < 8:
            left = end - time.time()
            if left <= 0:
                break
            s.settimeout(left)
            try:
                data, src = s.recvfrom(2048)
            except (socket.timeout, OSError):
                break
            m = re.search(rb"(?im)^location:\s*(\S+)\s*$", data)
            if not m:
                continue
            loc = m.group(1).decode("ascii", "replace")
            u = urllib.parse.urlsplit(loc)
            if u.scheme == "http" and u.hostname and _local_ok(u.hostname) and (u.hostname == src[0] or _local_ok(src[0])):
                if loc not in found:
                    found.append(loc)
                    end = min(end, time.time() + 0.4)   # one router answered: don't wait the full window
    finally:
        s.close()
    return found


_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _http(url, data=None, headers=None, limit=512 * 1024):
    u = urllib.parse.urlsplit(url)
    if u.scheme != "http" or not u.hostname or not _local_ok(u.hostname):
        raise MapError("not a local address")
    req = urllib.request.Request(url, data=data, headers=headers or {})
    try:
        with _opener.open(req, timeout=5) as r:
            return r.getcode(), r.read(limit + 1)[:limit]
    except urllib.error.HTTPError as e:
        try:
            return e.code, e.read(limit)
        except Exception:
            return e.code, b""
    except Exception:
        raise MapError("router didn't answer")


def _xml(raw):
    if b"<!DOCTYPE" in raw or b"<!ENTITY" in raw:
        raise MapError("unexpected XML")
    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        raise MapError("bad XML")
    for el in root.iter():
        if isinstance(el.tag, str) and "}" in el.tag:
            el.tag = el.tag.split("}", 1)[1]
    return root


def upnp_discover(lan_ip):
    """-> {control, service, router} of the first internet gateway that answers."""
    for loc in _ssdp_locations(lan_ip):
        try:
            code, raw = _http(loc)
            if code != 200:
                continue
            root = _xml(raw)
        except MapError:
            continue
        base = (root.findtext("URLBase") or "").strip() or loc
        name = (root.findtext(".//friendlyName") or root.findtext(".//modelName") or "").strip()[:60]
        services = {}
        for svc in root.iter("service"):
            st = (svc.findtext("serviceType") or "").strip()
            cu = (svc.findtext("controlURL") or "").strip()
            if st in _WAN_SERVICES and cu:
                services[st] = urllib.parse.urljoin(base, cu)
        for st in _WAN_SERVICES:
            if st in services and _local_ok(urllib.parse.urlsplit(services[st]).hostname or ""):
                return {"control": services[st], "service": st, "router": name}
    raise MapError("no router found")


def _soap(dev, action, args):
    body = "".join("<%s>%s</%s>" % (k, _esc(v), k) for k, v in args)
    env = ('<?xml version="1.0"?>\r\n<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
           's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/"><s:Body><u:%s xmlns:u="%s">%s</u:%s></s:Body></s:Envelope>'
           % (action, dev["service"], body, action))
    code, raw = _http(dev["control"], env.encode("utf-8"),
                      {"Content-Type": 'text/xml; charset="utf-8"', "SOAPAction": '"%s#%s"' % (dev["service"], action),
                       "Connection": "close"}, limit=64 * 1024)
    try:
        root = _xml(raw) if raw else None
    except MapError:
        root = None
    if code != 200:
        err = root.findtext(".//errorCode") if root is not None else None
        raise MapError("refused (%s)" % (err or code))
    return root


def _esc(v):
    return str(v).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def upnp_map(lan_ip, internal, external, lifetime=LEASE, dev=None):
    dev = dev or upnp_discover(lan_ip)
    args = [("NewRemoteHost", ""), ("NewExternalPort", external), ("NewProtocol", "TCP"), ("NewInternalPort", internal),
            ("NewInternalClient", lan_ip), ("NewEnabled", 1), ("NewPortMappingDescription", DESCRIPTION)]
    lease = lifetime
    try:
        _soap(dev, "AddPortMapping", args + [("NewLeaseDuration", lifetime)])
    except MapError as e:
        if "725" not in str(e):   # 725 = this router only does permanent mappings
            raise
        lease = 0
        _soap(dev, "AddPortMapping", args + [("NewLeaseDuration", 0)])
    ext_ip = ""
    try:
        root = _soap(dev, "GetExternalIPAddress", [])
        ext_ip = (root.findtext(".//NewExternalIPAddress") or "").strip() if root is not None else ""
    except MapError:
        pass
    return {"externalPort": external, "lease": lease, "externalIp": ext_ip, "dev": dev}


def upnp_unmap(dev, external):
    _soap(dev, "DeletePortMapping", [("NewRemoteHost", ""), ("NewExternalPort", external), ("NewProtocol", "TCP")])


# ---------------------------------------------------------------- the lease keeper
_METHODS = (("NAT-PMP", "natpmp"), ("PCP", "pcp"), ("UPnP", "upnp"))


def _attempt(method, lan_ip, port, held):
    if method == "natpmp":
        return natpmp_map(lan_ip, port, (held or {}).get("externalPort") or port)
    if method == "pcp":
        return pcp_map(lan_ip, port, (held or {}).get("externalPort") or port, nonce=(held or {}).get("nonce"))
    return upnp_map(lan_ip, port, port, dev=(held or {}).get("dev"))


def tick(enabled, port=None, lan_ip="", force=False):
    """Bring the mapping in line with what is wanted. Cheap when nothing is due. Returns state()."""
    with _lock:
        now = time.time()
        cur = _state
        if not enabled or not port or not lan_ip:
            if cur.get("state") != "off":
                release()
            return state()
        same = cur.get("internalPort") == port and cur.get("lanIp") == lan_ip
        if cur.get("state") == "mapped" and same and not force and now < cur.get("renewAt", 0):
            return state()
        if cur.get("state") in ("failed", "cgnat") and same and not force and now < _next_try[0]:
            return state()
        if cur.get("state") == "mapped" and not same:
            release()
            cur = _state
        held = cur.get("_held") if cur.get("state") == "mapped" and same else None
        order = list(_METHODS)
        if held:   # renew through whatever worked last time first
            order.sort(key=lambda m: m[1] != cur.get("_method"))
        errors, got, used = [], None, None
        for label, method in order:
            try:
                got = _attempt(method, lan_ip, port, held if held and method == cur.get("_method") else None)
                used = (label, method)
                break
            except MapError as e:
                errors.append("%s: %s" % (label, e))
            except Exception as e:   # a hostile / broken router must never take the server down
                errors.append("%s: %s" % (label, type(e).__name__))
        _state.clear()
        base = {"internalPort": port, "lanIp": lan_ip, "t": int(now)}
        if not got:
            refused = any("refused" in e for e in errors)
            _state.update(base, state="failed", detail="; ".join(errors)[:300], refused=refused)
            _next_try[0] = now + RETRY_FAILED
            return state()
        ext_ip, kind = got.get("externalIp", ""), kind_of(got.get("externalIp", ""))
        lease = got.get("lease") or 0
        _state.update(base, state="mapped", method=used[0], _method=used[1], externalIp=ext_ip,
                      externalPort=got["externalPort"], lease=lease, router=(got.get("dev") or {}).get("router", ""),
                      renewAt=now + (max(120, lease // 2) if lease else 1800),
                      _held={"externalPort": got["externalPort"], "nonce": got.get("nonce"), "dev": got.get("dev")})
        if kind in ("cgnat", "private"):
            # the router itself sits behind another router / the provider's shared address: a mapping here is useless
            ip = ext_ip
            release()
            _state.update(base, state="cgnat", externalIp=ip, cgnat=kind == "cgnat", method=used[0])
            _next_try[0] = now + RETRY_CGNAT
        return state()


def release():
    """Remove our mapping from the router (best effort) and forget it."""
    with _lock:
        cur = dict(_state)
        _state.clear()
        _state["state"] = "off"
        held = cur.get("_held")
        if cur.get("state") != "mapped" or not held:
            return
        try:
            if cur.get("_method") == "natpmp":
                natpmp_map(cur["lanIp"], cur["internalPort"], 0, lifetime=0)
            elif cur.get("_method") == "pcp":
                pcp_map(cur["lanIp"], cur["internalPort"], 0, lifetime=0, nonce=held.get("nonce"))
            elif held.get("dev"):
                upnp_unmap(held["dev"], held["externalPort"])
        except Exception:
            pass


def state():
    """What the Settings card shows (no internals)."""
    with _lock:
        return {k: v for k, v in _state.items() if not k.startswith("_") and k not in ("renewAt", "lanIp")}


def external():
    """(ip, port) of a live mapping whose outside address is a real public one, else None."""
    with _lock:
        if _state.get("state") == "mapped" and kind_of(_state.get("externalIp", "")) == "public":
            return _state["externalIp"], _state["externalPort"]
    return None
