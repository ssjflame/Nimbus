"""Profile PINs, trusted devices and per-device limits (on top of accounts.py).

- Profile PIN: needed to OPEN a profile on a device (any profile may have one). Not the parental "exit PIN".
- Owner / admin-level accounts' profiles need a PIN by default (settings.requirePinForAdmins).
- Trusted device: "this is my personal device - don't ask here".
- Device limits (set by the owner / admin-level only): allowedProfiles, noUpdate, noSettings, kidsDevice.
  Effective rights = account rights AND device limits.

server.py calls pre(handler) before accounts.gate() on every request. Python 3.9, stdlib only, no scrypt.
Contract: ACCOUNTS_API.md "UPDATE 21:30 - pins-limits" and API_NOTES.md.
"""
import hashlib
import hmac
import json
import os
import re
import threading
import time
import urllib.parse

GRANT_TTL = 12 * 3600
PIN_TRIES, PIN_WINDOW = 5, 300
PIN_ALL_TRIES, PIN_ALL_WINDOW = 20, 900   # one profile's PIN across ALL devices (a new sign-in is a new device)
_PIN_ITERS = 120000
LIMIT_KEYS = ("noUpdate", "noSettings", "kidsDevice")

_lock = threading.RLock()
_file = None
_cache = None
_fails = {}          # key -> [times of wrong PINs / passwords]
_deps = {}
_wrapped = False


# ------------------------------------------------------------------ storage
def _blank():
    return {"v": 1, "pins": {}, "devices": {}, "localTrusted": {}, "settings": {"requirePinForAdmins": True, "strictPinSetup": False},
            "grants": {}, "current": {}}


def _load():
    global _cache
    if _cache is None:
        d = None
        if _file is not None:
            try:
                with open(str(_file), "r", encoding="utf-8") as fh:
                    d = json.load(fh)
            except (OSError, ValueError):
                d = None
        base = _blank()
        if isinstance(d, dict):
            for k, v in base.items():
                if isinstance(d.get(k), type(v)):
                    base[k] = d[k]
        _cache = base
    return _cache


def _save():
    if _file is None or _cache is None:
        return
    tmp = "%s.%d.%d.tmp" % (_file, os.getpid(), threading.get_ident())
    try:
        os.makedirs(os.path.dirname(str(_file)), exist_ok=True)
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(_cache, fh, separators=(",", ":"))
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, str(_file))
    except OSError:
        try:
            os.unlink(tmp)
        except OSError:
            pass


def init(data_dir, accounts=None, parental=None, activity=None, load_profiles=None, handoff=None):
    """Wire up. Devices that already exist the first time this runs are trusted (nobody is locked out by an update)."""
    global _file, _cache, _wrapped
    _file = os.path.join(str(data_dir), "limits.json")
    _cache = None
    _fails.clear()
    _deps.update(accounts=accounts, parental=parental, activity=activity, load_profiles=load_profiles, handoff=handoff)
    with _lock:
        first = not os.path.exists(_file)
        d = _load()
        if first:
            try:
                for dev in _all_devices():
                    d["devices"][dev["id"]] = {"trusted": True, "c": dev.get("created") or 0}
            except Exception:
                pass
            _save()
    if accounts is not None and not _wrapped:
        _wrap_rights(accounts)
        if hasattr(accounts, "add_device_filter"):
            accounts.add_device_filter(perms_filter)
        _wrapped = True
    if accounts is not None:
        try:
            accounts.add_json_filter(_filter_profiles)
        except Exception:
            pass


def _acc():
    return _deps.get("accounts")


def _all_devices():
    acc = _acc()
    if acc is None:
        return []
    with acc._lock:
        return [dict(x) for x in acc._load()["devices"]]


def _profiles():
    load = _deps.get("load_profiles")
    try:
        return list(load() or []) if load else []
    except Exception:
        return []


def _profiles_of(uid):
    return [p for p in _profiles() if p.get("owner") == uid]


def _is_kids(p):
    if p.get("kids"):
        return True
    par = _deps.get("parental")
    try:
        r = par.profile_rules(p.get("id"), False) if par is not None else None
        return bool(r and r.get("kids"))
    except Exception:
        return False


def admin_level(user):
    """Owner, or the rank just under it — whatever accounts.py calls that role (asked by rank, not by name)."""
    if not user:
        return False
    acc = _acc()
    try:
        ranks = sorted(set(getattr(acc, "_RANK", {}).values()))
        floor = ranks[-2] if len(ranks) >= 2 else (ranks[-1] if ranks else 0)
        return floor > 0 and acc.rank(user) >= floor
    except Exception:
        return user.get("role") == "owner"


def _rank(user):
    acc = _acc()
    try:
        return acc.rank(user)
    except Exception:
        return -1


# ------------------------------------------------------------------ PINs
def _hash_pin(pin, salt=None):
    pin = str(pin if pin is not None else "")
    if not re.fullmatch(r"\d{4,8}", pin):
        raise ValueError("A PIN is 4 to 8 digits.")
    salt = salt or os.urandom(16).hex()
    return {"salt": salt, "hash": hashlib.pbkdf2_hmac("sha256", pin.encode("utf-8"), bytes.fromhex(salt), _PIN_ITERS).hex()}


def _check_pin(pin, rec):
    if not isinstance(rec, dict) or not rec.get("hash") or not rec.get("salt"):
        return False
    try:
        return hmac.compare_digest(_hash_pin(pin, rec["salt"])["hash"], rec["hash"])
    except (ValueError, TypeError):
        return False


def has_pin(pid):
    with _lock:
        rec = _load()["pins"].get(str(pid))
        return bool(isinstance(rec, dict) and rec.get("hash"))


def _throttled(key, tries=PIN_TRIES, window=PIN_WINDOW):
    now = time.time()
    fails = [t for t in _fails.get(key, []) if now - t < window]
    _fails[key] = fails
    if len(fails) >= tries:
        return int(window - (now - fails[0])) + 1
    return 0


def _fail(key):
    _fails.setdefault(key, []).append(time.time())
    if len(_fails) > 5000:
        for k in list(_fails)[:2500]:
            _fails.pop(k, None)
    return max(0, PIN_TRIES - len(_fails[key]))


def _password_ok(user, pw):
    acc = _acc()
    if not user or not isinstance(pw, str) or not pw:
        return False
    try:
        return bool(acc._verify_pw(pw, user.get("pw")))
    except Exception:
        return False


# ------------------------------------------------------------------ devices
def _devkey(a):
    dev = getattr(a, "device", None)
    if dev and dev.get("id"):
        return "dev:%s:%s" % (dev["id"], dev.get("created") or 0)
    return "local:" + str(a.uid or "")


def _rec(d, dev):
    """The stored record for this device, or {} - a record made for an earlier device with the same id doesn't count."""
    rec = d["devices"].get(str(dev.get("id"))) if dev else None
    if not isinstance(rec, dict) or rec.get("c") != (dev.get("created") or 0):
        return {}
    return rec


def _handoff_set(dev):
    """(mode, [pid]) from handoff.py - THE one place that stores which profiles a device has. Never call this while
    holding _lock (handoff takes its own lock and, once, the accounts lock)."""
    ho = _deps.get("handoff")
    if ho is None or not dev or not dev.get("id"):
        return None
    try:
        return ho.device_set(dev)
    except Exception:
        return None


def _migrate_allowed(dev, rec):
    """A list stored here by the first version of this module moves into handoff.py, once."""
    ap = rec.get("allowedProfiles")
    ho = _deps.get("handoff")
    if not isinstance(ap, list) or ho is None:
        return rec
    try:
        ho.set_device(dev["id"], "listed", [str(x) for x in ap])
    except Exception:
        return rec
    with _lock:
        d = _load()
        cur = dict(_rec(d, dev))
        cur.pop("allowedProfiles", None)
        cur["lockProfiles"] = True
        cur["c"] = dev.get("created") or 0
        d["devices"][dev["id"]] = cur
        _save()
        return cur


def _norm_limits(rec, dev=None):
    """allowedProfiles: the device's list when an owner / admin LOCKED it to chosen profiles (a "limited" device:
    it can't change profiles and every request is one of them), else None. `usable`: the profiles handoff.py lets the
    device use at all (None = no narrowing) - a newly signed-in device has an empty list without being "limited"."""
    rec = rec if isinstance(rec, dict) else {}
    if dev is not None and isinstance(rec.get("allowedProfiles"), list) and _deps.get("handoff") is not None:
        rec = _migrate_allowed(dev, rec)
    hs = _handoff_set(dev) if dev is not None else None
    if hs is None:                                   # no handoff module: the list lives here (old behaviour)
        ap = rec.get("allowedProfiles")
        allowed = [str(x) for x in ap] if isinstance(ap, list) else None
        usable = allowed
    else:
        mode, pids = hs
        usable = [str(x) for x in pids] if mode == "listed" else None
        allowed = usable if (rec.get("lockProfiles") and usable is not None) else None
    out = {"allowedProfiles": allowed}
    for k in LIMIT_KEYS:
        out[k] = bool(rec.get(k))
    out["_usable"] = usable
    return out


def _public(lim):
    return {k: v for k, v in lim.items() if not k.startswith("_")}


def _device_profiles(a):
    """Every profile record this device could name: its account's own, plus the ones handed to it (handoff.py)."""
    own = _profiles_of(a.uid)
    hs = _handoff_set(getattr(a, "device", None))
    if not hs or not hs[1]:
        return own
    have = {str(p.get("id")) for p in own}
    given = set(hs[1]) - have
    return own + [p for p in _profiles() if str(p.get("id")) in given] if given else own


def _profile_owner(p, fallback=None):
    acc = _acc()
    try:
        u = acc.get_user(p.get("owner")) if acc is not None and p.get("owner") else None
    except Exception:
        u = None
    return u or fallback


def _is_limited(lim):
    return lim["allowedProfiles"] is not None or any(lim[k] for k in LIMIT_KEYS)


def _limits_of(a):
    dev = getattr(a, "device", None)
    if not dev or not dev.get("id"):
        return _norm_limits(None)      # this computer is never limited
    with _lock:
        rec = dict(_rec(_load(), dev))
    return _norm_limits(rec, dev)


def _trusted(a):
    dev = getattr(a, "device", None)
    with _lock:
        d = _load()
        if dev and dev.get("id"):
            return bool(_rec(d, dev).get("trusted"))
        return bool(d["localTrusted"].get(str(a.uid or ""), True))   # this computer: trusted unless switched off


def device_allows(h, what):
    """what: "update" | "settings". False when the calling device's limits take that right away."""
    a = getattr(h, "auth", None)
    if a is None or not getattr(a, "active", False) or not getattr(a, "device", None):
        return True
    lim = _limits_of(a)
    return not lim["noSettings"] if what == "settings" else not lim["noUpdate"]


def perms_filter(user, device, perms):
    """accounts.add_device_filter hook: what this device's limits leave of the person's permissions."""
    if not device or not device.get("id"):
        return perms
    with _lock:
        lim = _norm_limits(_rec(_load(), device))
    out = dict(perms)
    if lim["noUpdate"]:
        for k in ("download", "upload", "editLibrary", "approveRequests", "convert", "delete"):
            if k in out:
                out[k] = False
    if lim["noSettings"]:
        for k in ("settings", "users"):
            if k in out:
                out[k] = False
    return out


def _wrap_rights(acc):
    """accounts.can_*(h, ...) answer False on a device whose limits remove that right (rights = account AND device)."""
    def wrap(fn, what):
        def inner(h, *args, **kw):
            if not device_allows(h, what):
                return False
            return fn(h, *args, **kw)
        inner.__name__ = getattr(fn, "__name__", "can")
        inner.__doc__ = getattr(fn, "__doc__", None)
        inner._limits_wrapped = True
        return inner
    for name in dir(acc):
        fn = getattr(acc, name, None)
        if name.startswith("can_") and callable(fn) and not getattr(fn, "_limits_wrapped", False):
            setattr(acc, name, wrap(fn, "settings" if name == "can_admin" else "update"))
    pub = getattr(acc, "_public_device", None)
    if callable(pub) and not getattr(pub, "_limits_wrapped", False):
        def public_device(dev, *args, **kw):
            out = pub(dev, *args, **kw)
            try:
                out.update(device_summary(dev))
            except Exception:
                pass
            return out
        public_device._limits_wrapped = True
        acc._public_device = public_device


def device_summary(dev):
    with _lock:
        rec = dict(_rec(_load(), dev))
    lim = _norm_limits(rec, dev)
    return {"trusted": bool(rec.get("trusted")), "limited": _is_limited(lim), "limits": _public(lim)}


def forget_profile(pid):
    with _lock:
        d = _load()
        pid = str(pid)
        hit = d["pins"].pop(pid, None) is not None
        for g in [g for g in d["grants"] if g.endswith("|" + pid)]:
            d["grants"].pop(g)
            hit = True
        for k in [k for k, v in d["current"].items() if v == pid]:
            d["current"].pop(k)
            hit = True
        if hit:
            _save()


# ------------------------------------------------------------------ open / access
def _is_open(key, pid):
    with _lock:
        return _load()["grants"].get(key + "|" + str(pid), 0) > time.time()


def _grant(key, pid):
    with _lock:
        d = _load()
        now = time.time()
        for g in [g for g, exp in d["grants"].items() if exp <= now]:
            d["grants"].pop(g)
        exp = int(now + GRANT_TTL)
        d["grants"][key + "|" + str(pid)] = exp
        d["current"][key] = str(pid)
        if len(d["current"]) > 4000:
            for k in list(d["current"])[:2000]:
                d["current"].pop(k)
        _save()
        return exp


def _needs_setup(owner):
    with _lock:
        return bool(admin_level(owner) and _load()["settings"].get("requirePinForAdmins", True))


def _aware(h):
    """The client says it knows the PIN flow (X-Nimbus-Caps: pins), or the owner asked for strict mode. Older apps
    that can't show "set a PIN" keep working until a PIN is actually set; a set PIN is always enforced."""
    caps = (h.headers.get("X-Nimbus-Caps") or "").lower() if h is not None else ""
    if "pins" in [c.strip() for c in caps.split(",")]:
        return True
    with _lock:
        return bool(_load()["settings"].get("strictPinSetup"))


def _access(a, p, lim=None, trusted=None, aware=True):
    """None when this device may use profile p now, else the refusal body (always a 403)."""
    pid = str(p.get("id"))
    lim = _limits_of(a) if lim is None else lim
    if lim.get("_usable") is not None and pid not in lim["_usable"]:
        return {"error": "This device can't use that profile.", "limit": "profile", "profile": pid}
    if lim["kidsDevice"] and not _is_kids(p):
        return {"error": "This device is set up for kids profiles only.", "limit": "kids", "profile": pid}
    if _trusted(a) if trusted is None else trusted:
        return None
    if has_pin(pid):
        if _is_open(_devkey(a), pid):
            return None
        return {"error": "Enter this profile's PIN.", "pin": "required", "profile": pid}
    if aware and _needs_setup(_profile_owner(p, a.user)) and not getattr(a, "local", False):
        return {"error": "Set a PIN for this profile first. Update Nimbus on this device if you can't see where.",
                "pin": "setup-required", "profile": pid}
    return None


def _filter_profiles(h, path, obj):
    """GET /api/profiles on a limited device only lists the profiles it may use."""
    if path != "/api/profiles" or not isinstance(obj, dict) or not isinstance(obj.get("profiles"), list):
        return obj
    a = getattr(h, "auth", None)
    if a is None or not getattr(a, "active", False) or not getattr(a, "device", None):
        return obj
    lim = _limits_of(a)
    if lim["allowedProfiles"] is None and not lim["kidsDevice"]:
        return obj
    keep = [p for p in obj["profiles"] if isinstance(p, dict)
            and (lim["allowedProfiles"] is None or str(p.get("id")) in lim["allowedProfiles"])
            and (not lim["kidsDevice"] or _is_kids(p))]
    return dict(obj, profiles=keep)


# ------------------------------------------------------------------ the pre-gate
_SETTINGS_WRITES = re.compile(r"/api/(?:users(?:/.*)?|devices(?:/.*)?|auth/(?:settings|password|account|2fa.*|invite.*)|pair/start)$")
_CHOOSE_OK = ("/api/profiles", "/api/avatars", "/api/library", "/api/status", "/api/ping")


def _refuse(h, body, code=403):
    acc = _acc()
    try:
        if h.command not in ("GET", "HEAD"):
            acc._drain(h)
        acc._send(h, body, code)
    except (BrokenPipeError, ConnectionResetError):
        pass
    return True


def pre(h):
    """Call before accounts.gate() in every do_*(). True = answered here."""
    acc = _acc()
    if acc is None or getattr(h, "link_ok", False):
        return False
    try:
        if not acc.is_setup():
            return False
        url = urllib.parse.urlparse(h.path)
        path = urllib.parse.unquote(url.path)
        is_api = path.startswith("/api/")
        if not is_api and not (path.startswith("/media/") or path.startswith("/subs/") or path.startswith("/linked/")):
            return False
        if path in ("/api/status", "/api/ping"):
            return False
        a = acc.identify(h, url)
        if not a.active or not a.user:
            return False            # accounts.gate answers 401
        if path == "/api/limits" or path.startswith("/api/limits/"):
            h.auth = a
            return _route(h, a, url, path)
        lim = _limits_of(a)
        write = h.command not in ("GET", "HEAD")
        if lim["noSettings"] and write and _SETTINGS_WRITES.match(path):
            return _refuse(h, {"error": "This device can't change settings.", "limit": "settings"})
        limited_profiles = lim["allowedProfiles"] is not None or lim["kidsDevice"]
        if limited_profiles and write and (path == "/api/profiles" or path.startswith("/api/profiles/")
                                           or path.startswith("/api/parental/")):
            return _refuse(h, {"error": "Profiles can't be changed from this device.", "limit": "profile"})
        if path.startswith("/api/auth/") or path.startswith("/api/pair/"):
            return False
        pids = urllib.parse.parse_qs(url.query or "", keep_blank_values=True).get("p") or []
        hp = (h.headers.get("X-Nimbus-Profile") or "").strip()
        if hp:
            pids = list(pids) + [hp]
        mine = {str(p.get("id")): p for p in _device_profiles(a)}
        named = [mine[x] for x in pids if x in mine]
        if named:
            trusted = _trusted(a)
            aware = _aware(h)
            for p in named:
                no = _access(a, p, lim, trusted, aware)
                if no:
                    return _refuse(h, no)
            return False
        if limited_profiles and not pids:
            key = _devkey(a)
            with _lock:
                cur = _load()["current"].get(key)
            p = mine.get(cur) if cur else None
            if p is not None and _access(a, p, lim, None, _aware(h)) is None:
                try:
                    h.headers["X-Nimbus-Profile"] = cur      # every request on a limited device is that profile's
                except Exception:
                    pass
                return False
            if path in _CHOOSE_OK or path.startswith("/api/avatars/"):
                return False
            return _refuse(h, {"error": "Choose a profile on this device first.", "profile": "choose"})
        return False
    except (BrokenPipeError, ConnectionResetError):
        return True
    except Exception as e:
        try:
            import diag
            diag.log_exception("limits %s" % getattr(h, "path", ""), e)
        except Exception:
            pass
        if os.environ.get("NIMBUS_DEBUG_LIMITS"):
            import traceback
            traceback.print_exc()
        return False


# ------------------------------------------------------------------ API
class _Err(Exception):
    def __init__(self, code, body):
        Exception.__init__(self, body.get("error", ""))
        self.code, self.body = code, body


def _bad(msg, code=400, **extra):
    return _Err(code, dict({"error": msg}, **extra))


def _log(a, detail, profile=None):
    act = _deps.get("activity")
    try:
        if act is not None:
            act.log("security", user=a.uid, user_name=(a.user or {}).get("name"), profile=profile, detail=detail)
    except Exception:
        pass


def _own_profile(a, pid):
    p = next((p for p in _profiles_of(a.uid) if str(p.get("id")) == str(pid)), None)
    if p is None:
        raise _bad("Unknown profile", 404)
    return p


def _state(a):
    lim = _limits_of(a)
    key = _devkey(a)
    trusted = _trusted(a)
    out = []
    for p in _device_profiles(a):
        pid = str(p.get("id"))
        no = _access(a, p, lim, trusted)
        hp = has_pin(pid)
        allowed = not (no and no.get("limit"))
        owner = _profile_owner(p, a.user)
        row = {"id": pid, "name": p.get("name"), "kids": _is_kids(p), "hasPin": hp,
               "pinRequired": bool(not trusted and (hp or (_needs_setup(owner) and not a.local))),
               "needsSetup": bool(not hp and _needs_setup(owner)), "open": no is None, "allowed": allowed}
        if p.get("owner") != a.uid:
            row["given"] = True
        out.append(row)
    with _lock:
        cur = _load()["current"].get(key)
    dev = getattr(a, "device", None)
    return {"device": {"id": dev.get("id") if dev else None, "local": bool(a.local), "trusted": trusted, "limits": _public(lim)},
            "profiles": [x for x in out if x["allowed"]], "current": cur if any(x["id"] == cur and x["open"] for x in out) else None,
            "settings": _settings_view(), "canSetLimits": bool(admin_level(a.user) and not _is_limited(lim))}


def _open(a, body):
    p = next((x for x in _device_profiles(a) if str(x.get("id")) == str(body.get("profile"))), None)
    if p is None:
        raise _bad("Unknown profile", 404)
    pid = str(p["id"])
    lim = _limits_of(a)
    trusted = _trusted(a)
    no = _access(a, p, lim, trusted)
    if no and no.get("limit"):
        raise _Err(403, no)
    key = _devkey(a)
    if trusted:
        pass
    elif has_pin(pid):
        fk = "pin|" + key + "|" + pid
        wait = max(_throttled(fk), _throttled("pinall|" + pid, PIN_ALL_TRIES, PIN_ALL_WINDOW))
        if wait:
            raise _Err(429, {"error": "Too many wrong PINs. Try again in a few minutes.", "retryAfter": wait})
        pin = body.get("pin")
        if pin in (None, ""):
            raise _Err(403, {"error": "Enter this profile's PIN.", "pin": "required", "profile": pid})
        with _lock:
            rec = _load()["pins"].get(pid)
        if not _check_pin(pin, rec):
            left = _fail(fk)
            _fail("pinall|" + pid)
            raise _Err(403, {"error": "That PIN isn't right.", "pin": "wrong", "triesLeft": left, "profile": pid})
        _fails.pop(fk, None)
    elif no:                                    # setup-required
        raise _Err(403, no)
    return {"ok": True, "profile": pid, "expires": _grant(key, pid)}


def _close(a, body):
    key = _devkey(a)
    pid = body.get("profile")
    with _lock:
        d = _load()
        for g in [g for g in d["grants"] if g.startswith(key + "|") and (not pid or g == key + "|" + str(pid))]:
            d["grants"].pop(g)
        if not pid or d["current"].get(key) == str(pid):
            d["current"].pop(key, None)
        _save()
    return {"ok": True}


def _prove(a, pid, body, first_ok_local=True):
    """The caller knows the current PIN or the account password (this computer may set a first PIN without)."""
    key = "prove|" + _devkey(a) + "|" + str(pid)
    wait = _throttled(key)
    if wait:
        raise _Err(429, {"error": "Too many wrong tries. Try again in a few minutes.", "retryAfter": wait})
    with _lock:
        rec = _load()["pins"].get(str(pid))
    if rec and body.get("currentPin") not in (None, "") and _check_pin(body.get("currentPin"), rec):
        _fails.pop(key, None)
        return
    if _password_ok(a.user, body.get("password")):
        _fails.pop(key, None)
        return
    if not rec and a.local and first_ok_local:
        return
    if body.get("currentPin") in (None, "") and body.get("password") in (None, ""):
        raise _Err(403, {"error": "Enter the current PIN or your account password.", "proof": "required"})
    _fail(key)
    raise _Err(403, {"error": "That PIN or password isn't right.", "proof": "wrong"})


def _set_pin(a, body):
    p = _own_profile(a, body.get("profile"))
    pid = str(p["id"])
    if _limits_of(a)["noSettings"]:
        raise _Err(403, {"error": "This device can't change settings.", "limit": "settings"})
    pin = body.get("pin")
    removing = pin in (None, "")
    if not removing:
        try:
            new = _hash_pin(pin)
        except ValueError as e:
            raise _bad(str(e))
    _prove(a, pid, body)
    if removing:
        if _needs_setup(a.user):
            raise _Err(409, {"error": "Owner and admin profiles need a PIN. Turn that rule off in Settings first.",
                             "pin": "required-for-admins"})
        with _lock:
            d = _load()
            d["pins"].pop(pid, None)
            _save()
        _log(a, "Profile PIN removed", pid)
        return {"ok": True, "hasPin": False}
    with _lock:
        d = _load()
        d["pins"][pid] = new
        key = _devkey(a)
        for g in [g for g in d["grants"] if g.endswith("|" + pid) and g != key + "|" + pid]:
            d["grants"].pop(g)                  # every other device has to enter the new PIN
        _save()
    exp = _grant(_devkey(a), pid)
    _log(a, "Profile PIN set", pid)
    return {"ok": True, "hasPin": True, "expires": exp}


def _reset_pin(a, body):
    pid = str(body.get("profile") or "")
    p = next((x for x in _profiles() if str(x.get("id")) == pid), None)
    if p is None:
        raise _bad("Unknown profile", 404)
    acc = _acc()
    if _limits_of(a)["noSettings"]:
        raise _Err(403, {"error": "This device can't change settings.", "limit": "settings"})
    if p.get("owner") == a.uid:
        key = "prove|" + _devkey(a) + "|" + pid
        wait = _throttled(key)
        if wait:
            raise _Err(429, {"error": "Too many wrong tries. Try again in a few minutes.", "retryAfter": wait})
        if not _password_ok(a.user, body.get("password")):
            if body.get("password") not in (None, ""):
                _fail(key)
            raise _Err(403, {"error": "Enter your account password to reset this PIN.", "proof": "required"})
        _fails.pop(key, None)
    else:
        target = acc.get_user(p.get("owner")) if p.get("owner") else None
        if not (admin_level(a.user) and target is not None and _rank(a.user) > _rank(target)):
            raise _Err(403, {"error": "Only the owner or an admin can reset someone else's PIN."})
    with _lock:
        d = _load()
        d["pins"].pop(pid, None)
        for g in [g for g in d["grants"] if g.endswith("|" + pid)]:
            d["grants"].pop(g)
        _save()
    _log(a, "Profile PIN reset", pid)
    return {"ok": True, "hasPin": False}


def _trust(a, body):
    if not (a.local or _trusted(a)):
        raise _Err(403, {"error": "Do this from a device you already trust, or on the computer that runs Nimbus.",
                         "trust": "untrusted"})
    on = bool(body.get("trusted"))
    target = body.get("device")
    with _lock:
        d = _load()
        if target in (None, ""):
            if not a.local:
                raise _bad("Name the device to trust.")
            d["localTrusted"][str(a.uid)] = on
        else:
            dev = next((x for x in _all_devices() if x["id"] == str(target)), None)
            if dev is None or dev.get("userId") != a.uid:
                raise _bad("Unknown device", 404)
            rec = dict(_rec(d, dev))
            rec.update(trusted=on, c=dev.get("created") or 0)
            d["devices"][dev["id"]] = rec
        _save()
    _log(a, "Device %s" % ("trusted" if on else "no longer trusted"))
    return {"ok": True, "trusted": on}


def _devices(a):
    acc = _acc()
    every = admin_level(a.user)
    names = {u["id"]: u.get("name") for u in acc.list_users()}
    cur = (getattr(a, "device", None) or {}).get("id")
    out = []
    for dev in _all_devices():
        if not every and dev.get("userId") != a.uid:
            continue
        row = {"id": dev["id"], "userId": dev.get("userId"), "userName": names.get(dev.get("userId")),
               "name": dev.get("name"), "platform": dev.get("platform"), "lastSeen": dev.get("lastSeen"),
               "current": dev["id"] == cur}
        row.update(device_summary(dev))
        out.append(row)
    return {"devices": out}


def _need_setter(a):
    if not admin_level(a.user):
        raise _Err(403, {"error": "Only the owner or an admin can do that."})
    if _is_limited(_limits_of(a)):
        raise _Err(403, {"error": "This device has limits, so it can't change them.", "limit": "settings"})


def _set_device(a, body):
    _need_setter(a)
    dev = next((x for x in _all_devices() if x["id"] == str(body.get("device") or "")), None)
    if dev is None:
        raise _bad("Unknown device", 404)
    acc = _acc()
    target = acc.get_user(dev.get("userId"))
    if dev.get("userId") != a.uid and (a.user or {}).get("role") != "owner" and not _rank(a.user) > _rank(target):
        raise _Err(403, {"error": "You can only limit devices of people ranked below you."})
    ho = _deps.get("handoff")
    lock_change = None
    if "allowedProfiles" in body:
        ap = body.get("allowedProfiles")
        if ap is not None:
            if not isinstance(ap, list) or len(ap) > 20:
                raise _bad("allowedProfiles is a list of profile ids, or null.")
            own = {str(p.get("id")) for p in _profiles_of(dev.get("userId"))}
            ap = [str(x) for x in ap]
            if any(x not in own for x in ap):
                raise _bad("Those profiles don't belong to this device's account.")
            ap = sorted(set(ap))
        if ho is not None:                       # the list itself is stored by handoff.py (one source of truth)
            try:
                if ap is None:
                    mode, pids = ho.device_set(dev)
                    own = {str(p.get("id")) for p in _profiles_of(dev.get("userId"))}
                    ho.set_device(dev["id"], "all", [x for x in pids if x not in own])
                else:
                    ho.set_device(dev["id"], "listed", ap)
            except ValueError as e:
                raise _bad(str(e))
        lock_change = ap
    with _lock:
        d = _load()
        rec = dict(_rec(d, dev))
        rec["c"] = dev.get("created") or 0
        if "allowedProfiles" in body:
            rec.pop("allowedProfiles", None)
            if lock_change is None:
                rec.pop("lockProfiles", None)
            else:
                rec["lockProfiles"] = True
                if ho is None:
                    rec["allowedProfiles"] = lock_change
        for k in LIMIT_KEYS:
            if k in body:
                if not isinstance(body.get(k), bool):
                    raise _bad("%s is true or false." % k)
                if body[k]:
                    rec[k] = True
                else:
                    rec.pop(k, None)
        d["devices"][dev["id"]] = rec
        _save()
    lim = _norm_limits(rec, dev)
    with _lock:
        d = _load()
        key = "dev:%s:%s" % (dev["id"], dev.get("created") or 0)
        cur = d["current"].get(key)
        if cur and lim["_usable"] is not None and cur not in lim["_usable"]:
            d["current"].pop(key, None)
            _save()
    _log(a, "Device limits changed: %s" % (dev.get("name") or dev["id"]))
    return dict({"ok": True, "device": dev["id"]}, **device_summary(dev))


def _settings(a, body):
    _need_setter(a)
    if isinstance(body.get("strictPinSetup"), bool) and "requirePinForAdmins" not in body:
        with _lock:
            d = _load()
            d["settings"]["strictPinSetup"] = body["strictPinSetup"]
            _save()
        return {"ok": True, "strictPinSetup": body["strictPinSetup"]}
    if "requirePinForAdmins" not in body or not isinstance(body.get("requirePinForAdmins"), bool):
        raise _bad("requirePinForAdmins is true or false.")
    on = body["requirePinForAdmins"]
    if not on:
        key = "prove|" + _devkey(a) + "|settings"
        wait = _throttled(key)
        if wait:
            raise _Err(429, {"error": "Too many wrong tries. Try again in a few minutes.", "retryAfter": wait})
        if body.get("iUnderstand") is not True:
            raise _Err(400, {"error": "Confirm that you understand the risk.", "confirm": "required"})
        if not _password_ok(a.user, body.get("password")):
            if body.get("password") not in (None, ""):
                _fail(key)
            raise _Err(403, {"error": "Enter your account password to turn this off.", "proof": "required"})
        _fails.pop(key, None)
    with _lock:
        d = _load()
        d["settings"]["requirePinForAdmins"] = on
        _save()
    _log(a, "PIN for owner and admin profiles: %s" % ("required" if on else "TURNED OFF"))
    return {"ok": True, "requirePinForAdmins": on}


def _settings_view():
    with _lock:
        st = _load()["settings"]
        return {"requirePinForAdmins": bool(st.get("requirePinForAdmins", True)), "strictPinSetup": bool(st.get("strictPinSetup"))}


def _route(h, a, url, path):
    acc = _acc()
    try:
        get = h.command in ("GET", "HEAD")
        if get:
            if path == "/api/limits/state":
                out = _state(a)
            elif path == "/api/limits/devices":
                out = _devices(a)
            elif path == "/api/limits/settings":
                out = _settings_view()
            else:
                acc._send(h, {"error": "Unknown endpoint"}, 404)
                return True
        elif h.command == "POST":
            try:
                body = acc._body(h, 8192)
            except Exception as e:
                acc._send(h, {"error": getattr(e, "msg", "Expected JSON.")}, getattr(e, "code", 400))
                return True
            fn = {"/api/limits/open": _open, "/api/limits/close": _close, "/api/limits/pin": _set_pin,
                  "/api/limits/pin/reset": _reset_pin, "/api/limits/trust": _trust, "/api/limits/device": _set_device,
                  "/api/limits/settings": _settings}.get(path)
            if fn is None:
                acc._send(h, {"error": "Unknown endpoint"}, 404)
                return True
            origin = h.headers.get("Origin")         # browsers: same-site only (cookies are SameSite=Lax, belt and braces)
            host = (h.headers.get("Host") or "").lower()
            if origin and origin.lower() not in ("http://" + host, "https://" + host):
                acc._send(h, {"error": "Cross-site request refused."}, 403)
                return True
            out = fn(a, body)
        else:
            acc._drain(h)
            acc._send(h, {"error": "Method not allowed"}, 405)
            return True
        acc._send(h, out)
    except _Err as e:
        hd = [("Retry-After", str(e.body["retryAfter"]))] if e.body.get("retryAfter") else []
        try:
            acc._send(h, e.body, e.code, hd)
        except (BrokenPipeError, ConnectionResetError):
            pass
    except (BrokenPipeError, ConnectionResetError):
        pass
    except Exception as e:
        try:
            acc._send(h, {"error": "Limits error: %s" % e}, 500)
        except Exception:
            pass
    return True
