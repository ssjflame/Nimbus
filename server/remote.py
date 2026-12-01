"""Remote access for Nimbus: who may reach the server from where, the HTTPS listener, and LAN discovery.

Modes (config.json -> "remote"):
  off          only this computer (plus whatever --lan already allowed)
  tailscale    your own tailnet devices (WireGuard already encrypts, so plain HTTP on the Tailscale address)
  portforward  the open internet through a router port-forward: HTTPS only, self-signed certificate whose
               SHA-256 fingerprint travels in the pairing QR so the native apps pin it (no domain needed)

Stdlib only (the certificate is made with the `openssl` command, which macOS ships). Python 3.9.
"""
import hashlib
import http.client
import ipaddress
import json
import os
import re
import shutil
import socket
import ssl
import subprocess
import threading
import time
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

import portmap

MODES = ("off", "tailscale", "portforward")
DEFAULT_TLS_PORT = 8443
HEADER_TIMEOUT = 20          # s a remote peer gets to send its request line + headers (slowloris)
REMOTE_IO_TIMEOUT = 300      # s a remote peer may stall mid body / mid response
MAX_REMOTE_BODY = 8 * 1024 * 1024
MAX_EXTRA_CONNS = 200        # simultaneous connections across the extra (non-loopback) listeners
_TS_NET4 = ipaddress.ip_network("100.64.0.0/10")
_TS_NET6 = ipaddress.ip_network("fd7a:115c:a1e0::/48")

_ctx = {}
_lock = threading.RLock()
_listeners = {}              # (host, port, tls) -> (server, thread)
_listen_errors = {}          # (host, port, tls) -> message
_conns = threading.BoundedSemaphore(MAX_EXTRA_CONNS)
_adv = {"proc": None, "args": None}
_auth_check = [None]
_last_test = {}
_public_ip = {}
_ts_cache = {"t": 0.0, "v": None}
_started = [False]
_kick = threading.Event()   # wakes the keeper loop right after a settings change


# ---------------------------------------------------------------- setup
def init(ctx):
    """ctx: data_dir, load_config, save_config, handler_cls, server_cls, port, bound_host, brand, version."""
    _ctx.update(ctx)


def set_auth_check(fn):
    """The accounts layer registers a callable that is True once every non-local request needs a signed-in user.
    Until it does, internet visitors are refused even in port-forward mode (the library would be wide open)."""
    _auth_check[0] = fn


def auth_enforced():
    fn = _auth_check[0] or _ctx.get("auth_enforced")
    try:
        return bool(fn and fn())
    except Exception:
        return False


def _cfg():
    try:
        return _ctx["load_config"]() or {}
    except Exception:
        return {}


def _port_ok(v, default):
    try:
        v = int(v)
    except (TypeError, ValueError):
        return default
    return v if 1024 <= v <= 65535 else default


def _clean_host(v):
    """A bare public host name or IP for the router's outside address ("" if it isn't one)."""
    v = str(v or "").strip().lower().rstrip(".")
    if not v or len(v) > 253:
        return ""
    try:
        return str(ipaddress.ip_address(v.strip("[]")))
    except ValueError:
        pass
    if re.fullmatch(r"(?=.{1,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+", v):
        return v
    return ""


def _clean_lookup(v):
    v = str(v or "").strip()
    if not v:
        return ""
    u = urllib.parse.urlsplit(v)
    if u.scheme != "https" or not u.hostname or u.username or u.password or len(v) > 300:
        raise ValueError("The public address lookup must be an https:// URL.")
    return v


def settings():
    r = _cfg().get("remote")
    r = r if isinstance(r, dict) else {}
    mode = r.get("mode") if r.get("mode") in MODES else "off"
    return {"mode": mode, "lan": bool(r.get("lan")), "publicHost": _clean_host(r.get("publicHost")),
            "port": _port_ok(r.get("port"), DEFAULT_TLS_PORT),
            "tls": True if mode == "portforward" else bool(r.get("tls")),
            "ipLookupUrl": str(r.get("ipLookupUrl") or ""),
            "autoMap": r.get("autoMap") is not False}   # ask the router to forward the port by itself (UPnP / NAT-PMP)


def set_settings(body):
    if not isinstance(body, dict):
        raise ValueError("Expected remote access settings.")
    cur = settings()
    if "mode" in body:
        if body["mode"] not in MODES:
            raise ValueError("Remote access mode must be off, tailscale or portforward.")
        cur["mode"] = body["mode"]
    if "lan" in body:
        cur["lan"] = bool(body["lan"])
    if "tls" in body:
        cur["tls"] = bool(body["tls"])
    if "autoMap" in body:
        cur["autoMap"] = bool(body["autoMap"])
    if "port" in body:
        try:
            p = int(body["port"])
        except (TypeError, ValueError):
            raise ValueError("The HTTPS port must be a number.")
        if not 1024 <= p <= 65535 or p == _ctx.get("port"):
            raise ValueError("Pick an HTTPS port between 1024 and 65535 that Nimbus isn't already using.")
        cur["port"] = p
    if "publicHost" in body:
        raw = str(body["publicHost"] or "").strip()
        host = _clean_host(raw)
        if raw and not host:
            raise ValueError("Enter just the address (like 203.0.113.7 or home.example.org), without http:// or a port.")
        cur["publicHost"] = host
    if "ipLookupUrl" in body:
        cur["ipLookupUrl"] = _clean_lookup(body["ipLookupUrl"])
    if cur["mode"] == "portforward":
        cur["tls"] = True
        if not openssl_path() and not _cert_files()[0].exists():
            raise ValueError("Port forwarding needs HTTPS, and the openssl command wasn't found on this computer.")
    cfg = _cfg()
    cfg["remote"] = cur
    _ctx["save_config"](cfg)
    apply()
    if cur["mode"] != "portforward" or not cur["autoMap"]:
        _port_mapping()            # leaving port-forward mode: take our rule off the router right away
    else:
        _kick.set()                # the router conversation takes a few seconds: the keeper loop does it
    return status()


def _info():
    fn = _ctx.get("server_info")   # accounts.server_info: one id / name for the whole server
    try:
        return fn() if fn else {}
    except Exception:
        return {}


def server_id():
    sid = _info().get("id")
    if isinstance(sid, str) and sid:
        return sid
    cfg = _cfg()
    sid = cfg.get("server_id")
    if not (isinstance(sid, str) and re.fullmatch(r"[0-9a-f]{16,64}", sid)):
        sid = uuid.uuid4().hex
        cfg["server_id"] = sid
        try:
            _ctx["save_config"](cfg)
        except Exception:
            pass
    return sid


def server_name():
    n = _info().get("name") or _cfg().get("server_name")
    if isinstance(n, str) and n.strip():
        return n.strip()[:60]
    try:
        return (socket.gethostname() or "Nimbus").split(".")[0][:60] or "Nimbus"
    except Exception:
        return "Nimbus"


# ---------------------------------------------------------------- who is calling
def peer_ip(handler):
    ip = str(handler.client_address[0])
    return ip[7:] if ip.lower().startswith("::ffff:") else ip.split("%")[0]


def classify(ip):
    """loopback | private (your LAN) | tailscale | public."""
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return "public"
    if isinstance(a, ipaddress.IPv6Address) and a.ipv4_mapped:
        a = a.ipv4_mapped
    if a.is_loopback:
        return "loopback"
    if (a.version == 4 and a in _TS_NET4) or (a.version == 6 and a in _TS_NET6):
        return "tailscale"
    if a.is_private or a.is_link_local:
        return "private"
    return "public"


def is_tls(handler):
    return isinstance(getattr(handler, "connection", None), ssl.SSLSocket)


def is_public(handler):
    try:
        return classify(peer_ip(handler)) == "public"
    except Exception:
        return True


def pre_request(handler):
    """Before the request line is read: remote peers get a deadline for their headers (loopback keeps none,
    so a paused local player never loses its stream)."""
    try:
        if classify(peer_ip(handler)) != "loopback":
            handler.connection.settimeout(HEADER_TIMEOUT)
    except Exception:
        pass


def gate(handler):
    """None to carry on, or (http status, message) to refuse. Called once the headers are parsed."""
    kind = classify(peer_ip(handler))
    if kind == "loopback":
        return None
    try:
        handler.connection.settimeout(REMOTE_IO_TIMEOUT)
    except Exception:
        pass
    if kind != "public":
        return None
    s = settings()
    if s["mode"] != "portforward":
        return 403, "Remote access over the internet is turned off on this Nimbus server."
    if not is_tls(handler):
        return 403, "Use the secure (https) address of this Nimbus server."
    if not auth_enforced():
        return 403, "This Nimbus server has no accounts yet, so it isn't open to the internet."
    cl = handler.headers.get("Content-Length")
    if cl is not None:
        try:
            n = int(cl)
        except ValueError:
            return 400, "Bad request."
        if n < 0 or n > MAX_REMOTE_BODY:
            return 413, "That upload is too large to send over the internet."
    if handler.headers.get("Transfer-Encoding"):
        return 400, "Bad request."
    return None


# ---------------------------------------------------------------- addresses
def lan_ip():
    """This computer's address on the local network ("" when offline). No packet is sent."""
    for target in ("192.168.0.1", "10.255.255.255", "8.8.8.8"):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect((target, 9))
            ip = s.getsockname()[0]
            if classify(ip) == "private":
                return ip
        except OSError:
            pass
        finally:
            s.close()
    return ""


def _tailscale_cli():
    for c in ("tailscale", "/Applications/Tailscale.app/Contents/MacOS/Tailscale", "/usr/local/bin/tailscale",
              "/opt/homebrew/bin/tailscale", "/usr/bin/tailscale"):
        p = shutil.which(c) if os.sep not in c else (c if os.access(c, os.X_OK) else None)
        if p:
            return p
    return None


def tailscale(fresh=False):
    """{installed, ip, name}: this computer's tailnet address and MagicDNS name, when Tailscale is up."""
    now = time.time()
    if not fresh and _ts_cache["v"] is not None and now - _ts_cache["t"] < 60:
        return _ts_cache["v"]
    out = {"installed": False, "ip": "", "name": ""}
    cli = _tailscale_cli()
    if cli:
        out["installed"] = True
        try:
            r = subprocess.run([cli, "status", "--json"], capture_output=True, text=True, timeout=4)
            me = (json.loads(r.stdout or "{}") or {}).get("Self") or {}
            for ip in me.get("TailscaleIPs") or []:
                if classify(ip) == "tailscale" and ":" not in ip:
                    out["ip"] = ip
                    break
            name = str(me.get("DNSName") or "").rstrip(".").lower()
            if _clean_host(name) and me.get("Online", True):
                out["name"] = name
        except Exception:
            pass
    if not out["ip"]:   # no CLI (App Store build): the route to Tailscale's resolver tells us our own address
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("100.100.100.100", 53))
            ip = s.getsockname()[0]
            if classify(ip) == "tailscale":
                out["ip"], out["installed"] = ip, True
        except OSError:
            pass
        finally:
            s.close()
    _ts_cache.update(t=now, v=out)
    return out


# ---------------------------------------------------------------- certificate
def openssl_path():
    return shutil.which("openssl") or ("/usr/bin/openssl" if os.access("/usr/bin/openssl", os.X_OK) else None)


def _tls_dir():
    return Path(_ctx["data_dir"]) / "tls"


def _cert_files():
    d = _tls_dir()
    return d / "cert.pem", d / "key.pem"


def _san_entries():
    names, ips = ["localhost"], ["127.0.0.1"]
    try:
        hn = socket.gethostname().lower()
        for n in (hn, hn.split(".")[0], hn.split(".")[0] + ".local"):
            if _clean_host(n) or re.fullmatch(r"[a-z0-9-]{1,63}", n or ""):
                names.append(n)
    except Exception:
        pass
    ts = tailscale()
    for v in (lan_ip(), ts["ip"]):
        if v:
            ips.append(v)
    for v in (ts["name"], settings()["publicHost"]):
        if not v:
            continue
        try:
            ips.append(str(ipaddress.ip_address(v)))
        except ValueError:
            names.append(v)
    out, seen = [], set()
    for kind, vals in (("DNS", names), ("IP", ips)):
        for v in vals:
            if v and (kind, v) not in seen:
                seen.add((kind, v))
                out.append(f"{kind}:{v}")
    return out


def ensure_cert(regenerate=False):
    """Make (or keep) the self-signed certificate. Returns its fingerprint, or raises ValueError with a plain reason.
    Regenerating changes the fingerprint, so paired devices must pair again: only ever done on request."""
    with _lock:
        cert, key = _cert_files()
        if cert.exists() and key.exists() and not regenerate:
            return fingerprint()
        exe = openssl_path()
        if not exe:
            raise ValueError("The openssl command wasn't found, so Nimbus can't make an HTTPS certificate.")
        d = _tls_dir()
        d.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(d, 0o700)
        except OSError:
            pass
        tmp_c, tmp_k, cnf = d / "cert.tmp", d / "key.tmp", d / "openssl.cnf"
        cnf.write_text("[req]\ndistinguished_name=dn\nx509_extensions=v3\nprompt=no\n[dn]\nCN=Nimbus\n"
                       "[v3]\nsubjectAltName=" + ",".join(_san_entries()) + "\n"
                       "basicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature,keyEncipherment\n"
                       "extendedKeyUsage=serverAuth\n", "utf-8")
        try:
            old = os.umask(0o077)
            try:
                for cmd in ([exe, "ecparam", "-genkey", "-name", "prime256v1", "-noout", "-out", str(tmp_k)],
                            [exe, "req", "-new", "-x509", "-key", str(tmp_k), "-config", str(cnf), "-sha256",
                             "-days", "3650", "-out", str(tmp_c)]):
                    r = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
                    if r.returncode != 0:
                        raise ValueError("openssl couldn't make the certificate: " + (r.stderr or "").strip()[-200:])
            finally:
                os.umask(old)
            os.chmod(tmp_k, 0o600)
            ssl.create_default_context(ssl.Purpose.CLIENT_AUTH).load_cert_chain(str(tmp_c), str(tmp_k))   # sanity
            os.replace(tmp_k, key)
            os.replace(tmp_c, cert)
        except (OSError, subprocess.SubprocessError, ssl.SSLError) as e:
            raise ValueError("Couldn't make the HTTPS certificate: " + str(e)[:200])
        finally:
            for f in (tmp_c, tmp_k, cnf):
                try:
                    f.unlink()
                except OSError:
                    pass
        return fingerprint()


def fingerprint():
    """SHA-256 of the certificate (hex, lower case) - what the apps pin. "" when there is no certificate."""
    try:
        pem = _cert_files()[0].read_text("ascii")
        return hashlib.sha256(ssl.PEM_cert_to_DER_cert(pem)).hexdigest()
    except Exception:
        return ""


def _ssl_context():
    cert, key = _cert_files()
    c = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    try:
        c.minimum_version = ssl.TLSVersion.TLSv1_2
    except (AttributeError, ValueError, NotImplementedError):
        # macOS's system Python is built on LibreSSL, where minimum_version may be missing: switch old TLS off by option
        c.options |= getattr(ssl, "OP_NO_SSLv3", 0) | getattr(ssl, "OP_NO_TLSv1", 0) | getattr(ssl, "OP_NO_TLSv1_1", 0)
    c.load_cert_chain(str(cert), str(key))
    return c


# ---------------------------------------------------------------- extra listeners
def _make_server(host, port, tls):
    base, handler = _ctx["server_cls"], _ctx["handler_cls"]
    ctx = _ssl_context() if tls else None

    class Extra(base):
        nimbus_extra = True
        nimbus_tls = bool(tls)
        no_sendfile = bool(tls)          # sendfile() can't go through TLS

        def finish_request(self, request, client_address):
            if not _conns.acquire(blocking=False):
                return                    # too many remote connections: drop (shutdown_request closes it)
            try:
                if ctx is not None:
                    # the TLS handshake happens here, on this connection's own thread with a deadline,
                    # so one slow or silent client can never stall accept() for everyone else
                    request.settimeout(10)
                    try:
                        request = ctx.wrap_socket(request, server_side=True)
                    except (ssl.SSLError, OSError):
                        return
                    request.settimeout(None)
                try:
                    self.RequestHandlerClass(request, client_address, self)
                finally:
                    if ctx is not None:
                        try:
                            request.close()
                        except OSError:
                            pass
            finally:
                _conns.release()

        def handle_error(self, request, client_address):
            pass                          # resets / scanners / bad handshakes: never a traceback in the log

    return Extra((host, port), handler)


def _wanted():
    s = settings()
    want = set()
    main_all = _ctx.get("bound_host") in ("0.0.0.0", "", "::")
    tls_on = s["mode"] == "portforward" or (s["tls"] and (s["mode"] == "tailscale" or s["lan"]))
    if tls_on:
        want.add(("0.0.0.0", s["port"], True))
    if not main_all:
        port = _ctx.get("port")
        if s["lan"]:
            ip = lan_ip()
            if ip:
                want.add((ip, port, False))
        if s["mode"] == "tailscale":
            ip = tailscale()["ip"]
            if ip:
                want.add((ip, port, False))
    return want


def apply():
    """Start / stop the extra listeners so they match the settings and this computer's current addresses."""
    if not _ctx.get("handler_cls"):
        return
    with _lock:
        want = _wanted()
        for key in [k for k in _listeners if k not in want]:
            srv, _t = _listeners.pop(key)
            threading.Thread(target=_close, args=(srv,), daemon=True).start()
        for key in list(_listen_errors):
            if key not in want:
                _listen_errors.pop(key, None)
        for key in sorted(want - set(_listeners)):
            host, port, tls = key
            try:
                if tls:
                    ensure_cert()
                srv = _make_server(host, port, tls)
            except (OSError, ValueError, ssl.SSLError) as e:
                _listen_errors[key] = ("Port %s is already in use by another app." % port
                                       if isinstance(e, OSError) and getattr(e, "errno", None) in (48, 98, 10048)
                                       else str(e)[:200])
                continue
            _listen_errors.pop(key, None)
            t = threading.Thread(target=srv.serve_forever, daemon=True, name="remote-%s-%s" % (host, port))
            t.start()
            _listeners[key] = (srv, t)
        _advertise()


def restart_tls():
    """After a new certificate: bring the HTTPS listener back up with it."""
    with _lock:
        for key in [k for k in _listeners if k[2]]:
            _close(_listeners.pop(key)[0])
    apply()
    return status()


def _close(srv):
    try:
        srv.shutdown()
        srv.server_close()
    except Exception:
        pass


def start():
    """Called once from main() after init(): bring listeners up and keep them matched to changing addresses."""
    if _started[0]:
        return
    _started[0] = True

    def loop():
        while True:
            forced = _kick.is_set()
            _kick.clear()
            try:
                apply()
            except Exception:
                pass
            try:
                _port_mapping(force=forced)
            except Exception:
                pass
            _kick.wait(30)
    threading.Thread(target=loop, daemon=True, name="remote-listeners").start()
    import atexit
    atexit.register(_stop_advertising)
    atexit.register(portmap.release)   # don't leave a hole in the router after quitting


def _port_mapping(force=False):
    """Keep (or remove) the router's automatic port forward so it matches the settings. Slow when the router has to
    be asked, so only the keeper loop calls it with work to do."""
    s = settings()
    on = s["mode"] == "portforward" and s["autoMap"] and any(tls for (_h, _p, tls) in _listeners)
    return portmap.tick(on, s["port"], lan_ip() if on else "", force=force)


def retry_port_mapping():
    """The Settings card's "Try again" button."""
    _port_mapping(force=True)
    return status()


def public_endpoint():
    """(host, port) other devices should use from the internet, or None. The address you typed wins; otherwise the
    outside address the router reported when it accepted the automatic rule."""
    s = settings()
    if s["mode"] != "portforward":
        return None
    ext = portmap.external()
    host = s["publicHost"] or (ext[0] if ext else "")
    if not host:
        return None
    return host, (ext[1] if ext else s["port"])


# ---------------------------------------------------------------- LAN discovery (_nimbus._tcp)
def _advertise():
    """Announce the server on the local network with the system's own mDNS tool (dns-sd on macOS,
    avahi-publish on Linux) - nothing hand-rolled listens on the network. Only when a non-loopback listener exists."""
    plain = sorted(p for (h, p, tls) in _listeners if not tls)
    tls_ports = sorted(p for (h, p, tls) in _listeners if tls)
    if _ctx.get("bound_host") in ("0.0.0.0", "", "::"):
        plain = [_ctx.get("port")] + plain
    port = (plain or tls_ports or [None])[0]
    args = None
    if port:
        name = server_name()
        txt = ["id=" + server_id(), "name=" + name, "v=" + str(_ctx.get("version", "")),
               "tls=" + (str(tls_ports[0]) if tls_ports else ""), "fp=" + (fingerprint()[:16] if tls_ports else ""),
               "http=" + (str(plain[0]) if plain else "")]
        if shutil.which("dns-sd"):
            args = ["dns-sd", "-R", name, "_nimbus._tcp", "local", str(port)] + txt
        elif shutil.which("avahi-publish"):
            args = ["avahi-publish", "-s", name, "_nimbus._tcp", str(port)] + txt
    if args == _adv["args"] and (_adv["proc"] is None or _adv["proc"].poll() is None):
        return
    _stop_advertising()
    if args:
        try:
            _adv["proc"] = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                            stderr=subprocess.DEVNULL)
            _adv["args"] = args
        except OSError:
            _adv["proc"] = None


def _stop_advertising():
    p, _adv["proc"], _adv["args"] = _adv["proc"], None, None
    if p is not None:
        try:
            p.terminate()
        except OSError:
            pass


# ---------------------------------------------------------------- status / helpers for the Settings card
def base_urls():
    """Every address another device could use, best first. Used by the Settings card and the pairing QR."""
    s, urls = settings(), []
    port, tport = _ctx.get("port"), s["port"]
    tls_up = any(tls for (_h, _p, tls) in _listeners)
    main_all = _ctx.get("bound_host") in ("0.0.0.0", "", "::")
    lip = lan_ip()
    if lip and (main_all or (lip, port, False) in _listeners):
        urls.append({"kind": "lan", "url": "http://%s:%s" % (lip, port), "tls": False})
    if lip and tls_up:
        urls.append({"kind": "lan", "url": "https://%s:%s" % (lip, tport), "tls": True})
    if s["mode"] == "tailscale":
        ts = tailscale()
        for host in (ts["name"], ts["ip"]):
            if host and (main_all or (ts["ip"], port, False) in _listeners):
                urls.append({"kind": "tailscale", "url": "http://%s:%s" % (host, port), "tls": False})
    pub = public_endpoint() if tls_up else None
    if pub:
        h = "[%s]" % pub[0] if ":" in pub[0] else pub[0]
        urls.append({"kind": "public", "url": "https://%s:%s" % (h, pub[1]), "tls": True})
    return urls


_ORDER = {"lan": 0, "public": 1, "tailscale": 2}


def candidates(handler=None):
    """Ordered addresses an app should try: home network first, then the direct internet address, then Tailscale.
    A caller from the internet who hasn't signed in only learns the public address (it already knows that one)."""
    out = sorted(base_urls(), key=lambda u: (_ORDER.get(u["kind"], 9), not u["tls"] if u["kind"] != "lan" else u["tls"]))
    if handler is not None:
        try:
            a = getattr(handler, "auth", None)
            if is_public(handler) and not (a is not None and getattr(a, "user", None)):
                out = [u for u in out if u["kind"] == "public"]
        except Exception:
            out = []
    return out[:6]


def urls():
    """Plain list of base URLs for the pairing QR (accounts.py), in the order apps should try them. Capped so the
    QR code stays small enough to scan."""
    return [u["url"] for u in candidates()][:4]


def status():
    s = settings()
    ts = tailscale()
    lip = lan_ip()
    tls_up = any(tls for (_h, _p, tls) in _listeners)
    out = {"mode": s["mode"], "lan": s["lan"], "tls": s["tls"], "port": s["port"], "publicHost": s["publicHost"],
           "ipLookupUrl": s["ipLookupUrl"], "urls": base_urls(), "fingerprint": fingerprint() if tls_up else "",
           "lanIp": lip, "tailscale": ts, "authEnforced": auth_enforced(), "openssl": bool(openssl_path()),
           "serverId": server_id(), "name": server_name(), "advertising": bool(_adv["proc"] and _adv["proc"].poll() is None),
           "listeners": [{"host": h, "port": p, "tls": t} for (h, p, t) in sorted(_listeners)],
           "errors": [m for _k, m in sorted(_listen_errors.items())],
           "rule": {"protocol": "TCP", "externalPort": s["port"], "internalIp": lip, "internalPort": s["port"]},
           "publicIp": _public_ip.get("ip", ""), "autoMap": s["autoMap"], "auto": portmap.state()}
    ext = out["auto"].get("externalIp") or ""
    if not out["publicIp"] and portmap.kind_of(ext) == "public":
        out["publicIp"] = ext                      # the router told us; no lookup website needed
    if out["auto"].get("externalPort"):
        out["rule"]["externalPort"] = out["auto"]["externalPort"]
    if _last_test:
        out["reachable"] = _last_test.get("ok")
        out["test"] = dict(_last_test)
    return out


def lookup_public_ip():
    """Ask the lookup service the owner configured (nothing is contacted unless they set one and press the button)."""
    url = settings()["ipLookupUrl"]
    if not url:
        raise ValueError("Set an address lookup service first (for example https://api.ipify.org).")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(urllib.request.Request(url, headers={"User-Agent": "Nimbus", "Accept": "text/plain"}), timeout=6) as r:
            text = r.read(256).decode("ascii", "replace").strip()
    except Exception:
        raise ValueError("The lookup service didn't answer.")
    try:
        ip = ipaddress.ip_address(text)
    except ValueError:
        raise ValueError("The lookup service didn't return an address.")
    if classify(str(ip)) != "public":
        raise ValueError("The lookup service returned a private address.")
    _public_ip.update(ip=str(ip), t=int(time.time()))
    return {"ip": str(ip)}


def test_reachable():
    """Try our own public address. A router that can't loop back ("hairpin") fails this even when the outside world
    gets through, so a failure here is a hint, not proof."""
    s = settings()
    res = {"ok": False, "t": int(time.time())}
    pub = public_endpoint()
    if not pub:
        res["detail"] = "Turn on port forwarding and enter your public address first."
    elif not any(tls for (_h, _p, tls) in _listeners):
        res["detail"] = "The HTTPS listener isn't running."
    else:
        c = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        c.check_hostname = False
        c.verify_mode = ssl.CERT_NONE
        try:
            with socket.create_connection(pub, timeout=6) as raw:
                with c.wrap_socket(raw) as tls:
                    der = tls.getpeercert(binary_form=True)
            if der and hashlib.sha256(der).hexdigest() == fingerprint():
                res.update(ok=True, detail="Reached this Nimbus server at its public address.")
            else:
                res["detail"] = "Something answered at that address, but it isn't this Nimbus server. Check the router rule."
        except (OSError, ssl.SSLError):
            res["detail"] = ("Couldn't reach the public address from inside your network. Many routers block that even "
                             "when the rule works: try from mobile data to be sure.")
    _last_test.clear()
    _last_test.update(res)
    return res
