"""Who is using this server right now.

Kept in memory only: one entry per signed-in device (or per address before accounts exist) that is not this computer.
The Mac app polls GET /api/presence to show "Sharing - 2 devices connected" in the menu bar, to warn before quitting
while someone is watching, and to hold the Mac awake only while a stream or download is actually running.
Python 3.9, standard library only."""
import threading
import time

ACTIVE_S = 300      # "connected": talked to the server in the last 5 minutes
STREAM_S = 75       # "streaming": asked for video bytes in the last 75 seconds (players read ahead, so not every second)
MAX_PEERS = 400

_lock = threading.Lock()
_peers = {}         # key -> {name, user, platform, ip, via, last, stream, what}
_deps = {}


def init(**deps):
    """deps: classify(ip) -> loopback|private|tailscale|public, peer_ip(handler), streams() -> list of dicts,
    remote_settings() -> {"mode", "lan"}, is_setup() -> bool"""
    _deps.update(deps)


def _is_media(path):
    return (path.startswith("/media/") or path.startswith("/linked/")
            or (path.startswith("/api/stream/") and not path.endswith(("/qualities", "/status", "/settings"))))


def note(handler, path):
    """Call once per request, after the sign-in gate. Never raises; costs a dict update."""
    try:
        auth = getattr(handler, "auth", None)
        if auth is not None and getattr(auth, "local", False):
            return      # this computer itself
        ip = _deps["peer_ip"](handler) if "peer_ip" in _deps else str(handler.client_address[0])
        via = _deps["classify"](ip) if "classify" in _deps else "private"
        dev = getattr(auth, "device", None) if auth is not None else None
        user = getattr(auth, "user", None) if auth is not None else None
        if getattr(handler, "link_ok", False):
            key, name, platform = "link:" + ip, "Linked device", "linked"
        elif dev:
            key, name, platform = "dev:" + str(dev.get("id")), dev.get("name") or "Device", dev.get("platform") or ""
        elif auth is not None and getattr(auth, "active", False):
            return      # accounts are on and this caller isn't signed in: not "connected"
        elif via == "loopback":
            return      # before accounts exist, this computer's own pages
        else:
            key, name, platform = "ip:" + ip, ip, ""
        now = time.time()
        media = _is_media(path)
        with _lock:
            p = _peers.get(key)
            if p is None:
                if len(_peers) >= MAX_PEERS:
                    oldest = min(_peers, key=lambda k: _peers[k]["last"])
                    _peers.pop(oldest, None)
                p = _peers[key] = {"stream": 0.0, "what": ""}
            p.update(name=str(name)[:60], user=(user or {}).get("name") or "", platform=str(platform)[:20],
                     ip=ip, via={"private": "lan"}.get(via, via), last=now)
            if media:
                p["stream"] = now
                p["what"] = "download" if getattr(handler, "headers", None) is not None and \
                    handler.headers.get("X-Nimbus-Download") else "stream"
    except Exception:
        pass


def forget(device_id):
    with _lock:
        _peers.pop("dev:" + str(device_id), None)


def snapshot(now=None):
    now = now or time.time()
    with _lock:
        for k in [k for k, p in _peers.items() if now - p["last"] > 3600]:
            _peers.pop(k, None)
        rows = [dict(p, key=k) for k, p in _peers.items() if now - p["last"] <= ACTIVE_S]
    rows.sort(key=lambda p: -p["last"])
    devices = [{"name": p["name"], "user": p["user"], "platform": p["platform"], "via": p["via"],
                "idle": int(now - p["last"]), "streaming": now - p["stream"] <= STREAM_S,
                "activity": p["what"] if now - p["stream"] <= STREAM_S else ""} for p in rows]
    try:
        conv = [s for s in (_deps["streams"]() if "streams" in _deps else []) if s.get("running")]
    except Exception:
        conv = []
    streaming = sum(1 for d in devices if d["streaming"])
    try:
        rs = _deps["remote_settings"]() if "remote_settings" in _deps else {}
    except Exception:
        rs = {}
    mode = rs.get("mode") or "off"
    reach = "internet" if mode in ("portforward", "tailscale", "p2p") else ("lan" if rs.get("lan") else "none")
    try:
        setup = bool(_deps["is_setup"]()) if "is_setup" in _deps else False
    except Exception:
        setup = False
    return {"devices": devices, "connected": len(devices), "streaming": streaming, "converting": len(conv),
            "busy": bool(streaming or conv), "reach": reach, "mode": mode, "accounts": setup, "at": int(now)}


def summary(snap=None):
    """One line for the menu bar."""
    s = snap or snapshot()
    if s["reach"] == "none":
        return "Not shared with other devices"
    n = s["connected"]
    if not n:
        return "Sharing · no devices connected"
    line = "Sharing · %d device%s connected" % (n, "" if n == 1 else "s")
    if s["streaming"]:
        line += " · %d watching" % s["streaming"]
    return line
