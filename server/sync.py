"""Per-profile sync: lets other devices (phone app, second computer) pull and push watch progress, ratings,
lists and preferences, including changes queued while offline.

The profile's state file stays the single source of truth, so the web UI and the Mac app keep working unchanged.
Beside it lives a small sidecar ("meta") that gives every key a sequence number, a timestamp and a hash:

    progress/<video path>      {t, d, at, title, done?, watched?, dismissed?, completedAt?}
    rating/<title key>         1..10
    like/<title key>           legacy 👍 (kept for old clients)
    play/<title key>           play counters
    pref/<name>                any JSON
    list/<list id>             {title, subtitle, showOnHome, prioList?, noRecs?, order}
    item/<list id>/<title key> {added, prio?, pos}        pos orders the titles inside a list

Whatever writes the state file (/api/state, /api/lists, a restore, a future endpoint) is picked up by
`reconcile`, which diffs the state against the hashes: that is the "log". Pulls return keys whose sequence
number is past the caller's cursor; deletes are tombstones. Pushes are merged key by key:

  * progress: across devices the furthest position wins, unless a newer change finishes, dismisses or resets it
  * list titles are separate keys, so two devices adding different titles to one list both survive
  * everything else: last writer wins by timestamp (ties broken by value hash, so every order agrees)

Pure functions over (state dict, meta dict): the caller does the locking and file I/O. Python 3.9, stdlib only.
"""
import hashlib
import json
import os

MAX_KEYS = 60000                 # live keys + tombstones per profile
MAX_KEY_LEN = 700
MAX_VALUE_BYTES = 64 * 1024
MAX_PUSH = 5000                  # changes per POST
MAX_PAGE = 2000                  # changes per GET page
SEEN_IDS = 6000                  # remembered change ids (idempotent replays)
TOMB_KEEP_MS = 90 * 24 * 3600 * 1000
TOMB_MAX = 8000
FUTURE_CLAMP_MS = 24 * 3600 * 1000   # further ahead than this (after clock correction) is rejected
MAX_LISTS, MAX_LIST_ITEMS = 50, 2000
DEFAULT_LIST = "mylist"
LOCAL_DEV = "server"             # changes made through the classic endpoints
PREFIXES = ("progress/", "rating/", "like/", "play/", "pref/", "list/", "item/")


def _h(v):
    return hashlib.sha1(json.dumps(v, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8", "replace")).hexdigest()[:12]


def new_meta():
    return {"v": 1, "epoch": os.urandom(6).hex(), "seq": 0, "floor": 0, "e": {}, "ids": []}


def _ok_meta(meta):
    return isinstance(meta, dict) and isinstance(meta.get("e"), dict) and isinstance(meta.get("seq"), int) and meta.get("epoch")


def ensure_meta(meta):
    if not _ok_meta(meta):
        return new_meta()
    meta.setdefault("floor", 0)
    if not isinstance(meta.get("ids"), list):
        meta["ids"] = []
    return meta


def cursor_of(meta):
    return f"{meta['epoch']}:{meta['seq']}"


def _parse_cursor(meta, cur):
    """Sequence number the caller has seen, or None when it must start over (new server data, or too far behind)."""
    try:
        epoch, seq = str(cur or "").split(":")
        seq = int(seq)
    except ValueError:
        return None
    if epoch != meta["epoch"] or seq < 0 or seq > meta["seq"] or seq < meta["floor"]:
        return None
    return seq


# ---------------------------------------------------------------- state <-> keys

def _item_key(lid, key):
    return f"item/{lid}/{key}"


def _split_item(k):
    lid, _, key = k[5:].partition("/")
    return lid, key


def _list_meta_value(l, order):
    v = {"title": l.get("title") or "", "subtitle": l.get("subtitle") or "", "showOnHome": l.get("showOnHome") is True, "order": order}
    for flag in ("prioList", "noRecs"):
        if l.get(flag) is True:
            v[flag] = True
    return v


def _positions(lid, items, entries):
    """pos for every title in a list: keeps the stored numbers while they still match the order, so adding
    or removing one title changes one key rather than renumbering the whole list."""
    stored = []
    for it in items:
        e = entries.get(_item_key(lid, it["key"]))
        stored.append(e.get("p") if e and not e.get("d") and isinstance(e.get("p"), (int, float)) else None)
    known = [p for p in stored if p is not None]
    if any(b <= a for a, b in zip(known, known[1:])):
        return [float(i) for i in range(len(items))]
    out, i, n = [], 0, len(stored)
    while i < n:
        if stored[i] is not None:
            out.append(float(stored[i]))
            i += 1
            continue
        j = i
        while j < n and stored[j] is None:
            j += 1
        lo = out[-1] if out else None
        hi = stored[j] if j < n else None
        gap = j - i
        if lo is None and hi is None:
            out.extend(float(x) for x in range(gap))
        elif lo is None:
            out.extend(hi - (gap - x) for x in range(gap))
        elif hi is None:
            out.extend(lo + 1 + x for x in range(gap))
        else:
            step = (hi - lo) / (gap + 1)
            out.extend(lo + step * (x + 1) for x in range(gap))
        i = j
    if any(b <= a for a, b in zip(out, out[1:])):          # float precision ran out: renumber
        return [float(i) for i in range(len(items))]
    return out


def flatten(state, meta):
    """{key: value} for everything in a profile's state."""
    out = {}
    entries = meta["e"]
    for p, v in (state.get("progress") or {}).items():
        if isinstance(p, str) and p and isinstance(v, dict):
            out["progress/" + p] = v
    for k, v in (state.get("ratings") or {}).items():
        if isinstance(v, int) and not isinstance(v, bool) and 1 <= v <= 10:
            out["rating/" + k] = v
    for name, pre in (("likes", "like/"), ("plays", "play/"), ("prefs", "pref/")):
        d = state.get(name)
        for k, v in (d.items() if isinstance(d, dict) else []):
            if isinstance(k, str) and k:
                out[pre + k] = v
    for i, l in enumerate(state.get("lists") or []):
        lid = str(l.get("id") or "")
        if not lid or "/" in lid:
            continue
        out["list/" + lid] = _list_meta_value(l, i)
        items = [it for it in (l.get("items") or []) if isinstance(it, dict) and it.get("key")]
        for it, pos in zip(items, _positions(lid, items, entries)):
            v = {"added": it.get("added") or 0, "pos": pos}
            if it.get("prio") is True:
                v["prio"] = True
            out[_item_key(lid, it["key"])] = v
    return {k: v for k, v in out.items() if len(k) <= MAX_KEY_LEN}


def _hint_ms(state, k, v, now):
    """When a change found by diffing probably happened (the state often records it)."""
    t = None
    if k.startswith("progress/"):
        t = v.get("at")
    elif k.startswith("rating/"):
        t = ((state.get("ratedAt") or {}).get(k[7:]) or 0) * 1000
    if isinstance(t, (int, float)) and 0 < t <= now:
        return int(t)
    return now


def _put(meta, k, t, h, dev, pos=None, dele=False):
    meta["seq"] += 1
    e = {"s": meta["seq"], "t": int(t), "h": h}
    if dele:
        e["d"] = 1
    if dev and dev != LOCAL_DEV:
        e["dev"] = dev
    if pos is not None:
        e["p"] = pos
    meta["e"][k] = e


def reconcile(state, meta, now, keep_t=False):
    """Record anything the state file has that the sidecar doesn't know yet. Returns the number of keys noted.
    keep_t: follow-up tidying after a push (renumbered positions) keeps the change's own timestamp."""
    flat = flatten(state, meta)
    entries, n = meta["e"], 0
    for k, v in flat.items():
        e = entries.get(k)
        h = _h(v)
        if e and not e.get("d") and e["h"] == h:
            continue
        t = _hint_ms(state, k, v, now)
        if keep_t and e and not e.get("d"):
            _put(meta, k, e["t"], h, e.get("dev"), v.get("pos") if k.startswith("item/") else None)
            n += 1
            continue
        if e and t <= e["t"]:
            t = max(now, e["t"] + 1) if e.get("d") or t < e["t"] else e["t"] + 1
        _put(meta, k, t, h, LOCAL_DEV, v.get("pos") if k.startswith("item/") else None)
        n += 1
    for k, e in list(entries.items()):
        if k not in flat and not e.get("d"):
            _put(meta, k, max(now, e["t"] + 1), "", LOCAL_DEV, dele=True)
            n += 1
    if n:
        compact(meta, now)
    return n


def compact(meta, now):
    """Drop old tombstones (and keep the sidecar bounded). Devices further behind than `floor` start over."""
    entries = meta["e"]
    tombs = sorted((e["s"], k) for k, e in entries.items() if e.get("d"))
    drop = [(s, k) for s, k in tombs if now - entries[k]["t"] > TOMB_KEEP_MS]
    keep = len(tombs) - len(drop)
    over = max(keep - TOMB_MAX, len(entries) - len(drop) - MAX_KEYS, 0)
    if over:
        gone = {k for _, k in drop}
        drop += [(s, k) for s, k in tombs if k not in gone][:over]
    for s, k in drop:
        meta["floor"] = max(meta["floor"], s)
        del entries[k]
    if len(meta["ids"]) > SEEN_IDS:
        meta["ids"] = meta["ids"][-SEEN_IDS:]


# ---------------------------------------------------------------- pull

def pull(state, meta, since, now, limit=MAX_PAGE, settled=False):
    """Changes after `since` (a cursor from an earlier pull, or empty for everything).
    settled: the caller knows the state file hasn't changed since the last reconcile (skips the diff)."""
    if not settled:
        reconcile(state, meta, now)
    seq = _parse_cursor(meta, since)
    reset = seq is None
    seq = 0 if reset else seq
    if seq == meta["seq"]:
        return {"cursor": cursor_of(meta), "changes": [], "more": False, "serverTime": now}
    flat = flatten(state, meta)
    todo = sorted((e["s"], k) for k, e in meta["e"].items() if e["s"] > seq and not (reset and e.get("d")))
    limit = max(1, min(int(limit or MAX_PAGE), MAX_PAGE))
    page, more = todo[:limit], len(todo) > limit
    changes = []
    for s, k in page:
        e = meta["e"][k]
        c = {"k": k, "t": e["t"]}
        if e.get("d"):
            c["del"] = True
        else:
            c["v"] = flat.get(k)
        changes.append(c)
    upto = page[-1][0] if more else meta["seq"]
    out = {"cursor": f"{meta['epoch']}:{upto}", "changes": changes, "more": more, "serverTime": now}
    if reset:
        out["reset"] = True                                 # forget local keys that aren't in this (paged) answer
    return out


# ---------------------------------------------------------------- push

class _Reject(Exception):
    pass


def _explicit(p):
    return bool(p.get("done") or p.get("dismissed"))


def _num(x):
    return float(x) if isinstance(x, (int, float)) and not isinstance(x, bool) else 0.0


def _merge_progress(cur, e, inc, t, dev, reset):
    """-> (value to store or None to keep the current one, timestamp). See the module docstring."""
    newer = t >= e["t"]
    if e.get("d") or cur is None:
        return (inc, t) if newer else (None, 0)
    if reset or (dev and e.get("dev", LOCAL_DEV) == dev):
        return (inc, t) if newer else (None, 0)             # one device's own history: plain last-writer-wins
    if newer:
        if _explicit(inc):
            return inc, t
        if _explicit(cur):                                  # watching again after finishing: keep the watched mark
            if cur.get("done") or cur.get("watched"):
                inc = dict(inc, watched=True)
            return inc, t
        if _num(inc.get("t")) >= _num(cur.get("t")):
            return (dict(inc, watched=True) if cur.get("watched") and not inc.get("watched") else inc), t
        return None, 0                                      # another device is already further in
    # an older change arriving late (it was queued offline)
    if inc.get("done") and not (cur.get("done") or cur.get("watched")):
        return dict(cur, watched=True), e["t"] + 1          # it was finished back then; the newer position stays
    if _explicit(cur) or _explicit(inc):
        return None, 0
    if _num(inc.get("t")) > _num(cur.get("t")):
        return (dict(inc, watched=True) if cur.get("watched") else inc), e["t"] + 1
    return None, 0


def _clean_change(c):
    if not isinstance(c, dict):
        raise _Reject("bad_change")
    k = c.get("k")
    if not isinstance(k, str) or not k.startswith(PREFIXES) or len(k) > MAX_KEY_LEN or any(ord(ch) < 32 or ord(ch) == 127 for ch in k):
        raise _Reject("bad_key")
    if k.endswith("/") and k.count("/") == 1:
        raise _Reject("bad_key")
    dele = c.get("del") is True
    v = None if dele else c.get("v")
    if not dele:
        if v is None:
            raise _Reject("bad_value")
        if len(json.dumps(v, separators=(",", ":"))) > MAX_VALUE_BYTES:
            raise _Reject("too_big")
    return k, v, dele


def _check_value(k, v):
    if k.startswith("progress/"):
        if not isinstance(v, dict) or not all(isinstance(v.get(f, 0), (int, float)) and not isinstance(v.get(f, 0), bool) for f in ("t", "d")):
            raise _Reject("bad_value")
    elif k.startswith("rating/"):
        if not isinstance(v, int) or isinstance(v, bool) or not 1 <= v <= 10:
            raise _Reject("bad_value")
    elif k.startswith("list/"):
        if not isinstance(v, dict) or "/" in k[5:]:
            raise _Reject("bad_value")
    elif k.startswith("item/"):
        lid, key = _split_item(k)
        if not isinstance(v, dict) or not lid or not key:
            raise _Reject("bad_value")


def push(state, meta, body, now):
    """Merge a device's queued changes into `state` (mutated in place). -> (response, state_changed)."""
    reconcile(state, meta, now)
    changes = body.get("changes")
    if not isinstance(changes, list) or len(changes) > MAX_PUSH:
        raise ValueError(f"Send up to {MAX_PUSH} changes at a time")
    dev = str(body.get("device") or "")[:64]
    # a device whose clock is off sends its own "now": every timestamp is shifted by the difference
    ct = body.get("clientTime")
    shift = (now - int(ct)) if isinstance(ct, (int, float)) and not isinstance(ct, bool) and ct > 0 else 0
    if abs(shift) < 5000:
        shift = 0
    entries = meta["e"]
    seen = set(meta["ids"])
    flat = flatten(state, meta)
    lists = {str(l.get("id")): l for l in state.setdefault("lists", [])}
    pos = {k: v["pos"] for k, v in flat.items() if k.startswith("item/")}
    order = {lid: flat["list/" + lid]["order"] for lid in lists if "list/" + lid in flat}
    touched_lists, relist = set(), False
    applied = duplicate = 0
    superseded = []                                         # changes that lost: the caller gets the winning value back
    rejected, dirty = [], False

    def lost(c, k):
        e = entries.get(k)
        r = {"k": k, "t": e["t"] if e else 0}
        if isinstance(c.get("id"), str):
            r["id"] = c["id"][:80]
        if k in flat:
            r["v"] = flat[k]
        else:
            r["del"] = True
        superseded.append(r)

    def rej(c, why):
        r = {"reason": why}
        if isinstance(c, dict):
            for f in ("id", "k"):
                if isinstance(c.get(f), str):
                    r[f] = c[f][:MAX_KEY_LEN]
            k = c.get("k")
            if isinstance(k, str) and k.startswith(PREFIXES):   # what the server has instead, so the device can undo
                if k in flat:
                    r["v"] = flat[k]
                else:
                    r["del"] = True
        rejected.append(r)

    for c in changes:
        try:
            k, v, dele = _clean_change(c)
            cid = c.get("id")
            cid = cid[:80] if isinstance(cid, str) and cid else None
            if dele and k == "list/" + DEFAULT_LIST:
                raise _Reject("default_list")
            if cid and cid in seen:                         # sent before (the reply got lost): don't apply twice,
                duplicate += 1                              # but say so if something else has won since
                if (k in flat) == dele or (not dele and flat.get(k) != v):
                    lost(c, k)
                continue
            t = c.get("t")
            if not isinstance(t, (int, float)) or isinstance(t, bool) or t <= 0:
                raise _Reject("bad_time")
            t = int(t) + shift
            if t > now + FUTURE_CLAMP_MS:
                raise _Reject("future")
            t = min(t, now)
            if not dele:
                _check_value(k, v)
            e = entries.get(k)
            cur = flat.get(k)
            store, when = v, t
            if k.startswith("progress/") and not dele and e:
                store, when = _merge_progress(cur, e, v, t, dev, c.get("reset") is True)
                if store is None:
                    lost(c, k)
                    if cid:
                        seen.add(cid); meta["ids"].append(cid)
                    continue
            elif e:
                h = "" if dele else _h(v)
                if t < e["t"] or (t == e["t"] and h <= e["h"]):
                    if not (t == e["t"] and h == e["h"]):
                        lost(c, k)
                    else:
                        duplicate += 1
                    if cid:
                        seen.add(cid); meta["ids"].append(cid)
                    continue
            elif len(entries) >= MAX_KEYS:
                raise _Reject("full")
            # ---- apply to the state
            kind, _, rest = k.partition("/")
            if kind == "progress":
                d = state.setdefault("progress", {})
                d.pop(rest, None) if dele else d.__setitem__(rest, store)
            elif kind == "rating":
                d, at = state.setdefault("ratings", {}), state.setdefault("ratedAt", {})
                if dele:
                    d.pop(rest, None); at.pop(rest, None)
                else:
                    d[rest] = store; at[rest] = when // 1000
            elif kind in ("like", "play", "pref"):
                d = state.setdefault({"like": "likes", "play": "plays", "pref": "prefs"}[kind], {})
                d.pop(rest, None) if dele else d.__setitem__(rest, store)
            elif kind == "list":
                l = lists.get(rest)
                if dele:
                    if l:
                        state["lists"].remove(l); del lists[rest]
                        for ik in [x for x in pos if _split_item(x)[0] == rest]:
                            del pos[ik]; flat.pop(ik, None)
                else:
                    if not l:
                        if len(lists) >= MAX_LISTS:
                            raise _Reject("full")
                        l = {"id": rest, "items": []}
                        state["lists"].append(l); lists[rest] = l
                    l["title"] = str(store.get("title") or "")[:40] or "Untitled list"
                    l["subtitle"] = str(store.get("subtitle") or "")[:80]
                    l["showOnHome"] = store.get("showOnHome") is True
                    for flag in ("prioList", "noRecs"):
                        if store.get(flag) is True:
                            l[flag] = True
                        else:
                            l.pop(flag, None)
                    order[rest] = _num(store.get("order")) if "order" in store else order.get(rest, float(len(lists)))
                    store = _list_meta_value(l, order[rest])
                relist = True
            else:                                           # item/<list>/<title>
                lid, key = _split_item(k)
                l = lists.get(lid)
                if not l:
                    le = entries.get("list/" + lid)
                    if dele or (le and le.get("d") and le["t"] >= t):
                        lost(c, k)                          # the list was deleted: nothing to add to / remove from
                        if cid:
                            seen.add(cid); meta["ids"].append(cid)
                        continue
                    raise _Reject("no_list")
                items = l.setdefault("items", [])
                old = next((i for i in items if i.get("key") == key), None)
                if dele:
                    if old:
                        items.remove(old)
                    pos.pop(k, None)
                else:
                    if not old and len(items) >= MAX_LIST_ITEMS:
                        raise _Reject("full")
                    it = {"key": key, "added": int(_num(store.get("added"))) or when // 1000}
                    if store.get("prio") is True:
                        it["prio"] = True
                    if old:
                        items[items.index(old)] = it
                    else:
                        items.append(it)
                    p = store.get("pos")
                    p = float(p) if isinstance(p, (int, float)) and not isinstance(p, bool) else (min(pos.get(_item_key(lid, i["key"]), 0.0) for i in items) - 1.0)
                    pos[k] = p
                    store = dict({"added": it["added"], "pos": p}, **({"prio": True} if it.get("prio") else {}))
                touched_lists.add(lid)
            if dele:
                flat.pop(k, None)
                _put(meta, k, when, "", dev, dele=True)
            else:
                flat[k] = store
                _put(meta, k, when, _h(store), dev, store.get("pos") if kind == "item" else None)
            applied += 1
            dirty = True
            if cid:
                seen.add(cid); meta["ids"].append(cid)
        except _Reject as ex:
            rej(c, str(ex))
        except (TypeError, ValueError, AttributeError, KeyError):
            rej(c, "bad_change")

    for lid in touched_lists:                               # put the titles in pos order (ties: key, so everyone agrees)
        l = lists.get(lid)
        if l:
            l["items"].sort(key=lambda i: (pos.get(_item_key(lid, i["key"]), 0.0), i["key"]))
    if relist:                                              # "My List" first, the rest by order
        ls = state["lists"]
        ls.sort(key=lambda l: (l.get("id") != DEFAULT_LIST, order.get(str(l.get("id")), 1e9), str(l.get("id"))))
    if dirty:
        reconcile(state, meta, now, keep_t=True)            # cascades (titles of a deleted list, renumbering)
    compact(meta, now)
    return ({"ok": True, "head": cursor_of(meta), "applied": applied, "superseded": superseded,
             "duplicate": duplicate, "rejected": rejected, "serverTime": now}, dirty)
