"""Account security on top of accounts.py: two-factor sign-in (TOTP, RFC 6238), one-time recovery codes,
"new device signed in" notices, and where each session last connected from.

Two-factor is asked for when signing in with a password - never for a device that is already paired (its token is
the second factor). The owner can also require it for anyone signing in from the internet.

Storage: DATA/security.json (0600). The TOTP secret has to be kept readable to check codes; recovery codes are
only kept as hashes. Stdlib only, Python 3.9.
"""
import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import struct
import threading
import time
import urllib.parse
from pathlib import Path

STEP = 30
DIGITS = 6
WINDOW = 1                 # accept the code one step either side (clock drift)
PENDING_TTL = 900          # s an unfinished enrolment stays valid
RECOVERY_CODES = 10
NOTICE_KEEP = 30 * 86400
NOTICE_MAX = 40            # per user
SEEN_WRITE_EVERY = 300     # s between disk writes of "last seen from"

_lock = threading.RLock()
_file = None
_cache = None
_dirty_at = [0.0]
_ISSUER = ["Nimbus"]


# ---------------------------------------------------------------- storage
def init(data_dir, brand="Nimbus"):
    global _file, _cache
    with _lock:
        _file = Path(data_dir) / "security.json"
        _cache = None
        _ISSUER[0] = str(brand or "Nimbus")


def reload():
    global _cache
    with _lock:
        _cache = None


def _blank():
    return {"v": 1, "policy": {"requireInternet2fa": False}, "totp": {}, "notices": {}, "seen": {}}


def _load():
    global _cache
    if _cache is None:
        d = None
        try:
            if _file is not None and _file.exists():
                d = json.loads(_file.read_text("utf-8"))
        except Exception:
            d = None
        if not isinstance(d, dict):
            d = _blank()
        for k, v in _blank().items():
            if not isinstance(d.get(k), type(v)):
                d[k] = v
        _cache = d
    return _cache


def _save():
    if _file is None or _cache is None:
        return
    _file.parent.mkdir(parents=True, exist_ok=True)
    tmp = _file.with_name(_file.name + ".%s.tmp" % "%d-%d" % (os.getpid(), threading.get_ident()))
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(_cache, fh, separators=(",", ":"))
    os.replace(str(tmp), str(_file))
    _dirty_at[0] = time.time()


def _acc():
    import accounts
    return accounts


def _rem():
    try:
        import remote
        return remote
    except Exception:
        return None


# ---------------------------------------------------------------- TOTP (RFC 6238 / RFC 4226)
def hotp(key, counter, digits=DIGITS, algo="sha1"):
    mac = hmac.new(key, struct.pack(">Q", counter), algo).digest()
    o = mac[-1] & 0x0F
    return str((struct.unpack(">I", mac[o:o + 4])[0] & 0x7FFFFFFF) % (10 ** digits)).zfill(digits)


def totp(key, t=None, step=STEP, digits=DIGITS, algo="sha1"):
    return hotp(key, int((time.time() if t is None else t) // step), digits, algo)


def new_secret():
    return base64.b32encode(secrets.token_bytes(20)).decode("ascii")   # 160 bits, no padding at this length


def _key(secret_b32):
    s = re.sub(r"[\s-]", "", str(secret_b32)).upper()
    return base64.b32decode(s + "=" * (-len(s) % 8))


def otpauth_uri(secret_b32, account):
    label = urllib.parse.quote("%s:%s" % (_ISSUER[0], account), safe="")
    return "otpauth://totp/%s?%s" % (label, urllib.parse.urlencode(
        {"secret": secret_b32, "issuer": _ISSUER[0], "algorithm": "SHA1", "digits": DIGITS, "period": STEP}))


def _match_step(secret_b32, code, now=None, after=None):
    """The time step this code is valid for (None if wrong). Steps <= `after` were already used: no replays."""
    code = re.sub(r"\D", "", str(code or ""))
    if len(code) != DIGITS:
        return None
    try:
        key = _key(secret_b32)
    except Exception:
        return None
    cur = int((time.time() if now is None else now) // STEP)
    hit = None
    for step in range(cur - WINDOW, cur + WINDOW + 1):
        if hmac.compare_digest(hotp(key, step), code) and (after is None or step > after):
            hit = step
    return hit


def _fmt_recovery(raw):
    return raw[:5] + "-" + raw[5:]


def _norm_recovery(code):
    return re.sub(r"[^a-z0-9]", "", str(code or "").lower())


def _recovery_hash(code):
    return hashlib.sha256(("nimbus-recovery:" + _norm_recovery(code)).encode("utf-8")).hexdigest()


def _new_recovery():
    alphabet = "abcdefghjkmnpqrstuvwxyz23456789"   # no 0/o/1/l/i
    codes = ["".join(secrets.choice(alphabet) for _ in range(10)) for _ in range(RECOVERY_CODES)]
    return [_fmt_recovery(c) for c in codes], [_recovery_hash(c) for c in codes]


def has_2fa(uid):
    with _lock:
        return bool((_load()["totp"].get(uid) or {}).get("enabled"))


def policy():
    with _lock:
        return dict(_load()["policy"])


# ---------------------------------------------------------------- where a request comes from
_VIA = {"loopback": "local", "private": "lan", "tailscale": "tailscale", "public": "internet"}


def origin(h):
    """(ip, via) with via one of: local (this computer) | lan | tailscale | internet."""
    r = _rem()
    try:
        ip = r.peer_ip(h) if r else str(h.client_address[0])
        return ip, _VIA.get(r.classify(ip) if r else "", "internet" if not ip.startswith("127.") and ip != "::1" else "local")
    except Exception:
        return "", "internet"


# ---------------------------------------------------------------- hooks called by accounts.py
def second_factor(h, user, body):
    """After the password checked out. Returns quietly, or raises accounts.AuthError (with .extra for the client)."""
    A = _acc()
    uid = user["id"]
    ip_raw = h.client_address[0]
    _ip, via = origin(h)
    with _lock:
        rec = dict(_load()["totp"].get(uid) or {})
        need_internet = bool(_load()["policy"].get("requireInternet2fa"))
    if not rec.get("enabled"):
        if need_internet and via == "internet":
            e = A.AuthError(403, "This server needs two-factor sign-in from outside the home network. Turn it on in "
                                 "Settings > Account on a device at home, or pair this device with a code instead.")
            e.extra = {"twoFactor": "setup-required"}
            raise e
        return
    code, recovery = body.get("code"), body.get("recovery")
    if not code and not recovery:
        e = A.AuthError(401, "Enter the 6-digit code from your authenticator app.")
        e.extra = {"twoFactor": "required"}
        raise e
    ok = False
    with _lock:
        d = _load()
        rec = d["totp"].get(uid) or {}
        if code:
            step = _match_step(rec.get("secret", ""), code, after=rec.get("lastStep"))
            if step is not None:
                rec["lastStep"] = step
                ok = True
        elif recovery:
            hsh = _recovery_hash(recovery)
            left = [x for x in rec.get("recovery", []) if not hmac.compare_digest(x, hsh)]
            if len(left) != len(rec.get("recovery", [])):
                rec["recovery"] = left          # single use
                ok = True
        if ok:
            _save()
    if not ok:
        A._fail("ip", ip_raw)
        A._fail("user", A._name_key(user["name"]))
        e = A.AuthError(401, "That code isn't right. Check your authenticator app and try again."
                        if code else "That recovery code isn't valid (each one works once).")
        e.extra = {"twoFactor": "required"}
        raise e


def on_new_device(h, user, dev, how=""):
    """A device token was just created (password sign-in, pairing code, invite). Remember it for the notices."""
    if h is None:
        return
    ip, via = origin(h)
    now = int(time.time())
    with _lock:
        d = _load()
        d["seen"][dev["id"]] = {"ip": ip, "via": via, "t": now}
        first = not d["notices"].get(user["id"]) and dev.get("platform") == "server"
        lst = [n for n in d["notices"].get(user["id"], []) if now - n.get("t", 0) < NOTICE_KEEP]
        if not first:
            lst.append({"id": secrets.token_hex(6), "t": now, "device": dev["id"], "name": dev.get("name", ""),
                        "platform": dev.get("platform", ""), "ip": ip, "via": via, "how": how or _how(h), "seen": [dev["id"]]})
        d["notices"][user["id"]] = lst[-NOTICE_MAX:]
        _save()


def _how(h):
    p = getattr(h, "path", "") or ""
    return "code" if "/api/pair/" in p else "invite" if "/invite" in p else "setup" if "/setup" in p else "password"


def on_seen(h, dev):
    """A paired device made a request: note where from (memory; written to disk at most every few minutes)."""
    ip, via = origin(h)
    with _lock:
        d = _load()
        cur = d["seen"].get(dev["id"]) or {}
        if cur.get("ip") == ip and cur.get("via") == via:
            return
        d["seen"][dev["id"]] = {"ip": ip, "via": via, "t": int(time.time())}
        if time.time() - _dirty_at[0] > SEEN_WRITE_EVERY or not cur:
            try:
                _save()
            except Exception:
                pass


def device_extra(dev):
    with _lock:
        s = _load()["seen"].get(dev.get("id")) or {}
    return {"lastIp": s.get("ip", ""), "via": s.get("via", "")} if s else {}


# ---------------------------------------------------------------- routes (/api/auth/2fa*, /api/auth/notices*)
def handles(path):
    return path == "/api/auth/2fa" or path.startswith("/api/auth/2fa/") or \
        path == "/api/auth/notices" or path.startswith("/api/auth/notices/")


def _is_owner(a):
    return bool(a.user) and a.user.get("role") in ("owner", "admin", "coowner")


def _viewer(a):
    return a.device["id"] if a.device else "local"


def _status(a):
    with _lock:
        d = _load()
        rec = d["totp"].get(a.uid) or {}
        return {"enabled": bool(rec.get("enabled")), "since": rec.get("since"),
                "recoveryLeft": len(rec.get("recovery", [])) if rec.get("enabled") else 0,
                "requireInternet": bool(d["policy"].get("requireInternet2fa")), "canRequire": _is_owner(a)}


def _need_password(h, a, body):
    A = _acc()
    ip = h.client_address[0]
    A._guard(ip, a.user["name"])
    if not A._verify_pw(body.get("password"), a.user.get("pw")):
        A._fail("ip", ip)
        A._fail("user", A._name_key(a.user["name"]))
        raise A.AuthError(403, "Your password is wrong.")


def route(h, a, url, path):
    A = _acc()
    m = "GET" if h.command == "HEAD" else h.command
    body = A._body(h) if m != "GET" else {}
    if m == "GET" and path == "/api/auth/notices" and (not a.active or not a.user):
        # the page asks on every load: no accounts yet / nobody signed in is an empty list, not an error in the console
        return A._send(h, {"notices": [], "unseen": 0})
    A._need_user(a)
    uid = a.uid

    if path == "/api/auth/2fa" and m == "GET":
        return A._send(h, _status(a))

    if path == "/api/auth/2fa/begin" and m == "POST":
        _need_password(h, a, body)
        secret = new_secret()
        with _lock:
            d = _load()
            rec = d["totp"].setdefault(uid, {})
            if rec.get("enabled"):
                raise A.AuthError(409, "Two-factor sign-in is already on. Turn it off first to start again.")
            rec["pending"] = {"secret": secret, "t": int(time.time())}
            _save()
        uri = otpauth_uri(secret, a.user["name"])
        return A._send(h, {"secret": secret, "secretPretty": " ".join(secret[i:i + 4] for i in range(0, len(secret), 4)),
                           "uri": uri, "qrSvg": A.qr_svg(uri, scale=5)})

    if path == "/api/auth/2fa/enable" and m == "POST":
        ip = h.client_address[0]
        A._guard(ip, a.user["name"])
        with _lock:
            d = _load()
            rec = d["totp"].get(uid) or {}
            pend = rec.get("pending") or {}
            if rec.get("enabled"):
                raise A.AuthError(409, "Two-factor sign-in is already on.")
            if not pend or time.time() - pend.get("t", 0) > PENDING_TTL:
                raise A.AuthError(409, "That setup timed out. Start again.")
            step = _match_step(pend["secret"], body.get("code"))
            if step is not None:
                plain, hashes = _new_recovery()
                d["totp"][uid] = {"secret": pend["secret"], "enabled": True, "since": int(time.time()), "lastStep": step,
                                  "recovery": hashes}
                _save()
        if step is None:   # (outside our lock: accounts takes its own)
            A._fail("ip", ip)
            raise A.AuthError(400, "That code isn't right. Check the app shows this server, then try the next code.")
        return A._send(h, dict(_status(a), recoveryCodes=plain))

    if path == "/api/auth/2fa/disable" and m == "POST":
        _need_password(h, a, body)
        with _lock:
            d = _load()
            d["totp"].pop(uid, None)
            _save()
        return A._send(h, _status(a))

    if path == "/api/auth/2fa/recovery" and m == "POST":   # make a fresh set (the old ones stop working)
        _need_password(h, a, body)
        with _lock:
            d = _load()
            rec = d["totp"].get(uid) or {}
            if not rec.get("enabled"):
                raise A.AuthError(409, "Turn two-factor sign-in on first.")
            plain, rec["recovery"] = _new_recovery()
            _save()
        return A._send(h, dict(_status(a), recoveryCodes=plain))

    if path == "/api/auth/2fa/policy" and m == "POST":
        if not _is_owner(a):
            raise A.AuthError(403, "Only the server's owner can change this.")
        with _lock:
            d = _load()
            if "requireInternet" in body:
                d["policy"]["requireInternet2fa"] = bool(body["requireInternet"])
            _save()
        return A._send(h, _status(a))

    if path == "/api/auth/notices" and m == "GET":
        me = _viewer(a)
        now = int(time.time())
        # A device only hears about sign-ins that happened after it joined, and never about itself: a friend's TV that
        # was just signed in shouldn't open with "New sign-in to your account" for the person's older devices.
        since = int((a.device or {}).get("created") or 0)
        with A._lock:
            alive = {x["id"] for x in A._load()["devices"] if x["userId"] == uid}
        with _lock:
            lst = [n for n in _load()["notices"].get(uid, []) if now - n.get("t", 0) < NOTICE_KEEP]
        # notices are kept in sign-in order: everything up to this device's own sign-in came before it joined
        mine = [i for i, n in enumerate(lst) if n["device"] == me]
        first = mine[0] if mine else -1
        lst = [dict(n, _before=(i <= first if first >= 0 else n.get("t", 0) < since)) for i, n in enumerate(lst)]
        out = [{"id": n["id"], "t": n["t"], "device": n["device"], "name": n.get("name", ""), "platform": n.get("platform", ""),
                "ip": n.get("ip", ""), "via": n.get("via", ""), "how": n.get("how", ""), "active": n["device"] in alive,
                "thisDevice": n["device"] == me, "new": me not in n.get("seen", []) and n["device"] in alive and n["device"] != me
                       and not n["_before"]}
               for n in reversed(lst)]
        return A._send(h, {"notices": out, "unseen": sum(1 for n in out if n["new"])})

    if path == "/api/auth/notices/seen" and m == "POST":
        me = _viewer(a)
        ids = body.get("ids")
        with _lock:
            d = _load()
            for n in d["notices"].get(uid, []):
                if (ids is None or (isinstance(ids, list) and n["id"] in ids)) and me not in n.get("seen", []):
                    n.setdefault("seen", []).append(me)
                    n["seen"] = n["seen"][-40:]
            _save()
        return A._send(h, {"ok": True})

    raise A.AuthError(404, "Unknown endpoint")
