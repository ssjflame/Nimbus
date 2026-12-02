"""Activity log for Nimbus (Python 3.9, stdlib only): who watched, downloaded for offline, added to the server
or requested what. Append-only JSON lines in DATA_DIR/activity.jsonl, bounded, queryable by an owner / co-owner.

One event: {"t": ms, "kind": "watch"|"download"|"add"|"request", "user": id|None, "userName": str|None,
            "profile": id|None, "id": title key or library id, "title": str, "detail": str|None}
"""
import json
import os
import re
import threading
import time
from pathlib import Path

KINDS = ("watch", "download", "add", "request", "security")
MAX_EVENTS = 40000          # compacted back to KEEP_EVENTS when the file grows past this
KEEP_EVENTS = 30000
WATCH_DEDUPE = 30 * 60      # the same person re-opening the same video within 30 min is one "watched" line

_lock = threading.RLock()
_file = None
_count = None               # lines in the file (lazy)
_recent = {}                # (kind, user, profile, id) -> last time logged, for de-duping


def init(data_dir):
    global _file, _count
    with _lock:
        _file = Path(data_dir) / "activity.jsonl"
        _count = None
        _recent.clear()


def _clean(s, limit):
    return re.sub(r"[\x00-\x1f]", " ", str(s))[:limit] if s not in (None, "") else None


def _lines():
    if _file is None or not _file.exists():
        return []
    out = []
    with open(str(_file), "r", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if isinstance(e, dict) and e.get("kind") in KINDS:
                out.append(e)
    return out


def _compact(events):
    events = events[-KEEP_EVENTS:]
    tmp = _file.with_name(_file.name + ".%s.tmp" % "%d-%d" % (os.getpid(), threading.get_ident()))
    with open(str(tmp), "w", encoding="utf-8") as fh:
        for e in events:
            fh.write(json.dumps(e, separators=(",", ":")) + "\n")
    os.replace(str(tmp), str(_file))
    return len(events)


def log(kind, user=None, user_name=None, profile=None, tid=None, title=None, detail=None, now=None, dedupe=None):
    """Record one event. Returns the event, or None when it was skipped (unknown kind, duplicate, no store)."""
    global _count
    if kind not in KINDS or _file is None:
        return None
    now = time.time() if now is None else now
    key = (kind, user, profile, tid)
    window = WATCH_DEDUPE if (dedupe is None and kind == "watch") else (dedupe or 0)
    with _lock:
        if window and now - _recent.get(key, 0) < window:
            return None
        _recent[key] = now
        if len(_recent) > 5000:
            for k in sorted(_recent, key=_recent.get)[:2500]:
                _recent.pop(k)
        e = {"t": int(now * 1000), "kind": kind, "user": _clean(user, 64), "userName": _clean(user_name, 64),
             "profile": _clean(profile, 32), "id": _clean(tid, 400), "title": _clean(title, 160), "detail": _clean(detail, 200)}
        try:
            _file.parent.mkdir(parents=True, exist_ok=True)
            with open(str(_file), "a", encoding="utf-8") as fh:
                fh.write(json.dumps(e, separators=(",", ":")) + "\n")
            if _count is None:
                _count = len(_lines())
            else:
                _count += 1
            if _count > MAX_EVENTS:
                _count = _compact(_lines())
        except OSError:
            return None
        return e


def query(user=None, profile=None, kind=None, since=None, limit=200, before=None):
    """Newest first. since / before are ms timestamps; limit is capped at 1000."""
    try:
        limit = max(1, min(1000, int(limit or 200)))
    except (TypeError, ValueError):
        limit = 200
    try:
        since = int(since) if since not in (None, "") else None
        before = int(before) if before not in (None, "") else None
    except (TypeError, ValueError):
        raise ValueError("since / before are millisecond timestamps")
    if kind not in (None, "") and kind not in KINDS:
        raise ValueError("kind is one of: " + ", ".join(KINDS))
    with _lock:
        events = _lines()
    out = []
    events.sort(key=lambda e: e.get("t", 0))   # stable: file order breaks ties
    for e in reversed(events):
        if user and e.get("user") != user:
            continue
        if profile and e.get("profile") != profile:
            continue
        if kind and e.get("kind") != kind:
            continue
        if since is not None and e.get("t", 0) <= since:
            continue
        if before is not None and e.get("t", 0) >= before:
            continue
        out.append(e)
        if len(out) >= limit:
            break
    return out


def forget_user(uid):
    """Account deleted: drop its history."""
    global _count
    with _lock:
        events = [e for e in _lines() if e.get("user") != uid]
        if _file is not None and _file.exists():
            _count = _compact(events) if events else 0
            if not events:
                _file.unlink()
