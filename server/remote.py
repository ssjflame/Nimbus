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
# Connections that arrive through the zero-setup gateway (nimbus-p2p-gateway, iroh) get a stand-in peer address in
# the IPv6 documentation range, one per device, so they count as "the internet" everywhere (sign-in required, never
# "this computer") and one device's failed sign-ins never lock out another's.
_P2P_NET = ipaddress.ip_network("2001:db8:4e1b::/48")
P2P_ALPN = "nimbus/http/1"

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
_tls_shift = [0]             # home-network HTTPS moves up a port (at most 5) when another app already has it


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
            # HTTPS is on unless switched off: on the home network too, so sign-in tokens and pairing codes
            # never cross Wi-Fi in the clear (apps pin the certificate's fingerprint; browsers keep using http)
            # older versions saved "tls": false with any remote setting; only a false chosen since then counts
            "tls": True if mode == "portforward" else not (r.get("tlsChosen") is True and r.get("tls") is False),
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
        cur["tlsChosen"] = True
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
    old = cfg.get("remote") if isinstance(cfg.get("remote"), dict) else {}
    cfg["remote"] = dict(old, **cur)   # keep the keys this card doesn't own (zero-setup "p2p", "p2pRelays")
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
    if a.version == 6 and a in _P2P_NET:
        return "public"            # a device connected through the gateway (see _P2P_NET)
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


_hdr_deadlines = {}            # socket -> time by which its request line + headers must be in (remote peers)
_hdr_lock = threading.Lock()
_hdr_watch = []


def _hdr_watchdog():
    while True:
        time.sleep(1.0)
        now = time.monotonic()
        with _hdr_lock:
            late = [s for s, t in _hdr_deadlines.items() if t <= now]
            for s in late:
                _hdr_deadlines.pop(s, None)
        for s in late:   # a client still dribbling its headers: cut it off (the idle timeout alone resets per byte)
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass


def pre_request(handler):
    """Before the request line is read: remote peers get a deadline for their headers (loopback keeps none,
    so a paused local player never loses its stream). The socket timeout catches a silent client; the deadline
    catches one that sends a byte every few seconds forever (slowloris)."""
    try:
        if classify(peer_ip(handler)) != "loopback":
            handler.connection.settimeout(HEADER_TIMEOUT)
            with _hdr_lock:
                _hdr_deadlines[handler.connection] = time.monotonic() + HEADER_TIMEOUT
                if not _hdr_watch:
                    t = threading.Thread(target=_hdr_watchdog, name="header-deadline", daemon=True)
                    _hdr_watch.append(t)
                    t.start()
    except Exception:
        pass


def headers_done(handler):
    with _hdr_lock:
        _hdr_deadlines.pop(getattr(handler, "connection", None), None)


def via_p2p(handler):
    """True for a request that came through the zero-setup gateway (iroh)."""
    return bool(getattr(getattr(handler, "server", None), "nimbus_p2p", False))


def gate(handler):
    """None to carry on, or (http status, message) to refuse. Called once the headers are parsed."""
    headers_done(handler)
    if via_p2p(handler):
        try:
            handler.connection.settimeout(REMOTE_IO_TIMEOUT)
        except Exception:
            pass
        if not auth_enforced():
            return 403, "This Nimbus server has no accounts yet, so it isn't open to the internet."
        return _body_limits(handler)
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
    return _body_limits(handler)


def _body_limits(handler):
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


_TS_PATHS = ("/usr/local/bin/tailscale", "/opt/homebrew/bin/tailscale", "/usr/bin/tailscale")
_TS_APP = "/Applications/Tailscale.app/Contents/MacOS/Tailscale"


def _tailscale_cli():
    """The Tailscale command, or None. A real command-line tool is preferred over the Mac app's own binary: that one
    is also the app, and started without a terminal it can come up as the app (and send the browser to its sign-in
    page) unless TAILSCALE_BE_CLI is set, which tailscale() always does."""
    p = shutil.which("tailscale")
    if p:
        return p
    for c in _TS_PATHS + (_TS_APP,):
        if os.access(c, os.X_OK):
            return c
    return None


def tailscale(fresh=False):
    """{installed, ip, name}: this computer's tailnet address and MagicDNS name, when Tailscale is up.

    Passive unless remote access is set to Tailscale: the address comes from the routing table and nothing is run.
    Only in Tailscale mode is the one read-only `tailscale status --json` asked for the MagicDNS name, at most once a
    minute. Nimbus never runs anything else of Tailscale's and never opens it or a browser."""
    now = time.time()
    mode = settings()["mode"]
    c = _ts_cache["v"]
    if c is not None and _ts_cache.get("mode") == mode and now - _ts_cache["t"] < 60:
        return c
    cli = _tailscale_cli()
    out = {"installed": bool(cli), "ip": "", "name": ""}
    if cli and mode == "tailscale":
        try:
            r = subprocess.run([cli, "status", "--json"], capture_output=True, text=True, timeout=4,
                               stdin=subprocess.DEVNULL, env=dict(os.environ, TAILSCALE_BE_CLI="1"))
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
    _ts_cache.update(t=now, v=out, mode=mode)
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
    tls_on = s["mode"] == "portforward" or (s["tls"] and (s["mode"] == "tailscale" or s["lan"] or main_all))
    if tls_on:
        # a router rule names the port, so port-forward mode never moves; on the home network apps learn the port
        # from the server, so a busy 8443 mustn't leave Wi-Fi traffic unencrypted
        shift = 0 if s["mode"] == "portforward" else _tls_shift[0]
        want.add(("0.0.0.0", min(65535, s["port"] + shift), True))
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
                busy = isinstance(e, OSError) and getattr(e, "errno", None) in (48, 98, 10048)
                if busy and tls and settings()["mode"] != "portforward" and _tls_shift[0] < 5:
                    _tls_shift[0] += 1
                    return apply()     # RLock: try the next port right away
                _listen_errors[key] = ("Port %s is already in use by another app." % port if busy else str(e)[:200])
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
                p2p_tick()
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
    atexit.register(p2p_stop)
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
    port = _ctx.get("port")
    tport = next((p for (_h, p, tls) in sorted(_listeners) if tls), s["port"])   # where HTTPS really listens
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
    out = sorted(base_urls(), key=lambda u: (_ORDER.get(u["kind"], 9), not u["tls"]))   # https before http, always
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
           "publicIp": _public_ip.get("ip", ""), "autoMap": s["autoMap"], "auto": portmap.state(), "p2p": p2p_status()}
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


# ---------------------------------------------------------------- zero-setup remote access (iroh gateway)
# nimbus-p2p-gateway (server-rs/p2p-client/src/gateway.rs) is a small helper program the Mac app ships. It holds this
# server's iroh key (DATA/p2p.key, the same file the Rust server uses, so the id never changes) and pipes every
# connection a paired device opens, from anywhere, through NAT, directly or via a relay, to a loopback listener kept
# only for it. Each piped connection starts with `NIMBUS-P2P <device id>\r\n`, which only that listener accepts.
# On by default once an owner account exists; config.json "remote": {"p2p": false} or NIMBUS_P2P=0 turns it off,
# "p2pRelays": ["https://…"] uses your own relay servers instead of the public ones.
_gw = {"proc": None, "srv": None, "port": 0, "args": None, "started": 0.0, "fails": 0, "error": "", "log": None}
_gw_lock = threading.RLock()
_PREFACE = re.compile(rb"NIMBUS-P2P ([0-9A-Za-z]{1,128})\r\n")


def _p2p_peer(device):
    """The stand-in address for one gateway device (see _P2P_NET)."""
    h = hashlib.sha256(device.encode("ascii", "replace")).digest()
    return str(ipaddress.IPv6Address(_P2P_NET.network_address.packed[:6] + h[:10]))


def _make_p2p_server():
    base, handler = _ctx["server_cls"], _ctx["handler_cls"]

    class P2P(base):
        nimbus_extra = True
        nimbus_tls = False
        nimbus_p2p = True

        def finish_request(self, request, client_address):
            if not _conns.acquire(blocking=False):
                return
            try:
                request.settimeout(10)
                line = b""
                while not line.endswith(b"\n") and len(line) < 160:
                    try:
                        c = request.recv(1)
                    except OSError:
                        return
                    if not c:
                        return
                    line += c
                m = _PREFACE.fullmatch(line)
                if not m:
                    return                # not the gateway: drop it
                request.settimeout(None)
                self.RequestHandlerClass(request, (_p2p_peer(m.group(1).decode("ascii")), 0), self)
            finally:
                _conns.release()

        def handle_error(self, request, client_address):
            pass

    return P2P(("127.0.0.1", 0), handler)


def p2p_settings():
    r = _cfg().get("remote")
    r = r if isinstance(r, dict) else {}
    relays = [str(x).strip() for x in (r.get("p2pRelays") or []) if isinstance(x, str) and x.strip()][:8]
    env_off = os.environ.get("NIMBUS_P2P", "").strip().lower() in ("0", "off", "false")
    return {"enabled": r.get("p2p") is not False and not env_off, "relays": relays, "envOff": env_off}


def set_p2p_settings(body):
    if not isinstance(body, dict):
        raise ValueError("Expected settings.")
    cfg = _cfg()
    r = cfg.get("remote") if isinstance(cfg.get("remote"), dict) else {}
    r = dict(r)
    if "enabled" in body:
        r["p2p"] = bool(body["enabled"])
    if "relays" in body:
        out = []
        for x in (body["relays"] or [])[:8]:
            x = str(x or "").strip()
            u = urllib.parse.urlsplit(x)
            if u.scheme not in ("https", "http") or not u.hostname or len(x) > 200:
                raise ValueError("Relay addresses look like https://relay.example.com")
            out.append(x)
        r["p2pRelays"] = out
    cfg["remote"] = r
    _ctx["save_config"](cfg)
    with _gw_lock:
        _gw["fails"] = 0
    p2p_stop()                    # comes back with the new settings (or stays off) right away
    p2p_tick()
    out = p2p_status()
    out["restartNeeded"] = False
    return out


def gateway_bin():
    """Where the helper program is: NIMBUS_P2P_GATEWAY, the Mac app's Resources/p2p/ (next to Resources/server/),
    a source checkout's server-rs build, or PATH."""
    cands = [os.environ.get("NIMBUS_P2P_GATEWAY", "")]
    here = Path(__file__).resolve().parent
    exe = "nimbus-p2p-gateway" + (".exe" if os.name == "nt" else "")
    cands += [str(here.parent / "p2p" / exe), str(here / exe),
              str(here.parent / "server-rs" / "target" / "release" / exe),
              str(here.parent / "server-rs" / "target" / "debug" / exe), shutil.which(exe) or ""]
    for c in cands:
        if c and os.path.isfile(c) and os.access(c, os.X_OK):
            return c
    return ""


def _status_file():
    return Path(_ctx.get("data_dir") or ".") / "p2p-status.json"


def _read_status():
    try:
        d = json.loads(_status_file().read_text())
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _gw_running():
    p = _gw["proc"]
    return p is not None and p.poll() is None


def p2p_tick():
    """Start / stop the gateway so it matches the settings: on once an owner account exists (and the helper exists)."""
    if not _ctx.get("handler_cls"):
        return
    s = p2p_settings()
    binp = gateway_bin()
    want = s["enabled"] and auth_enforced() and bool(binp) and not os.environ.get("NIMBUS_READONLY")
    with _gw_lock:
        if not want:
            if _gw["proc"] is not None:
                p2p_stop()
            return
        if _gw_running():
            return
        if _gw["proc"] is not None:          # it quit by itself: note why, retry with a growing pause
            st = _read_status()
            _gw["error"] = st.get("error") or "The direct-connection helper stopped (exit code %s)." % _gw["proc"].returncode
            _gw["proc"] = None
            _gw["fails"] += 1
        if _gw["fails"] and time.time() - _gw["started"] < min(300, 15 * _gw["fails"]):
            return
        if _gw["srv"] is None:
            srv = _make_p2p_server()
            threading.Thread(target=srv.serve_forever, daemon=True, name="remote-p2p").start()
            _gw["srv"], _gw["port"] = srv, srv.server_address[1]
        args = [binp, "--data", str(_ctx.get("data_dir") or "."), "--port", str(_gw["port"]),
                "--status", str(_status_file()), "--parent", str(os.getpid()), "--exit-on-stdin-eof"]
        for r in s["relays"]:
            args += ["--relay", r]
        try:
            _status_file().unlink()
        except OSError:
            pass
        try:
            log = open(str(Path(_ctx.get("data_dir") or ".") / "p2p-gateway.log"), "ab")
            # we keep its stdin open: when this server stops (or crashes) the pipe closes and the helper quits too
            _gw["proc"] = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=log, stderr=log, close_fds=True)
            log.close()
            _gw["args"], _gw["started"] = args, time.time()
            _gw["error"] = ""
        except OSError as e:
            _gw["error"] = "Couldn't start the direct-connection helper: %s" % e
            _gw["started"] = time.time()
            _gw["fails"] += 1


def p2p_stop():
    with _gw_lock:
        p, _gw["proc"] = _gw["proc"], None
    if p is not None and p.poll() is None:
        try:
            p.terminate()
            p.wait(5)
        except Exception:
            try:
                p.kill()
            except Exception:
                pass
    try:
        _status_file().unlink()
    except OSError:
        pass


def p2p_info():
    """What paired devices need to connect from anywhere: {id, relays, alpn}, or None while it isn't running.
    Published in /api/auth/state, so devices paired before this existed learn it on their next visit."""
    if not _gw_running():
        if p2p_settings()["enabled"] and auth_enforced() and gateway_bin():
            _kick.set()                       # e.g. the owner account was just created: start it now
        return None
    st = _read_status()
    if not st.get("id") or abs(time.time() - float(st.get("t") or 0)) > 15:
        return None
    return {"id": st["id"], "relays": [r for r in st.get("relays") or [] if isinstance(r, str)], "alpn": P2P_ALPN}


def p2p_node_id():
    i = p2p_info()
    return i["id"] if i else ""


def p2p_status():
    """For the owner's Remote access card (same shape as the Rust server's /api/p2p/status)."""
    s = p2p_settings()
    info = p2p_info()
    out = {"enabled": s["enabled"], "running": bool(info), "customRelays": s["relays"], "available": bool(gateway_bin()),
           "clients": [], "error": "" if info else _gw["error"]}
    if not out["available"] and s["enabled"]:
        out["error"] = "This copy of Nimbus doesn't include the direct-connection helper (nimbus-p2p-gateway)."
    elif s["enabled"] and not auth_enforced():
        out["error"] = "Turns on by itself once the owner account exists."
    if info:
        out["id"], out["relays"] = info["id"], info["relays"]
        st = _read_status()
        for c in st.get("clients") or []:
            if isinstance(c, dict) and isinstance(c.get("id"), str):
                out["clients"].append({"id": c["id"], "since": c.get("since"), "path": c.get("path") or "connecting",
                                       "rttMs": c.get("rttMs")})
    return out
