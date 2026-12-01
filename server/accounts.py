"""Nimbus accounts: the server IS the account system (no central service).

Users (scrypt passwords), per-device tokens, roles, invites, 6-digit + QR device pairing, and the request gate.
Python 3.9, standard library only. server.py calls init() once and gate() at the top of every request.

Until an owner account exists ("setup" is false) nothing is gated: the server behaves exactly as it did
before accounts. Once an owner exists, every request needs a signed-in device, except requests from this
computer itself (loopback peer + loopback Host), which act as the owner unless `requireLocalSignIn` is on.
"""
import hashlib
import hmac
import json
import os
import re
import secrets
import socket
import threading
import time
import urllib.parse
from pathlib import Path

ROLES = ("owner", "coowner", "admin", "member")   # highest rank first
_RANK = {"owner": 3, "coowner": 2, "admin": 1, "member": 0}
PERMS = ("canAddToServer", "canDeleteFromServer", "canManageUsers")
MAX_PROFILES_PER_ACCOUNT = 10
TOKEN_COOKIE = "nimbus_token"
MAX_USERS = 50
MAX_DEVICES_PER_USER = 30
PAIR_TTL = 300            # seconds a pairing code lives
PAIR_TRIES = 5            # wrong claims (server-wide) before a live code dies
INVITE_TTL = 7 * 86400
FAIL_LIMIT = 5            # failed logins...
FAIL_WINDOW = 300         # ...per 5 minutes, per IP and per username
_SCRYPT = {"n": 2 ** 14, "r": 8, "p": 1, "dklen": 32}
_LOOPBACK_HOST = re.compile(r"(?:localhost|127\.0\.0\.1|\[::1\])(?::\d+)?", re.I)
_LOOPBACK_PEERS = ("127.0.0.1", "::1", "::ffff:127.0.0.1")

_lock = threading.RLock()
_deps = {}
_file = None              # DATA/accounts.json
_cache = None             # parsed accounts.json
_fails = {}               # ("ip"|"user"|"pair", key) -> [timestamps of failures]
_pairs = {}               # code -> {"user": id, "expires": t, "tries": n}
_broken = False           # accounts.json exists but can't be read: other devices are refused until it's fixed


class AuthError(Exception):
    def __init__(self, code, msg, retry=None):
        super().__init__(msg)
        self.code, self.msg, self.retry = code, msg, retry


class Auth(object):
    """Who is making this request. active = accounts are set up; local = this computer acting as the owner."""
    __slots__ = ("active", "local", "user", "device", "loopback")

    def __init__(self, active=False, local=False, user=None, device=None, loopback=False):
        self.active, self.local, self.user, self.device, self.loopback = active, local, user, device, loopback

    @property
    def uid(self):
        return self.user["id"] if self.user else None

    @property
    def role(self):
        return self.user["role"] if self.user else None

    @property
    def admin(self):   # may add to / edit the library
        return has_perm(self.user, "canAddToServer")


# ---------------------------------------------------------------- storage
def init(data_dir, **deps):
    """deps: brand, version, port (callable), load_profiles, save_profiles, profile_lock, drop_profile(pid)."""
    global _file, _cache
    with _lock:
        _file = Path(data_dir) / "accounts.json"
        _cache = None
        _deps.clear()
        _deps.update(deps)
        _fails.clear()
        _pairs.clear()


def _blank():
    return {"v": 1, "server": {}, "settings": {"requireLocalSignIn": False}, "users": [], "devices": [], "invites": []}


def _read(path):
    d = json.loads(path.read_text("utf-8"))
    if not isinstance(d, dict) or not isinstance(d.get("users"), list):
        raise ValueError("not an accounts file")
    return d


def _load():
    global _cache, _broken
    if _cache is None:
        d = None
        _broken = False
        if _file is not None and _file.exists():
            try:
                d = _read(_file)
            except Exception:
                bak = _file.with_name(_file.name + ".bak")
                try:
                    d = _read(bak)   # the copy kept from the previous save
                except Exception:
                    d = None
                    _broken = True   # never fall open: a damaged file must not silently turn sign-in off
        if not isinstance(d, dict):
            d = _blank()
        for k, v in _blank().items():
            if not isinstance(d.get(k), type(v)):
                d[k] = v
        _cache = d
    return _cache


def reload():
    """After a backup was restored: read accounts.json again and give profiles nobody owns to the owner."""
    global _cache
    with _lock:
        _cache = None
        d = _load()
        owner = next((u for u in d["users"] if u.get("role") == "owner" and u.get("pw")), None)
    sec = _security()
    if sec is not None and hasattr(sec, "reload"):
        try:
            sec.reload()
        except Exception:
            pass
    if owner:
        _adopt_profiles(owner["id"])


def _save():
    global _broken
    if _file is None:
        return
    _file.parent.mkdir(parents=True, exist_ok=True)
    try:
        if _broken and _file.exists():   # keep the unreadable file for a human to look at
            os.replace(str(_file), str(_file.with_name(_file.name + ".damaged")))
        elif _file.exists():
            bak = _file.with_name(_file.name + ".bak")
            fd = os.open(str(bak), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "wb") as fh:
                fh.write(_file.read_bytes())
    except OSError:
        pass
    _broken = False
    tmp = _file.with_name(_file.name + ".tmp")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(_cache, fh, separators=(",", ":"))
    os.replace(str(tmp), str(_file))
    try:
        os.chmod(str(_file), 0o600)
    except OSError:
        pass


def server_info():
    with _lock:
        d = _load()
        s = d["server"]
        if not s.get("id"):
            s["id"] = secrets.token_hex(8)
            s.setdefault("name", "")
            _save()
        name = s.get("name") or _default_server_name()
        info = {"id": s["id"], "name": name, "version": _deps.get("version")}
    fp = _fingerprint()
    if fp:
        info["fingerprint"] = fp
    urls = _candidates()
    if urls:
        info["urls"] = urls
    return info


def _default_server_name():
    try:
        host = socket.gethostname().split(".")[0]
    except Exception:
        host = ""
    return (host or str(_deps.get("brand") or "Nimbus"))[:40]


def _remote():
    try:
        import remote   # optional module (TLS / port forwarding), owned by another part of the server
        return remote
    except Exception:
        return None


_tl = threading.local()    # .h = the request being answered on this thread (for the security hooks)


def _security():
    try:
        import security   # optional module: two-factor sign-in, new-device notices, where sessions connect from
        return security
    except Exception:
        return None


def _sec(name, *args):
    """Best-effort call into security.py; a problem there never breaks sign-in bookkeeping."""
    fn = getattr(_security(), name, None)
    if callable(fn):
        try:
            return fn(*args)
        except AuthError:
            raise
        except Exception:
            pass
    return None


def _candidates():
    """Ordered addresses apps should try (home network, direct, Tailscale): remote.candidates()."""
    r = _remote()
    fn = getattr(r, "candidates", None) if r else None
    if callable(fn):
        try:
            return [{"kind": str(u["kind"]), "url": str(u["url"]), "tls": bool(u.get("tls"))}
                    for u in fn(getattr(_tl, "h", None)) if re.match(r"https?://", str(u.get("url", "")))]
        except Exception:
            pass
    return []


def _fingerprint():
    r = _remote()
    for name in ("fingerprint", "tls_fingerprint"):
        fn = getattr(r, name, None) if r else None
        if callable(fn):
            try:
                fp = fn()
                if isinstance(fp, str) and re.fullmatch(r"[0-9a-fA-F:]{32,128}", fp):
                    return fp.replace(":", "").lower()
            except Exception:
                pass
    return ""


def is_setup():
    with _lock:
        return any(u.get("role") == "owner" and u.get("pw") for u in _load()["users"])


def settings():
    with _lock:
        return dict(_load()["settings"])


# ---------------------------------------------------------------- small helpers
def _clean_name(name, limit=32):
    name = re.sub(r"[\x00-\x1f\x7f<>]", "", str(name if name is not None else "")).strip()
    return re.sub(r"\s+", " ", name)[:limit]


def _check_password(pw):
    if not isinstance(pw, str) or len(pw) < 8:
        raise AuthError(400, "Use a password of at least 8 characters.")
    if len(pw) > 256:
        raise AuthError(400, "That password is too long.")


_HAS_SCRYPT = hasattr(hashlib, "scrypt")   # macOS's system Python is built on LibreSSL, which has no scrypt
_PBKDF2_ITERS = 600000


def _hash_pw(pw, salt=None):
    salt = salt or secrets.token_bytes(16)
    if _HAS_SCRYPT:
        h = hashlib.scrypt(pw.encode("utf-8"), salt=salt, **_SCRYPT)
        return {"alg": "scrypt", "n": _SCRYPT["n"], "r": _SCRYPT["r"], "p": _SCRYPT["p"], "salt": salt.hex(), "hash": h.hex()}
    h = hashlib.pbkdf2_hmac("sha256", pw.encode("utf-8"), salt, _PBKDF2_ITERS, dklen=32)
    return {"alg": "pbkdf2-sha256", "iter": _PBKDF2_ITERS, "salt": salt.hex(), "hash": h.hex()}


def _burn():
    # spend the same time as a real check so a missing user can't be told apart by timing
    if _HAS_SCRYPT:
        hashlib.scrypt(b"x", salt=b"0" * 16, **_SCRYPT)
    else:
        hashlib.pbkdf2_hmac("sha256", b"x", b"0" * 16, _PBKDF2_ITERS, dklen=32)


def _verify_pw(pw, rec):
    try:
        alg = rec.get("alg") if rec else None
        if not isinstance(pw, str) or alg not in ("scrypt", "pbkdf2-sha256"):
            _burn()
            return False
        raw = pw.encode("utf-8")[:1024]
        if alg == "pbkdf2-sha256":
            iters = int(rec["iter"])
            if not 10000 <= iters <= 5000000:
                return False
            h = hashlib.pbkdf2_hmac("sha256", raw, bytes.fromhex(rec["salt"]), iters, dklen=len(rec["hash"]) // 2)
        else:
            if not _HAS_SCRYPT:
                return False
            h = hashlib.scrypt(raw, salt=bytes.fromhex(rec["salt"]), n=int(rec["n"]), r=int(rec["r"]),
                               p=int(rec["p"]), dklen=len(rec["hash"]) // 2)
        return hmac.compare_digest(h.hex(), rec["hash"])
    except Exception:
        return False


def _token_hash(token):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def rank(user):
    """3 owner, 2 co-owner, 1 admin, 0 member, -1 nobody. A user may only change users of strictly lower rank."""
    return _RANK.get(user.get("role"), 0) if user else -1


def perms(user):
    """Effective permissions: defaults from the role, then per-user switches set by an owner / co-owner."""
    if not user:
        return {k: False for k in PERMS}
    r = rank(user)
    out = {"canAddToServer": r >= 1, "canDeleteFromServer": r >= 2, "canManageUsers": r >= 2}
    if r < 3:   # the owner always has everything
        for k, v in (user.get("perms") or {}).items():
            if k in out and isinstance(v, bool):
                out[k] = v
        if r < 2:
            out["canManageUsers"] = False   # managing people is for the owner and co-owners only
    return out


def has_perm(user, perm):
    return bool(perms(user).get(perm))


def current_user(h):
    """The signed-in user record for this request (the owner for this computer itself), or None.
    None also when accounts aren't set up - check accounts_active(h) to tell the two apart."""
    a = getattr(h, "auth", None)
    return a.user if a is not None else None


def accounts_active(h=None):
    a = getattr(h, "auth", None) if h is not None else None
    return a.active if a is not None else is_setup()


def get_user(uid):
    with _lock:
        return _find_user(_load(), uid=uid)


def list_users():
    with _lock:
        return [dict(u) for u in _load()["users"]]


def profile_user(pid):
    """The user record that owns profile pid, or None."""
    load = _deps.get("load_profiles")
    if not load:
        return None
    owner = next((p.get("owner") for p in load() if p.get("id") == pid), None)
    return get_user(owner) if owner else None


# Which profiles a request may use. handoff.py replaces the default ("the caller's own") so a device can be limited
# to a list, or given a profile that belongs to another account.
_profile_access = [None]


def set_profile_access(fn):
    _profile_access[0] = fn


def may_use_profile(a, pid):
    fn = _profile_access[0]
    if fn is not None:
        try:
            return bool(fn(a, pid))
        except Exception:
            return False
    return owns_profile(a.uid, pid)


def list_devices():
    with _lock:
        return [dict(x) for x in _load()["devices"]]


def request_profile(h):
    """Profile id named by this request's ?p= (already checked to belong to the caller), or ''."""
    q = urllib.parse.urlparse(h.path).query
    return (urllib.parse.parse_qs(q).get("p") or [""])[0] if q else ""


# Hook points for features built on accounts (parental controls, activity, requests):
#   add_request_check(fn): fn(handler, url, path) runs after sign-in is settled, before the endpoint. Return None to
#       let the request through, or (status, message) to refuse it (e.g. a stream a restricted profile may not watch).
#   add_json_filter(fn): fn(handler, path, obj) -> obj runs on every JSON response; return the object (changed or not).
#       Use it to drop titles a user / profile may not see from catalogue, library, search, recs and details replies.
_request_checks = []
_json_filters = []


def add_request_check(fn):
    if fn not in _request_checks:
        _request_checks.append(fn)


def add_json_filter(fn):
    if fn not in _json_filters:
        _json_filters.append(fn)


def filter_json(h, obj):
    if not _json_filters:
        return obj
    path = urllib.parse.unquote(urllib.parse.urlparse(h.path).path)
    for fn in list(_json_filters):
        try:
            obj = fn(h, path, obj)
        except Exception:
            pass
    return obj


def _public_user(u):
    return {"id": u["id"], "name": u["name"], "role": u["role"], "rank": rank(u), "perms": perms(u)}


def _find_user(d, uid=None, name=None):
    for u in d["users"]:
        if uid is not None and u["id"] == uid:
            return u
        if name is not None and u["name"].casefold() == name.casefold():
            return u
    return None


def _new_id(prefix, taken):
    while True:
        i = prefix + secrets.token_hex(5)
        if i not in taken:
            return i


def _platform(p):
    p = re.sub(r"[^a-z0-9_-]", "", str(p or "").lower())[:20]
    return p or "unknown"


def _new_device(d, user, name, platform):
    """Create a device for user and return (token, device record). Oldest devices fall off past the cap."""
    token = secrets.token_urlsafe(32)
    now = int(time.time())
    dev = {"id": _new_id("d", {x["id"] for x in d["devices"]}), "userId": user["id"],
           "name": _clean_name(name, 40) or "Device", "platform": _platform(platform),
           "created": now, "lastSeen": now, "tokenHash": _token_hash(token)}
    mine = sorted((x for x in d["devices"] if x["userId"] == user["id"]), key=lambda x: x.get("lastSeen", 0))
    while len(mine) >= MAX_DEVICES_PER_USER:
        d["devices"].remove(mine.pop(0))
    d["devices"].append(dev)
    _sec("on_new_device", getattr(_tl, "h", None), user, dev)
    return token, dev


def _public_device(dev, current=None):
    out = {"id": dev["id"], "name": dev["name"], "platform": dev["platform"], "created": dev.get("created"),
           "lastSeen": dev.get("lastSeen"), "current": bool(current and current["id"] == dev["id"])}
    out.update(_sec("device_extra", dev) or {})   # lastIp + via (lan | tailscale | internet | local)
    return out


# ---------------------------------------------------------------- rate limiting
def _limited(kind, key, limit=FAIL_LIMIT, window=FAIL_WINDOW):
    """Seconds until this key may try again (0 = allowed)."""
    now = time.time()
    with _lock:
        ts = [t for t in _fails.get((kind, key), []) if now - t < window]
        if ts:
            _fails[(kind, key)] = ts
        else:
            _fails.pop((kind, key), None)
        if len(ts) >= limit:
            return max(1, int(window - (now - ts[0])) + 1)
    return 0


def _fail(kind, key):
    with _lock:
        _fails.setdefault((kind, key), []).append(time.time())
        if len(_fails) > 5000:   # never let a flood of made-up names grow this without bound
            now = time.time()
            for k in [k for k, v in _fails.items() if not v or now - v[-1] > FAIL_WINDOW]:
                _fails.pop(k, None)


def _clear(kind, key):
    with _lock:
        _fails.pop((kind, key), None)


def _guard(ip, name=None):
    wait = max(_limited("ip", ip), _limited("user", name.casefold()) if name else 0)
    if wait:
        raise AuthError(429, "Too many attempts. Try again in a few minutes.", retry=wait)


# ---------------------------------------------------------------- identity
def _request_token(h, url):
    a = h.headers.get("Authorization") or ""
    if a[:7].lower() == "bearer " and a[7:].strip():
        return a[7:].strip()
    for part in (h.headers.get("Cookie") or "").split(";"):
        k, _, v = part.strip().partition("=")
        if k == TOKEN_COOKIE and v:
            return v
    if h.command in ("GET", "HEAD") and url.query:   # players (mpv) can't always send headers
        t = urllib.parse.parse_qs(url.query).get("t")
        if t and t[0]:
            return t[0]
    return ""


def is_loopback(h):
    """This computer itself: loopback peer, loopback Host, not relayed, and not a cross-site browser request."""
    if h.headers.get("Tailscale-Funnel-Request") or h.headers.get("X-Forwarded-For") or h.headers.get("Forwarded"):
        return False
    if h.client_address[0] not in _LOOPBACK_PEERS:
        return False
    host = h.headers.get("Host", "")
    if not _LOOPBACK_HOST.fullmatch(host):
        return False
    origin = h.headers.get("Origin")
    return not origin or origin.lower() in ("http://" + host.lower(), "https://" + host.lower())


def identify(h, url=None):
    """Work out who is calling. Never raises."""
    url = url or urllib.parse.urlparse(h.path)
    loop = is_loopback(h)
    with _lock:
        d = _load()
        active = any(u.get("role") == "owner" and u.get("pw") for u in d["users"])
        if not active:
            return Auth(active=False, local=loop, loopback=loop)
        token = _request_token(h, url)
        if token and len(token) <= 200:
            th = _token_hash(token)
            for dev in d["devices"]:
                if hmac.compare_digest(dev["tokenHash"], th):
                    user = _find_user(d, uid=dev["userId"])
                    if user and user.get("pw"):
                        now = int(time.time())
                        if now - dev.get("lastSeen", 0) > 600:   # keep "last seen" fresh without a write per request
                            dev["lastSeen"] = now
                            try:
                                _save()
                            except Exception:
                                pass
                        _sec("on_seen", h, dev)
                        return Auth(active=True, local=False, user=user, device=dev, loopback=loop)
                    break
        if loop and not d["settings"].get("requireLocalSignIn"):
            owner = next(u for u in d["users"] if u.get("role") == "owner" and u.get("pw"))
            return Auth(active=True, local=True, user=owner, loopback=True)
        return Auth(active=True, local=False, loopback=loop)


def can_manage(h, legacy):
    """Library/settings management. Before setup: the old host-only rule. After: this computer (acting as the owner)
    or a signed-in user with canAddToServer (owner, co-owner, admin by default)."""
    a = getattr(h, "auth", None)
    if a is None or not a.active:
        return legacy
    return a.admin


def can_admin(h, legacy):
    """Server settings (API keys, folders, remote access, backups, encoding, Prowlarr connection).
    Before setup: the old host-only rule. After: this computer (the owner), or a signed-in owner / co-owner."""
    a = getattr(h, "auth", None)
    if a is None or not a.active:
        return legacy
    return rank(a.user) >= 2


def can_delete(h, legacy):
    """Deleting from the library. Before setup: the old host-only rule. After: canDeleteFromServer."""
    a = getattr(h, "auth", None)
    if a is None or not a.active:
        return legacy
    return has_perm(a.user, "canDeleteFromServer")


def can_use_prowlarr(h, legacy):
    """Prowlarr search / grab. Before setup: this computer only. After: also any signed-in user with canAddToServer."""
    a = getattr(h, "auth", None)
    if a is None or not a.active:
        return legacy
    if not a.admin:
        return False
    if a.local or a.loopback:
        return legacy
    origin = h.headers.get("Origin")   # a signed-in device elsewhere: same-site browser requests or native apps only
    host = h.headers.get("Host", "").lower()
    return not origin or origin.lower() in ("http://" + host, "https://" + host)


def profile_owner(h):
    """User id that owns the profiles this request may see, or None when accounts are off (no scoping)."""
    a = getattr(h, "auth", None)
    return a.uid if a is not None and a.active else None


# ---------------------------------------------------------------- responses
def _send(h, obj, code=200, headers=()):
    body = json.dumps(obj, separators=(",", ":")).encode("utf-8")
    h.send_response(code)
    h.send_header("Content-Type", "application/json; charset=utf-8")
    h.send_header("Content-Length", str(len(body)))
    h.send_header("Cache-Control", "no-store")
    secure = False
    try:
        r = _remote()
        secure = bool(r is not None and r.is_tls(h))
    except Exception:
        pass
    for k, v in headers:
        if secure and k == "Set-Cookie" and "Secure" not in v:   # over https the cookie never travels in the clear
            v += "; Secure"
        h.send_header(k, v)
    h.end_headers()
    if h.command != "HEAD":
        h.wfile.write(body)


def _cookie(token, clear=False):
    if clear:
        return ("Set-Cookie", TOKEN_COOKIE + "=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0")
    return ("Set-Cookie", "%s=%s; Path=/; HttpOnly; SameSite=Lax; Max-Age=%d" % (TOKEN_COOKIE, token, 400 * 86400))


def _body(h, limit=4096):
    try:
        n = int(h.headers.get("Content-Length") or 0)
    except ValueError:
        n = -1
    if n < 0 or n > limit:
        h.close_connection = True
        raise AuthError(400, "Request too large.")
    if n == 0:
        return {}
    try:
        b = json.loads(h.rfile.read(n).decode("utf-8"))
    except Exception:
        raise AuthError(400, "Expected JSON.")
    if not isinstance(b, dict):
        raise AuthError(400, "Expected a JSON object.")
    return b


def _drain(h):
    """Read an unread request body so the keep-alive connection stays usable after an early refusal."""
    try:
        n = int(h.headers.get("Content-Length") or 0)
    except ValueError:
        n = 0
    if n > 65536 or n < 0:
        h.close_connection = True
    elif n:
        try:
            h.rfile.read(n)
        except Exception:
            h.close_connection = True


# ---------------------------------------------------------------- the gate
_OPEN_API = ("/api/status", "/api/ping")


def _exempt(path, method):
    if path.startswith("/api/"):
        return method in ("GET", "HEAD") and path in _OPEN_API
    # the web app itself (HTML/JS/CSS/fonts/icons) is public; the library (/media, /subs) is not
    return not (path.startswith("/media/") or path.startswith("/subs/"))


def gate(h):
    """Call first in every do_*(). Returns True when the request has been fully answered here."""
    if getattr(h, "link_ok", False):   # a linked server's signed request for a shared file (linked.py checked it)
        h.auth = Auth()
        return False
    url = urllib.parse.urlparse(h.path)
    path = urllib.parse.unquote(url.path)
    _tl.h = h
    try:
        h.auth = identify(h, url)
    except Exception:
        h.auth = Auth()
    a = h.auth
    try:
        sec = _security()
        if sec is not None and sec.handles(path):   # two-factor + sign-in notices (security.py)
            sec.route(h, a, url, path)
            return True
        if path.startswith("/api/auth/") or path.startswith("/api/pair/") or path == "/api/users" or \
                path.startswith("/api/users/") or path == "/api/devices" or path.startswith("/api/devices/"):
            _route(h, a, url, path)
            return True
        if _broken and not a.loopback and not _exempt(path, h.command):
            _drain(h)
            _send(h, {"error": "This server's accounts file is damaged. Open " + str(_deps.get("brand") or "Nimbus")
                      + " on the computer that runs it to set accounts up again."}, 503)
            return True
        if not a.active or _exempt(path, h.command):
            return False
        if not a.user:
            _drain(h)
            _send(h, {"error": "Sign in to use this " + str(_deps.get("brand") or "Nimbus") + " server.", "auth": "required"},
                  401, [("WWW-Authenticate", 'Bearer realm="nimbus"')])
            return True
        if url.query:   # a profile id in the query must be one of this user's profiles
            pids = urllib.parse.parse_qs(url.query, keep_blank_values=True).get("p") or []
            if any(not may_use_profile(a, pid) for pid in pids):
                _drain(h)
                _send(h, {"error": "Unknown profile"}, 403)
                return True
        for fn in list(_request_checks):
            no = fn(h, url, path)
            if no:
                _drain(h)
                _send(h, {"error": str(no[1])}, int(no[0]))
                return True
        return False
    except AuthError as e:
        hd = [("Retry-After", str(e.retry))] if e.retry else []
        out = {"error": e.msg}
        if e.retry:
            out["retryAfter"] = e.retry
        out.update(getattr(e, "extra", None) or {})   # e.g. twoFactor: "required"
        try:
            _send(h, out, e.code, hd)
        except (BrokenPipeError, ConnectionResetError):
            pass
        return True
    except (BrokenPipeError, ConnectionResetError):
        return True
    except Exception as e:   # never let an accounts bug take the request down with a stack trace
        try:
            try:
                import diag
                ref = diag.log_exception("accounts %s" % getattr(h, "path", ""), e)
                body = {"error": diag.friendly(e), "details": "Accounts error: %s: %s" % (type(e).__name__, e), "ref": ref}
            except Exception:
                body = {"error": "Accounts error: " + str(e)}
            _send(h, body, 500)
        except Exception:
            pass
        return True


# ---------------------------------------------------------------- profiles <-> users
def owns_profile(uid, pid):
    load = _deps.get("load_profiles")
    if not load:
        return True
    return any(p.get("id") == pid and p.get("owner") == uid for p in load())


def _adopt_profiles(uid):
    """First-time setup: every existing profile (and so its state file) becomes the owner's."""
    load, save, lock = _deps.get("load_profiles"), _deps.get("save_profiles"), _deps.get("profile_lock")
    if not load or not save:
        return
    with (lock or _lock):
        profiles = load()
        changed = False
        with _lock:
            known = {u["id"] for u in _load()["users"]}
        for p in profiles:
            if p.get("owner") not in known:   # no owner yet, or one left behind by a lost accounts file
                p["owner"] = uid
                changed = True
        if changed:
            save(profiles)


def _move_profiles(src, dst):
    load, save, lock = _deps.get("load_profiles"), _deps.get("save_profiles"), _deps.get("profile_lock")
    if not load or not save:
        return
    with (lock or _lock):
        profiles = load()
        for p in profiles:
            if p.get("owner") == src:
                if dst:
                    p["owner"] = dst
                else:
                    p.pop("owner", None)
        save(profiles)


def _drop_profiles(uid):
    load, drop = _deps.get("load_profiles"), _deps.get("drop_profile")
    if not load or not drop:
        return
    for p in [p for p in load() if p.get("owner") == uid]:
        try:
            drop(p["id"])
        except Exception:
            pass


# ---------------------------------------------------------------- pairing
def _base_urls(h):
    """Addresses another device can try, best guess first."""
    r = _remote()
    for name in ("urls", "base_urls"):
        fn = getattr(r, name, None) if r else None
        if callable(fn):
            try:
                got = [u for u in fn() if isinstance(u, str) and re.match(r"https?://", u)]
                if got:
                    return got[:6]
            except Exception:
                pass
    port = None
    try:
        port = int(_deps["port"]()) if callable(_deps.get("port")) else None
    except Exception:
        port = None
    host = h.headers.get("Host", "")
    if port is None:
        m = re.search(r":(\d+)$", host)
        port = int(m.group(1)) if m else 80
    out = []
    if host and not _LOOPBACK_HOST.fullmatch(host):
        out.append("http://" + host)
    for ip in _lan_ips():
        u = "http://%s:%d" % (ip, port)
        if u not in out:
            out.append(u)
    return out[:6]


def _lan_ips():
    ips = []
    for target in ("10.255.255.255", "192.168.255.255", "100.100.100.100"):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect((target, 1))   # no packet is sent; this only asks the OS which address it would use
            ip = s.getsockname()[0]
            if ip and not ip.startswith("127.") and ip not in ips:
                ips.append(ip)
        except Exception:
            pass
        finally:
            s.close()
    return ips


_QR_MAX_BYTES = 331   # what the largest QR code made below can hold (version 13, level M, byte mode)


def _pair_link(h, code, urls=None):
    """The link inside the pairing QR. Addresses come best first, so when the link would be too long for a QR code
    the least useful ones are left out (it always keeps at least one)."""
    info = server_info()
    urls = list(_base_urls(h) if urls is None else urls)
    while True:
        q = urllib.parse.urlencode({"u": ",".join(urls), "c": code, "s": info["id"], "f": info.get("fingerprint", "")},
                                   safe=":/,")
        link = "nimbus://pair?" + q
        if len(link) <= _QR_MAX_BYTES or len(urls) <= 1:
            return link
        urls.pop()


def _pair_start(h, a):
    now = time.time()
    with _lock:
        for c in [c for c, p in _pairs.items() if p["expires"] < now or p["user"] == a.uid]:
            _pairs.pop(c, None)   # one live code per user
        while True:
            code = "%06d" % secrets.randbelow(1000000)
            if code not in _pairs:
                break
        _pairs[code] = {"user": a.uid, "expires": now + PAIR_TTL, "tries": 0}
    return {"code": code[:3] + " " + code[3:], "qr": _pair_link(h, code), "expires": int(now + PAIR_TTL),
            "qrSvg": "/api/pair/qr.svg?code=" + code}


def _pair_claim(h, body):
    ip = h.client_address[0]
    wait = _limited("pair", ip)
    if wait:
        raise AuthError(429, "Too many wrong codes. Try again in a few minutes.", retry=wait)
    code = re.sub(r"\D", "", str(body.get("code", "")))
    now = time.time()
    with _lock:
        for c in [c for c, p in _pairs.items() if p["expires"] < now]:
            _pairs.pop(c, None)
        p = _pairs.pop(code, None) if len(code) == 6 else None
        if not p:
            for c in list(_pairs):   # a wrong guess counts against every live code, so guessing can't pay off
                _pairs[c]["tries"] += 1
                if _pairs[c]["tries"] >= PAIR_TRIES:
                    _pairs.pop(c, None)
            _fail("pair", ip)
            raise AuthError(403, "That code isn't valid any more. Ask for a new one.")
        d = _load()
        user = _find_user(d, uid=p["user"])
        if not user or not user.get("pw"):
            raise AuthError(403, "That code isn't valid any more. Ask for a new one.")
        token, dev = _new_device(d, user, body.get("deviceName"), body.get("platform"))
        _save()
    return token, {"token": token, "user": _public_user(user), "device": _public_device(dev, dev), "server": server_info()}


# ---------------------------------------------------------------- routes
def _need_user(a):
    if not a.active:
        raise AuthError(409, "Set up an account on the computer running this server first.")
    if not a.user:
        raise AuthError(401, "Sign in first.")


def _need_manager(a):
    _need_user(a)
    if not has_perm(a.user, "canManageUsers"):
        raise AuthError(403, "Only the server's owner or a co-owner can do that.")


def _lower(a, user):
    if rank(user) >= rank(a.user):
        raise AuthError(403, "You can only change people below your own role.")


def _state(h, a):
    out = {"setup": a.active, "damaged": bool(_broken), "signedIn": bool(a.user), "local": bool(a.local or (not a.active and a.loopback)),
           "server": server_info(), "requireLocalSignIn": bool(settings().get("requireLocalSignIn"))}
    if a.user:
        out["user"] = _public_user(a.user)
    if a.device:
        out["device"] = _public_device(a.device, a.device)
    return out


def _route(h, a, url, path):
    m = h.command
    if m == "HEAD":
        m = "GET"
    ip = h.client_address[0]

    # ---- state / setup / login / logout
    if path == "/api/auth/state" and m == "GET":
        return _send(h, _state(h, a))

    if path == "/api/auth/setup" and m == "POST":
        body = _body(h)
        if a.active:
            raise AuthError(409, "This server already has an owner. Sign in instead.")
        if not a.loopback:
            raise AuthError(403, "Set this server up on the computer that runs it.")
        name = _clean_name(body.get("name"))
        if not name:
            raise AuthError(400, "Choose a name for your account.")
        _check_password(body.get("password"))
        with _lock:
            d = _load()
            if any(u.get("role") == "owner" and u.get("pw") for u in d["users"]):
                raise AuthError(409, "This server already has an owner. Sign in instead.")
            user = {"id": _new_id("u", {u["id"] for u in d["users"]}), "name": name, "role": "owner",
                    "created": int(time.time()), "pw": _hash_pw(body["password"])}
            d["users"] = [user]
            d["devices"], d["invites"] = [], []
            if not d["server"].get("id"):
                d["server"]["id"] = secrets.token_hex(8)
            sname = _clean_name(body.get("serverName"), 40)
            if sname:
                d["server"]["name"] = sname
            token, dev = _new_device(d, user, body.get("deviceName") or "This computer", body.get("platform") or "server")
            _save()
        _adopt_profiles(user["id"])
        return _send(h, {"user": _public_user(user), "token": token, "device": _public_device(dev, dev), "server": server_info()},
                     200, [_cookie(token)])

    if path == "/api/auth/login" and m == "POST":
        body = _body(h)
        if not a.active:
            raise AuthError(409, "This server has no accounts yet. Set it up on the computer that runs it.")
        name = _clean_name(body.get("name"))
        _guard(ip, name or None)
        with _lock:
            d = _load()
            user = _find_user(d, name=name) if name else None
            rec = user.get("pw") if user else None
        ok = _verify_pw(body.get("password"), rec)   # scrypt runs outside the lock
        if not ok or not user:
            _fail("ip", ip)
            if name:
                _fail("user", name.casefold())
            raise AuthError(401, "Wrong name or password.")
        sec = _security()
        if sec is not None:   # two-factor code, when this account (or the owner's policy) asks for one
            try:
                sec.second_factor(h, user, body)
            except AuthError:
                raise
            except Exception:
                raise AuthError(500, "Two-factor sign-in couldn't be checked. Try again.")
        _clear("user", name.casefold())
        with _lock:
            d = _load()
            user = _find_user(d, uid=user["id"])
            if not user:
                raise AuthError(401, "Wrong name or password.")
            token, dev = _new_device(d, user, body.get("deviceName"), body.get("platform"))
            _save()
        return _send(h, {"token": token, "user": _public_user(user), "device": _public_device(dev, dev), "server": server_info()},
                     200, [_cookie(token)])

    if path == "/api/auth/logout" and m == "POST":
        _body(h)
        if a.device:
            with _lock:
                d = _load()
                d["devices"] = [x for x in d["devices"] if x["id"] != a.device["id"]]
                _save()
        return _send(h, {}, 200, [_cookie("", clear=True)])

    if path == "/api/auth/password" and m == "POST":
        body = _body(h)
        _need_user(a)
        _guard(ip, a.user["name"])
        if not _verify_pw(body.get("current"), a.user.get("pw")):
            _fail("ip", ip)
            _fail("user", a.user["name"].casefold())
            raise AuthError(403, "Your current password is wrong.")
        _check_password(body.get("new"))
        with _lock:
            d = _load()
            u = _find_user(d, uid=a.uid)
            u["pw"] = _hash_pw(body["new"])
            keep = a.device["id"] if a.device else None   # every other device is signed out
            d["devices"] = [x for x in d["devices"] if x["userId"] != u["id"] or x["id"] == keep]
            _save()
        return _send(h, {"ok": True})

    if path == "/api/auth/settings" and m == "POST":
        body = _body(h)
        _need_user(a)
        if rank(a.user) < 2:
            raise AuthError(403, "Only the server's owner or a co-owner can change this.")
        with _lock:
            d = _load()
            if "requireLocalSignIn" in body:
                d["settings"]["requireLocalSignIn"] = bool(body["requireLocalSignIn"])
            if "serverName" in body:
                d["server"]["name"] = _clean_name(body.get("serverName"), 40)
            _save()
        return _send(h, {"ok": True, "requireLocalSignIn": bool(settings().get("requireLocalSignIn")), "server": server_info()})

    if path == "/api/auth/account" and m == "DELETE":
        body = _body(h)
        _need_user(a)
        _guard(ip, a.user["name"])
        if not _verify_pw(body.get("password"), a.user.get("pw")):
            _fail("ip", ip)
            _fail("user", a.user["name"].casefold())
            raise AuthError(403, "Wrong password.")
        if _clean_name(body.get("confirm")).casefold() != a.user["name"].casefold():
            raise AuthError(400, "Type your account name to confirm.")
        uid = a.uid
        reset = False
        with _lock:
            d = _load()
            others = [u for u in d["users"] if u["id"] != uid]
            if a.role == "owner":
                heir = _find_user(d, uid=str(body.get("transferTo") or "")) if body.get("transferTo") else None
                if others and (not heir or heir["id"] == uid or not heir.get("pw")):
                    raise AuthError(409, "Other people use this server. Make one of them the owner first, or remove them.")
                if heir:
                    heir["role"] = "owner"
                else:
                    reset = True   # the last account is going: the server returns to its no-accounts state
            d["users"] = others
            d["devices"] = [x for x in d["devices"] if x["userId"] != uid]
            d["invites"] = [i for i in d["invites"] if i.get("userId") != uid and (not reset)]
            _save()
        if reset:
            _move_profiles(uid, None)   # the profiles and what they watched stay on this computer
        else:
            _drop_profiles(uid)
        return _send(h, {"ok": True, "setup": not reset}, 200, [_cookie("", clear=True)])

    # ---- invites
    if path == "/api/auth/invite/accept" and m == "POST":
        body = _body(h)
        if not a.active:
            raise AuthError(409, "This server has no accounts yet.")
        wait = _limited("ip", ip)
        if wait:
            raise AuthError(429, "Too many attempts. Try again in a few minutes.", retry=wait)
        code = re.sub(r"[^A-Z0-9]", "", str(body.get("code", "")).upper())
        _check_password(body.get("password"))
        pw = _hash_pw(body["password"])
        with _lock:
            d = _load()
            now = time.time()
            d["invites"] = [i for i in d["invites"] if i["expires"] > now]
            inv = next((i for i in d["invites"] if hmac.compare_digest(i["code"], code)), None) if code else None
            user = _find_user(d, uid=inv["userId"]) if inv else None
            if not inv or not user or user.get("pw"):
                _fail("ip", ip)
                raise AuthError(403, "That invite isn't valid any more. Ask for a new one.")
            name = _clean_name(body.get("name")) or user["name"]
            other = _find_user(d, name=name)
            if other and other["id"] != user["id"]:
                raise AuthError(409, "Someone on this server already uses that name.")
            user["name"], user["pw"] = name, pw
            d["invites"].remove(inv)
            token, dev = _new_device(d, user, body.get("deviceName"), body.get("platform"))
            _save()
        return _send(h, {"token": token, "user": _public_user(user), "device": _public_device(dev, dev), "server": server_info()},
                     200, [_cookie(token)])

    # ---- users
    if path == "/api/users" and m == "GET":
        _need_manager(a)
        with _lock:
            d = _load()
            now = time.time()
            pend = {i["userId"]: i for i in d["invites"] if i["expires"] > now}
            users = []
            for u in d["users"]:
                x = _public_user(u)
                x["canEdit"] = rank(u) < rank(a.user)
                x["created"] = u.get("created")
                x["pending"] = not u.get("pw")
                x["devices"] = sum(1 for dv in d["devices"] if dv["userId"] == u["id"])
                if u["id"] in pend:
                    x["invite"] = {"code": _fmt_invite(pend[u["id"]]["code"]), "expires": int(pend[u["id"]]["expires"])}
                users.append(x)
        return _send(h, {"users": users})

    if path == "/api/users" and m == "POST":
        body = _body(h)
        _need_manager(a)
        name = _clean_name(body.get("name"))
        role = body.get("role") or "member"
        if not name:
            raise AuthError(400, "Give the person a name.")
        if role not in ("coowner", "admin", "member"):
            raise AuthError(400, "Role must be coowner, admin or member.")
        if _RANK[role] >= rank(a.user):
            raise AuthError(403, "You can only add people below your own role.")
        with _lock:
            d = _load()
            if _find_user(d, name=name):
                raise AuthError(409, "Someone on this server already uses that name.")
            if len(d["users"]) >= MAX_USERS:
                raise AuthError(400, "This server has reached its limit of %d accounts." % MAX_USERS)
            user = {"id": _new_id("u", {u["id"] for u in d["users"]}), "name": name, "role": role,
                    "created": int(time.time()), "pw": None}
            if isinstance(body.get("perms"), dict):
                user["perms"] = {k: v for k, v in body["perms"].items() if k in PERMS and isinstance(v, bool)}
            d["users"].append(user)
            inv = _new_invite(d, user)
            _save()
        out = _public_user(user)
        out["pending"] = True
        return _send(h, {"user": out, "invite": {"code": _fmt_invite(inv["code"]), "expires": int(inv["expires"])}})

    mu = re.fullmatch(r"/api/users/(u[0-9a-f]{10})(/invite)?", path)
    if mu:
        uid, sub = mu.group(1), mu.group(2)
        if m in ("POST", "PATCH", "DELETE"):
            body = _body(h)
        _need_manager(a)
        with _lock:
            d = _load()
            user = _find_user(d, uid=uid)
            if not user:
                raise AuthError(404, "Unknown user.")
            _lower(a, user)
            if sub and m == "POST":   # a fresh invite code for someone who hasn't joined yet
                if user.get("pw"):
                    raise AuthError(409, "That person has already joined.")
                inv = _new_invite(d, user)
                _save()
                return _send(h, {"invite": {"code": _fmt_invite(inv["code"]), "expires": int(inv["expires"])}})
            if not sub and m == "PATCH":
                role = body.get("role")
                if role is not None:
                    if role not in ("coowner", "admin", "member"):
                        raise AuthError(400, "Role must be coowner, admin or member.")
                    if _RANK[role] >= rank(a.user):
                        raise AuthError(403, "You can only give roles below your own.")
                    user["role"] = role
                if "perms" in body:
                    if not isinstance(body["perms"], dict) or any(k not in PERMS or not isinstance(v, bool)
                                                                 for k, v in body["perms"].items()):
                        raise AuthError(400, "Unknown permission.")
                    p = dict(user.get("perms") or {})
                    p.update(body["perms"])
                    user["perms"] = p
                _save()
                return _send(h, {"user": _public_user(user)})
            if not sub and m == "DELETE":
                d["users"].remove(user)
                d["devices"] = [x for x in d["devices"] if x["userId"] != uid]
                d["invites"] = [i for i in d["invites"] if i["userId"] != uid]
                _save()
            else:
                raise AuthError(405, "Method not allowed.")
        _drop_profiles(uid)
        return _send(h, {"ok": True})

    # ---- devices
    if path == "/api/devices" and m == "GET":
        _need_user(a)
        with _lock:
            devs = [_public_device(x, a.device) for x in _load()["devices"] if x["userId"] == a.uid]
        devs.sort(key=lambda x: (not x["current"], -(x["lastSeen"] or 0)))
        return _send(h, {"devices": devs})

    md = re.fullmatch(r"/api/devices/(d[0-9a-f]{10})", path)
    if md and m == "DELETE":
        _body(h)
        _need_user(a)
        with _lock:
            d = _load()
            dev = next((x for x in d["devices"] if x["id"] == md.group(1)), None)
            mine = bool(dev) and dev["userId"] == a.uid
            if dev and not mine:   # owner / co-owners may sign out devices of people below them
                target = _find_user(d, uid=dev["userId"])
                mine = has_perm(a.user, "canManageUsers") and rank(target) < rank(a.user)
            if not dev or not mine:
                raise AuthError(404, "Unknown device.")
            d["devices"].remove(dev)
            _save()
        cur = bool(a.device and a.device["id"] == dev["id"])
        return _send(h, {"ok": True}, 200, [_cookie("", clear=True)] if cur else [])

    # ---- pairing
    if path == "/api/pair/start" and m == "POST":
        _body(h)
        _need_user(a)
        return _send(h, _pair_start(h, a))

    if path == "/api/pair/qr.svg" and m == "GET":
        _need_user(a)
        code = re.sub(r"\D", "", (urllib.parse.parse_qs(url.query).get("code") or [""])[0])
        with _lock:
            p = _pairs.get(code)
            ok = bool(p and p["user"] == a.uid and p["expires"] > time.time())
        if not ok:
            raise AuthError(404, "That code isn't valid any more.")
        svg = qr_svg(_pair_link(h, code)).encode("utf-8")
        h.send_response(200)
        h.send_header("Content-Type", "image/svg+xml")
        h.send_header("Content-Length", str(len(svg)))
        h.send_header("Cache-Control", "no-store")
        h.end_headers()
        if h.command != "HEAD":
            h.wfile.write(svg)
        return None

    if path == "/api/pair/claim" and m == "POST":
        body = _body(h)
        if not a.active:
            raise AuthError(409, "This server has no accounts yet.")
        token, out = _pair_claim(h, body)
        return _send(h, out, 200, [_cookie(token)])

    if m not in ("GET", "POST", "DELETE", "PATCH"):
        raise AuthError(405, "Method not allowed.")
    if m != "GET":
        _drain(h)
    raise AuthError(404, "Unknown endpoint.")


_INVITE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"   # no 0/O/1/I


def _new_invite(d, user):
    d["invites"] = [i for i in d["invites"] if i["userId"] != user["id"] and i["expires"] > time.time()]
    inv = {"code": "".join(secrets.choice(_INVITE_ALPHABET) for _ in range(10)), "userId": user["id"],
           "expires": time.time() + INVITE_TTL}
    d["invites"].append(inv)
    return inv


def _fmt_invite(code):
    return code[:5] + "-" + code[5:]


# ---------------------------------------------------------------- QR codes (byte mode, EC level M, versions 1-13)
# (EC codewords per block, [(blocks, data codewords per block), ...]) for level M
_QR_M = {
    1: (10, [(1, 16)]), 2: (16, [(1, 28)]), 3: (26, [(1, 44)]), 4: (18, [(2, 32)]), 5: (24, [(2, 43)]),
    6: (16, [(4, 27)]), 7: (18, [(4, 31)]), 8: (22, [(2, 38), (2, 39)]), 9: (22, [(3, 36), (2, 37)]),
    10: (26, [(4, 43), (1, 44)]), 11: (30, [(1, 50), (4, 51)]), 12: (22, [(6, 36), (2, 37)]),
    13: (22, [(8, 37), (1, 38)]),
}
_QR_ALIGN = {1: [], 2: [6, 18], 3: [6, 22], 4: [6, 26], 5: [6, 30], 6: [6, 34], 7: [6, 22, 38], 8: [6, 24, 42],
             9: [6, 26, 46], 10: [6, 28, 50], 11: [6, 30, 54], 12: [6, 32, 58], 13: [6, 34, 62]}

_GF_EXP = [0] * 512
_GF_LOG = [0] * 256


def _gf_init():
    x = 1
    for i in range(255):
        _GF_EXP[i] = x
        _GF_LOG[x] = i
        x <<= 1
        if x & 0x100:
            x ^= 0x11D
    for i in range(255, 512):
        _GF_EXP[i] = _GF_EXP[i - 255]


_gf_init()


def _gf_mul(a, b):
    return 0 if a == 0 or b == 0 else _GF_EXP[_GF_LOG[a] + _GF_LOG[b]]


def _rs_ec(data, n):
    """n Reed-Solomon error-correction codewords for data (QR generator: roots 2^0..2^(n-1))."""
    gen = [1]
    for i in range(n):
        nxt = [0] * (len(gen) + 1)
        for j, g in enumerate(gen):
            nxt[j] ^= g
            nxt[j + 1] ^= _gf_mul(g, _GF_EXP[i])
        gen = nxt
    rem = [0] * n
    for b in data:
        f = b ^ rem[0]
        rem = rem[1:] + [0]
        for j in range(n):
            rem[j] ^= _gf_mul(gen[j + 1], f)
    return rem


def _qr_codewords(data):
    """Pick the smallest version that fits and return (version, interleaved data+EC codewords)."""
    for ver in sorted(_QR_M):
        ec, groups = _QR_M[ver]
        cap = sum(n * k for n, k in groups)
        cbits = 8 if ver <= 9 else 16
        if 4 + cbits + 8 * len(data) <= cap * 8:
            break
    else:
        raise ValueError("Too much data for a QR code")
    bits = [0, 1, 0, 0] + [(len(data) >> i) & 1 for i in range(cbits - 1, -1, -1)]
    for b in data:
        bits += [(b >> i) & 1 for i in range(7, -1, -1)]
    bits += [0] * min(4, cap * 8 - len(bits))
    bits += [0] * (-len(bits) % 8)
    cw = [int("".join(map(str, bits[i:i + 8])), 2) for i in range(0, len(bits), 8)]
    pad = (0xEC, 0x11)
    i = 0
    while len(cw) < cap:
        cw.append(pad[i % 2])
        i += 1
    blocks, pos = [], 0
    for n, k in groups:
        for _ in range(n):
            blocks.append(cw[pos:pos + k])
            pos += k
    ecs = [_rs_ec(b, ec) for b in blocks]
    out = []
    for i in range(max(len(b) for b in blocks)):
        out += [b[i] for b in blocks if i < len(b)]
    for i in range(ec):
        out += [e[i] for e in ecs]
    return ver, out


def _bch(value, bits, poly, plen):
    v = value << (plen - 1)
    for i in range(bits + plen - 2, plen - 2, -1):
        if v >> i & 1:
            v ^= poly << (i - (plen - 1))
    return (value << (plen - 1)) | v


_QR_MASKS = (
    lambda r, c: (r + c) % 2 == 0, lambda r, c: r % 2 == 0, lambda r, c: c % 3 == 0, lambda r, c: (r + c) % 3 == 0,
    lambda r, c: (r // 2 + c // 3) % 2 == 0, lambda r, c: (r * c) % 2 + (r * c) % 3 == 0,
    lambda r, c: ((r * c) % 2 + (r * c) % 3) % 2 == 0, lambda r, c: ((r + c) % 2 + (r * c) % 3) % 2 == 0,
)


def _qr_penalty(m):
    n = len(m)
    score = 0
    lines = m + [[m[r][c] for r in range(n)] for c in range(n)]
    p1, p2 = [1, 0, 1, 1, 1, 0, 1, 0, 0, 0, 0], [0, 0, 0, 0, 1, 0, 1, 1, 1, 0, 1]
    for line in lines:
        run = 1
        for i in range(1, n):
            if line[i] == line[i - 1]:
                run += 1
            else:
                if run >= 5:
                    score += run - 2
                run = 1
        if run >= 5:
            score += run - 2
        for i in range(n - 10):
            seg = line[i:i + 11]
            if seg == p1 or seg == p2:
                score += 40
    for r in range(n - 1):
        for c in range(n - 1):
            if m[r][c] == m[r][c + 1] == m[r + 1][c] == m[r + 1][c + 1]:
                score += 3
    dark = sum(map(sum, m))
    score += 10 * (abs(dark * 20 - n * n * 10) // (n * n))
    return score


def qr_matrix(text):
    """QR code for text (str or bytes) as a list of rows of 0/1 (1 = dark). No quiet zone."""
    data = text.encode("utf-8") if isinstance(text, str) else bytes(text)
    ver, cw = _qr_codewords(data)
    n = 17 + 4 * ver
    m = [[0] * n for _ in range(n)]
    fn = [[False] * n for _ in range(n)]   # function modules (not data, not masked)

    def put(r, c, v):
        m[r][c] = 1 if v else 0
        fn[r][c] = True

    def finder(r0, c0):
        for dr in range(-1, 8):
            for dc in range(-1, 8):
                r, c = r0 + dr, c0 + dc
                if 0 <= r < n and 0 <= c < n:
                    inside = 0 <= dr <= 6 and 0 <= dc <= 6
                    put(r, c, inside and (dr in (0, 6) or dc in (0, 6) or (2 <= dr <= 4 and 2 <= dc <= 4)))

    finder(0, 0)
    finder(0, n - 7)
    finder(n - 7, 0)
    al = _QR_ALIGN[ver]
    for r0 in al:
        for c0 in al:
            if fn[r0][c0]:
                continue   # overlaps a finder pattern
            for dr in range(-2, 3):
                for dc in range(-2, 3):
                    put(r0 + dr, c0 + dc, max(abs(dr), abs(dc)) != 1)
    for i in range(8, n - 8):
        if not fn[6][i]:
            put(6, i, i % 2 == 0)
        if not fn[i][6]:
            put(i, 6, i % 2 == 0)
    put(n - 8, 8, 1)   # the dark module
    # reserve format areas
    for i in range(9):
        if not fn[8][i]:
            put(8, i, 0)
        if not fn[i][8]:
            put(i, 8, 0)
    for i in range(8):
        put(8, n - 1 - i, 0)
        put(n - 1 - i, 8, m[n - 1 - i][8])
    if ver >= 7:
        vbits = _bch(ver, 6, 0x1F25, 13)
        for i in range(18):
            b = vbits >> i & 1
            put(i // 3, n - 11 + i % 3, b)
            put(n - 11 + i % 3, i // 3, b)
    # data, in the zig-zag order
    bits = []
    for b in cw:
        bits += [(b >> i) & 1 for i in range(7, -1, -1)]
    k = 0
    c = n - 1
    up = True
    while c > 0:
        if c == 6:
            c -= 1
        rows = range(n - 1, -1, -1) if up else range(n)
        for r in rows:
            for cc in (c, c - 1):
                if not fn[r][cc]:
                    m[r][cc] = bits[k] if k < len(bits) else 0
                    k += 1
        up = not up
        c -= 2
    best = None
    for mi, mask in enumerate(_QR_MASKS):
        t = [[(m[r][c] ^ 1 if (not fn[r][c] and mask(r, c)) else m[r][c]) for c in range(n)] for r in range(n)]
        fbits = _bch(mi, 5, 0x537, 11) ^ 0x5412   # level M = 00, then the 3 mask bits
        for i in range(15):
            b = fbits >> i & 1   # bit i, least significant first
            if i < 6:            # first copy: around the top-left finder
                t[i][8] = b
            elif i == 6:
                t[7][8] = b
            elif i == 7:
                t[8][8] = b
            elif i == 8:
                t[8][7] = b
            else:
                t[8][14 - i] = b
            if i < 8:            # second copy: top-right row, then bottom-left column
                t[8][n - 1 - i] = b
            else:
                t[n - 15 + i][8] = b
        p = _qr_penalty(t)
        if best is None or p < best[0]:
            best = (p, t)
    return best[1]


def qr_svg(text, scale=8, quiet=4):
    m = qr_matrix(text)
    n = len(m)
    size = (n + 2 * quiet) * scale
    path = []
    for r in range(n):
        c = 0
        while c < n:
            if m[r][c]:
                s = c
                while c < n and m[r][c]:
                    c += 1
                path.append("M%d %dh%dv1h-%dz" % (s + quiet, r + quiet, c - s, c - s))
            else:
                c += 1
    return ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 %d %d" width="%d" height="%d" shape-rendering="crispEdges">'
            '<rect width="100%%" height="100%%" fill="#fff"/><path fill="#000" d="%s"/></svg>'
            % (n + 2 * quiet, n + 2 * quiet, size, size, "".join(path)))
