"""Title requests: anyone signed in can ask for a film or show the server doesn't have yet.

People with "add to the server" rights (owner / co-owner / admin, or anyone given canAddToServer) see every request and
approve or decline it; a request flips to "available" by itself once the title shows up in the library.

Who is asking: with accounts set up it is the signed-in user ("u:<id>"); before that it is the profile ("p:<id>") and
the computer running Nimbus is the approver. Stored in DATA/requests.json. Python 3.9, standard library only.
"""
import json
import os
import re
import threading
import time

STATUSES = ("pending", "approved", "declined", "available")
DEFAULT_LIMIT = 10          # open (pending) requests one person may have at a time
MAX_LIMIT = 100
MAX_REQUESTS = 2000         # hard cap on the file; the oldest closed requests are dropped first
NEWS_DAYS = 14              # how long "because you asked" stays on a fulfilled request
_APPROVER_ROLES = ("owner", "admin", "coowner")

_lock = threading.RLock()
_deps = {}
_link = {}      # set by linked.py: targets(h) -> [{id, name, online}], call(pid, method, path, body) -> (code, json), name() -> str
OPEN_TARGET = ("sending", "pending", "approved")
_file = [None]
_cache = {"mtime": None, "data": None}


class RequestError(Exception):
    def __init__(self, code, msg):
        super().__init__(msg)
        self.code, self.msg = code, msg


def init(data_dir, **deps):
    """deps: scan() -> library dict, details(kind, tmdb_id) -> {title, year, poster} or None,
    profiles() -> [profile], legacy_manage(handler) -> bool, can_add(user) -> bool, allowed(handler, kind, tmdb_id, details) -> bool (optional,
    parental limits)."""
    _file[0] = os.path.join(str(data_dir), "requests.json")
    _deps.clear()
    _deps.update(deps)
    _cache.update(mtime=None, data=None)


# ---------------------------------------------------------------- storage
def _blank():
    return {"requests": [], "settings": {"limit": DEFAULT_LIMIT}, "seq": 0, "outbox": []}


def _load():
    path = _file[0]
    try:
        m = os.stat(path).st_mtime_ns
    except OSError:
        m = None
    if _cache["data"] is not None and _cache["mtime"] == m:
        return _cache["data"]
    d = _blank()
    if m is not None:
        try:
            with open(path, "r", encoding="utf-8") as f:
                raw = json.load(f)
            if isinstance(raw, dict):
                d["requests"] = [r for r in raw.get("requests") or [] if isinstance(r, dict) and r.get("id")]
                if isinstance(raw.get("settings"), dict):
                    d["settings"].update(raw["settings"])
                d["seq"] = int(raw.get("seq") or 0)
                d["outbox"] = [o for o in raw.get("outbox") or [] if isinstance(o, dict) and o.get("id") and isinstance(o.get("targets"), dict)]
        except (OSError, ValueError):
            pass
    _cache.update(mtime=m, data=d)
    return d


def _save():
    d = _cache["data"]
    path = _file[0]
    if len(d["requests"]) > MAX_REQUESTS:
        closed = sorted((r for r in d["requests"] if r["status"] in ("declined", "available")), key=lambda r: r.get("updated", 0))
        drop = {r["id"] for r in closed[:len(d["requests"]) - MAX_REQUESTS]}
        d["requests"] = [r for r in d["requests"] if r["id"] not in drop]
    tmp = path + ".%s.tmp" % "%d-%d" % (os.getpid(), threading.get_ident())
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, path)
    try:
        _cache["mtime"] = os.stat(path).st_mtime_ns
    except OSError:
        _cache["mtime"] = None


def limit():
    with _lock:
        try:
            return max(1, min(MAX_LIMIT, int(_load()["settings"].get("limit") or DEFAULT_LIMIT)))
        except (TypeError, ValueError):
            return DEFAULT_LIMIT


# ---------------------------------------------------------------- who is asking
def _auth(h):
    return getattr(h, "auth", None)


def can_approve(h):
    """May this request approve / decline (i.e. add things to the server)?"""
    a = _auth(h)
    if a is None or not getattr(a, "active", False):
        fn = _deps.get("legacy_manage")
        return bool(fn and fn(h))
    u = getattr(a, "user", None)
    if not u:
        return False
    if hasattr(a, "admin"):   # the person's right to add, minus this device's own limits (accounts.py)
        try:
            return bool(a.perms["approveRequests"]) if hasattr(a, "perms") else bool(a.admin)
        except Exception:
            return False
    fn = _deps.get("can_add")
    if fn:   # accounts.has_perm(user, "canAddToServer"): owner / co-owner / admin by default, or switched on for a member
        try:
            return bool(fn(u))
        except Exception:
            return False
    perms = u.get("perms") or u.get("permissions") or {}
    if "canAddToServer" in perms:
        return bool(perms["canAddToServer"])
    return u.get("role") in _APPROVER_ROLES


def _who(h, pid):
    """(key, display name) for the requester, or raise."""
    a = _auth(h)
    if a is not None and getattr(a, "active", False):
        u = getattr(a, "user", None)
        if not u:
            raise RequestError(401, "Sign in first.")
        return "u:" + str(u["id"]), str(u.get("name") or "Someone")
    prof = None
    try:
        prof = next((p for p in (_deps["profiles"]() or []) if p.get("id") == pid), None)
    except Exception:
        prof = None
    if not prof:
        raise RequestError(400, "Pick a profile first.")
    return "p:" + str(prof["id"]), str(prof.get("name") or "Someone")


# ---------------------------------------------------------------- library matching
def _owned(titles):
    """{(kind, tmdbId): set of seasons you have (empty set for films)} for everything playable in the library."""
    out = {}
    for t in titles or []:
        tid = t.get("tmdbId")
        if not tid or t.get("available") is False:
            continue
        kind = "show" if t.get("type") == "show" else "movie"
        if kind == "show" and not (t.get("episodes") or t.get("seasons")):
            continue
        try:
            key = (kind, int(tid))
        except (TypeError, ValueError):
            continue
        seasons = out.setdefault(key, set())
        if kind == "show":
            for s in t.get("seasons") or {e.get("season") for e in t.get("episodes") or []}:
                if isinstance(s, int):
                    seasons.add(s)
    return out


def _fulfilled(r, owned):
    have = owned.get((r["kind"], r["tmdbId"]))
    if have is None:
        return False
    want = r.get("seasons")
    return not want or all(s in have for s in want)


def on_scan(titles):
    """Library scan hook: flip open requests to "available" when their title (and wanted seasons) are in the library."""
    with _lock:
        d = _load()
        todo = [r for r in d["requests"] if r["status"] in ("pending", "approved")]
        if not todo:
            return 0
        owned = _owned(titles)
        n, now = 0, int(time.time() * 1000)
        for r in todo:
            if _fulfilled(r, owned):
                r.update(status="available", updated=now, availableAt=now, seen=[])
                n += 1
        if n:
            _save()
        return n


def _reconcile():
    fn = _deps.get("scan")
    if not fn:
        return
    with _lock:
        if not any(r["status"] in ("pending", "approved") for r in _load()["requests"]):
            return
    try:
        on_scan((fn() or {}).get("titles") or [])
    except Exception:
        pass


# ---------------------------------------------------------------- views
def _public(r, who, approver):
    mine = any(b["who"] == who for b in r["by"])
    by = [{"name": b["name"], "note": b.get("note", ""), "t": b.get("t"), "me": b["who"] == who}
          for b in r["by"] if approver or b["who"] == who]
    out = {"id": r["id"], "key": "tmdb:%s:%d" % (r["kind"], r["tmdbId"]), "tmdbId": r["tmdbId"], "kind": r["kind"],
           "title": r.get("title", ""), "year": r.get("year"), "poster": r.get("poster"), "seasons": r.get("seasons"),
           "status": r["status"], "created": r.get("created"), "updated": r.get("updated"), "mine": mine,
           "by": by, "wanted": len(r["by"]), "others": len(r["by"]) - (1 if mine else 0)}
    if r.get("reason"):
        out["reason"] = r["reason"]
    rel = r.get("release")
    if isinstance(rel, dict):   # a release the requester picked in Prowlarr: approvers can send it in one click
        out["release"] = {"title": rel.get("title", ""), "size": rel.get("size"), "seeders": rel.get("seeders"),
                          "indexer": rel.get("indexer", "")}
        if approver:
            out["release"].update(magnet=rel.get("magnet", ""), hasFile=bool(rel.get("dl")), by=rel.get("by", ""))
    if approver and r.get("decidedBy"):
        out["decidedBy"] = r["decidedBy"]
    if r["status"] == "available" and mine:
        at = r.get("availableAt") or r.get("updated") or 0
        out["availableAt"] = at
        out["fresh"] = (time.time() * 1000 - at) < NEWS_DAYS * 86400 * 1000
        out["unseen"] = who not in (r.get("seen") or [])
    return out


def listing(h, pid):
    _reconcile()
    approver = can_approve(h)
    try:
        who, _name = _who(h, pid)
    except RequestError:
        if not approver:
            raise
        who = ""
    with _lock:
        d = _load()
        rows = [r for r in d["requests"] if approver or any(b["who"] == who for b in r["by"])]
        rows.sort(key=lambda r: -(r.get("updated") or 0))
        out = [_public(r, who, approver) for r in rows]
        if who:   # where my requests went: this server and/or linked servers
            boxes = {(o["kind"], o["tmdbId"]): o for o in d["outbox"] if o["who"] == who}
            out = [_out_public(boxes.pop((r["kind"], r["tmdbId"]), None), row) if row["mine"] else row
                   for row, r in zip(out, rows)]
            extra = [_out_public(o, None) for o in boxes.values()]
            extra.sort(key=lambda x: -(x.get("updated") or 0))
            out = extra + out
        mine_open = sum(1 for r in d["requests"] if r["status"] == "pending" and any(b["who"] == who for b in r["by"]))
        lim = limit()
    return {"requests": out, "canApprove": approver, "limit": lim, "open": mine_open,
            "pending": sum(1 for r in out if r["status"] == "pending") if approver else 0}


# ---------------------------------------------------------------- actions
def _seasons(v):
    if v in (None, "", [], "all"):
        return None
    if not isinstance(v, list) or len(v) > 100:
        raise RequestError(400, "Pick the seasons you want.")
    out = sorted({int(s) for s in v if isinstance(s, int) and not isinstance(s, bool) and 0 <= s <= 999})
    if not out:
        raise RequestError(400, "Pick the seasons you want.")
    return out


def _text(v, n):
    return re.sub(r"\s+", " ", re.sub(r"[\x00-\x1f\x7f]+", "", str(v or ""))).strip()[:n]


_MAGNET = re.compile(r"magnet:\?xt=urn:bt(?:ih|mh):[a-z0-9]+(?:&[^\s\"'<>]*)?$", re.I)


def _release(body, name):
    """The Prowlarr result a requester attached: {title, size, seeders, indexer, magnet?, grab?}. The grab id is
    swapped for the download address it stands for (kept server-side, never shown) so it outlives the search."""
    rel = body.get("release") if isinstance(body, dict) else None
    if not isinstance(rel, dict):
        return None
    title = _text(rel.get("title"), 300)
    if not title:
        return None
    num = lambda v: v if isinstance(v, int) and not isinstance(v, bool) and 0 <= v < 10 ** 15 else None
    out = {"title": title, "size": num(rel.get("size")), "seeders": num(rel.get("seeders")),
           "indexer": _text(rel.get("indexer"), 80), "by": name, "t": int(time.time() * 1000)}
    m = rel.get("magnet")
    if isinstance(m, str) and len(m) <= 4000 and _MAGNET.match(m):
        out["magnet"] = m
    g = rel.get("grab")
    peek = _deps.get("peek_grab")
    if isinstance(g, str) and 0 < len(g) <= 64 and peek:
        try:
            dl = peek(g)
        except Exception:
            dl = None
        if dl:
            out["dl"] = dl
    return out if out.get("magnet") or out.get("dl") else None


def download(h, pid, rid, body):
    """Approver, one click: mark the request approved and send its attached release on. A .torrent opens in this
    server's torrent app (the VPN guard applies here); a magnet link is returned for the approver's own device."""
    if not can_approve(h):
        raise RequestError(403, "Only people who can approve requests can do that.")
    a = _auth(h)
    if a is not None and getattr(a, "active", False) and hasattr(a, "perms") and not a.perms["download"]:
        raise RequestError(403, "You can approve requests, but not send downloads to this server.")
    with _lock:
        r = _find(_load(), rid)
        rel = dict(r.get("release") or {})
    if not rel.get("magnet") and not rel.get("dl"):
        raise RequestError(409, "This request has no release attached. Use Find with Prowlarr.")
    out = {}
    if rel.get("magnet"):
        out["magnet"] = rel["magnet"]
    else:
        fn = _deps.get("grab_url")
        if not fn:
            raise RequestError(501, "Downloads aren't available on this server.")
        try:
            res = fn(h, rel["dl"], bool(isinstance(body, dict) and body.get("anyway") is True))
        except RequestError:
            raise
        except Exception as e:
            raise RequestError(502, str(e) or "Couldn't fetch that release. Use Find with Prowlarr.")
        if isinstance(res, dict) and res.get("vpn"):
            return dict(res, request=None)
        out.update(res if isinstance(res, dict) else {})
    dec = decide(h, pid, rid, {"status": "approved"})
    out["request"] = dec["request"]
    out["ok"] = True
    return out


def create(h, pid, body):
    if not isinstance(body, dict):
        raise RequestError(400, "Expected a request.")
    kind = body.get("kind") or body.get("type")
    kind = "show" if kind in ("show", "tv") else "movie" if kind == "movie" else None
    tid = body.get("tmdbId")
    if kind is None or isinstance(tid, bool) or not isinstance(tid, int) or not 0 < tid < 10 ** 9:
        raise RequestError(400, "That title can't be requested.")
    seasons = _seasons(body.get("seasons")) if kind == "show" else None
    note = _text(body.get("note"), 280)
    who, name = _who(h, pid)
    approver = can_approve(h)
    release = _release(body, name)

    det = None
    try:
        det = _deps["details"](kind, tid) if _deps.get("details") else None
    except Exception:
        det = None
    allowed = _deps.get("allowed")
    if allowed and not allowed(h, kind, tid, det):
        raise RequestError(403, "Not available for this profile.")
    title = _text((det or {}).get("title") or body.get("title"), 200)
    if not title:
        raise RequestError(400, "That title can't be requested right now.")
    year = (det or {}).get("year") or body.get("year")
    year = year if isinstance(year, int) and not isinstance(year, bool) and 1870 <= year <= 2200 else None
    poster = (det or {}).get("poster")
    if not poster:
        p = body.get("poster")
        poster = p if isinstance(p, str) and len(p) < 400 and re.match(r"^(https://image\.tmdb\.org/|/)[^\s\"'<>]*$", p) else None

    local, out_peers = _targets_arg(h, body)
    res = None
    if local:
        res = _create_local(h, pid, who, name, approver, kind, tid, seasons, note, release, title, year, poster)
    sent = {}
    if out_peers:
        o = _queue_out(who, name, kind, tid, seasons, note, title, year, poster, out_peers)
        for p in out_peers:
            _flush_one(o["id"], p["id"])
        with _lock:
            o = next((x for x in _load()["outbox"] if x["id"] == o["id"]), o)
            sent = {k: v.get("status") for k, v in o["targets"].items()}
            if res is None:
                res = {"request": _out_public(o, None), "merged": False}
            else:
                res["request"] = _out_public(o, res["request"])
    res["sent"] = sent
    return res


def _create_local(h, pid, who, name, approver, kind, tid, seasons, note, release, title, year, poster):
    owned = {}
    try:
        owned = _owned((_deps["scan"]() or {}).get("titles") or []) if _deps.get("scan") else {}
    except Exception:
        owned = {}
    probe = {"kind": kind, "tmdbId": tid, "seasons": seasons}
    if _fulfilled(probe, owned):
        raise RequestError(409, "That's already in the library.")

    now = int(time.time() * 1000)
    with _lock:
        d = _load()
        r = next((x for x in d["requests"] if x["kind"] == kind and x["tmdbId"] == tid and x["status"] != "available"), None)
        if r is not None and any(b["who"] == who for b in r["by"]) and r["status"] in ("pending", "approved"):
            me = next(b for b in r["by"] if b["who"] == who)
            changed = False
            if note and note != me.get("note"):
                me["note"] = note
                changed = True
            if kind == "show":
                merged = _merge_seasons(r.get("seasons"), seasons)
                if merged != r.get("seasons"):
                    r["seasons"] = merged
                    changed = True
            if release:
                r["release"] = release
                changed = True
            if changed:
                r["updated"] = now
                _save()
            return {"request": _public(r, who, approver), "merged": True}
        if not approver:
            mine_open = sum(1 for x in d["requests"] if x["status"] == "pending" and any(b["who"] == who for b in x["by"]))
            if mine_open >= limit():
                raise RequestError(429, "You already have %d requests waiting. Wait for one to be answered first." % mine_open)
        entry = {"who": who, "name": name, "note": note, "t": now}
        if r is not None:   # someone else already asked (or it was declined before): join it
            r["by"] = [b for b in r["by"] if b["who"] != who] + [entry]
            if kind == "show":
                r["seasons"] = _merge_seasons(r.get("seasons"), seasons)
            if r["status"] == "declined":
                r.update(status="pending", prevReason=r.pop("reason", ""), decidedBy=None)
            if release:
                r["release"] = release
            r["updated"] = now
            _save()
            _note(h, pid, kind, tid, r.get("title") or title, seasons)
            return {"request": _public(r, who, approver), "merged": True}
        d["seq"] = int(d.get("seq") or 0) + 1
        r = {"id": "r%d" % d["seq"], "kind": kind, "tmdbId": tid, "title": title, "year": year, "poster": poster,
             "seasons": seasons, "status": "pending", "by": [entry], "created": now, "updated": now}
        if release:
            r["release"] = release
        d["requests"].append(r)
        _save()
        _note(h, pid, kind, tid, title, seasons)
        return {"request": _public(r, who, approver), "merged": False}


def _note(h, pid, kind, tid, title, seasons):
    """Activity log: who asked for what (optional `note(handler, profile, key, title, detail)` dependency)."""
    fn = _deps.get("note")
    if not fn:
        return
    try:
        detail = None if kind != "show" else ("All seasons" if seasons is None else "Season%s %s" % ("" if len(seasons) == 1 else "s", ", ".join(str(n) for n in seasons)))
        fn(h, pid, "%s:%d" % (kind, tid), title, detail)
    except Exception:
        pass   # never in the way of the request itself


def _merge_seasons(a, b):
    """None means "everything"; asking for everything wins."""
    if a is None or b is None:
        return None
    return sorted(set(a) | set(b))


def _find(d, rid):
    r = next((x for x in d["requests"] if x["id"] == rid), None)
    if r is None:
        raise RequestError(404, "That request is gone.")
    return r


def decide(h, pid, rid, body):
    """Approver: {status: approved|declined|available|pending, reason}."""
    if not can_approve(h):
        raise RequestError(403, "Only people who can add to the server can answer requests.")
    status = (body or {}).get("status")
    if status not in STATUSES:
        raise RequestError(400, "Unknown status.")
    reason = _text((body or {}).get("reason"), 280)
    try:
        who, name = _who(h, pid)
    except RequestError:
        who, name = "", "Host"
    now = int(time.time() * 1000)
    with _lock:
        d = _load()
        r = _find(d, rid)
        r.update(status=status, updated=now, decidedBy=name)
        if status == "declined":
            r["reason"] = reason
        else:
            r.pop("reason", None)
        if status == "available":
            r.update(availableAt=now, seen=[])
        _save()
        return {"request": _public(r, who, True)}


def withdraw(h, pid, rid, own_only=False):
    """Requester takes their own ask back (the request goes when nobody wants it any more); approvers can remove it.
    own_only: only ever take this person's own ask back, even for an approver (cancel from "My requests")."""
    approver = can_approve(h)
    try:
        who, _n = _who(h, pid)
    except RequestError:
        if not approver:
            raise
        who = ""
    with _lock:
        d = _load()
        r = _find(d, rid)
        mine = any(b["who"] == who for b in r["by"])
        if mine and (len(r["by"]) > 1 or not approver or own_only):
            r["by"] = [b for b in r["by"] if b["who"] != who]
        elif approver and not own_only:
            r["by"] = []
        else:
            raise RequestError(403, "That isn't your request.")
        if not r["by"]:
            d["requests"] = [x for x in d["requests"] if x["id"] != rid]
        else:
            r["updated"] = int(time.time() * 1000)
        _save()
    return {"ok": True}


def seen(h, pid, body):
    ids = (body or {}).get("ids")
    if not isinstance(ids, list):
        raise RequestError(400, "Expected ids.")
    who, _n = _who(h, pid)
    ids = {str(i) for i in ids[:500]}
    with _lock:
        d = _load()
        n = 0
        for r in d["requests"]:
            if r["id"] in ids and r["status"] == "available" and any(b["who"] == who for b in r["by"]):
                s = r.setdefault("seen", [])
                if who not in s:
                    s.append(who)
                    n += 1
        if n:
            _save()
    return {"ok": True, "seen": n}


def set_settings(h, body):
    if not can_approve(h):
        raise RequestError(403, "Only people who can add to the server can change this.")
    v = (body or {}).get("limit")
    if isinstance(v, bool) or not isinstance(v, int) or not 1 <= v <= MAX_LIMIT:
        raise RequestError(400, "Pick a limit between 1 and %d." % MAX_LIMIT)
    with _lock:
        d = _load()
        d["settings"]["limit"] = v
        _save()
    return {"limit": v}


# ---------------------------------------------------------------- sending requests to linked servers
# A request can go to this server ("local") and/or to linked servers the person may ask (picked one by one, nothing
# but this server ticked by default). What went where is kept in DATA/requests.json "outbox" on the server the person
# is signed in to: one entry per person and title, with a status per linked server. Sends and cancels that can't
# reach a server stay queued ("op") and are retried until they get through, so an offline server catches up later.
def connect_linked(targets=None, call=None, name=None):
    _link.update({k: v for k, v in (("targets", targets), ("call", call), ("name", name)) if v})
    if not _link.get("thread"):
        t = threading.Thread(target=_sync_loop, daemon=True, name="request-sync")
        _link["thread"] = t
        t.start()


def _sync_loop():
    every = float(os.environ.get("NIMBUS_REQ_SYNC") or 30)
    while True:
        time.sleep(every)
        try:
            sync_outbox()
        except Exception:
            pass


def link_targets(h):
    """Servers this person can send a request to: this one first, then linked servers that take their requests."""
    here = {"id": "local", "name": (_link["name"]() if _link.get("name") else "") or "This server", "here": True, "online": True}
    out = [here]
    fn = _link.get("targets")
    if fn:
        try:
            for t in fn(h) or []:
                if t.get("id") and t["id"] != "local":
                    out.append({"id": str(t["id"]), "name": str(t.get("name") or "Linked server"), "here": False,
                                "online": bool(t.get("online"))})
        except Exception:
            pass
    return out


def _targets_arg(h, body):
    """(ask this server?, [linked servers]) from body["targets"]; no list = this server only (older apps)."""
    want = body.get("targets")
    if want is None:
        return True, []
    if not isinstance(want, list) or not want or len(want) > 32:
        raise RequestError(400, "Pick where to send the request.")
    want = [str(x) for x in want]
    avail = {t["id"]: t for t in link_targets(h)}
    peers = []
    for t in want:
        if t not in avail:
            raise RequestError(403, "You can't send requests to that server.")
        if t != "local" and all(p["id"] != t for p in peers):
            peers.append(avail[t])
    return "local" in want, peers


def _queue_out(who, name, kind, tid, seasons, note, title, year, poster, peers):
    now = int(time.time() * 1000)
    with _lock:
        d = _load()
        o = next((x for x in d["outbox"] if x["who"] == who and x["kind"] == kind and x["tmdbId"] == tid), None)
        if o is None:
            d["seq"] = int(d.get("seq") or 0) + 1
            o = {"id": "o%d" % d["seq"], "who": who, "name": name, "kind": kind, "tmdbId": tid, "title": title,
                 "year": year, "poster": poster, "seasons": seasons, "note": note, "created": now, "targets": {}}
            d["outbox"].append(o)
        else:
            o["seasons"] = _merge_seasons(o.get("seasons"), seasons) if kind == "show" else None
            if note:
                o["note"] = note
        for p in peers:
            t = o["targets"].get(p["id"])
            if t is None or t.get("status") not in OPEN_TARGET or t.get("op") == "cancel":
                o["targets"][p["id"]] = {"name": p["name"], "status": "sending", "op": "send", "t": now,
                                         "rid": (t or {}).get("rid") if t and t.get("op") == "cancel" else None}
            else:
                t["op"] = "send"      # send again: seasons / note may have changed (the other side merges)
        o["updated"] = now
        _save()
        return dict(o)


def _flush_one(oid, pid):
    """Push one queued send / cancel to its server. Network outside the lock; result applied under it."""
    call = _link.get("call")
    if not call:
        return
    with _lock:
        o = next((x for x in _load()["outbox"] if x["id"] == oid), None)
        t = (o or {}).get("targets", {}).get(pid)
        if not o or not t or not t.get("op"):
            return
        op = t["op"]
        payload = {"action": "cancel", "rid": t.get("rid"), "who": o["who"]} if op == "cancel" else {
            "action": "create", "who": o["who"], "name": o["name"], "kind": o["kind"], "tmdbId": o["tmdbId"],
            "title": o["title"], "year": o.get("year"), "poster": o.get("poster"), "seasons": o.get("seasons"),
            "note": o.get("note", "")}
    try:
        code, j = call(pid, "POST", "/api/link/treq", payload)
    except Exception:
        return      # offline: stays queued
    if not code:
        return
    j = j if isinstance(j, dict) else {}
    with _lock:
        d = _load()
        o = next((x for x in d["outbox"] if x["id"] == oid), None)
        t = (o or {}).get("targets", {}).get(pid)
        if not o or not t or t.get("op") != op:
            return      # changed while we were away; the next round sends the new op
        now = int(time.time() * 1000)
        if op == "cancel":
            if code in (200, 401, 403, 404):    # taken back, already gone, or no longer linked: nothing left there
                del o["targets"][pid]
        elif code == 200:
            t.update(status=str(j.get("status") or "pending"), rid=j.get("rid"), op=None, t=now)
            t.pop("error", None)
        elif code in (401, 403, 409, 429):
            t.update(status="declined" if code != 409 else "available", op=None, t=now,
                     error=str(j.get("error") or "That server didn't take the request.")[:200])
        else:
            return
        if not o["targets"] and not o.get("keep"):
            d["outbox"] = [x for x in d["outbox"] if x["id"] != oid]
        o["updated"] = now
        _save()


def sync_outbox():
    """Retry queued sends / cancels and ask linked servers how open requests are doing."""
    call = _link.get("call")
    if not call:
        return
    with _lock:
        d = _load()
        todo = [(o["id"], pid) for o in d["outbox"] for pid, t in o["targets"].items() if t.get("op")]
        ask = {}
        for o in d["outbox"]:
            for pid, t in o["targets"].items():
                if not t.get("op") and t.get("rid") and t.get("status") in ("pending", "approved"):
                    ask.setdefault(pid, []).append(t["rid"])
    for oid, pid in todo:
        _flush_one(oid, pid)
    for pid, rids in ask.items():
        try:
            code, j = call(pid, "POST", "/api/link/treq", {"action": "status", "rids": rids[:500]})
        except Exception:
            continue
        if code != 200 or not isinstance(j, dict) or not isinstance(j.get("status"), dict):
            continue
        with _lock:
            d = _load()
            changed = False
            for o in d["outbox"]:
                t = o["targets"].get(pid)
                if not t or t.get("op") or t.get("rid") not in j["status"]:
                    continue
                st = j["status"][t["rid"]]
                st = "declined" if st == "gone" else st
                if st in STATUSES and st != t.get("status"):
                    t.update(status=st, t=int(time.time() * 1000))
                    if st == "declined" and isinstance(j.get("reasons"), dict) and j["reasons"].get(t["rid"]):
                        t["reason"] = _text(j["reasons"][t["rid"]], 280)
                    changed = True
            if changed:
                _save()


def _target_view(pid, t):
    out = {"id": pid, "name": t.get("name") or "Linked server", "status": "cancelled" if t.get("op") == "cancel" else t.get("status"),
           "syncing": bool(t.get("op"))}
    if t.get("reason") or t.get("error"):
        out["reason"] = t.get("reason") or t.get("error")
    return out


def _out_public(o, local):
    """One "my requests" row: the local request (if any) plus where else it went."""
    if local is not None:
        row = dict(local)
        here = [{"id": "local", "name": (_link["name"]() if _link.get("name") else "") or "This server",
                 "status": local["status"], "syncing": False}]
    else:
        row = {"id": o["id"], "key": "tmdb:%s:%d" % (o["kind"], o["tmdbId"]), "tmdbId": o["tmdbId"], "kind": o["kind"],
               "title": o.get("title", ""), "year": o.get("year"), "poster": o.get("poster"), "seasons": o.get("seasons"),
               "created": o.get("created"), "updated": o.get("updated"), "mine": True, "by": [], "wanted": 1, "others": 0}
        here = []
    row["targets"] = here + ([_target_view(pid, t) for pid, t in (o or {}).get("targets", {}).items()])
    if local is None:
        sts = [t["status"] for t in row["targets"]]
        row["status"] = next((s for s in ("available", "approved", "pending", "sending", "declined", "cancelled") if s in sts), "pending")
        row["remote"] = True
    return row


def cancel(h, pid, rid, body):
    """Requester takes back their request on some or all servers it went to: {targets: [...]} or {all: true}."""
    who, _n = _who(h, pid)
    body = body if isinstance(body, dict) else {}
    want = body.get("targets")
    every = body.get("all") is True or want is None
    want = None if every else {str(x) for x in want} if isinstance(want, list) else set()
    with _lock:
        d = _load()
        local = next((x for x in d["requests"] if x["id"] == rid), None)
        o = next((x for x in d["outbox"] if x["id"] == rid), None)
        if local is not None and o is None:
            o = next((x for x in d["outbox"] if x["who"] == who and x["kind"] == local["kind"] and x["tmdbId"] == local["tmdbId"]), None)
        if o is not None and o["who"] != who:
            raise RequestError(403, "That isn't your request.")
        if local is None and o is not None:
            local = next((x for x in d["requests"] if x["kind"] == o["kind"] and x["tmdbId"] == o["tmdbId"]
                          and any(b["who"] == who for b in x["by"])), None)
        if local is None and o is None:
            raise RequestError(404, "That request is gone.")
        if o is None and not any(b["who"] == who for b in local["by"]):
            raise RequestError(403, "That isn't your request.")
        peers = []
        if o is not None:
            for p, t in list(o["targets"].items()):
                if every or p in want:
                    if not t.get("rid") and t.get("op") == "send" and t.get("status") == "sending":
                        del o["targets"][p]        # never got there: nothing to take back
                    else:
                        t["op"] = "cancel"
                        peers.append(p)
            if not o["targets"]:
                d["outbox"] = [x for x in d["outbox"] if x["id"] != o["id"]]
            _save()
        oid = o["id"] if o is not None else None
        local_id = local["id"] if local is not None and (every or "local" in want) and any(b["who"] == who for b in local["by"]) else None
    if local_id:
        withdraw(h, pid, local_id, own_only=True)
    for p in peers:
        _flush_one(oid, p)
    return {"ok": True, "cancelled": (["local"] if local_id else []) + peers}


def peer_receive(peer_id, peer_name, body):
    """A linked server relays one of its people's requests (signed; linked.py checked this device may ask)."""
    body = body if isinstance(body, dict) else {}
    action = body.get("action")
    if action == "status":
        rids = {str(r) for r in (body.get("rids") or [])[:500]}
        pre = "l:%s:" % peer_id
        with _lock:
            d = _load()
            out, reasons = {}, {}
            for r in d["requests"]:
                if r["id"] in rids and any(b["who"].startswith(pre) for b in r["by"]):
                    out[r["id"]] = r["status"]
                    if r.get("reason"):
                        reasons[r["id"]] = r["reason"]
        return 200, {"status": dict({x: "gone" for x in rids}, **out), "reasons": reasons}
    who = "l:%s:%s" % (peer_id, _text(body.get("who"), 80))
    if action == "cancel":
        with _lock:
            d = _load()
            r = next((x for x in d["requests"] if x["id"] == str(body.get("rid") or "")), None)
            if r is None or not any(b["who"] == who for b in r["by"]):
                return 404, {"error": "That request is gone."}
            r["by"] = [b for b in r["by"] if b["who"] != who]
            if not r["by"]:
                d["requests"] = [x for x in d["requests"] if x["id"] != r["id"]]
            else:
                r["updated"] = int(time.time() * 1000)
            _save()
        return 200, {"ok": True}
    if action != "create":
        return 400, {"error": "Unknown action."}
    kind = "show" if body.get("kind") == "show" else "movie" if body.get("kind") == "movie" else None
    tid = body.get("tmdbId")
    if kind is None or isinstance(tid, bool) or not isinstance(tid, int) or not 0 < tid < 10 ** 9:
        return 400, {"error": "That title can't be requested."}
    try:
        seasons = _seasons(body.get("seasons")) if kind == "show" else None
        det = _deps["details"](kind, tid) if _deps.get("details") else None
    except RequestError as e:
        return e.code, {"error": e.msg}
    except Exception:
        det = None
    title = _text((det or {}).get("title") or body.get("title"), 200)
    if not title:
        return 400, {"error": "That title can't be requested right now."}
    year = (det or {}).get("year") or body.get("year")
    year = year if isinstance(year, int) and not isinstance(year, bool) and 1870 <= year <= 2200 else None
    poster = (det or {}).get("poster") or None
    name = "%s (%s)" % (_text(body.get("name"), 60) or "Someone", _text(peer_name, 60) or "linked server")
    try:
        res = _create_local(None, "", who, name, False, kind, tid, seasons, _text(body.get("note"), 280), None, title, year, poster)
    except RequestError as e:
        return e.code, {"error": e.msg}
    return 200, {"rid": res["request"]["id"], "status": res["request"]["status"]}


# ---------------------------------------------------------------- HTTP
def handles(path):
    return path == "/api/requests" or path.startswith("/api/requests/")


def route(h, method, path, pid, read_body):
    """Returns (code, json). read_body() -> parsed JSON body (called at most once, only for writes)."""
    try:
        rest = path[len("/api/requests"):].strip("/")
        if method in ("GET", "HEAD"):
            if rest == "targets":
                return 200, {"targets": link_targets(h)}
            if rest:
                raise RequestError(404, "Unknown endpoint")
            return 200, listing(h, pid)
        try:
            body = read_body() if method != "DELETE" else {}
        except (ValueError, UnicodeError):
            raise RequestError(400, "Expected JSON.")
        if method == "POST":
            if not rest:
                return 200, create(h, pid, body)
            if rest == "seen":
                return 200, seen(h, pid, body)
            if rest == "settings":
                return 200, set_settings(h, body)
            if rest.endswith("/cancel"):   # requester: take it back here and / or on linked servers
                return 200, cancel(h, pid, rest[:-len("/cancel")].strip("/"), body)
            if rest.endswith("/download"):   # approve + send the attached release on
                res = download(h, pid, rest[:-len("/download")].strip("/"), body)
                return (409 if res.get("vpn") else 200), res
            if isinstance(body, dict) and body.get("withdraw") is True:   # for clients that can't send DELETE
                return 200, withdraw(h, pid, rest)
            return 200, decide(h, pid, rest, body)
        if method == "PATCH" and rest:
            return 200, decide(h, pid, rest, body)
        if method == "DELETE" and rest:
            return 200, withdraw(h, pid, rest)
        raise RequestError(404, "Unknown endpoint")
    except RequestError as e:
        return e.code, {"error": e.msg}
