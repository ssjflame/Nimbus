"""Parental controls for Nimbus (Python 3.9, stdlib only).

Two halves:
  * pure rules  - the UK-style rating ladder, decide(), layered decisions and a JSON scrubber. No I/O.
  * a small store - restrictions per ACCOUNT (set by an owner / co-owner on anyone ranked below them) and per
    PROFILE (set by the account holder), profile PINs and "this device is locked to that profile" records,
    kept in DATA_DIR/parental.json.

A restriction record:
  {"maxRating": "U"|"PG"|"12"|"15"|"18"|None, "kids": bool, "hideUnrated": bool|None,
   "allow": [{"key": "movie:603", "title": "...", "year": 1999}], "block": [...same...], "pin": {"salt","hash"}|None}

Title keys: "movie:<tmdb id>" / "show:<tmdb id>" when the title is matched on TMDB, else "lib:<library id>".
"""
import copy
import hashlib
import hmac
import json
import os
import re
import threading
import time
from pathlib import Path

# ------------------------------------------------------------------ the ladder
LADDER = ("U", "PG", "12", "15", "18")           # what a limit can be set to
_LEVEL = {"U": 0, "PG": 1, "12A": 2, "12": 2, "15": 3, "18": 4, "R18": 4}
KIDS_DEFAULT = "PG"                              # a Kids profile with no explicit limit
RANK = {"owner": 4, "admin": 3, "coowner": 3, "member": 1}
CONTROLLERS = ("owner", "admin", "coowner")
MAX_LIST = 500                                   # allow / block entries per record
PIN_TRIES, PIN_WINDOW = 5, 300


def level(cert):
    """0 (U) .. 4 (18) for a UK certificate as the rest of Nimbus normalises them; None when it isn't one."""
    if cert is None:
        return None
    return _LEVEL.get(str(cert).strip().upper().replace(" ", ""))


def clean_limit(value):
    """A limit as stored: one of LADDER, or None for "no limit". 12A is the same step as 12."""
    if value in (None, "", "none", "None", "off", "all"):
        return None
    v = str(value).strip().upper().replace(" ", "")
    if v == "12A":
        v = "12"
    if v == "R18":
        v = "18"
    if v not in LADDER:
        raise ValueError("Pick an age rating: U, PG, 12, 15 or 18")
    return v


def title_key(kind, tmdb_id=None, lib_id=None):
    """Canonical key used by the allow / block lists."""
    k = "show" if str(kind) in ("show", "tv", "series") else "movie"
    try:
        if tmdb_id not in (None, "", 0, "0"):
            return "%s:%d" % (k, int(tmdb_id))
    except (TypeError, ValueError):
        pass
    return "lib:" + str(lib_id) if lib_id else None


def key_of(item):
    """Key of a title-shaped dict ({"id", "type", "tmdbId"?}); None when it isn't one."""
    if not isinstance(item, dict):
        return None
    tid = item.get("id")
    if isinstance(tid, str):
        m = re.fullmatch(r"tmdb:(movie|show|tv):(\d+)", tid)
        if m:
            return title_key(m.group(1), m.group(2))
    return title_key(item.get("type"), item.get("tmdbId"), tid if isinstance(tid, str) else None)


def _clean_keys(items):
    out, seen = [], set()
    for it in items or []:
        if isinstance(it, str):
            it = {"key": it}
        if not isinstance(it, dict):
            continue
        key = str(it.get("key") or "")
        if not re.fullmatch(r"(?:movie|show):\d{1,10}|lib:[^\x00-\x1f]{1,400}", key) or key in seen:
            continue
        seen.add(key)
        e = {"key": key}
        if it.get("title"):
            e["title"] = re.sub(r"[\x00-\x1f<>]", "", str(it["title"]))[:120]
        try:
            if it.get("year"):
                e["year"] = int(it["year"])
        except (TypeError, ValueError):
            pass
        out.append(e)
        if len(out) >= MAX_LIST:
            break
    return out


def normalize(r):
    """Any stored / posted record -> a complete, safe one (never raises on junk; bad limits become None)."""
    r = r if isinstance(r, dict) else {}
    try:
        limit = clean_limit(r.get("maxRating"))
    except ValueError:
        limit = None
    hide = r.get("hideUnrated")
    out = {"maxRating": limit, "kids": bool(r.get("kids")),
           "hideUnrated": None if hide is None else bool(hide),
           "allow": _clean_keys(r.get("allow")), "block": _clean_keys(r.get("block"))}
    pin = r.get("pin")
    out["pin"] = pin if isinstance(pin, dict) and pin.get("hash") and pin.get("salt") else None
    return out


def is_active(r):
    """Does this record restrict anything at all?"""
    if not r:
        return False
    return bool(r.get("maxRating") or r.get("kids") or r.get("hideUnrated") or r.get("block"))


def effective_limit(r):
    """The rating limit in force: the explicit one, or PG for a Kids record without one. None = no limit."""
    if not r:
        return None
    if r.get("maxRating"):
        return r["maxRating"]
    return KIDS_DEFAULT if r.get("kids") else None


def hides_unrated(r):
    """Unrated titles are hidden when asked to, and by default in Kids mode."""
    if not r:
        return False
    if r.get("hideUnrated") is not None:
        return bool(r["hideUnrated"])
    return bool(r.get("kids"))


def decide(key, cert, r, known=True):
    """One record against one title -> (allowed, reason).

    key   - title key (may be None for something that can't be identified)
    cert  - its UK-normalised certificate, or None when it has none
    known - False when the certificate simply hasn't been looked up yet (fail closed while a limit applies)
    Order: block list > allow list > rating limit > unrated rule.
    Reasons: "open", "allowed", "blocked", "rating", "unrated", "pending", "ok".
    """
    if not r:
        return True, "open"
    if key:
        if any(e.get("key") == key for e in r.get("block") or ()):
            return False, "blocked"
        if any(e.get("key") == key for e in r.get("allow") or ()):
            return True, "allowed"
    limit = effective_limit(r)
    hide = hides_unrated(r)
    if not limit and not hide:
        return True, "open"
    lv = level(cert)
    if lv is None:
        if not known:
            return False, "pending"
        return (False, "unrated") if hide else (True, "ok")
    if limit and lv > _LEVEL[limit]:
        return False, "rating"
    return True, "ok"


def decide_all(key, cert, layers, known=True):
    """Every layer (account, profile) must allow it. An allow-list entry only overrides its own layer."""
    for r in layers or ():
        ok, why = decide(key, cert, r, known)
        if not ok:
            return False, why
    return True, "ok"


def needs_rating(layers):
    """True when a decision can depend on the certificate (so it is worth looking one up)."""
    return any(effective_limit(r) or hides_unrated(r) for r in layers or ())


def restricts(layers):
    return any(is_active(r) for r in layers or ())


def combined_limit(layers):
    """The strictest limit across layers (for the UI: "this profile shows up to 12")."""
    lims = [effective_limit(r) for r in layers or () if effective_limit(r)]
    return min(lims, key=lambda x: _LEVEL[x]) if lims else None


# ------------------------------------------------------------------ scrubbing JSON answers
def is_title(d):
    """A title card / details object as every Nimbus endpoint shapes them."""
    return isinstance(d, dict) and d.get("type") in ("movie", "show") and isinstance(d.get("id"), str) and "title" in d


def collect_titles(obj, out=None, depth=0):
    """Every title-shaped dict anywhere inside a JSON-like answer."""
    out = [] if out is None else out
    if depth > 12:
        return out
    if isinstance(obj, dict):
        if is_title(obj):
            out.append(obj)
        for v in obj.values():
            if isinstance(v, (dict, list)):
                collect_titles(v, out, depth + 1)
    elif isinstance(obj, list):
        for v in obj:
            if isinstance(v, (dict, list)):
                collect_titles(v, out, depth + 1)
    return out


_GONE = object()


def scrub(obj, allowed, depth=0):
    """A copy of obj without the titles `allowed(title_dict)` refuses: dropped from lists, None as dict values.
    Rows ({"items": [...]} inside a "rows" list) that end up empty are dropped too. Never mutates obj."""
    out = _scrub(obj, allowed, depth)
    return None if out is _GONE else out


def _scrub(obj, allowed, depth):
    if depth > 12:
        return obj
    if isinstance(obj, dict):
        if is_title(obj) and not allowed(obj):
            return _GONE
        new = {}
        for k, v in obj.items():
            if isinstance(v, (dict, list)):
                v2 = _scrub(v, allowed, depth + 1)
                if v2 is _GONE:
                    v2 = None
                elif k == "rows" and isinstance(v2, list):
                    v2 = [r for r in v2 if not (isinstance(r, dict) and isinstance(r.get("items"), list) and not r["items"]
                                                and _had_items(v, r))]
                new[k] = v2
            else:
                new[k] = v
        return new
    if isinstance(obj, list):
        res = []
        for v in obj:
            if isinstance(v, (dict, list)):
                v2 = _scrub(v, allowed, depth + 1)
                if v2 is _GONE:
                    continue
                res.append(v2)
            else:
                res.append(v)
        return res
    return obj


def _had_items(before_rows, row):
    """Only drop a row that the scrub emptied (rows that were empty to begin with are left alone)."""
    key = row.get("key") or row.get("title")
    for b in before_rows:
        if isinstance(b, dict) and (b.get("key") or b.get("title")) == key:
            return bool(b.get("items"))
    return True


# ------------------------------------------------------------------ PINs
def hash_pin(pin, salt=None):
    pin = str(pin or "")
    if not re.fullmatch(r"\d{4,8}", pin):
        raise ValueError("A PIN is 4 to 8 digits")
    salt = salt or os.urandom(16).hex()
    h = hashlib.pbkdf2_hmac("sha256", pin.encode("utf-8"), bytes.fromhex(salt), 120000).hex()
    return {"salt": salt, "hash": h}


def check_pin(pin, rec):
    if not rec or not rec.get("hash") or not rec.get("salt"):
        return False
    try:
        got = hash_pin(pin, rec["salt"])["hash"]
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(got, rec["hash"])


# ------------------------------------------------------------------ roles
def rank(role):
    return RANK.get(str(role or ""), 0)


def can_control(actor_role, target_role):
    """Owners and co-owners set parental controls on anyone ranked strictly below them."""
    return actor_role in CONTROLLERS and rank(actor_role) > rank(target_role)


# ------------------------------------------------------------------ the store
_lock = threading.RLock()
_file = None
_cache = None
_fails = {}      # lock key -> [times of wrong PINs]


def init(data_dir):
    global _file, _cache
    with _lock:
        _file = Path(data_dir) / "parental.json"
        _cache = None
        _fails.clear()


def _blank():
    return {"v": 1, "users": {}, "profiles": {}, "locks": {}}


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
    if _file is None:
        return
    _file.parent.mkdir(parents=True, exist_ok=True)
    tmp = _file.with_name(_file.name + ".%s.tmp" % "%d-%d" % (os.getpid(), threading.get_ident()))
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(_cache, fh, separators=(",", ":"))
    os.replace(str(tmp), str(_file))


def any_rules():
    """Cheap test used on every request: is anything configured at all?"""
    with _lock:
        d = _load()
        return bool(d["users"] or d["profiles"] or d["locks"])


def user_rules(uid):
    with _lock:
        r = _load()["users"].get(str(uid)) if uid else None
        return normalize(r) if r else None


def profile_rules(pid, kids_flag=False):
    """Stored rules for a profile; the profile's own Kids switch (profiles.json) turns Kids mode on too."""
    with _lock:
        r = _load()["profiles"].get(str(pid)) if pid else None
    if not r and not kids_flag:
        return None
    out = normalize(r or {})
    if kids_flag:
        out["kids"] = True
    return out


def public(r):
    """A record as the page may see it: no PIN hash, just whether one is set."""
    if not r:
        r = normalize({})
    out = {k: copy.deepcopy(r.get(k)) for k in ("maxRating", "kids", "hideUnrated", "allow", "block")}
    out["hasPin"] = bool(r.get("pin"))
    out["limit"] = effective_limit(r)
    out["hidesUnrated"] = hides_unrated(r)
    out["active"] = is_active(r)
    return out


def _merge(old, body, allow_pin):
    """Apply the fields present in body onto the stored record. Raises ValueError on a bad value."""
    new = normalize(old or {})
    if "maxRating" in body:
        new["maxRating"] = clean_limit(body.get("maxRating"))
    if "kids" in body:
        new["kids"] = bool(body.get("kids"))
    if "hideUnrated" in body:
        new["hideUnrated"] = None if body.get("hideUnrated") is None else bool(body.get("hideUnrated"))
    for k in ("allow", "block"):
        if k in body:
            if not isinstance(body.get(k), list):
                raise ValueError("Expected a list of titles")
            new[k] = _clean_keys(body[k])
    blocked = {e["key"] for e in new["block"]}
    new["allow"] = [e for e in new["allow"] if e["key"] not in blocked]   # a title can't be on both lists
    if allow_pin:
        if body.get("clearPin"):
            new["pin"] = None
        elif body.get("pin") not in (None, ""):
            new["pin"] = hash_pin(body["pin"])
    return new


def set_user_rules(uid, body):
    with _lock:
        d = _load()
        new = _merge(d["users"].get(str(uid)), body or {}, allow_pin=False)
        new["pin"] = None
        if is_active(new) or new["allow"]:
            d["users"][str(uid)] = new
        else:
            d["users"].pop(str(uid), None)
        _save()
        return new


def set_profile_rules(pid, body):
    with _lock:
        d = _load()
        new = _merge(d["profiles"].get(str(pid)), body or {}, allow_pin=True)
        if is_active(new) or new["allow"] or new["pin"]:
            d["profiles"][str(pid)] = new
        else:
            d["profiles"].pop(str(pid), None)
        _save()
        return new


def forget_user(uid):
    with _lock:
        d = _load()
        if d["users"].pop(str(uid), None) is not None:
            _save()


def forget_profile(pid):
    with _lock:
        d = _load()
        hit = d["profiles"].pop(str(pid), None) is not None
        for dev in [k for k, v in d["locks"].items() if v.get("profile") == str(pid)]:
            d["locks"].pop(dev)
            hit = True
        if hit:
            _save()


# ---- device locks: "this device is in profile X until the PIN is entered"
def locked_profile(device):
    with _lock:
        rec = _load()["locks"].get(str(device)) if device else None
        return rec.get("profile") if rec else None


def lock(device, pid):
    with _lock:
        d = _load()
        d["locks"][str(device)] = {"profile": str(pid), "t": int(time.time())}
        if len(d["locks"]) > 2000:   # oldest first
            for k in sorted(d["locks"], key=lambda x: d["locks"][x].get("t", 0))[:len(d["locks"]) - 2000]:
                d["locks"].pop(k)
        _save()


def unlock(device, pin=None, force=False):
    """Leave a locked profile. A profile with a PIN needs it (5 wrong tries -> wait 5 minutes).
    Returns (ok, error, retry_after)."""
    with _lock:
        d = _load()
        rec = d["locks"].get(str(device))
        if not rec:
            return True, None, None
        prof = d["profiles"].get(rec.get("profile")) or {}
        pinrec = prof.get("pin") if isinstance(prof.get("pin"), dict) else None
        if pinrec and not force:
            now = time.time()
            fails = [t for t in _fails.get(str(device), []) if now - t < PIN_WINDOW]
            if len(fails) >= PIN_TRIES:
                return False, "Too many wrong PINs. Try again in a few minutes.", int(PIN_WINDOW - (now - fails[0])) + 1
            if not check_pin(pin, pinrec):
                fails.append(now)
                _fails[str(device)] = fails
                return False, "That PIN isn't right", None
            _fails.pop(str(device), None)
        d["locks"].pop(str(device), None)
        _save()
        return True, None, None


def verify_profile_pin(pid, pin):
    with _lock:
        prof = _load()["profiles"].get(str(pid)) or {}
        return check_pin(pin, prof.get("pin"))


def profile_has_pin(pid):
    with _lock:
        prof = _load()["profiles"].get(str(pid)) or {}
        return bool(isinstance(prof.get("pin"), dict) and prof["pin"].get("hash"))


# ====================================================================== HTTP glue (wired up by server.py)
# deps (all callables): meta_cached(kind, tmdb) -> meta|None, fetch_meta(kind, tmdb), titles() -> library titles,
# lib_cert(title) -> cert|None, load_profiles(), accounts (module), legacy_manage(h) -> bool, user_by_id(uid),
# users() -> [public users], verify_password(uid, pw) -> bool, activity (module), online() -> bool
_deps = {}
_titles_cache = {"at": 0.0, "val": None}
_LOOKUP_CAP, _LOOKUP_SECONDS = 80, 8.0
_pending_meta = set()
_pending_lock = threading.Lock()


def wire(**deps):
    _deps.clear()
    _deps.update(deps)
    _titles_cache.update(at=0.0, val=None)
    _prof_cache.update(sig=None, val=[])


def _dep(name):
    return _deps.get(name)


def _auth(h):
    return getattr(h, "auth", None)


def _user(h):
    a = _auth(h)
    return a.user if a is not None and getattr(a, "active", False) else None


def device_key(h):
    """What a profile lock is tied to: the signed-in device, else "this computer" (per user when accounts are on)."""
    a = _auth(h)
    dev = getattr(a, "device", None) if a is not None else None
    if dev and dev.get("id"):
        return "dev:" + str(dev["id"])
    u = _user(h)
    if u is not None:
        return "local:" + u["id"]
    if a is not None and getattr(a, "local", False):
        return "local:"
    return "lan:" + str(h.client_address[0]) + ":" + re.sub(r"[^A-Za-z0-9.\-\[\]:]", "", h.headers.get("Host", ""))[:80]


_prof_cache = {"sig": None, "val": []}


def _profiles():
    """All profiles. Re-read only when profiles.json changes (this runs on every request)."""
    load = _dep("load_profiles")
    if not load:
        return []
    pf = _dep("profiles_file")
    sig = None
    if pf is not None:
        try:
            st = os.stat(str(pf))
            sig = (st.st_mtime_ns, st.st_size)
        except OSError:
            sig = ("missing",)
        if sig == _prof_cache["sig"]:
            return _prof_cache["val"]
    try:
        val = load() or []
    except Exception:
        val = []
    if sig is not None:
        _prof_cache.update(sig=sig, val=val)
    return val


def _profile(pid):
    return next((p for p in _profiles() if p.get("id") == pid), None) if pid else None


def _request_profile(h, url=None):
    """(profile id, hard) - hard when this device is locked to it; otherwise whatever the page says it is using."""
    cached = getattr(h, "_pc_profile", None)
    if cached is not None:
        return cached
    locked = locked_profile(device_key(h))
    if locked and _profile(locked) is None:      # the profile was deleted: the lock goes with it
        forget_profile(locked)
        locked = None
    if locked:
        out = (locked, True)
    else:
        pid = (h.headers.get("X-Nimbus-Profile") or "").strip()
        if not pid:
            try:
                import urllib.parse as _up
                q = _up.parse_qs((url.query if url is not None else _up.urlparse(h.path).query) or "")
                pid = (q.get("p") or [""])[0]
            except Exception:
                pid = ""
        p = _profile(pid) if re.fullmatch(r"p\d{1,12}", pid or "") else None
        u = _user(h)
        if p is not None and u is not None and p.get("owner") not in (None, u["id"]) and not _given(h, p):
            p = None
        out = (p["id"] if p else None, False)
    h._pc_profile = out
    return out


def _given(h, p):
    """A profile of another account that this device was given (handoff.py): its limits still apply here."""
    try:
        import handoff
        a = getattr(h, "auth", None)
        return bool(a is not None and a.device is not None and handoff.may_use(a, p["id"]))
    except Exception:
        return False


def begin(h):
    """Start of every request (handlers are reused on keep-alive connections)."""
    h._pc_profile = None
    h._pc_layers = None


def layers(h, url=None):
    """The restriction records in force for this request: the account's, then the profile's."""
    cached = getattr(h, "_pc_layers", None)
    if cached is not None:
        return cached
    out = []
    if any_rules() or any(p.get("kids") for p in _profiles()):
        u = _user(h)
        if u is not None:
            r = user_rules(u["id"])
            if r and (is_active(r) or r["allow"]):
                out.append(r)
        pid, _hard = _request_profile(h, url)
        if pid:
            p = _profile(pid) or {}
            r = profile_rules(pid, bool(p.get("kids")))
            if r and (is_active(r) or r["allow"]):
                out.append(r)
        if not any(is_active(r) for r in out):   # allow-lists alone restrict nothing
            out = []
    h._pc_layers = out
    return out


def _cert_of(kind, tmdb, item=None):
    """(certificate or None, known?) from the ratings cache and from what the card itself carries - the stricter
    of the two when they disagree, so nothing is ever shown with a badge above the limit."""
    own = None
    if isinstance(item, dict):
        ar = item.get("ageRating")
        if isinstance(ar, dict) and level(ar.get("cert")) is not None:
            own = ar["cert"]
    cached, have = None, False
    mc = _dep("meta_cached")
    if tmdb and mc:
        try:
            m = mc(kind, tmdb)
        except Exception:
            m = None
        if m:
            have = True
            c = (m.get("ageRating") or {}).get("cert")
            cached = c if level(c) is not None else None
    if own is not None and cached is not None:
        return (own if level(own) >= level(cached) else cached), True
    if own is not None or cached is not None:
        return (own if own is not None else cached), True
    if have or not tmdb:
        return None, True       # looked up and unrated, or an unmatched home video: genuinely unrated
    return None, False          # matched on TMDB but not looked up yet


def _lookup(pairs):
    """Fetch missing certificates now (bounded), so a restricted page doesn't come back empty the first time."""
    fetch, online = _dep("fetch_meta"), _dep("online")
    pairs = list(dict.fromkeys(pairs))[:_LOOKUP_CAP]
    if not pairs or not fetch or (online and not online()):
        return
    import concurrent.futures
    ex = concurrent.futures.ThreadPoolExecutor(max_workers=8)
    try:
        futs = [ex.submit(fetch, k, t) for k, t in pairs]
        concurrent.futures.wait(futs, timeout=_LOOKUP_SECONDS)
    except Exception:
        pass
    finally:
        ex.shutdown(wait=False)


def _item_ids(item):
    key = key_of(item)
    kind = tmdb = None
    if key and not key.startswith("lib:"):
        kind, tmdb = key.split(":")
        tmdb = int(tmdb)
    return key, kind, tmdb


def title_allowed(h, item, url=None):
    ls = layers(h, url)
    if not ls:
        return True
    key, kind, tmdb = _item_ids(item)
    cert, known = _cert_of(kind, tmdb, item)
    if not known and needs_rating(ls):
        _lookup([(kind, tmdb)])
        cert, known = _cert_of(kind, tmdb, item)
    return decide_all(key, cert, ls, known)[0]


def filter_json(h, obj):
    """Called from send_json: strip every title this request may not see. No-op for unrestricted requests."""
    try:
        ls = layers(h)
        if not ls or not isinstance(obj, (dict, list)):
            return obj
        titles = collect_titles(obj)
        if not titles:
            return obj
        if needs_rating(ls):
            need = []
            for t in titles:
                key, kind, tmdb = _item_ids(t)
                if tmdb and not _cert_of(kind, tmdb, t)[1]:
                    need.append((kind, tmdb))
            _lookup(need)

        def ok(t):
            key, kind, tmdb = _item_ids(t)
            cert, known = _cert_of(kind, tmdb, t)
            return decide_all(key, cert, ls, known)[0]
        out = scrub(obj, ok)
        return out if out is not None else {"error": "Not available on this profile", "restricted": True}
    except Exception:
        # fail closed: a bug here must never leak a filtered title
        return {"error": "Parental controls error", "restricted": True}


def _library_titles():
    now = time.time()
    if _titles_cache["val"] is None or now - _titles_cache["at"] > 5:
        fn = _dep("titles")
        try:
            _titles_cache.update(at=now, val=fn() if fn else [])
        except Exception:
            _titles_cache.update(at=now, val=[])
    return _titles_cache["val"]


def title_for_ref(ref):
    """Library title that owns a library id or a file path inside it (longest folder match)."""
    ref = str(ref or "").strip("/")
    if not ref:
        return None
    if ref.startswith("linked:"):       # a file on a linked device (linked.py knows which merged title owns it)
        fn = _dep("linked_title")
        try:
            return fn(ref) if fn else None
        except Exception:
            return None
    best, best_len = None, -1
    for t in _library_titles():
        for i in [t.get("id")] + list(t.get("copies") or []) + list(t.get("merged") or []) + [p.get("videoPath") for p in t.get("parts") or []]:
            if not i:
                continue
            if i == ref:
                return t
            base = i.split("/~show/")[0]
            if (ref == base or ref.startswith(base + "/")) and len(base) > best_len:
                best, best_len = t, len(base)
    return best


def ref_allowed(h, ref=None, kind=None, tmdb=None, url=None):
    """Is a title addressed by library id / file path / TMDB id visible to this request? Unknown refs fail closed."""
    ls = layers(h, url)
    if not ls:
        return True
    if ref and not tmdb:
        m = re.fullmatch(r"tmdb:(movie|show|tv):(\d+)", str(ref))
        if m:
            kind, tmdb = m.group(1), m.group(2)
    if tmdb:
        try:
            tmdb = int(tmdb)
        except (TypeError, ValueError):
            return False
        return title_allowed(h, {"id": "tmdb:%s:%d" % ("show" if kind in ("show", "tv") else "movie", tmdb),
                                 "type": "show" if kind in ("show", "tv") else "movie", "tmdbId": tmdb, "title": ""}, url)
    t = title_for_ref(ref)
    if t is None:
        return False
    item = dict(t)
    lc = _dep("lib_cert")
    if lc and not (isinstance(item.get("ageRating"), dict) and item["ageRating"].get("cert")):
        try:
            c = lc(t)
            if c:
                item["ageRating"] = {"cert": c}
        except Exception:
            pass
    return title_allowed(h, item, url)


# path -> how its title is addressed: ("lib", query param) | ("tmdb", type param or fixed kind, id param) | ("any", id param, tmdb param)
_GATES = {
    "/api/catalog/details": ("tmdb", "type", "id"),
    "/api/catalog/season": ("tmdb", "=show", "id"),
    "/api/play": ("lib", "v"), "/api/stream": ("lib", "v"), "/api/thumb": ("lib", "v"), "/api/subtrack": ("lib", "v"),
    "/api/mediainfo": ("lib", "id"), "/api/markers": ("lib", "id"), "/api/bars": ("lib", "video"),
    "/api/subs/list": ("lib", "video"), "/api/subs/search": ("lib", "video"), "/api/subs/syncstatus": ("lib", "path"),
    "/api/markers/prefetch": ("lib", "title"), "/api/encode/tracks": ("lib", "id"),
    "/api/shows/missing": ("any", "id", "tmdb"), "/api/prowlarr/episode": ("any", "id", "tmdb"),
    "/api/prowlarr/complete": ("any", "id", "tmdb"),
}
_LOCKED_WRITES = ("/api/profiles", "/api/parental/user", "/api/parental/profile", "/api/config", "/api/backup/import")


def _deny(h, msg="Not available on this profile", extra=None, code=403):
    out = {"error": msg, "restricted": True}
    out.update(extra or {})
    try:
        h.send_json(out, code)
    except (BrokenPipeError, ConnectionResetError):
        pass
    return True


def _drain(h):
    try:
        n = int(h.headers.get("Content-Length") or 0)
        if 0 < n <= 1 << 20:
            h.rfile.read(n)
        elif n > 0:
            h.close_connection = True
    except Exception:
        h.close_connection = True


def handle(h):
    """One call per GET / POST, right after the accounts gate. True = answered here."""
    import urllib.parse as _up
    begin(h)
    url = _up.urlparse(h.path)
    path = _up.unquote(url.path)
    try:
        pid, hard = _request_profile(h, url)
        if hard:      # this device is inside a restricted profile until its PIN is entered
            qs = {k: v[0] for k, v in _up.parse_qs(url.query or "").items()}
            if qs.get("p") and qs["p"] != pid:
                if h.command == "POST":
                    _drain(h)
                return _deny(h, "This device is locked to a profile. Enter its PIN to switch.", {"locked": pid})
            if h.command not in ("GET", "HEAD") and path in _LOCKED_WRITES:
                _drain(h)
                return _deny(h, "This device is locked to a profile. Enter its PIN first.", {"locked": pid})
    except (BrokenPipeError, ConnectionResetError):
        return True
    if route(h, url, path):
        return True
    return gate(h, url, path)


def gate(h, url, path):
    """Call after the accounts gate in do_GET / do_POST. True = the request was refused here."""
    try:
        import urllib.parse as _up
        qs = {k: v[0] for k, v in _up.parse_qs(url.query or "").items()}
        ls = layers(h, url)
        if not ls:
            _note_play(h, path, qs)
            return False
        ok = True
        g = _GATES.get(path) if h.command in ("GET", "HEAD") else None
        if g:
            if g[0] == "lib":
                ok = ref_allowed(h, qs.get(g[1], ""), url=url)
            elif g[0] == "tmdb":
                # /api/catalog/details: show / tv / series are a show, anything else a film (server.catalog_kind)
                kind = g[1][1:] if g[1].startswith("=") else ("show" if str(qs.get(g[1]) or "").strip().lower() in ("show", "tv", "series") else "movie")
                ok = ref_allowed(h, kind=kind, tmdb=qs.get(g[2]), url=url)
            else:
                ok = ref_allowed(h, qs.get(g[1]) or None, kind="show", tmdb=qs.get(g[2]) or None, url=url)
        elif h.command in ("GET", "HEAD") and (path.startswith("/media/") or path.startswith("/subs/")):
            ok = ref_allowed(h, path.split("/", 2)[2], url=url)
        if not ok:
            return _deny(h)
        _note_play(h, path, qs)
        return False
    except (BrokenPipeError, ConnectionResetError):
        return True
    except Exception:
        try:
            return _deny(h, "Parental controls error", code=500)
        except Exception:
            return True


# ---------------------------------------------------------------- activity hooks
def _who(h):
    u = _user(h)
    return (u["id"], u.get("name")) if u else (None, None)


def note(h, kind, tid=None, title=None, detail=None, profile=None):
    act = _dep("activity")
    if not act:
        return None
    uid, name = _who(h)
    if profile is None:
        try:
            profile = _request_profile(h)[0]
        except Exception:
            profile = None
    try:
        return act.log(kind, user=uid, user_name=name, profile=profile, tid=tid, title=title, detail=detail)
    except Exception:
        return None


def _note_play(h, path, qs):
    if h.command != "GET" or path not in ("/api/play", "/api/stream"):
        return
    ref = qs.get("v") or ""
    t = title_for_ref(ref)
    if not t:
        return
    detail = None
    if t.get("type") == "show":
        for e in t.get("episodes") or []:
            if ref and str(e.get("video") or "").endswith(ref) or e.get("id") == ref:
                detail = "S%sE%s" % (e.get("season"), e.get("episode"))
                break
    note(h, "watch", tid=key_of(t) or t.get("id"), title=t.get("title"), detail=detail)


# ---------------------------------------------------------------- API
def _role(h):
    u = _user(h)
    return u.get("role") if u else None


def _is_controller(h):
    """May use the parental screens at all: owner / co-owner with accounts; the host computer without."""
    if _user(h) is not None:
        return _role(h) in CONTROLLERS
    a = _auth(h)
    if a is not None and getattr(a, "active", False):
        return False
    lm = _dep("legacy_manage")
    return bool(lm and lm(h))


def _target_user(uid):
    f = _dep("user_by_id")
    try:
        return f(uid) if f and uid else None
    except Exception:
        return None


def _may_control_user(h, target):
    u = _user(h)
    return bool(u and target and can_control(u.get("role"), target.get("role")))


def _body(h, limit=65536):
    try:
        n = int(h.headers.get("Content-Length") or 0)
    except ValueError:
        n = 0
    if n <= 0:
        return {}
    if n > limit:
        h.close_connection = True
        raise ValueError("Too much data")
    try:
        b = json.loads(h.rfile.read(n).decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise ValueError("Expected JSON")
    if not isinstance(b, dict):
        raise ValueError("Expected a JSON object")
    return b


def _profiles_of(uid):
    ps = _profiles()
    return [p for p in ps if p.get("owner") == uid] if uid else [p for p in ps if not p.get("owner")]


def _profile_view(p):
    return {"id": p["id"], "name": p.get("name"), "kids": bool(p.get("kids")),
            "rules": public(profile_rules(p["id"], bool(p.get("kids"))))}


def _me(h, url):
    pid, hard = _request_profile(h, url)
    ls = layers(h, url)
    u = _user(h)
    acct = user_rules(u["id"]) if u else None
    return {"restricted": restricts(ls), "limit": combined_limit(ls),
            "hidesUnrated": any(hides_unrated(r) for r in ls),
            "profile": pid, "locked": pid if hard else None,
            "lockedHasPin": bool(hard and profile_has_pin(pid)),
            "account": {"limit": effective_limit(acct), "active": is_active(acct)} if acct else None,
            "canControl": _is_controller(h), "ladder": list(LADDER),
            "profiles": [_profile_view(p) for p in _profiles_of(u["id"] if u else None)]}


def route(h, url, path):
    """Answers /api/parental* and /api/activity*. True = handled."""
    if not (path == "/api/parental" or path.startswith("/api/parental/") or path == "/api/activity" or
            path.startswith("/api/activity/")):
        return False
    import urllib.parse as _up
    qs = {k: v[0] for k, v in _up.parse_qs(url.query or "").items()}
    try:
        a = _auth(h)
        if a is not None and getattr(a, "active", False) and _user(h) is None:
            if h.command == "POST":
                _drain(h)
            h.send_json({"error": "Sign in first", "auth": "required"}, 401)
            return True
        if h.command == "GET":
            if path == "/api/parental/me":
                h.send_json(_me(h, url))
            elif path == "/api/parental":
                h.send_json(_get_rules(h, qs))
            elif path == "/api/activity":
                h.send_json(_activity(h, qs))
            else:
                h.send_json({"error": "Unknown"}, 404)
            return True
        if h.command != "POST":
            h.send_json({"error": "Unknown"}, 404)
            return True
        body = _body(h)
        if path == "/api/parental/enter":
            h.send_json(_enter(h, url, body))
        elif path == "/api/parental/leave":
            ok, err, retry = unlock(device_key(h), body.get("pin"))
            if not ok:
                out = {"error": err}
                if retry:
                    out["retryAfter"] = retry
                h.send_json(out, 429 if retry else 403)
            else:
                h._pc_profile = h._pc_layers = None
                h.send_json({"ok": True, "locked": None})
        elif path == "/api/parental/user":
            h.send_json(_set_user(h, body))
        elif path == "/api/parental/profile":
            h.send_json(_set_profile(h, body))
        elif path == "/api/activity/log":
            kind = body.get("kind")
            if kind not in ("download", "watch", "add"):
                raise ValueError("kind is download, watch or add")
            if kind == "add":   # "added to the server" is only true of someone who can add to it
                may = _dep("legacy_manage")
                if _user(h) is not None and may and not may(h):
                    raise PermissionError("Only people who can add to the server log that")
            e = note(h, kind, tid=body.get("id"), title=body.get("title"), detail=body.get("detail"),
                     profile=body.get("profile") if _profile(body.get("profile")) else None)
            h.send_json({"ok": True, "logged": bool(e)})
        else:
            h.send_json({"error": "Unknown"}, 404)
    except PermissionError as e:
        h.send_json({"error": str(e) or "Not allowed"}, 403)
    except ValueError as e:
        h.send_json({"error": str(e)}, 400)
    except (BrokenPipeError, ConnectionResetError):
        pass
    return True


def _get_rules(h, qs):
    u = _user(h)
    uid = qs.get("user") or (u["id"] if u else None)
    if u is None:                                   # no accounts: the host computer manages the profiles
        if not _is_controller(h):
            raise PermissionError("Parental controls are managed on the computer running Nimbus")
        return {"user": None, "profiles": [_profile_view(p) for p in _profiles()], "canEditAccount": False}
    target = u if uid == u["id"] else _target_user(uid)
    if target is None:
        raise ValueError("Unknown user")
    mine = target["id"] == u["id"]
    if not mine and not _may_control_user(h, target):
        raise PermissionError("You can only manage people ranked below you")
    return {"user": {"id": target["id"], "name": target.get("name"), "role": target.get("role"),
                     "rules": public(user_rules(target["id"]))},
            "profiles": [_profile_view(p) for p in _profiles_of(target["id"])],
            "canEditAccount": not mine and _may_control_user(h, target)}


def _set_user(h, body):
    target = _target_user(body.get("user"))
    if target is None:
        raise ValueError("Unknown user")
    if not _may_control_user(h, target):
        raise PermissionError("Only an owner or co-owner can set this, for people ranked below them")
    new = set_user_rules(target["id"], body)
    return {"ok": True, "rules": public(new)}


def _set_profile(h, body):
    p = _profile(body.get("profile"))
    if p is None:
        raise ValueError("Unknown profile")
    u = _user(h)
    controller = False
    if u is None:
        if not _is_controller(h):
            raise PermissionError("Parental controls are managed on the computer running Nimbus")
    else:
        owner = p.get("owner")
        if owner == u["id"]:
            pass
        else:
            target = _target_user(owner)
            if not _may_control_user(h, target):
                raise PermissionError("That profile belongs to someone else")
            controller = True
    if profile_has_pin(p["id"]) and not controller:
        ok = verify_profile_pin(p["id"], body.get("currentPin"))
        if not ok and u is not None and body.get("password"):
            vp = _dep("verify_password")
            ok = bool(vp and vp(u["id"], body.get("password")))
        if not ok:
            raise PermissionError("Enter this profile's PIN" + (" (or your account password)" if u is not None else "") + " to change its controls")
    new = set_profile_rules(p["id"], body)
    return {"ok": True, "profile": dict(_profile_view(p), rules=public(dict(new, kids=new["kids"] or bool(p.get("kids")))))}


def _enter(h, url, body):
    pid = body.get("profile")
    p = _profile(pid)
    if p is None:
        raise ValueError("Unknown profile")
    u = _user(h)
    if u is not None and p.get("owner") != u["id"] and not _given(h, p):
        raise PermissionError("That profile belongs to someone else")
    dev = device_key(h)
    cur = locked_profile(dev)
    if cur and cur != pid:
        ok, err, retry = unlock(dev, body.get("pin"))
        if not ok:
            raise PermissionError(err)
    r = profile_rules(pid, bool(p.get("kids")))
    if r and is_active(r):
        lock(dev, pid)
        locked = pid
    else:
        locked = None
    h._pc_profile = h._pc_layers = None
    return {"ok": True, "locked": locked, "hasPin": profile_has_pin(pid) if locked else False,
            "limit": effective_limit(r) if r else None}


def _activity(h, qs):
    act = _dep("activity")
    if not _is_controller(h) or not act:
        raise PermissionError("Only an owner or co-owner can see activity")
    u = _user(h)
    users = []
    fn = _dep("users")
    if u is not None and fn:
        try:
            users = [x for x in fn() if x["id"] == u["id"] or can_control(u.get("role"), x.get("role"))]
        except Exception:
            users = []
    allowed = {x["id"] for x in users}
    want = qs.get("user") or None
    if u is not None and want and want not in allowed:
        raise PermissionError("You can only see people ranked below you")
    events = act.query(user=want, profile=qs.get("profile") or None, kind=qs.get("kind") or None,
                       since=qs.get("since"), before=qs.get("before"), limit=qs.get("limit") or 200)
    if u is not None and not want:
        events = [e for e in events if e.get("user") in allowed or e.get("user") is None]
    names = {p["id"]: p.get("name") for p in _profiles()}
    return {"events": events, "users": users,
            "profiles": [{"id": p["id"], "name": p.get("name"), "owner": p.get("owner")} for p in _profiles()
                         if u is None or p.get("owner") in allowed], "profileNames": names}
