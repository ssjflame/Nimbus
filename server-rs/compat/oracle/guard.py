"""Safety nets for people you barely know: a signed-in member can't flood the server or send it huge bodies.

Runs as an accounts request check (after sign-in is settled, before the endpoint). People who may add to the
server (owner, admins) and this computer itself are never limited - the limits are for guests.

  * writes (POST / PUT / PATCH / DELETE): WRITES per minute per person, then 429 with Retry-After
  * /api/activity/log: LOGS per minute per person (the activity history is shared; a flood would push real history out)
  * request bodies: at most BODY_MAX bytes (a profile picture is the biggest thing a member legitimately sends)
"""
import collections
import os
import threading
import time

WINDOW = 60.0
WRITES = int(os.environ.get("NIMBUS_GUARD_WRITES") or 600)
LOGS = int(os.environ.get("NIMBUS_GUARD_LOGS") or 30)
BODY_MAX = 8 * 1024 * 1024

_lock = threading.Lock()
_hits = {}          # (kind, who) -> deque of timestamps
_accounts = None


def init(accounts):
    global _accounts
    _accounts = accounts
    accounts.add_request_check(check)


def _who(h):
    a = getattr(h, "auth", None)
    if a is None or not getattr(a, "active", False):
        return None                      # no accounts yet: nothing to tell people apart by
    user = a.user
    if not user:
        return None                      # signed-out callers only reach the sign-in API, which has its own limits
    if getattr(a, "local", False) or _accounts.has_perm(user, "canAddToServer"):
        return None                      # this computer, the owner, admins
    return str(user.get("id") or "")


def _take(kind, who, limit, now=None):
    """0 when this hit is allowed, else seconds to wait."""
    now = time.time() if now is None else now
    with _lock:
        q = _hits.get((kind, who))
        if q is None:
            if len(_hits) > 4000:
                for k in [k for k, v in _hits.items() if not v or now - v[-1] > WINDOW]:
                    _hits.pop(k, None)
            q = _hits[(kind, who)] = collections.deque()
        while q and now - q[0] >= WINDOW:
            q.popleft()
        if len(q) >= limit:
            return max(1, int(WINDOW - (now - q[0])) + 1)
        q.append(now)
    return 0


def check(h, url, path):
    if h.command not in ("POST", "PUT", "PATCH", "DELETE"):
        return None
    who = _who(h)
    if not who:
        return None
    try:
        n = int(h.headers.get("Content-Length") or 0)
    except ValueError:
        n = -1
    if n < 0 or n > BODY_MAX:
        h.close_connection = True
        return (413, "That's too large to send.")
    wait = _take("log", who, LOGS) if path == "/api/activity/log" else 0
    wait = wait or _take("write", who, WRITES)
    if wait:
        return (429, "Too many requests. Try again in %d seconds." % wait)
    return None


def take_job(h, kind, per_minute):
    """True when this caller may start another costly job of this kind (always for owner / admins / this computer)."""
    who = _who(h)
    return not who or not _take("job:" + kind, who, per_minute)


def reset():
    with _lock:
        _hits.clear()
