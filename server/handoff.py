"""Profiles on devices, profile hand-off and roaming profiles.

Three things, all built on accounts.py (which says who is calling) and sync.py (which merges state):

1. Which profiles a DEVICE may use. A device is in one of two modes:
     all     every profile of the account it is signed in to, plus profiles it was given (the default)
     listed  only the listed profiles - a family TV that shows Family and Kids, a phone given one profile
   A given profile may belong to another account. It can be used (state, sync, play) but not renamed or deleted
   from that device. Only the top two ranks (owner and the rank under it) or this computer change a device's set.

2. Hand-off: a signed-in device shows a 6-digit code; a device that already uses the profile, a top-two-rank
   person or this computer approves, and the profile is added to the asking device. Codes live 5 minutes, work
   once and die after 5 wrong guesses.

3. Roaming: every profile has a stable uuid. /api/profiles/export gives a bundle (look, picture, ratings, lists,
   preferences - never watch positions, which are file paths on one server); /api/profiles/import creates or
   merges it under the caller's own account on another server. The client carries the bundle; servers never
   talk to each other. Afterwards the client keeps the "portable" keys equal through /api/sync?portable=1.

Stdlib only, Python 3.9 (and the LibreSSL build macOS ships: nothing here needs scrypt or TLS 1.3).
"""
import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
import urllib.parse
from pathlib import Path

REQ_TTL = 300                # seconds a hand-off code lives
REQ_TRIES = 5                # wrong codes (server-wide) before a live request dies
MAX_REQS = 200
MAX_BUNDLE_BYTES = 6 * 1024 * 1024
MAX_PORTABLE = 20000         # keys in one bundle
PORTABLE = ("rating/", "like/", "pref/", "list/", "item/")
PATHS = ("/api/handoff/", "/api/profiles/export", "/api/profiles/import", "/api/profiles/find")
_PID = re.compile(r"p\d{1,12}")
_UUID = re.compile(r"[0-9a-f]{32}")

_lock = threading.RLock()
_deps = {}
_file = [None]
_cache = [None]
_reqs = {}                   # id -> {code, device, user, created, expires, tries, status, want, profile}


class Refuse(Exception):
    def __init__(self, code, msg):
        super().__init__(msg)
        self.code, self.msg = code, msg


# ---------------------------------------------------------------- storage
def init(data_dir, **deps):
    """deps: accounts (module), avatars (module), load_profiles, save_profiles, profile_lock, sync_pull(pid, since, limit),
    sync_push(pid, body), new_profile_id(everyone) -> pid, clean_name(str) -> str, colors, faces, max_profiles."""
    with _lock:
        _file[0] = Path(data_dir) / "handoff.json"
        _cache[0] = None
        _deps.clear()
        _deps.update(deps)
        _deps["data_dir"] = Path(data_dir)
        _reqs.clear()
    acc = deps.get("accounts")
    if acc is not None and hasattr(acc, "set_profile_access"):
        acc.set_profile_access(may_use)


def _blank():
    # v 2: a newly signed-in device starts with NO profiles ("ask"); devices paired before that keep what they had.
    return {"v": 0, "secret": "", "settings": {"newDevices": "ask", "askSince": 0}, "devices": {}}


def _load():
    if _cache[0] is None:
        d = None
        try:
            if _file[0] is not None and _file[0].exists():
                d = json.loads(_file[0].read_text("utf-8"))
        except Exception:
            d = None
        if not isinstance(d, dict):
            d = _blank()
        d.setdefault("settings", {})
        if d["settings"].get("newDevices") not in ("all", "ask"):
            d["settings"]["newDevices"] = "ask"
        d["settings"].setdefault("askSince", 0)
        if not isinstance(d.get("devices"), dict):
            d["devices"] = {}
        _cache[0] = d
    return _cache[0]


def migrate():
    """Once per data folder (marked v 2): every device that is paired NOW gets an explicit entry that keeps exactly
    what it can use today, and - unless someone chose "all" on purpose - devices signed in from now on start with no
    profiles. Safe to call often; does nothing after the first time. Never call it while holding _lock's caller's
    accounts lock in the other order: it takes the accounts lock first, then ours."""
    with _lock:
        if _load().get("v") == 2:
            return
    acc = _acc()
    try:
        devs = acc.list_devices() if acc is not None and hasattr(acc, "list_devices") else []
    except Exception:
        devs = []
    with _lock:
        d = _load()
        if d.get("v") == 2:
            return
        s = d["settings"]
        was_ask = d.get("v") == 1 and s.get("newDevices") == "ask" and int(s.get("askSince") or 0) > 0
        for x in devs:
            if x.get("id") in d["devices"]:
                continue
            if was_ask and int(x.get("created") or 0) >= int(s.get("askSince") or 0):
                d["devices"][x["id"]] = {"mode": "listed", "profiles": []}     # already started empty under v 1
            else:
                d["devices"][x["id"]] = {"mode": "all", "profiles": []}
        if not s.get("explicit"):
            s["newDevices"] = "all" if os.environ.get("NIMBUS_NEW_DEVICES") == "all" else "ask"
        s["askSince"] = 0            # every device without an entry is new from here on
        d["v"] = 2
        if _file[0] is not None:
            _save()


def _save():
    d = _load()
    f = _file[0]
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_name("%s.%d.%s.tmp" % (f.name, os.getpid(), secrets.token_hex(4)))
    tmp.write_text(json.dumps(d, separators=(",", ":")), "utf-8")
    try:
        os.chmod(str(tmp), 0o600)
    except OSError:
        pass
    tmp.replace(f)


def _secret():
    d = _load()
    if not re.fullmatch(r"[0-9a-f]{64}", str(d.get("secret") or "")):
        d["secret"] = secrets.token_hex(32)
        _save()
    return bytes.fromhex(d["secret"])


# ---------------------------------------------------------------- profiles
def _profiles():
    load = _deps.get("load_profiles")
    return load() if load else []


def ensure_uuids():
    """Give every profile a stable uuid (once). Returns the profile list."""
    load, save, lock = _deps.get("load_profiles"), _deps.get("save_profiles"), _deps.get("profile_lock")
    if not load:
        return []
    ps = load()
    if all(_UUID.fullmatch(str(p.get("uuid") or "")) for p in ps) or not save:
        return ps
    with (lock or _lock):
        ps = load()
        changed = False
        for p in ps:
            if not _UUID.fullmatch(str(p.get("uuid") or "")):
                p["uuid"] = secrets.token_hex(16)
                changed = True
        if changed:
            save(ps)
    return ps


def _acc():
    return _deps.get("accounts")


def _top_two(user):
    acc = _acc()
    if acc is None or not user:
        return False
    ranks = sorted(set(getattr(acc, "_RANK", {}).values()))
    floor = ranks[-2] if len(ranks) >= 2 else (ranks[-1] if ranks else 0)
    return acc.rank(user) >= floor and floor > 0


def _is_local(a):
    return bool(a is not None and a.active and a.local and a.loopback)


def _may_manage(a):
    """Change which profiles a device has: this computer, or the top two ranks."""
    return _is_local(a) or bool(a is not None and a.user and a.device is not None and _top_two(a.user)) \
        or bool(a is not None and a.user and a.device is None and a.local)


def _entry(dev):
    """(mode, [pid]) for an accounts device record."""
    d = _load()
    e = d["devices"].get(dev["id"])
    if isinstance(e, dict) and e.get("mode") in ("all", "listed"):
        return e["mode"], [p for p in (e.get("profiles") or []) if isinstance(p, str)]
    s = d["settings"]
    if s.get("newDevices") == "ask" and int(dev.get("created") or 0) >= int(s.get("askSince") or 0):
        return "listed", []
    return "all", []


def device_set(dev):
    """(mode, [pid]) for an accounts device RECORD (no device listing). For limits.py."""
    if not dev or not dev.get("id"):
        return "all", []
    migrate()
    with _lock:
        return _entry(dev)


def device_profiles(device_id):
    """{"mode", "profiles"} for a device id, or None when the device is unknown. For limits / UI code."""
    dev = _device(device_id)
    if dev is None:
        return None
    migrate()
    with _lock:
        mode, pids = _entry(dev)
    return {"mode": mode, "profiles": pids}


def _device(device_id):
    acc = _acc()
    if acc is None or not hasattr(acc, "list_devices"):
        return None
    return next((x for x in acc.list_devices() if x.get("id") == device_id), None)


def usable(a, profiles=None):
    """The profile records this request may use, each with given=True when it isn't the caller's own."""
    ps = profiles if profiles is not None else _profiles()
    if a is None or not getattr(a, "active", False):
        return [dict(p) for p in ps]
    if not a.user:
        return []
    uid = a.uid
    own = [dict(p) for p in ps if p.get("owner") == uid]
    if a.device is None:                      # this computer acting as the owner
        return own
    migrate()
    with _lock:
        mode, pids = _entry(a.device)
    by = {p.get("id"): p for p in ps}
    if mode == "all":
        extra = [dict(by[i], given=True) for i in pids if i in by and by[i].get("owner") != uid]
        return own + extra
    out = []
    for i in pids:
        if i in by:
            p = dict(by[i])
            if p.get("owner") != uid:
                p["given"] = True
            out.append(p)
    return out


def may_use(a, pid):
    """accounts.py asks this for every ?p= ; parental.py for X-Nimbus-Profile."""
    if a is None or not getattr(a, "active", False):
        return True
    if not isinstance(pid, str) or not _PID.fullmatch(pid):
        return False
    return any(p.get("id") == pid for p in usable(a))


def visible(h):
    """What GET /api/profiles answers."""
    a = getattr(h, "auth", None)
    ps = ensure_uuids()
    return usable(a, ps)


def set_device(device_id, mode, profiles):
    """Record a device's mode and list. Raises ValueError on bad input."""
    if mode not in ("all", "listed"):
        raise ValueError("mode must be all or listed")
    if _device(device_id) is None:
        raise ValueError("Unknown device")
    known = {p.get("id") for p in _profiles()}
    pids = []
    for p in (profiles or []):
        if not isinstance(p, str) or p not in known:
            raise ValueError("Unknown profile")
        if p not in pids:
            pids.append(p)
    if len(pids) > 40:
        raise ValueError("Too many profiles for one device")
    migrate()
    with _lock:
        _load()["devices"][device_id] = {"mode": mode, "profiles": pids}
        _save()
    return {"mode": mode, "profiles": pids}


def _grant(dev, pid):
    migrate()
    with _lock:
        mode, pids = _entry(dev)
        if pid not in pids:
            pids.append(pid)
        _load()["devices"][dev["id"]] = {"mode": mode, "profiles": pids}
        _save()


def check_profile_action(h, body):
    """Before POST /api/profiles. A 'listed' device may only touch the profiles on its list, and may only create a
    profile when it already holds every profile of its account (so: a new person's first device, or their main one)."""
    a = getattr(h, "auth", None)
    if a is None or not a.active or a.device is None or not a.user:
        return
    migrate()
    with _lock:
        mode, pids = _entry(a.device)
    if mode != "listed":
        return
    act = body.get("action") if isinstance(body, dict) else None
    if act == "create":
        # allowed on a person's own main device: one that already holds every profile of its account (a new
        # person's first device holds all zero of them). A device still waiting to be given a profile can't make more.
        if any(p.get("owner") == a.uid and p.get("id") not in pids for p in _profiles()):
            raise PermissionError("This device can only use the profiles chosen for it. Add your profile from a device that has it.")
    elif act in ("update", "delete"):
        if body.get("id") not in pids:
            raise PermissionError("This device can't change that profile.")


def after_profile_action(h, body, result, before_ids):
    """After POST /api/profiles: a profile a 'listed' device just made is added to its list; the answer lists what
    the device may use (so given profiles don't vanish from the picker after an edit)."""
    a = getattr(h, "auth", None)
    if a is None or not a.active or not a.user or not isinstance(result, dict):
        return result
    if a.device is not None and isinstance(body, dict) and body.get("action") == "create":
        with _lock:
            mode, _ = _entry(a.device)
        if mode == "listed":
            for p in result.get("profiles") or []:
                if p.get("id") not in before_ids and p.get("owner") == a.uid:
                    _grant(a.device, p["id"])
    out = dict(result)
    out["profiles"] = usable(a, ensure_uuids())
    return out


# ---------------------------------------------------------------- hand-off requests
def _public_profile(p):
    out = {k: p.get(k) for k in ("id", "name", "color", "face", "kids", "avatar", "uuid") if p.get(k) is not None}
    if p.get("given"):
        out["given"] = True
    return out


def _prune(now=None):
    now = now or time.time()
    for rid in [r for r, q in _reqs.items() if q["expires"] + 600 < now]:
        _reqs.pop(rid, None)
    for q in _reqs.values():
        if q["status"] == "pending" and q["expires"] < now:
            q["status"] = "expired"


def _fmt(code):
    return code[:3] + " " + code[3:]


def _find_profile(ref):
    ps = ensure_uuids()
    if isinstance(ref, str) and _PID.fullmatch(ref):
        return next((p for p in ps if p.get("id") == ref), None)
    if isinstance(ref, str) and _UUID.fullmatch(ref):
        return next((p for p in ps if p.get("uuid") == ref), None)
    return None


def _req_start(a, body):
    if a.device is None:
        raise Refuse(400, "This computer already has every profile. Ask from the device that needs one.")
    want = None
    ref = body.get("profile")
    if ref is not None:
        p = _find_profile(ref)
        if p is None:
            raise Refuse(404, "That profile isn't on this server.")
        want = p["id"]
    now = time.time()
    with _lock:
        _prune(now)
        for q in _reqs.values():          # one live request per device
            if q["device"] == a.device["id"] and q["status"] == "pending":
                q["status"] = "expired"
        if len(_reqs) >= MAX_REQS:
            raise Refuse(429, "Too many requests are waiting. Try again in a few minutes.")
        live = {q["code"] for q in _reqs.values() if q["status"] == "pending"}
        code = "%06d" % secrets.randbelow(1000000)
        while code in live:
            code = "%06d" % secrets.randbelow(1000000)
        rid = "h" + secrets.token_hex(8)
        _reqs[rid] = {"code": code, "device": a.device["id"], "deviceName": a.device.get("name") or "Device",
                      "platform": a.device.get("platform") or "", "user": a.uid, "userName": a.user.get("name") or "",
                      "created": now, "expires": now + REQ_TTL, "tries": 0, "status": "pending", "want": want,
                      "profile": None}
    return {"id": rid, "code": _fmt(code), "expires": int(now + REQ_TTL)}


def _req_status(a, rid):
    with _lock:
        _prune()
        q = _reqs.get(rid)
        if q is None or a.device is None or q["device"] != a.device["id"]:
            raise Refuse(404, "Unknown request")
        out = {"status": q["status"], "expires": int(q["expires"])}
        pid = q.get("profile")
    if out["status"] == "approved" and pid:
        p = next((x for x in usable(a, ensure_uuids()) if x.get("id") == pid), None)
        if p is not None:
            out["profile"] = _public_profile(p)
    return out


def _sees_all(a):
    return _is_local(a) or _top_two(a.user) or (a.device is None and a.local)


def _pending(a):
    with _lock:
        _prune()
        out = []
        for rid, q in _reqs.items():
            if q["status"] != "pending":
                continue
            if not (_sees_all(a) or q["user"] == a.uid):
                continue
            if a.device is not None and q["device"] == a.device["id"]:
                continue
            item = {"id": rid, "deviceName": q["deviceName"], "platform": q["platform"], "userName": q["userName"],
                    "hint": "…" + q["code"][-2:], "expires": int(q["expires"])}
            if q.get("want"):
                p = _find_profile(q["want"])
                if p is not None and may_use(a, p["id"]):
                    item["profile"] = _public_profile(p)
            out.append(item)
    return {"requests": out}


def _approve(a, body):
    pid = body.get("profile")
    code = re.sub(r"\D", "", str(body.get("code") or ""))
    rid = body.get("id")
    with _lock:
        _prune()
        q = None
        if code:
            if len(code) != 6:
                raise Refuse(400, "Enter the 6-digit code shown on the other device.")
            q = next((x for x in _reqs.values() if x["status"] == "pending" and hmac.compare_digest(x["code"], code)), None)
            if q is None:
                for x in _reqs.values():      # a wrong guess counts against every live code
                    if x["status"] == "pending":
                        x["tries"] += 1
                        if x["tries"] >= REQ_TRIES:
                            x["status"] = "expired"
                raise Refuse(400, "That code isn't right, or it has expired. Check the other device.")
        elif isinstance(rid, str):
            q = _reqs.get(rid)
            if q is None or q["status"] != "pending":
                raise Refuse(404, "That request has expired. Ask again on the other device.")
            if not (_sees_all(a) or q["user"] == a.uid):
                raise Refuse(403, "Enter the code shown on the other device.")
        else:
            raise Refuse(400, "Enter the 6-digit code shown on the other device.")
        if pid is None:
            pid = q.get("want")
        p = _find_profile(pid) if pid else None
        if p is None:
            raise Refuse(400, "Choose which profile to add.")
        # who may hand this profile over: a device that itself uses it, the top two ranks, or this computer
        if not (_sees_all(a) or (a.device is not None and may_use(a, p["id"]))):
            raise Refuse(403, "Only a device that already has this profile, or the server's owner, can add it.")
        dev = _device(q["device"])
        if dev is None:
            q["status"] = "expired"
            raise Refuse(404, "That device has been signed out.")
        _grant(dev, p["id"])
        q["status"], q["profile"] = "approved", p["id"]
        name = q["deviceName"]
    return {"ok": True, "device": {"id": dev["id"], "name": name}, "profile": _public_profile(p)}


def _deny(a, body):
    rid = body.get("id")
    with _lock:
        _prune()
        q = _reqs.get(rid) if isinstance(rid, str) else None
        if q is None or q["status"] != "pending":
            raise Refuse(404, "That request has expired.")
        mine = a.device is not None and q["device"] == a.device["id"]
        if not (mine or _sees_all(a) or q["user"] == a.uid):
            raise Refuse(403, "Not yours to refuse.")
        q["status"] = "denied"
    return {"ok": True}


# ---------------------------------------------------------------- devices (admin view)
def _devices_view():
    acc = _acc()
    devs = acc.list_devices() if acc is not None and hasattr(acc, "list_devices") else []
    names = {u["id"]: u.get("name") for u in (acc.list_users() if acc is not None else [])}
    known = {p.get("id") for p in _profiles()}
    out = []
    migrate()
    with _lock:
        d = _load()
        ids = {x["id"] for x in devs}
        stale = [k for k in d["devices"] if k not in ids]
        for k in stale:
            d["devices"].pop(k, None)
        if stale:
            _save()
        for x in devs:
            mode, pids = _entry(x)
            pids = [p for p in pids if p in known]
            out.append({"id": x["id"], "name": x.get("name"), "platform": x.get("platform"), "userId": x.get("userId"),
                        "userName": names.get(x.get("userId")), "mode": mode,
                        "profiles": pids if mode == "listed" else [], "extra": pids if mode == "all" else []})
        return {"devices": out, "newDevices": d["settings"]["newDevices"]}


def _set_settings(body):
    v = body.get("newDevices")
    if v not in ("all", "ask"):
        raise Refuse(400, "newDevices must be all or ask")
    migrate()
    acc = _acc()
    devs_now = acc.list_devices() if acc is not None and hasattr(acc, "list_devices") else []
    with _lock:
        s = _load()["settings"]
        if v != s.get("newDevices"):
            entries = _load()["devices"]       # devices that exist now keep exactly what they have
            for x in devs_now:
                if x["id"] not in entries:
                    mode, pids = _entry(x)
                    entries[x["id"]] = {"mode": mode, "profiles": pids}
        s["newDevices"] = v
        s["explicit"] = True
        _save()
    return {"ok": True, "newDevices": v}


# ---------------------------------------------------------------- roaming: export / import
def is_portable(key):
    return isinstance(key, str) and key.startswith(PORTABLE)


def _sign(bundle):
    body = {k: v for k, v in bundle.items() if k != "sig"}
    raw = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hmac.new(_secret(), raw, hashlib.sha256).hexdigest()


def _server_info():
    acc = _acc()
    try:
        info = acc.server_info() if acc is not None else {}
    except Exception:
        info = {}
    return {"id": str(info.get("id") or ""), "name": str(info.get("name") or "")}


def export_bundle(a, pid):
    p = next((x for x in usable(a, ensure_uuids()) if x.get("id") == pid), None)
    if p is None:
        raise Refuse(403, "Unknown profile")
    bundle = {"v": 1, "kind": "nimbus-profile", "uuid": p["uuid"], "name": p.get("name") or "",
              "color": int(p.get("color") or 0), "face": int(p.get("face") or 0), "kids": bool(p.get("kids")),
              "exported": int(time.time() * 1000), "source": _server_info()}
    ref = str(p.get("avatar") or "")
    av = _deps.get("avatars")
    if ref.startswith("up:") and av is not None:
        f = av.file_for(_deps["data_dir"], ref[3:])
        if f is not None:
            data = f.read_bytes()
            bundle["avatar"] = {"data": base64.b64encode(data).decode("ascii"), "type": av.TYPES.get(f.suffix[1:], "")}
    elif ref:
        bundle["avatar"] = {"ref": ref}
    pull = _deps.get("sync_pull")
    portable = []
    if pull:
        since = ""
        for _ in range(100):
            page = pull(pid, since, 2000)
            for c in page.get("changes") or []:
                if is_portable(c.get("k")) and not c.get("del") and "v" in c:
                    portable.append({"k": c["k"], "v": c["v"], "t": c.get("t") or 0})
            since = page.get("cursor") or ""
            if not page.get("more"):
                break
    bundle["portable"] = portable[:MAX_PORTABLE]
    bundle["sig"] = _sign(bundle)
    return {"bundle": bundle}


def _clean_bundle(b):
    if not isinstance(b, dict) or b.get("kind") != "nimbus-profile":
        raise Refuse(400, "That isn't a Nimbus profile.")
    if b.get("v") != 1:
        raise Refuse(400, "This profile was made by a newer Nimbus. Update this server first.")
    uuid = str(b.get("uuid") or "")
    if not _UUID.fullmatch(uuid):
        raise Refuse(400, "That profile is damaged (no id).")
    clean = _deps.get("clean_name") or (lambda s: str(s).strip()[:20])
    name = clean(b.get("name"))
    if not name:
        raise Refuse(400, "That profile has no name.")
    try:
        color = int(b.get("color") or 0) % int(_deps.get("colors") or 8)
        face = int(b.get("face") or 0) % int(_deps.get("faces") or 6)
    except (TypeError, ValueError):
        color = face = 0
    items = b.get("portable")
    if items is None:
        items = []
    if not isinstance(items, list) or len(items) > MAX_PORTABLE:
        raise Refuse(400, "That profile holds too much to bring over in one go.")
    out = []
    for c in items:
        if not isinstance(c, dict) or not is_portable(c.get("k")) or "v" not in c:
            continue
        t = c.get("t")
        if isinstance(t, bool) or not isinstance(t, (int, float)) or t < 0:
            t = 0
        out.append({"k": c["k"], "v": c["v"], "t": int(t)})
    # lists before their titles, so a title never arrives for a list that doesn't exist yet
    out.sort(key=lambda c: (0 if c["k"].startswith("list/") else 1))
    return {"uuid": uuid, "name": name, "color": color, "face": face, "kids": bool(b.get("kids")),
            "avatar": b.get("avatar"), "portable": out}


def _avatar_ref(av_field):
    av = _deps.get("avatars")
    if av is None or not isinstance(av_field, dict):
        return ""
    if isinstance(av_field.get("data"), str):
        data = av.decode_body({"data": av_field["data"]})     # size + base64 checks (ValueError)
        return av.store(_deps["data_dir"], data)               # sniff() validates type and dimensions
    ref = av_field.get("ref")
    if isinstance(ref, str) and ref.startswith("lib:"):
        return av.clean_ref(ref)
    return ""


def import_bundle(a, body):
    if not a.user:
        raise Refuse(401, "Sign in first.")
    raw = body.get("bundle")
    b = _clean_bundle(raw)
    src = raw.get("source") if isinstance(raw.get("source"), dict) else {}
    me = _server_info()
    if me["id"] and src.get("id") == me["id"]:
        if not hmac.compare_digest(str(raw.get("sig") or ""), _sign(raw)):
            raise Refuse(400, "That profile was changed on the way. Export it again.")
    load, save, lock = _deps.get("load_profiles"), _deps.get("save_profiles"), _deps.get("profile_lock")
    into = body.get("into")
    try:
        ref = _avatar_ref(b["avatar"])
    except ValueError as e:
        raise Refuse(400, str(e))
    created = False
    with (lock or _lock):
        everyone = load()
        mine = [p for p in everyone if p.get("owner") == a.uid]
        target = None
        if into is not None:
            target = next((p for p in mine if p.get("id") == into), None)
            if target is None:
                raise Refuse(403, "Unknown profile")
        if target is None:
            target = next((p for p in mine if p.get("uuid") == b["uuid"]), None)
        if target is None:
            cap = int(_deps.get("max_profiles") or 10)
            if len(mine) >= cap:
                raise Refuse(400, "You can have up to %d profiles" % cap)
            taken = any(p.get("uuid") == b["uuid"] for p in everyone)   # same profile already under another account here
            pid = _deps["new_profile_id"](everyone)
            target = {"id": pid, "name": b["name"], "color": b["color"], "face": b["face"], "kids": b["kids"],
                      "owner": a.uid, "uuid": secrets.token_hex(16) if taken else b["uuid"]}
            if ref:
                target["avatar"] = ref
            everyone.append(target)
            created = True
            save(everyone)
        elif b["kids"] and not target.get("kids"):
            target["kids"] = True            # bringing a kids profile never loosens it
            save(everyone)
        result = dict(target)
    if created and a.device is not None:
        with _lock:
            mode, _ = _entry(a.device)
        if mode == "listed":
            _grant(a.device, result["id"])
    merged = {"applied": 0, "superseded": 0, "rejected": 0}
    push = _deps.get("sync_push")
    if push and b["portable"]:
        tag = hashlib.sha256((b["uuid"] + ":" + me["id"]).encode()).hexdigest()[:10]
        items = b["portable"]
        for i in range(0, len(items), 2000):
            chunk = []
            for c in items[i:i + 2000]:
                cid = "imp-" + hashlib.sha256(("%s|%s|%s" % (tag, c["k"], c["t"])).encode("utf-8")).hexdigest()[:24]
                chunk.append({"id": cid, "k": c["k"], "v": c["v"], "t": c["t"]})
            try:
                out = push(result["id"], {"device": "import", "changes": chunk})
            except ValueError as e:
                raise Refuse(400, str(e))
            merged["applied"] += int(out.get("applied") or 0)
            merged["superseded"] += len(out.get("superseded") or [])
            merged["rejected"] += len(out.get("rejected") or [])
    return {"ok": True, "profile": _public_profile(result), "created": created, "merged": merged}


def _find(a, uuid):
    if not _UUID.fullmatch(uuid or ""):
        raise Refuse(400, "Send the profile's uuid.")
    ps = ensure_uuids()
    mine_all = usable(a, ps)
    p = next((x for x in ps if x.get("uuid") == uuid), None)
    here = any(x.get("uuid") == uuid for x in mine_all)
    return {"known": p is not None, "here": here, "mine": bool(p is not None and a.user and p.get("owner") == a.uid),
            "canRequest": bool(p is not None and not here and a.device is not None), "count": len(mine_all)}


# ---------------------------------------------------------------- HTTP
def handles(path):
    return path.startswith(PATHS[0]) or path in PATHS[1:]


def _read(h, limit):
    try:
        n = int(h.headers.get("Content-Length") or 0)
    except ValueError:
        n = -1
    if n < 0 or n > limit:
        h.close_connection = True
        h._handoff_read = True
        raise Refuse(413, "Too much data.")
    h._handoff_read = True
    if n == 0:
        return {}
    try:
        b = json.loads(h.rfile.read(n).decode("utf-8"))
    except Exception:
        raise Refuse(400, "Expected JSON.")
    if not isinstance(b, dict):
        raise Refuse(400, "Expected a JSON object.")
    return b


def route(h, url, path):
    """Returns True when the request was answered here. Call after accounts.gate()."""
    if not handles(path):
        return False
    a = getattr(h, "auth", None)
    method = h.command
    try:
        if a is None or not a.active:
            raise Refuse(409, "Set up an account on this server first.")
        if not a.user:
            raise Refuse(401, "Sign in first.")
        q = {k: v[0] for k, v in urllib.parse.parse_qs(url.query).items()}
        if path == "/api/profiles/export" and method in ("GET", "HEAD"):
            out = export_bundle(a, q.get("p") or "")
        elif path == "/api/profiles/import" and method == "POST":
            out = import_bundle(a, _read(h, MAX_BUNDLE_BYTES))
        elif path == "/api/profiles/find" and method in ("GET", "HEAD"):
            out = _find(a, q.get("uuid") or "")
        elif path == "/api/handoff/me" and method in ("GET", "HEAD"):
            mode = None
            if a.device is not None:
                with _lock:
                    mode = _entry(a.device)[0]
            out = {"device": {"id": a.device["id"], "mode": mode} if a.device is not None else None,
                   "profiles": [_public_profile(p) for p in usable(a, ensure_uuids())],
                   "canApprove": True, "canManage": _may_manage(a)}
        elif path == "/api/handoff/request" and method == "POST":
            out = _req_start(a, _read(h, 2048))
        elif path == "/api/handoff/request" and method in ("GET", "HEAD"):
            out = _req_status(a, q.get("id") or "")
        elif path == "/api/handoff/pending" and method in ("GET", "HEAD"):
            out = _pending(a)
        elif path == "/api/handoff/approve" and method == "POST":
            out = _approve(a, _read(h, 2048))
        elif path == "/api/handoff/deny" and method == "POST":
            out = _deny(a, _read(h, 2048))
        elif path == "/api/handoff/devices" and method in ("GET", "HEAD"):
            if not _may_manage(a):
                raise Refuse(403, "Only the owner or an admin can see every device's profiles.")
            out = _devices_view()
        elif path == "/api/handoff/settings" and method == "POST":
            if not _may_manage(a):
                raise Refuse(403, "Only the owner or an admin can change this.")
            out = _set_settings(_read(h, 2048))
        elif path.startswith("/api/handoff/devices/") and method in ("POST", "PUT"):
            if not _may_manage(a):
                raise Refuse(403, "Only the owner or an admin can choose a device's profiles.")
            body = _read(h, 8192)
            try:
                e = set_device(path.rsplit("/", 1)[1], body.get("mode"), body.get("profiles"))
            except ValueError as err:
                raise Refuse(400, str(err))
            out = dict(e, id=path.rsplit("/", 1)[1], ok=True)
        else:
            raise Refuse(404, "Unknown endpoint")
        h.send_json(out)
    except Refuse as e:
        _drain(h)
        h.send_error_json(e.code, e.msg)
    return True


def _drain(h):
    if getattr(h, "_handoff_read", False):
        return
    try:
        n = int(h.headers.get("Content-Length") or 0)
    except ValueError:
        n = 0
    if n:                      # an unread body would be parsed as the next request on this connection
        h.close_connection = True
