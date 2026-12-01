"""Should this device stay awake right now?

One answer for every platform that can run a Nimbus server (the Mac app, the Windows / Linux app, later a phone):
the app polls GET /api/awake on its own server and holds a *system* sleep lock (never the display) while `hold` is
true. The person chooses the rule in Settings -> This device -> "Keep this device awake":

    never    Nimbus doesn't control sleep at all
    big      (default) only while other devices still have more than N GB to fetch from this one (N = 30, 1..500)
    active   while someone is watching or downloading
    always   whenever Nimbus is sharing with other devices

What counts as a transfer: /media and /linked file requests from another device (downloads say so with the
X-Nimbus-Download header; a download queue may state what is left of the whole queue in X-Nimbus-Download-Remaining),
running conversions, and uploads to this device. Memory only; settings live in config.json under "awake".
Python 3.9, standard library only."""
import re
import threading
import time

MODES = ("never", "big", "active", "always")
DEFAULT = {"mode": "big", "thresholdGb": 30}
GB = 1000 ** 3
LIVE_S = 75          # a transfer counts for this long after its last request (players and downloaders read ahead)
MAX_ITEMS = 600

_lock = threading.Lock()
_items = {}          # (peer key, path) -> {name, kind, remaining, last, queue}
_released = {"on": False}
_deps = {}


def init(**deps):
    """deps: load_config() -> dict, save_config(dict), media_size(path) -> int|None, presence (the presence module),
    streams() -> list of running conversions"""
    _deps.update(deps)


# ---- settings ----

def settings():
    try:
        raw = (_deps["load_config"]() or {}).get("awake") or {}
    except Exception:
        raw = {}
    mode = raw.get("mode") if raw.get("mode") in MODES else DEFAULT["mode"]
    gb = raw.get("thresholdGb")
    if type(gb) not in (int, float) or not 1 <= gb <= 500:
        gb = DEFAULT["thresholdGb"]
    return {"mode": mode, "thresholdGb": int(gb)}


def set_settings(body):
    if not isinstance(body, dict):
        raise ValueError("Expected the sleep settings.")
    cur = settings()
    if "mode" in body:
        if body["mode"] not in MODES:
            raise ValueError("Pick one of: never, big, active, always.")
        cur["mode"] = body["mode"]
    if "thresholdGb" in body:
        gb = body["thresholdGb"]
        if type(gb) not in (int, float) or not 1 <= gb <= 500:
            raise ValueError("The size limit must be between 1 and 500 GB.")
        cur["thresholdGb"] = int(gb)
    cfg = _deps["load_config"]() or {}
    cfg["awake"] = cur
    _deps["save_config"](cfg)
    with _lock:
        _released["on"] = False
    return state()


def release():
    """"Let it sleep": drop the hold until the current transfers have finished (or new settings are saved)."""
    with _lock:
        _released["on"] = True
    return state()


# ---- what is being transferred ----

def _range_start(value):
    m = re.match(r"\s*bytes=(\d+)-", value or "")
    return int(m.group(1)) if m else 0


def _int_header(headers, name, limit=10 ** 15):
    try:
        v = int(str(headers.get(name) or "").strip())
        return v if 0 <= v <= limit else None
    except (TypeError, ValueError):
        return None


def note(handler, path, method="GET"):
    """Call once per request next to presence.note(). Never raises."""
    try:
        auth = getattr(handler, "auth", None)
        if auth is not None and getattr(auth, "local", False):
            return
        media = path.startswith("/media/") or path.startswith("/linked/")
        upload = method == "POST" and path.startswith("/api/upload")
        if not media and not upload:
            return
        headers = handler.headers
        dev = getattr(auth, "device", None) if auth is not None else None
        ip = str(handler.client_address[0])
        if getattr(handler, "link_ok", False):
            peer, name = "link:" + ip, "a linked device"
        elif dev:
            peer, name = "dev:" + str(dev.get("id")), dev.get("name") or "a device"
        elif auth is not None and getattr(auth, "active", False):
            return
        elif _this_computer(handler, ip):
            return
        else:
            peer, name = "ip:" + ip, ip
        if upload:
            kind, remaining, queue = "upload", _int_header(headers, "Content-Length") or 0, None
        else:
            kind = "download" if headers.get("X-Nimbus-Download") else "stream"
            size = None
            try:
                size = _deps["media_size"](path) if "media_size" in _deps else None
            except Exception:
                size = None
            remaining = max(0, int(size) - _range_start(headers.get("Range"))) if size else 0
            queue = _int_header(headers, "X-Nimbus-Download-Remaining") if kind == "download" else None
        track(peer, name, path, kind, remaining, queue)
    except Exception:
        pass


def _this_computer(handler, ip):
    fn = getattr(handler, "is_this_computer", None)
    if callable(fn):
        try:
            return bool(fn())
        except Exception:
            pass
    return ip in ("127.0.0.1", "::1", "::ffff:127.0.0.1")


def track(peer, name, path, kind, remaining, queue=None, now=None):
    now = now or time.time()
    with _lock:
        if len(_items) >= MAX_ITEMS:
            for k in sorted(_items, key=lambda k: _items[k]["last"])[:MAX_ITEMS // 4]:
                _items.pop(k, None)
        _items[(peer, path)] = {"name": str(name)[:60], "kind": kind, "remaining": int(remaining or 0),
                                "queue": queue, "last": now}


def _live(now):
    with _lock:
        for k in [k for k, it in _items.items() if now - it["last"] > LIVE_S]:
            _items.pop(k, None)
        return {k: dict(it) for k, it in _items.items()}


def state(now=None):
    """{hold, reason, bytesRemaining, mode, thresholdGb, transfers, released}"""
    now = now or time.time()
    st = settings()
    live = _live(now)
    per_peer = {}
    for (peer, _path), it in live.items():
        p = per_peer.setdefault(peer, {"name": it["name"], "bytes": 0, "queue": None, "kinds": set()})
        p["kinds"].add(it["kind"])
        if it["kind"] != "stream":          # watching is "someone is here", not a pile of bytes still owed
            p["bytes"] += it["remaining"]
            if it["queue"] is not None:
                p["queue"] = max(p["queue"] or 0, it["queue"])
    for p in per_peer.values():
        if p["queue"] is not None:
            p["bytes"] = max(p["bytes"], p["queue"])   # the client knows its whole queue; we only see the open file
    total = sum(p["bytes"] for p in per_peer.values())
    try:
        converting = len([s for s in (_deps["streams"]() if "streams" in _deps else []) if s.get("running")])
    except Exception:
        converting = 0
    watching = sum(1 for p in per_peer.values() if "stream" in p["kinds"])
    moving = [p for p in per_peer.values() if p["kinds"] - {"stream"}]
    busy = bool(per_peer or converting)
    sharing = True
    try:
        if "presence" in _deps:
            sharing = _deps["presence"].snapshot(now).get("reach") != "none"
    except Exception:
        sharing = True
    biggest = max(moving, key=lambda p: p["bytes"]) if moving else None
    mode = st["mode"]
    hold, reason = False, ""
    if mode == "big":
        if total > st["thresholdGb"] * GB:
            hold, reason = True, "sending %s to %s" % (_size(total), _who(moving, biggest))
    elif mode == "active":
        if moving:
            hold, reason = True, "sending %s to %s" % (_size(total), _who(moving, biggest))
        elif watching:
            hold, reason = True, "%d device%s watching" % (watching, " is" if watching == 1 else "s are")
        elif converting:
            hold, reason = True, "converting a video for another device"
    elif mode == "always":
        if sharing:
            hold, reason = True, "sharing is on"
    with _lock:
        if _released["on"] and not busy:
            _released["on"] = False        # the transfers it was released for are over; the rule applies again
        released = _released["on"]
    if released and hold:
        hold, reason = False, "you let it sleep; the rule comes back after these transfers"
    return {"hold": hold, "reason": reason, "bytesRemaining": int(total), "mode": mode,
            "thresholdGb": st["thresholdGb"], "transfers": len(moving), "watching": watching,
            "converting": converting, "released": released,
            "line": ("Staying awake: " + reason) if hold else ""}


def _who(moving, biggest):
    if not biggest:
        return "another device"
    return biggest["name"] if len(moving) == 1 else "%s and %d more" % (biggest["name"], len(moving) - 1)


def _size(n):
    if n >= 10 * GB:
        return "%d GB" % round(n / GB)
    if n >= GB:
        return "%.1f GB" % (n / GB)
    return "%d MB" % max(1, round(n / 1000 ** 2))


def _reset_for_tests():
    with _lock:
        _items.clear()
        _released["on"] = False
