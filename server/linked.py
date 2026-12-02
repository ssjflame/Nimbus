"""Linked servers: several Nimbus servers shown as ONE library.

Two servers are linked once the owner of each has agreed (a 6-digit code typed on one, or a "Link" click on a server
found on the home network plus "Approve" on the other). Each side then keeps the other as a peer:
    {id, name, urls: [...], fingerprint, secret, status}
The shared secret only ever signs requests (HMAC). It is never sent in the clear, not even while linking:
  * with a code, both sides run SPAKE2 (linkpake.py) - the code never travels, an eavesdropper learns nothing, and a
    device that doesn't know the code gets a handful of online guesses before the code dies;
  * with a "Link" click there is no code, so the key comes from a Diffie-Hellman exchange. That defeats listening,
    not tampering: both owners are shown the same 4-digit check number unless someone sits in between;
  * the key is replaced every 30 days (rekey), the old one honoured for a few hours.
Not covered: plain-HTTP traffic on the home network is signed, not encrypted - titles and video are visible to
someone listening on that network (use the HTTPS listener / Tailscale between homes).

What a peer may do here (and nothing else): read this server's OWN library index and fetch the media, subtitles,
thumbnails, skip markers, black-bar data and on-the-fly conversions of files in it. It can't see accounts, profiles,
watch state, lists or settings, and it can't change or delete anything.

Merging happens on the "home" server (the one an app is signed in to): its own titles first, then every linked
server's. The same film on two servers becomes one title with two sources; a show split across servers becomes one
show. Only direct links are merged - a peer's library export never includes what IT got from its own peers.

Streaming: linked files appear under /linked/<peer id>/... on the home server, which passes range requests through
to the peer (so the web and Mac players work unchanged). Apps that can reach the peer directly ask
GET /api/link/play?video=... for a direct address with a short-lived signed ticket.
"""
import base64
import copy
import hashlib
import hmac
import http.client
import json
import os
import re
import secrets
import shutil
import socket
import ssl
import subprocess
import threading
import time
import urllib.parse

import linkpake

ID_PREFIX = "linked:"          # ids / video paths of a peer's titles: linked:<peer id>/<their id>
URL_PREFIX = "/linked/"        # their files through this server: /linked/<peer id>/media/...
_URL_HEADS = ("/media/", "/subs/", "/api/thumb", "/api/epthumb", "/api/subtrack", "/api/stream/")
_ID_KEYS = ("id", "videoPath", "key", "path", "video_rel")
CODE_TTL = 600
CODE_TRIES = 5
SKEW = 300                     # seconds a signed request stays valid
TICKET_MAX = 6 * 3600
POLL = float(os.environ.get("NIMBUS_LINK_POLL") or 30)
ONLINE_FOR = max(3 * POLL + 10, 12)
MAX_PEERS = 24
MAX_PENDING = 8
PREV_FOR = TICKET_MAX + 3600      # an old link key stays valid this long after a re-key (open tickets, lost replies)
REKEY_EVERY = 30 * 86400
HS_TTL = 60

# What a linked server (signed request) may ask for. Everything else answers 403.
_PEER_GET = ("/media/", "/subs/")
_PEER_GET_EXACT = ("/api/thumb", "/api/epthumb", "/api/markers", "/api/bars", "/api/subs/list", "/api/subtrack",
                   "/api/mediainfo", "/api/stream/qualities", "/api/subs/syncstatus")
_PEER_POST_EXACT = ("/api/stream/start", "/api/stream/stop", "/api/bars/playing")
_STREAM_FILE = re.compile(r"/api/stream/[A-Za-z0-9_-]{16,40}/[A-Za-z0-9.-]{1,24}")
# API calls about one video that the home server passes on when the video lives on a peer
_FORWARD_GET = _PEER_GET_EXACT
_FORWARD_POST = _PEER_POST_EXACT
_FORWARD_PARAMS = ("video", "id", "v", "path")

_lock = threading.RLock()
_ctx = {}
_state = None
_codes = {}            # code -> {"exp", "tries"}  (one open code at a time)
_handshakes = {}       # id -> {"exp", "key", "info", "secret", "code"}: a code claim waiting for its proof
_claim_fail = {}       # ip -> [times]
_base_ok = {}          # peer id -> {"url", "at"}
_seen = {}             # peer id -> last good hello (time)
_libs = {}             # peer id -> {"etag", "titles", "x": transformed titles}
_export = {}            # peer id -> {"at", "val"}
_nearby = {"at": 0.0, "list": [], "busy": False}
_orig_scan = [None]
_started = [False]


# ---------------------------------------------------------------- storage
def _file():
    return _ctx["data"] / "linked.json"


def _load():
    global _state
    if _state is None:
        try:
            _state = json.loads(_file().read_text("utf-8"))
        except Exception:
            _state = {}
        if not isinstance(_state, dict):
            _state = {}
        _state.setdefault("peers", {})
        _state.setdefault("settings", {})
    return _state


def _save():
    f = _file()
    tmp = f.with_name(f.name + ".%s.tmp" % "%d-%d" % (os.getpid(), threading.get_ident()))
    with open(str(tmp), "w", encoding="utf-8") as fh:
        json.dump(_state, fh, separators=(",", ":"))
    os.replace(str(tmp), str(f))
    try:
        os.chmod(str(f), 0o600)
    except OSError:
        pass


def _lib_dir():
    d = _ctx["data"] / "linked"
    d.mkdir(parents=True, exist_ok=True)
    return d


def settings():
    with _lock:
        s = _load()["settings"]
        return {"hideOffline": bool(s.get("hideOffline")), "noDownloads": bool(s.get("noDownloads")),
                "defaultTarget": str(s.get("defaultTarget") or "local")}


def peers(status=None):
    with _lock:
        ps = [dict(p) for p in _load()["peers"].values()]
    return [p for p in ps if status is None or p.get("status") == status]


def _peer(pid):
    with _lock:
        p = _load()["peers"].get(str(pid))
        return dict(p) if p else None


# ---------------------------------------------------------------- who am I
_me_cache = {"at": 0.0, "val": None}


def my_info(fresh=False):
    """This server's id, name and addresses (remembered for a few seconds: asked on every request)."""
    hit = _me_cache["val"]
    if hit is not None and not fresh and time.time() - _me_cache["at"] < 10:
        return dict(hit)
    info = _ctx["accounts"].server_info()
    out = {"id": info.get("id", ""), "name": os.environ.get("NIMBUS_LINK_NAME") or info.get("name") or "Nimbus", "urls": my_urls(), "v": 1}
    if info.get("fingerprint"):
        out["fingerprint"] = info["fingerprint"]
    _me_cache.update(at=time.time(), val=out)
    return dict(out)


def my_urls():
    out = []
    try:
        out += [u for u in _ctx["remote"].urls() if isinstance(u, str)]
    except Exception:
        pass
    out += [u.strip() for u in (os.environ.get("NIMBUS_LINK_URLS") or "").split(",") if u.strip()]
    port = _ctx["port"]()
    if port:   # last resort, for two servers on one computer (a wrong match is caught by the id check)
        out.append("http://127.0.0.1:%s" % port)
    seen, uniq = set(), []
    for u in out:
        u = _clean_url(u)
        if u and u not in seen:
            seen.add(u)
            uniq.append(u)
    return uniq[:6]


def _clean_url(u):
    """A peer's address: http(s)://host[:port] and nothing else (no path, query, user info)."""
    if not isinstance(u, str) or len(u) > 200:
        return None
    try:
        p = urllib.parse.urlsplit(u.strip())
        if p.scheme not in ("http", "https") or not p.hostname or p.username is not None or p.password is not None:
            return None
        if p.path not in ("", "/") or p.query or p.fragment:
            return None
        port = p.port
    except ValueError:
        return None
    host = p.hostname
    if not re.fullmatch(r"[A-Za-z0-9.\-:]{1,120}", host):
        return None
    if ":" in host:
        host = "[%s]" % host
    return "%s://%s%s" % (p.scheme, host, (":%d" % port) if port else "")


def _clean_urls(urls):
    out = []
    for u in urls if isinstance(urls, list) else []:
        u = _clean_url(u)
        if u and u not in out:
            out.append(u)
    return out[:6]


def _clean_peer_info(d):
    if not isinstance(d, dict):
        raise ValueError("That isn't a Nimbus server.")
    pid = str(d.get("id") or "")
    if not re.fullmatch(r"[A-Za-z0-9_-]{4,64}", pid):
        raise ValueError("That isn't a Nimbus server.")
    name = re.sub(r"[\x00-\x1f<>]", "", str(d.get("name") or "Nimbus")).strip()[:60] or "Nimbus"
    fp = str(d.get("fingerprint") or "").lower()
    fp = fp if re.fullmatch(r"[0-9a-f:]{32,128}", fp) else ""
    return {"id": pid, "name": name, "urls": _clean_urls(d.get("urls")), "fingerprint": fp}


# ---------------------------------------------------------------- signing
def _sig(secret, *parts):
    return hmac.new(secret.encode("utf-8"), "|".join(str(p) for p in parts).encode("utf-8"), hashlib.sha256).hexdigest()


def _auth_header(peer, method, pathq):
    ts, nonce = str(int(time.time())), secrets.token_hex(6)
    return "%s.%s.%s.%s" % (my_info()["id"], ts, nonce, _sig(peer["secret"], "req", method.upper(), pathq, ts, nonce))


try:
    _TEST_SKEW = float(os.environ.get("NIMBUS_TEST_CLOCK_SKEW") or 0)   # tests only: act as a device whose clock is off
except ValueError:
    _TEST_SKEW = 0.0


def _now():
    """This device's idea of the time for link signatures and tickets."""
    return time.time() + _TEST_SKEW


_clock = {}          # peer id -> seconds their clock is ahead of ours (learnt from a "clocks differ" answer)


def _peer_now(pid):
    return _now() + _clock.get(pid, 0)


def _auth_headers(peer, method, pathq, data=b""):
    """X-Nimbus-Link (older peers check this one) and X-Nimbus-Link2, which also covers the body: without it someone
    on the path could swap a request's body (a re-key's public value, a download) while keeping a valid signature.
    Both carry the same fresh nonce; the receiver refuses a nonce it has already seen."""
    ts, nonce = str(int(_peer_now(peer.get("id")))), secrets.token_hex(8)
    me, m = my_info()["id"], method.upper()
    bh = hashlib.sha256(data or b"").hexdigest()
    return {"X-Nimbus-Link": "%s.%s.%s.%s" % (me, ts, nonce, _sig(peer["secret"], "req", m, pathq, ts, nonce)),
            "X-Nimbus-Link2": "%s.%s.%s.%s" % (me, ts, nonce, _sig(peer["secret"], "req2", m, pathq, ts, nonce, bh))}


_nonces = {}          # (peer id, nonce) -> when it was used: a signed request is accepted once


def _nonce_fresh(pid, nonce):
    now = time.time()
    with _lock:
        if len(_nonces) > 20000 or (_nonces and now - min(_nonces.values()) > 4 * SKEW):
            for k in [k for k, t in _nonces.items() if now - t > 2 * SKEW + 5]:
                del _nonces[k]
        if (pid, nonce) in _nonces:
            return False
        _nonces[(pid, nonce)] = now
        return True


def _secrets_of(peer):
    """The link key, then the previous one while it is still honoured (after a re-key)."""
    out = [peer.get("secret")] if peer.get("secret") else []
    prev = peer.get("prev")
    if isinstance(prev, dict) and prev.get("secret") and prev.get("until", 0) > time.time():
        out.append(prev["secret"])
    return out


def _check_header(value, method, pathq, want_secret=False, body=None, v2=None):
    """The peer a signed request comes from, or None. With want_secret: (peer, the key that signed it).
    v2 = the X-Nimbus-Link2 value (signature over the body too); once a peer has sent one, it must always send one.
    Each nonce is accepted once (a recorded request can't be played again)."""
    try:
        pid, ts, nonce, sig = str(v2 or value).split(".")
        peer = _peer(pid)
        if not peer or abs(_now() - int(ts)) > SKEW or not (8 <= len(nonce) <= 64):
            return None
        if not v2 and peer.get("v2"):
            return None                                    # this peer signs bodies: an unsigned body is someone else
        bh = hashlib.sha256(body or b"").hexdigest() if v2 else None
        for sec in _secrets_of(peer):
            want = _sig(sec, "req2", method.upper(), pathq, ts, nonce, bh) if v2 else _sig(sec, "req", method.upper(), pathq, ts, nonce)
            if hmac.compare_digest(sig, want):
                if not _nonce_fresh(pid, nonce):
                    return None
                if v2 and not peer.get("v2"):
                    with _lock:
                        q = _load()["peers"].get(pid)
                        if q is not None and not q.get("v2"):
                            q["v2"] = True
                            _save()
                return (peer, sec) if want_secret else peer
        return None
    except (ValueError, TypeError):
        return None


def _skewed(value):
    """Seconds a known peer's signed request is off our clock, when that (and not the signature) is why it failed."""
    try:
        pid, ts, nonce, sig = str(value).split(".")
        d = int(ts) - _now()
        return int(d) if _peer(pid) and abs(d) > SKEW else None
    except (ValueError, TypeError):
        return None


def make_ticket(peer, path, user="", ttl=TICKET_MAX):
    """Signed by the home server for one file on `peer`: lets an app fetch it straight from that server."""
    exp = str(int(_peer_now(peer.get("id")) + min(ttl, TICKET_MAX)))
    uh = hashlib.sha256(("%s|%s" % (peer["secret"], user)).encode("utf-8")).hexdigest()[:10]
    return "%s.%s.%s.%s" % (my_info()["id"], exp, uh, _sig(peer["secret"], "ticket", path, exp, uh)[:40])


def _check_ticket(value, path):
    try:
        pid, exp, uh, sig = str(value).split(".")
        peer = _peer(pid)
        if not peer or peer.get("status") != "active":
            return None
        if not (_now() < int(exp) <= _now() + TICKET_MAX + SKEW):
            return None
        for sec in _secrets_of(peer):
            if hmac.compare_digest(sig, _sig(sec, "ticket", path, exp, uh)[:40]):
                return peer
        return None
    except (ValueError, TypeError):
        return None


# ---------------------------------------------------------------- talking to a peer
class PeerError(Exception):
    pass


def _connect(base, fingerprint="", timeout=8):
    u = urllib.parse.urlsplit(base)
    if u.scheme == "https":
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE          # self-signed: trusted by its fingerprint instead (checked below)
        c = http.client.HTTPSConnection(u.hostname, u.port or 443, timeout=timeout, context=ctx)
        c.connect()
        want = re.sub(r"[^0-9a-f]", "", (fingerprint or "").lower())
        got = hashlib.sha256(c.sock.getpeercert(True) or b"").hexdigest()
        if not want or not hmac.compare_digest(want, got):
            c.close()
            raise PeerError("certificate mismatch")
        return c
    c = http.client.HTTPConnection(u.hostname, u.port or 80, timeout=timeout)
    c.connect()
    return c


def _probe(base, fingerprint="", timeout=3):
    """The server id answering at `base` (GET /api/ping only), or None."""
    try:
        c = _connect(base, fingerprint, timeout)
        try:
            c.request("GET", "/api/ping", headers={"Accept": "application/json"})
            r = c.getresponse()
            data = r.read(4096)
            if r.status != 200:
                return None
            j = json.loads(data.decode("utf-8"))
            return str(j.get("id") or "") if isinstance(j, dict) else None
        finally:
            c.close()
    except Exception:
        return None


def _base(peer, fresh=False):
    """A working address of this peer (checked by id), best first; remembered for a minute."""
    pid = peer["id"]
    hit = _base_ok.get(pid)
    if hit and not fresh and time.time() - hit["at"] < 60 and hit["url"] in peer.get("urls", []):
        return hit["url"]
    for u in peer.get("urls", []):
        if _probe(u, peer.get("fingerprint", "")) == pid:
            _base_ok[pid] = {"url": u, "at": time.time()}
            return u
    _base_ok.pop(pid, None)
    return None


def _open(peer, method, pathq, body=None, headers=None, timeout=20):
    """Signed request to a peer. Returns (connection, response) - the caller closes the connection."""
    last = None
    for attempt in (0, 1):
        base = _base(peer, fresh=bool(attempt))
        if not base:
            break
        try:
            for clock_try in (0, 1):
                c = _connect(base, peer.get("fingerprint", ""), timeout)
                data = json.dumps(body).encode("utf-8") if body is not None else None
                hd = _auth_headers(peer, method, pathq, data or b"")
                hd["Accept-Encoding"] = "identity"
                hd.update(headers or {})
                if data is not None:
                    hd["Content-Type"] = "application/json"
                    hd["Content-Length"] = str(len(data))
                c.request(method, pathq, body=data, headers=hd)
                r = c.getresponse()
                theirs = r.getheader("X-Nimbus-Server-Time") if r.status == 401 else None
                if theirs and not clock_try:
                    try:                                  # their clock is off from ours: sign with their time and try again
                        _clock[peer["id"]] = max(-10 * 365 * 86400, min(10 * 365 * 86400, int(theirs) - _now()))
                    except ValueError:
                        return c, r
                    try:
                        r.read()
                    except Exception:
                        pass
                    c.close()
                    continue
                return c, r
        except (OSError, http.client.HTTPException, PeerError) as e:
            last = e
            _base_ok.pop(peer["id"], None)
    raise PeerError("can't reach %s%s" % (peer.get("name") or "that server", (": %s" % last) if last else ""))


def _call(peer, method, pathq, body=None, timeout=20, cap=64 * 1024 * 1024):
    c, r = _open(peer, method, pathq, body, timeout=timeout)
    try:
        data = r.read(cap + 1)
        if len(data) > cap:
            raise PeerError("answer too large")
        try:
            j = json.loads(data.decode("utf-8")) if data else {}
        except ValueError:
            j = {}
        return r.status, j
    finally:
        c.close()


# ---------------------------------------------------------------- this server's own library, for peers
_QUAL = re.compile(r"(?i)\b(2160p|4k|uhd|1080p|720p|480p)\b")


def _quality(name):
    m = _QUAL.search(name or "")
    if not m:
        return ""
    q = m.group(1).lower()
    return "4K" if q in ("2160p", "4k", "uhd") else q


def _scope(d):
    d = d if isinstance(d, dict) else {}
    clean = lambda v: [str(x) for x in v if isinstance(x, str) and 0 < len(x) < 600][:5000] if isinstance(v, list) else []
    return {"mode": "only" if d.get("mode") == "only" else "all", "exclude": clean(d.get("exclude")), "only": clean(d.get("only"))}


def sharing():
    with _lock:
        sh = _load().get("share")
        sh = sh if isinstance(sh, dict) else {}
        return {"all": _scope(sh.get("all")), "peers": {str(k): _scope(v) for k, v in (sh.get("peers") or {}).items() if isinstance(v, dict)}}


def _title_ids(t):
    ids = {t.get("id")} | set(t.get("copies") or []) | set(t.get("merged") or [])
    ids |= {"root:" + r for r in (t.get("roots") or [t.get("root", "main")])}
    return {i for i in ids if i}


def _allowed_by(scope, ids):
    if scope["mode"] == "only" and not (ids & set(scope["only"])):
        return False
    return not (ids & set(scope["exclude"]))


def _is_shared(t, pid, sh=None):
    sh = sh or sharing()
    ids = _title_ids(t)
    return _allowed_by(sh["all"], ids) and (pid not in sh["peers"] or _allowed_by(sh["peers"][pid], ids))


def export(pid=""):
    """Own titles that have a file and are shared with this peer (never anything merged in from other peers)."""
    with _lock:
        hit = _export.get(pid)
        if hit is not None and time.time() - hit["at"] < 15:
            return hit["val"]
    srv = _ctx["srv"]
    sh = sharing()
    titles, denied = [], set()
    for t in (_orig_scan[0]() or {}).get("titles", []):
        if not t.get("available"):
            continue
        if not _is_shared(t, pid, sh):
            denied |= {i for i in _title_ids(t) if not i.startswith("root:")}
            continue
        t = dict(t)
        for k in ("copies", "merged", "root", "roots", "rootName", "hiddenEpisodes", "featured"):
            t.pop(k, None)
        if t.get("type") == "movie" and t.get("videoPath"):
            try:
                t["size"] = srv.lib_path(t["videoPath"]).stat().st_size
            except (OSError, ValueError):
                pass
            t["quality"] = _quality(t["videoPath"])
        titles.append(t)
    body = json.dumps(titles, sort_keys=True, separators=(",", ":"))
    val = {"etag": hashlib.sha1(body.encode("utf-8")).hexdigest()[:20], "titles": titles, "denied": denied}
    with _lock:
        _export[pid] = {"at": time.time(), "val": val}
    return val


def _path_shared(pid, rels):
    """False when any of these library paths belongs to a title this peer isn't given."""
    denied = export(pid)["denied"]
    if not denied:
        return True
    idx = getattr(_ctx["srv"], "VIDEO_INDEX", {})
    for r in rels:
        r = str(r or "").lstrip("/")
        if not r:
            continue
        if idx.get(r) in denied or any(r == d or r.startswith(d.rstrip("/") + "/") for d in denied):
            return False
    return True


def _request_rels(path, query):
    rels = []
    for head in ("/media/", "/subs/"):
        if path.startswith(head):
            rels.append(path[len(head):])
    for k, v in urllib.parse.parse_qsl(query or "", keep_blank_values=True):
        if k in _FORWARD_PARAMS + ("title",):
            rels.append(v)
    return rels


def set_sharing(body):
    body = body if isinstance(body, dict) else {}
    scope = str(body.get("scope") or "all")
    with _lock:
        st = _load()
        sh = st.setdefault("share", {})
        if not isinstance(sh, dict):
            sh = st["share"] = {}
        if scope == "all":
            cur = _scope(sh.get("all"))
        else:
            if scope not in st["peers"]:
                raise ValueError("That device isn't linked.")
            cur = _scope((sh.get("peers") or {}).get(scope))
        if body.get("reset"):
            cur = _scope(None)
        if body.get("mode") in ("all", "only"):
            cur["mode"] = body["mode"]
        for key in ("exclude", "only"):
            if isinstance(body.get(key), list):
                cur[key] = _scope({key: body[key]})[key]
        tgt = "only" if cur["mode"] == "only" and body.get("list") != "exclude" else "exclude"
        if isinstance(body.get("add"), str) and body["add"] and body["add"] not in cur[tgt]:
            cur[tgt].append(body["add"][:600])
        if isinstance(body.get("remove"), str):
            cur["exclude"] = [x for x in cur["exclude"] if x != body["remove"]]
            cur["only"] = [x for x in cur["only"] if x != body["remove"]]
        if scope == "all":
            sh["all"] = cur
        else:
            sh.setdefault("peers", {})[scope] = cur
        _save()
        _export.clear()
    return sharing_view()


def sharing_view():
    names, folders = {}, {}
    try:
        for t in (_orig_scan[0]() or {}).get("titles", []):
            if t.get("available"):
                names[t["id"]] = {"id": t["id"], "title": t.get("title"), "type": t.get("type"), "year": t.get("year"),
                                  "root": t.get("root", "main")}
        for f in _ctx["srv"].folder_list():
            folders["root:" + f["id"]] = {"id": "root:" + f["id"], "title": f.get("name") or "Library", "type": "folder"}
    except Exception:
        pass
    sh = sharing()

    def view(sc):
        lab = lambda i: names.get(i) or folders.get(i) or {"id": i, "title": i.rsplit("/", 1)[-1], "type": "gone"}
        return {"mode": sc["mode"], "exclude": [lab(i) for i in sc["exclude"]], "only": [lab(i) for i in sc["only"]]}
    return {"all": view(sh["all"]), "peers": {k: view(v) for k, v in sh["peers"].items()},
            "titles": sorted(names.values(), key=lambda t: str(t.get("title") or "").lower()), "folders": list(folders.values())}


# ---------------------------------------------------------------- peers' libraries, merged in
def _xform(pid, o, key=None):
    if isinstance(o, dict):
        return {k: _xform(pid, v, k) for k, v in o.items()}
    if isinstance(o, list):
        return [_xform(pid, v, key) for v in o]
    if isinstance(o, str) and o:
        if o.startswith(_URL_HEADS):
            return URL_PREFIX + pid + o
        if key in _ID_KEYS and not o.startswith(("http://", "https://", "/")):
            return ID_PREFIX + pid + "/" + o
    return o


def _set_lib(pid, etag, titles, store=True):
    x = []
    for t in titles if isinstance(titles, list) else []:
        if isinstance(t, dict) and t.get("type") in ("movie", "show") and isinstance(t.get("id"), str) and t.get("title"):
            x.append(_xform(pid, t))
    with _lock:
        _libs[pid] = {"etag": etag, "x": x}
    if store:
        try:
            (_lib_dir() / (pid + ".json")).write_text(json.dumps({"etag": etag, "titles": titles}, separators=(",", ":")), "utf-8")
        except OSError:
            pass


def _load_lib(pid):
    if pid in _libs:
        return
    try:
        j = json.loads((_lib_dir() / (pid + ".json")).read_text("utf-8"))
        _set_lib(pid, j.get("etag", ""), j.get("titles", []), store=False)
    except Exception:
        with _lock:
            _libs.setdefault(pid, {"etag": "", "x": []})


def online(pid):
    return time.time() - _seen.get(pid, 0) < ONLINE_FOR


def _src(t, server, name, is_online=True):
    return {"server": server, "name": name, "online": is_online, "video": t.get("video"), "videoPath": t.get("videoPath"),
            "subtitles": t.get("subtitles") or [], "native": t.get("native"), "quality": t.get("quality") or _quality(t.get("videoPath") or ""),
            "size": t.get("size")}


def merge_into(val):
    """Add every active peer's titles to a library scan result (a private copy - changed in place)."""
    act = peers("active")
    if not act or not isinstance(val, dict):
        return val
    srv = _ctx["srv"]
    titles = val.get("titles") or []
    me = my_info()
    hide = settings()["hideOffline"]
    by_tmdb, by_name = {}, {}
    hidden_all = set(hidden("all"))

    def nk(t):
        try:
            return (t.get("type"), srv.nkey(t.get("title")))
        except Exception:
            return (t.get("type"), str(t.get("title") or "").lower())

    def index(t):
        if t.get("tmdbId"):
            try:
                by_tmdb.setdefault((t.get("type"), int(t["tmdbId"])), t)
            except (ValueError, TypeError):
                pass
        by_name.setdefault(nk(t), []).append(t)

    def find(t):
        if t.get("tmdbId"):
            try:
                hit = by_tmdb.get((t.get("type"), int(t["tmdbId"])))
            except (ValueError, TypeError):
                hit = None
            if hit is not None:
                return hit
        for c in by_name.get(nk(t), []):
            if c.get("tmdbId") and t.get("tmdbId") and str(c["tmdbId"]) != str(t["tmdbId"]):
                continue
            if not t.get("year") or not c.get("year") or str(t["year"]) == str(c["year"]):
                return c
        return None

    for t in titles:
        index(t)
    # peers you can reach at home first, then the rest; stable by name
    order = sorted(act, key=lambda p: (not online(p["id"]), (p.get("name") or "").lower(), p["id"]))
    for p in order:
        pid, pname, on = p["id"], p.get("name") or "Nimbus", online(p["id"])
        if hide and not on:
            continue
        if "peer:" + pid in hidden_all:
            continue
        _load_lib(pid)
        for pt in (_libs.get(pid) or {}).get("x", []):
            if pt.get("id") in hidden_all:
                continue
            home = find(pt)
            if home is None:
                t = copy.deepcopy(pt)
                t["linked"] = pid
                t["servers"] = [{"id": pid, "name": pname, "online": on}]
                if t["type"] == "movie":
                    t["sources"] = [_src(t, pid, pname, on)]
                else:
                    for e in t.get("episodes") or []:
                        e["server"] = pid
                        if not on:
                            e["offline"] = True
                if not on:
                    t["serverOffline"] = True
                    t["available"] = False
                    if t["type"] == "movie":
                        t["video"] = None
                titles.append(t)
                index(t)
                continue
            sv = home.setdefault("servers", [] if home.get("linked") else [{"id": me["id"], "name": me["name"], "online": True, "here": True}])
            if not any(s["id"] == pid for s in sv):
                sv.append({"id": pid, "name": pname, "online": on})
            if home["type"] == "movie":
                if not home.get("sources"):
                    home["sources"] = [_src(home, "local", me["name"])] if home.get("video") else []
                home["sources"].append(_src(pt, pid, pname, on))
                better = on and (not home.get("video") or home.get("serverOffline"))
                if better:   # nothing playable here yet: play the peer's copy
                    for k in ("video", "videoPath", "subtitles", "native", "altVideos"):
                        home[k] = copy.deepcopy(pt.get(k))
                    home["available"] = True
                    home.pop("serverOffline", None)
                    home.setdefault("linkedSource", pid)
            else:
                if not on:
                    continue        # a show you partly have: just leave out the episodes of a server that's off
                have = {(e.get("season"), e.get("episode")) for e in home.get("episodes") or []}
                add = [copy.deepcopy(e) for e in pt.get("episodes") or [] if (e.get("season"), e.get("episode")) not in have]
                for e in add:
                    e["server"] = pid
                if add:
                    eps = (home.get("episodes") or []) + add
                    eps.sort(key=lambda e: (e.get("season") or 0, e.get("episode") or 0, str(e.get("id"))))
                    home["episodes"] = eps
                    home["seasons"] = sorted({e.get("season") for e in eps if e.get("season") is not None})
                    home["available"] = True
                    home.pop("serverOffline", None)
                    home["added"] = max(home.get("added") or 0, pt.get("added") or 0)
                for k in ("poster", "backdrop", "logo", "description"):
                    if not home.get(k) and pt.get(k):
                        home[k] = pt[k]
    rank = {"4K": 4, "1080p": 3, "720p": 2, "480p": 1}
    for t in titles:
        src = t.get("sources")
        if not src or t.get("type") != "movie":
            continue
        for v in src:
            v["label"] = "%s · %s" % (v.get("quality") or "Original", v.get("name") or "")
            v["here"] = v.get("server") == "local"
        # the version on this device plays by default; otherwise the best one that's reachable
        if not any(v["here"] and v.get("video") for v in src):
            best = max([v for v in src if v.get("online") and v.get("video")] or [None],
                       key=lambda v: (rank.get(v.get("quality"), 0), v.get("size") or 0) if v else (0, 0))
            if best and best.get("videoPath") != t.get("videoPath"):
                for k in ("video", "videoPath", "subtitles", "native"):
                    t[k] = copy.deepcopy(best.get(k))
                t["available"] = True
                t.pop("serverOffline", None)
        for v in src:
            v["selected"] = bool(v.get("videoPath")) and v.get("videoPath") == t.get("videoPath")
        t["versions"] = src
    val["titles"] = titles
    return val


def _wrap_scan(orig):
    def scan_library(*a, **k):
        val = orig(*a, **k)
        try:
            return merge_into(val)
        except Exception as e:      # a bad peer answer must never break the library
            print("  ! linked servers: merge skipped:", e)
            return val
    scan_library.__doc__ = orig.__doc__
    return scan_library


# ---------------------------------------------------------------- keeping peers fresh
def _hello(peer):
    """True/False: reached; None: they no longer know us."""
    try:
        st, j = _call(peer, "GET", "/api/link/hello", timeout=8)
    except PeerError:
        return False
    if st in (401, 403):
        return None
    if st != 200 or not isinstance(j, dict) or j.get("id") != peer["id"]:
        return False
    pid = peer["id"]
    _seen[pid] = time.time()
    changed = False
    with _lock:
        p = _load()["peers"].get(pid)
        if not p:
            return True
        urls = _clean_urls(j.get("urls"))
        name = re.sub(r"[\x00-\x1f<>]", "", str(j.get("name") or "")).strip()[:60]
        fp = str(j.get("fingerprint") or "").lower()
        if urls and urls != p.get("urls"):
            p["urls"], changed = urls, True
        if name and name != p.get("name"):
            p["name"], changed = name, True
        if re.fullmatch(r"[0-9a-f:]{32,128}", fp) and not p.get("fingerprint"):
            p["fingerprint"], changed = fp, True
        if p.get("status") == "pending-out" and j.get("status") == "active":
            p["status"], changed = "active", True
        p["lastSeen"] = int(time.time())
        status = p.get("status")
        if changed:
            _save()
    if status == "active":
        _load_lib(pid)
        if j.get("rev") and j.get("rev") != (_libs.get(pid) or {}).get("etag"):
            _fetch_lib(_peer(pid))
    return True


def _fetch_lib(peer):
    pid = peer["id"]
    try:
        st, j = _call(peer, "GET", "/api/link/library?etag=" + urllib.parse.quote((_libs.get(pid) or {}).get("etag", "")), timeout=60)
    except PeerError:
        return False
    if st != 200 or not isinstance(j, dict):
        return False
    if not j.get("unchanged"):
        _set_lib(pid, str(j.get("etag") or ""), j.get("titles") or [])
        _invalidate()
    return True


def _invalidate():
    try:
        _ctx["srv"].invalidate_scan()
    except Exception:
        pass


_misses = {}           # peer id -> polls in a row without an answer
_polls = [0]


def refresh(pid=None):
    was = {p["id"]: online(p["id"]) for p in peers()}
    if not pid:
        _polls[0] += 1
    for p in peers():
        if pid and p["id"] != pid:
            continue
        if p.get("status") not in ("active", "pending-out"):
            continue
        miss = _misses.get(p["id"], 0)
        if not pid and miss > 5 and _polls[0] % min(2 ** (miss - 5), 20):
            continue                      # a device that stays off is asked less and less often (at most every 20 polls)
        r = _hello(p)
        _misses[p["id"]] = 0 if r else min(miss + 1, 12)
        if r is None and time.time() - (p.get("added") or 0) > 20:   # the other side unlinked (or declined)
            _forget(p["id"])
    if any(was.get(p["id"]) != online(p["id"]) for p in peers()):
        _invalidate()


def _forget(pid):
    with _lock:
        if _load()["peers"].pop(pid, None) is not None:
            _save()
        _libs.pop(pid, None)
        _seen.pop(pid, None)
        _base_ok.pop(pid, None)
    try:
        (_lib_dir() / (pid + ".json")).unlink()
    except OSError:
        pass
    _invalidate()


def _loop():
    while True:
        try:
            if peers():
                refresh()
                _rekey_due()
        except Exception as e:
            print("  ! linked servers:", e)
        time.sleep(POLL)


def _kick(pid=None):
    threading.Thread(target=lambda: refresh(pid), daemon=True, name="link-refresh").start()


# ---------------------------------------------------------------- finding servers on the home network
def _mdns():
    """[(url)] of Nimbus servers announced on the local network, via the system's own mDNS tool."""
    out = []

    def run(args, secs):
        try:
            p = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        except OSError:
            return ""
        try:
            return p.communicate(timeout=secs)[0].decode("utf-8", "replace")
        except subprocess.TimeoutExpired:
            p.kill()
            try:
                return p.communicate(timeout=2)[0].decode("utf-8", "replace")
            except Exception:
                return ""

    if shutil.which("dns-sd"):
        names = []
        for line in run(["dns-sd", "-B", "_nimbus._tcp", "local"], 2.0).splitlines():
            m = re.search(r"\s_nimbus\._tcp\.\s+(.+?)\s*$", line)
            if m and " Add " in line and m.group(1) not in names:
                names.append(m.group(1))
        for n in names[:12]:
            txt = run(["dns-sd", "-L", n, "_nimbus._tcp", "local"], 1.5)
            m = re.search(r"can be reached at\s+(\S+?)\.?:(\d+)", txt)
            if not m:
                continue
            host = m.group(1)
            http_p = re.search(r"\bhttp=(\d+)", txt)
            tls_p = re.search(r"\btls=(\d+)", txt)
            try:
                ip = socket.getaddrinfo(host, None, socket.AF_INET)[0][4][0]
            except OSError:
                ip = host
            if http_p:
                out.append("http://%s:%s" % (ip, http_p.group(1)))
            elif tls_p:
                out.append("https://%s:%s" % (ip, tls_p.group(1)))
            else:
                out.append("http://%s:%s" % (ip, m.group(2)))
    elif shutil.which("avahi-browse"):
        for line in run(["avahi-browse", "-rptk", "_nimbus._tcp"], 3.0).splitlines():
            f = line.split(";")
            if len(f) >= 9 and f[0] == "=" and f[2] == "IPv4":
                http_p = re.search(r"http=(\d+)", f[9] if len(f) > 9 else "")
                out.append("http://%s:%s" % (f[7], http_p.group(1) if http_p else f[8]))
    return out


def _info_at(base):
    try:
        c = _connect(base, "", 3) if base.startswith("http://") else None
        if c is None:
            return None
        try:
            c.request("GET", "/api/link/info", headers={"Accept": "application/json"})
            r = c.getresponse()
            data = r.read(8192)
            if r.status != 200:
                return None
            j = json.loads(data.decode("utf-8"))
            return _clean_peer_info(j) if isinstance(j, dict) and j.get("link") else None
        finally:
            c.close()
    except Exception:
        return None


def _discover():
    try:
        urls = [u.strip() for u in (os.environ.get("NIMBUS_LINK_DISCOVER") or "").split(",") if u.strip()]
        urls += _mdns()
        me = my_info()["id"]
        found, seen = [], set()
        for u in urls:
            u = _clean_url(u)
            if not u or u in seen:
                continue
            seen.add(u)
            info = _info_at(u)
            if info and info["id"] != me and not any(f["id"] == info["id"] for f in found):
                found.append({"id": info["id"], "name": info["name"], "url": u})
        with _lock:
            _nearby.update(at=time.time(), list=found)
    finally:
        _nearby["busy"] = False


def nearby(wait=False):
    with _lock:
        stale = time.time() - _nearby["at"] > 20
        first = _nearby["at"] == 0
        start = stale and not _nearby["busy"]
        if start:
            _nearby["busy"] = True
    if start:
        t = threading.Thread(target=_discover, daemon=True, name="link-discover")
        t.start()
        if wait or first:
            t.join(8 if wait else 2)
    known = {p["id"] for p in peers()}
    with _lock:
        return [dict(n) for n in _nearby["list"] if n["id"] not in known]


# ---------------------------------------------------------------- linking
def _reachable_for_peers():
    """Linking needs the other server to reach this one: turn on home-network access if nothing is listening there."""
    try:
        rem = _ctx["remote"]
        if rem.urls():
            return False
        if not rem.settings().get("lan"):
            rem.set_settings({"lan": True})
            return True
    except Exception:
        pass
    return False


def new_code():
    opened = _reachable_for_peers()
    my_info(fresh=True)
    with _lock:
        now = time.time()
        for c in [c for c, v in _codes.items() if v["exp"] < now]:
            _codes.pop(c, None)
        _codes.clear()                 # one open code at a time: a claim never says which code it is for
        _handshakes.clear()
        code = "%06d" % secrets.randbelow(1000000)
        _codes[code] = {"exp": now + CODE_TTL, "tries": 0}
    me = my_info()
    link = "nimbus://link?c=%s&s=%s&u=%s" % (code, me["id"], urllib.parse.quote(",".join(me["urls"]), safe=""))
    if me.get("fingerprint"):
        link += "&f=" + me["fingerprint"]
    out = {"code": code[:3] + " " + code[3:], "expires": int(now + CODE_TTL), "link": link, "openedLan": opened}
    try:
        out["qr"] = _ctx["accounts"].qr_svg(link)
    except Exception:
        pass
    return out


def _limited(ip):
    now = time.time()
    with _lock:
        hits = [t for t in _claim_fail.get(ip, []) if now - t < 300]
        _claim_fail[ip] = hits
        return len(hits) >= 10


def _add_peer(info, secret, status, check=False):
    """check=True: linked without a code, so remember the 4-digit number both owners should compare."""
    with _lock:
        ps = _load()["peers"]
        if info["id"] == my_info()["id"]:
            raise ValueError("That's this server.")
        if info["id"] not in ps and len(ps) >= MAX_PEERS:
            raise ValueError("That's the most servers you can link.")
        ps[info["id"]] = {"id": info["id"], "name": info["name"], "urls": info["urls"], "fingerprint": info["fingerprint"],
                          "secret": secret, "status": status, "added": int(time.time()), "p2p": "",
                          "rekeyed": int(time.time())}
        if check:
            ps[info["id"]]["check"] = linkpake.sas(secret)
        _save()
    _base_ok.pop(info["id"], None)


_OLD_VERSION = "Update Nimbus on the other device to the newest version, then link again."


def _info_digest(info):
    return json.dumps([info.get("id"), info.get("name"), info.get("urls"), info.get("fingerprint")], separators=(",", ":"))


def _open_code():
    """The one code this device is showing right now (and its entry), or (None, None)."""
    now = time.time()
    for c, v in list(_codes.items()):
        if v["exp"] < now or v["tries"] >= CODE_TRIES:
            _codes.pop(c, None)
    for c, v in _codes.items():
        return c, v
    return None, None


def claim(body, ip):
    """Unsigned: another device's owner typed the code this device is showing.
    Two steps (SPAKE2, linkpake.py): the code itself never travels, and neither does the link key in the clear.
      1. {v:2, peer, x}            -> {v:2, peer, y, hid, enc, tag, mac}   (key sealed under the session key)
      2. {v:2, hid, mac}           -> {ok}                                 (proof they knew the code: now linked)
    Every step-1 counts as a try against the open code, so a device that doesn't know it gets a handful of guesses."""
    body = body if isinstance(body, dict) else {}
    if _limited(ip):
        return 429, {"error": "Too many tries. Wait a few minutes."}
    if body.get("v") != 2:
        return 400, {"error": _OLD_VERSION, "update": True}
    wrong = (403, {"error": "That code isn't right, or it has run out."})
    with _lock:
        now = time.time()
        for k in [k for k, v in _handshakes.items() if v["exp"] < now]:
            _handshakes.pop(k, None)
        if body.get("hid"):                                  # ---- step 2
            hs = _handshakes.pop(str(body["hid"]), None)
            if not hs or not hmac.compare_digest(str(body.get("mac") or ""), linkpake.mac(hs["key"], "client", hs["digest"])):
                _claim_fail.setdefault(ip, []).append(now)
                return wrong
            if hs["code"] not in _codes:
                return wrong
            _codes.pop(hs["code"], None)
            _handshakes.clear()
            info, secret = hs["info"], hs["secret"]
        else:                                                # ---- step 1
            code, ent = _open_code()
            if not code:
                _claim_fail.setdefault(ip, []).append(now)
                return wrong
            ent["tries"] += 1
            try:
                info = _clean_peer_info(body.get("peer"))
                digest = _info_digest(info)
                info["urls"] = _with_observed(info["urls"], ip)
                me = my_info()
                if info["id"] == me["id"]:
                    raise ValueError("That's this server.")
                key, y = linkpake.spake_b(code, body.get("x"), info["id"], me["id"])
            except ValueError as e:
                return 400, {"error": str(e) if "server" in str(e) else "Bad link request."}
            secret = secrets.token_urlsafe(32)
            enc, tag = linkpake.seal(key, secret)
            hid = secrets.token_urlsafe(12)
            if len(_handshakes) >= 8:
                _handshakes.clear()
            _handshakes[hid] = {"exp": now + HS_TTL, "key": key, "info": info, "secret": secret, "code": code, "digest": digest}
            return 200, {"v": 2, "peer": me, "y": y, "hid": hid, "enc": enc, "tag": tag,
                         "mac": linkpake.mac(key, "server", _info_digest(_clean_peer_info(me)))}
    try:
        _add_peer(info, secret, "active")
    except ValueError as e:
        return 400, {"error": str(e)}
    _kick(info["id"])
    return 200, {"ok": True, "peer": my_info()}


def _with_observed(urls, ip):
    """Addresses the other server gave, plus the one it actually came from (same port as its first address)."""
    out = list(urls)
    try:
        port = urllib.parse.urlsplit(urls[0]).port if urls else None
        scheme = urllib.parse.urlsplit(urls[0]).scheme if urls else "http"
        if port and ip:
            host = "[%s]" % ip if ":" in ip else ip
            u = "%s://%s:%d" % (scheme, host, port)
            if u not in out:
                out.append(u)
    except ValueError:
        pass
    return out[:6]


def incoming(body, ip, kind):
    """Unsigned: a device on the home network asks to link (its owner clicked Link). Waits for this device's owner
    to approve. There is no code to lean on here, so the key comes from a plain Diffie-Hellman exchange: hidden from
    anyone listening, and both owners see the same 4-digit check number unless someone is tampering in between."""
    body = body if isinstance(body, dict) else {}
    if kind not in ("loopback", "private", "tailscale"):
        return 403, {"error": "Link requests only work on your home network. Use a link code instead."}
    if _limited(ip):
        return 429, {"error": "Too many tries. Wait a few minutes."}
    if body.get("v") != 2:
        return 400, {"error": _OLD_VERSION, "update": True}
    try:
        info = _clean_peer_info(body.get("peer"))
        me = my_info()
        if info["id"] == me["id"]:
            raise ValueError("That's this server.")
        y, pub = linkpake.dh_start()
        secret = linkpake.secret_from(linkpake.dh_key(y, body.get("x"), "nimbus-link-dh", info["id"], me["id"], str(body.get("x")), pub))
        info["urls"] = _with_observed(info["urls"], ip)
        with _lock:
            ps = _load()["peers"]
            cur = ps.get(info["id"])
            if cur and cur.get("status") == "active":
                return 409, {"error": "These servers are already linked."}
            if not cur and len([p for p in ps.values() if p.get("status") == "pending-in"]) >= MAX_PENDING:
                _claim_fail.setdefault(ip, []).append(time.time())
                return 429, {"error": "Too many link requests are waiting on that server."}
        if cur and cur.get("status") == "pending-out":      # both owners clicked Link: that's two approvals
            _add_peer(info, secret, "active", check=True)
            _kick(info["id"])
            return 200, {"v": 2, "peer": me, "status": "active", "y": pub}
        _add_peer(info, secret, "pending-in", check=True)
    except ValueError as e:
        return 400, {"error": str(e) if "server" in str(e) else "Bad link request."}
    return 200, {"v": 2, "peer": me, "status": "pending", "y": pub}


def _post_plain(base, path, body, fingerprint="", timeout=8):
    c = _connect(base, fingerprint, timeout)
    try:
        data = json.dumps(body).encode("utf-8")
        c.request("POST", path, body=data, headers={"Content-Type": "application/json", "Content-Length": str(len(data))})
        r = c.getresponse()
        raw = r.read(1 << 20)
        try:
            j = json.loads(raw.decode("utf-8")) if raw else {}
        except ValueError:
            j = {}
        return r.status, j if isinstance(j, dict) else {}
    finally:
        c.close()


def join(body):
    """This server's owner typed a code (or pasted a link) shown by another server."""
    body = body if isinstance(body, dict) else {}
    text = str(body.get("code") or "").strip()
    urls, fp, want = [], "", ""
    if "nimbus://" in text or "?c=" in text:
        q = urllib.parse.parse_qs(urllib.parse.urlsplit(text.replace("nimbus://link", "http://x/")).query)
        code = re.sub(r"\D", "", (q.get("c") or [""])[0])
        urls = _clean_urls((q.get("u") or [""])[0].split(","))
        fp = (q.get("f") or [""])[0]
        want = (q.get("s") or [""])[0]
    else:
        code = re.sub(r"\D", "", text)
    if len(code) != 6:
        raise ValueError("Type the 6-digit code the other server is showing.")
    _reachable_for_peers()
    me = my_info()
    tried = False
    cands = urls + [n["url"] for n in nearby(wait=True)]
    for base in cands:
        if _probe(base, fp) in (None, "", me["id"]):
            continue
        tried = True
        try:
            state, x = linkpake.spake_start_a(code)
            st, j = _post_plain(base, "/api/link/claim", {"v": 2, "peer": me, "x": x}, fp)
        except Exception:
            continue
        if st == 400 and j.get("update"):
            raise ValueError(_OLD_VERSION)
        if st == 429:
            raise ValueError(j.get("error") or "Too many tries. Wait a few minutes.")
        if st != 200 or j.get("v") != 2:
            if st == 200:
                raise ValueError(_OLD_VERSION)
            continue
        try:
            info = _clean_peer_info(j.get("peer"))
            key = linkpake.spake_finish_a(state, x, j.get("y"), me["id"], info["id"])
            if not hmac.compare_digest(str(j.get("mac") or ""), linkpake.mac(key, "server", _info_digest(info))):
                continue                      # wrong code (or not the device that is showing it)
            secret = linkpake.unseal(key, j.get("enc"), j.get("tag"))
        except ValueError:
            continue
        if want and info["id"] != want:
            continue
        try:        # the other side saw our addresses plus the one we came from; sign what we actually sent
            st2, j2 = _post_plain(base, "/api/link/claim", {"v": 2, "hid": j.get("hid"), "mac": linkpake.mac(key, "client", _info_digest(_clean_peer_info(me)))}, fp)
        except Exception:
            continue
        if st2 != 200:
            continue
        if base not in info["urls"]:
            info["urls"] = ([base] + info["urls"])[:6]
        _add_peer(info, secret, "active")
        _seen[info["id"]] = time.time()
        _kick(info["id"])
        return {"ok": True, "peer": public_peer(_peer(info["id"]))}
    if not tried:
        raise ValueError("Couldn't find the other server. Make sure both are on the same Wi-Fi with Nimbus open, "
                         "or paste the link it shows under its code.")
    raise ValueError("That code isn't right, or it has run out. Get a new one on the other server.")


def connect(pid):
    """This server's owner clicked Link on a server found on the home network."""
    n = next((x for x in nearby() if x["id"] == pid), None)
    if not n:
        raise ValueError("That server isn't on your network any more.")
    _reachable_for_peers()
    me = my_info()
    x, pub = linkpake.dh_start()
    try:
        st, j = _post_plain(n["url"], "/api/link/request", {"v": 2, "peer": me, "x": pub})
    except Exception:
        raise ValueError("Couldn't reach %s." % n["name"])
    if st == 400 and j.get("update"):
        raise ValueError(_OLD_VERSION)
    if st != 200:
        raise ValueError(j.get("error") or "%s didn't accept the request." % n["name"])
    if j.get("v") != 2:
        raise ValueError(_OLD_VERSION)
    info = _clean_peer_info(j.get("peer"))
    if info["id"] != pid:
        raise ValueError("A different device answered. Try again.")
    try:
        secret = linkpake.secret_from(linkpake.dh_key(x, j.get("y"), "nimbus-link-dh", me["id"], info["id"], pub, str(j.get("y"))))
    except ValueError:
        raise ValueError("%s sent a bad answer." % n["name"])
    if n["url"] not in info["urls"]:
        info["urls"] = ([n["url"]] + info["urls"])[:6]
    _add_peer(info, secret, "active" if j.get("status") == "active" else "pending-out", check=True)
    _kick(info["id"])
    return {"ok": True, "peer": public_peer(_peer(info["id"]))}


# ---------------------------------------------------------------- changing the link key from time to time
def rekey(pid):
    """Agree a fresh key with a linked device (Diffie-Hellman inside a request signed with the current key).
    The old key stays valid for PREV_FOR so open tickets and a lost answer don't break the link."""
    peer = _peer(pid)
    if not peer or peer.get("status") != "active":
        raise ValueError("That device isn't linked.")
    me = my_info()
    x, pub = linkpake.dh_start()
    used = peer["secret"]
    st, j = _call(peer, "POST", "/api/link/rekey", {"x": pub}, timeout=10)
    if st != 200 or not isinstance(j, dict):
        raise ValueError("%s didn't agree a new key (is it up to date?)." % (peer.get("name") or "That device"))
    try:
        key = linkpake.dh_key(x, j.get("y"), "nimbus-link-rekey", me["id"], pid, pub, str(j.get("y")))
    except ValueError:
        raise ValueError("Bad answer while changing the key.")
    if not hmac.compare_digest(str(j.get("mac") or ""), _sig(used, "rekey", pub, str(j.get("y")))):
        raise ValueError("Bad answer while changing the key.")
    _set_key(pid, linkpake.secret_from(key), used)
    return {"ok": True}


def _set_key(pid, new, old):
    with _lock:
        p = _load()["peers"].get(pid)
        if not p:
            return
        if p.get("secret") != new:
            if old and old != new:
                p["prev"] = {"secret": old, "until": int(time.time() + PREV_FOR)}
            p["secret"] = new
        p["rekeyed"] = int(time.time())
        _save()


def _rekey_answer(peer, used, body):
    """The other end of rekey(). `used` is the key their request was signed with (current or previous)."""
    y, pub = linkpake.dh_start()
    xs = str((body or {}).get("x") or "")
    key = linkpake.dh_key(y, xs, "nimbus-link-rekey", peer["id"], my_info()["id"], xs, pub)
    _set_key(peer["id"], linkpake.secret_from(key), used)
    return {"y": pub, "mac": _sig(used, "rekey", xs, pub)}


def _rekey_due():
    me = my_info()["id"]
    for p in peers("active"):
        if me < p["id"] and online(p["id"]) and time.time() - (p.get("rekeyed") or p.get("added") or 0) > REKEY_EVERY:
            try:
                rekey(p["id"])
            except (ValueError, PeerError):
                with _lock:          # not now: try again tomorrow rather than every poll
                    q = _load()["peers"].get(p["id"])
                    if q:
                        q["rekeyed"] = int(time.time() - REKEY_EVERY + 86400)
                        _save()


def approve(pid):
    with _lock:
        p = _load()["peers"].get(str(pid))
        if not p or p.get("status") != "pending-in":
            raise ValueError("That request is no longer waiting.")
        p["status"] = "active"
        _save()
    _reachable_for_peers()
    _kick(pid)
    return {"ok": True}


def remove(pid):
    p = _peer(pid)
    if not p:
        raise ValueError("That server isn't linked.")
    if p.get("status") in ("active", "pending-out"):
        def tell():
            try:
                _call(p, "POST", "/api/link/unlink", {}, timeout=6)
            except PeerError:
                pass
        threading.Thread(target=tell, daemon=True).start()
    _forget(p["id"])
    return {"ok": True}


def set_settings(body):
    with _lock:
        s = _load()["settings"]
        body = body if isinstance(body, dict) else {}
        if "hideOffline" in body:
            s["hideOffline"] = bool(body["hideOffline"])
        if "noDownloads" in body:
            s["noDownloads"] = bool(body["noDownloads"])
        if isinstance(body.get("defaultTarget"), str):
            s["defaultTarget"] = body["defaultTarget"][:80] or "local"
        _save()
    _invalidate()
    return settings()


def public_peer(p):
    pid = p["id"]
    base = (_base_ok.get(pid) or {}).get("url", "")
    via = "offline"
    if online(pid) and p.get("status") == "active":
        try:
            host = urllib.parse.urlsplit(base).hostname or ""
            kind = _ctx["remote"].classify(socket.gethostbyname(host)) if host else "public"
        except Exception:
            kind = "public"
        via = "lan" if kind in ("loopback", "private") else "tailscale" if kind == "tailscale" else "internet"
    _load_lib(pid)
    x = (_libs.get(pid) or {}).get("x", [])
    g = p.get("grants") if isinstance(p.get("grants"), dict) else {}
    return {"id": pid, "name": p.get("name"), "status": p.get("status"), "online": online(pid), "via": via,
            "grants": {"add": bool(g.get("add")), "delete": bool(g.get("delete")), "users": list(g.get("users") or []),
                       "requests": g.get("requests") is not False},
            "free": (_target_cache.get(pid) or {}).get("free"),
            "films": sum(1 for t in x if t.get("type") == "movie"), "shows": sum(1 for t in x if t.get("type") == "show"),
            "lastSeen": p.get("lastSeen"), "added": p.get("added"),
            "check": p.get("check") if p.get("status") in ("pending-in", "pending-out") else None}


def status():
    ps = [public_peer(p) for p in peers()]
    me = {k: v for k, v in my_info().items() if k in ("id", "name")}
    try:
        mine = (_orig_scan[0]() or {}).get("titles", [])
        me.update(films=sum(1 for t in mine if t.get("type") == "movie" and t.get("available")),
                  shows=sum(1 for t in mine if t.get("type") == "show" and t.get("available")), free=_free())
    except Exception:
        pass
    return {"me": me, "activity": activity(),
            "peers": [p for p in ps if p["status"] in ("active", "pending-out")],
            "requests": [p for p in ps if p["status"] == "pending-in"],
            "nearby": nearby(), "settings": settings(),
            "reachable": bool(my_urls()[:-1]) or bool(os.environ.get("NIMBUS_LINK_URLS"))}


def selftest():
    """Why can't the other device see this one? Plain checks, each with what to do about it."""
    checks = []

    def add(key, ok, title, fix=""):
        checks.append({"key": key, "ok": bool(ok), "title": title, "fix": "" if ok else fix})

    rem = _ctx["remote"]
    try:
        lan_on = bool(rem.settings().get("lan")) or rem.settings().get("mode") in ("tailscale", "portforward")
    except Exception:
        lan_on = False
    urls = [u for u in my_urls() if not re.match(r"https?://(127\.|localhost|\[::1\])", u)]
    add("lan", lan_on or bool(urls), "This device accepts connections from your home Wi-Fi",
        "Turn on “Also allow devices on my home Wi-Fi” under Remote access (linking does this for you when you ask for a code).")
    add("address", bool(urls), "This device has an address other devices can use" + ((": " + urls[0]) if urls else ""),
        "Connect this device to your Wi-Fi or network cable. If it is connected, quit and reopen Nimbus.")
    tool = "dns-sd" if shutil.which("dns-sd") else "avahi-browse" if shutil.which("avahi-browse") else ""
    add("discovery", bool(tool), "This device can look for others on the network",
        "This system has no network-discovery tool. Link with a code instead and paste the link shown under it.")
    seen_self = None
    if tool and urls:
        try:
            found = _mdns()
            ports = {urllib.parse.urlsplit(u).port for u in urls}
            seen_self = any(urllib.parse.urlsplit(f).port in ports for f in found)
        except Exception:
            seen_self = False
        add("announce", seen_self, "This device is announcing itself on the network",
            "Your Mac's firewall may be blocking Nimbus: System Settings → Network → Firewall → Options → allow incoming "
            "connections for Nimbus (and Python). Then quit and reopen Nimbus.")
    others = nearby(wait=True)
    add("others", bool(others) or bool(peers()), "Another Nimbus device is visible" + ((": " + ", ".join(o["name"] for o in others[:3])) if others else ""),
        "Open Nimbus on the other device and check both are on the same Wi-Fi (not a guest network, and not one on mobile "
        "data or a VPN). Some routers stop devices seeing each other (“client isolation”): link with a code and paste the "
        "link shown under it, or use Tailscale.")
    off = [p for p in peers("active") if not online(p["id"])]
    if peers("active"):
        add("peers", not off, "Linked devices are answering",
            "%s %s not answering. Check it is switched on with Nimbus open; its films stay listed and come back by themselves."
            % (", ".join(p.get("name") or "A device" for p in off[:3]), "is" if len(off) == 1 else "are"))
    return {"ok": all(c["ok"] for c in checks), "checks": checks}


# ---------------------------------------------------------------- HTTP: before sign-in is checked
def _send(h, obj, code=200, headers=None):
    body = json.dumps(obj).encode("utf-8")
    h.send_response(code)
    h.send_header("Content-Type", "application/json; charset=utf-8")
    h.send_header("Content-Length", str(len(body)))
    h.send_header("Cache-Control", "no-store")
    for k, v in (headers or {}).items():
        h.send_header(k, v)
    h.end_headers()
    if h.command != "HEAD":
        h.wfile.write(body)


def _body(h, cap=64 * 1024):
    try:
        n = int(h.headers.get("Content-Length") or 0)
    except ValueError:
        n = 0
    if n <= 0:
        return {}
    if n > cap:
        raise ValueError("Too large")
    try:
        j = json.loads(h.rfile.read(n).decode("utf-8") or "{}")
    except ValueError:
        raise ValueError("Bad JSON")
    return j if isinstance(j, dict) else {}


def _raw_body(h, cap=256 * 1024):
    """Read a small request body and hand it back to the handler that runs next."""
    import io
    try:
        n = int(h.headers.get("Content-Length") or 0)
    except ValueError:
        n = 0
    raw = h.rfile.read(n) if 0 < n <= cap else b""
    h.rfile = io.BufferedReader(io.BytesIO(raw))
    h.close_connection = True
    return raw


def _peer_allowed(method, path):
    if method in ("GET", "HEAD"):
        return path.startswith(_PEER_GET) or path in _PEER_GET_EXACT or bool(_STREAM_FILE.fullmatch(path))
    if method == "POST":
        return path in _PEER_POST_EXACT
    return False


def pre(h):
    """First thing in do_GET / do_POST. True = answered here. Sets h.link_ok for a peer's allowed request so the
    sign-in gate lets it through to the normal handler (and only those paths)."""
    h.link_ok = False
    raw = h.path
    url = urllib.parse.urlsplit(raw)
    path = urllib.parse.unquote(url.path)
    method = "GET" if h.command == "HEAD" else h.command
    sig = h.headers.get("X-Nimbus-Link")
    sig2 = h.headers.get("X-Nimbus-Link2")
    try:
        if sig or sig2:
            body = _raw_body(h, 9 * 1024 * 1024) if sig2 and h.command == "POST" else b""
            hit = _check_header(sig, method, raw, want_secret=True, body=body, v2=sig2)
            if not hit:
                skew = _skewed(sig2 or sig)
                if skew is not None:
                    _send(h, {"error": "This device's clock and that one's are %d minutes apart." % (abs(skew) // 60), "link": "clock",
                              "serverTime": int(_now())}, 401, {"X-Nimbus-Server-Time": str(int(_now()))})
                    return True
                _send(h, {"error": "These servers aren't linked.", "link": "unknown"}, 401)
                return True
            peer, used = hit
            if path == "/api/link/rekey" and method == "POST" and peer.get("status") == "active":
                try:
                    _send(h, _rekey_answer(peer, used, _body(h)))
                except ValueError:
                    _send(h, {"error": "Bad request."}, 400)
                return True
            if path.startswith("/api/link/"):
                return _peer_api(h, peer, method, path, url)
            if peer.get("status") != "active" or not _peer_allowed(method, path):
                _send(h, {"error": "Linked devices can't do that."}, 403)
                return True
            rels = _request_rels(path, url.query)
            if method == "POST":
                raw_body = _raw_body(h)
                try:
                    jb = json.loads(raw_body.decode("utf-8") or "{}")
                except ValueError:
                    jb = {}
                rels += [jb.get(k) for k in _FORWARD_PARAMS if isinstance(jb, dict) and isinstance(jb.get(k), str)]
            if not _path_shared(peer["id"], rels):
                _send(h, {"error": "That title isn't shared with this device."}, 403)
                return True
            h.link_ok = True
            return False
        q = urllib.parse.parse_qs(url.query)
        if "lt" in q:
            tp = _check_ticket(q["lt"][0], path) if method == "GET" and path.startswith("/media/") else None
            if not tp or not _path_shared(tp["id"], [path[len("/media/"):]]):
                _send(h, {"error": "That link has run out."}, 403)
                return True
            h.link_ok = True
            return False
        if path == "/api/link/info" and method == "GET":
            me = my_info()
            _send(h, {"id": me["id"], "name": me["name"], "link": True})
            return True
        if method == "POST" and path in ("/api/link/claim", "/api/link/request"):
            ip = _ctx["remote"].peer_ip(h)
            try:
                body = _body(h)
            except ValueError as e:
                _send(h, {"error": str(e)}, 400)
                return True
            if path == "/api/link/claim":
                code, out = claim(body, ip)
            else:
                code, out = incoming(body, ip, _ctx["remote"].classify(ip))
            _send(h, out, code)
            return True
    except Exception as e:
        try:
            _send(h, {"error": "Linked servers: %s" % type(e).__name__}, 500)
        except Exception:
            pass
        return True
    return False


def _peer_api(h, peer, method, path, url):
    if path == "/api/link/hello" and method == "GET":
        me = my_info()
        out = {"id": me["id"], "name": me["name"], "urls": me["urls"], "fingerprint": me.get("fingerprint", ""),
               "status": "active" if peer.get("status") == "active" else "pending"}
        if peer.get("status") == "active":
            out["rev"] = export(peer["id"])["etag"]
            _seen[peer["id"]] = time.time()     # they reached us: they're up
        _send(h, out)
        return True
    if path == "/api/link/unlink" and method == "POST":
        try:
            _body(h)
        except ValueError:
            pass
        _forget(peer["id"])
        _send(h, {"ok": True})
        return True
    if peer.get("status") != "active":
        _send(h, {"error": "This link hasn't been approved yet."}, 403)
        return True
    if path == "/api/link/target" and method == "GET":
        _send(h, target_info(peer))
        return True
    if path == "/api/link/grab" and method == "POST":
        try:
            code, out = receive_grab(peer, _body(h, 8 * 1024 * 1024))
        except ValueError as e:
            code, out = 400, {"error": str(e)}
        _send(h, out, code)
        return True
    if path == "/api/link/treq" and method == "POST":   # one of their people asks for a title here / takes it back
        try:
            body = _body(h)
        except ValueError:
            body = None
        if not isinstance(body, dict):
            _send(h, {"error": "Bad request."}, 400)
            return True
        if body.get("action") in ("create",) and not _takes_requests(peer):
            _log("request-refused", device=peer.get("name"), user=str(body.get("name") or "")[:60], title=str(body.get("title") or "")[:200])
            _send(h, {"error": "%s doesn't take requests from %s." % (my_info()["name"], peer.get("name") or "that device")}, 403)
            return True
        import titlerequests
        code, out = titlerequests.peer_receive(peer["id"], peer.get("name") or "", body)
        _send(h, out, code)
        return True
    if path == "/api/link/library" and method == "GET":
        ex = export(peer["id"])
        have = (urllib.parse.parse_qs(url.query).get("etag") or [""])[0]
        _send(h, {"etag": ex["etag"], "unchanged": True} if have == ex["etag"] else {"etag": ex["etag"], "titles": ex["titles"]})
        return True
    _send(h, {"error": "Linked servers can't do that."}, 403)
    return True


# ---------------------------------------------------------------- parental controls on linked files
def _base_of(ref):
    """Folder a linked file sits in, when that folder is specific to one title (linked:<peer>/<kind>/<title>/...)."""
    hit = _split_id(ref)
    if not hit:
        return None
    parts = hit[1].split("/")
    return ID_PREFIX + hit[0] + "/" + "/".join(parts[:-1]) if len(parts) >= 3 else None


def title_for_ref(ref):
    """Merged title that owns a linked id / file path (linked:<peer>/...). None when nothing matches."""
    ref = str(ref or "").split("/~show/")[0].rstrip("/")
    if not ref.startswith(ID_PREFIX):
        return None
    try:
        titles = _ctx["srv"].scan_library()["titles"]
    except Exception:
        return None
    best, best_len = None, -1
    for t in titles:
        cands = []
        tid = str(t.get("id") or "").split("/~show/")[0]
        if tid.startswith(ID_PREFIX):
            cands.append((tid, tid))
        for v in list(t.get("versions") or []) + list(t.get("episodes") or []):
            for k in ("videoPath", "id"):
                c = v.get(k) if isinstance(v, dict) else None
                if isinstance(c, str) and c.startswith(ID_PREFIX):
                    cands.append((c, _base_of(c)))
        for exact, base in cands:
            if exact == ref:
                return t
            if base and (ref == base or ref.startswith(base + "/")) and len(base) > best_len:
                best, best_len = t, len(base)
    return best


def _parental_ok(h, ref):
    """May this request's profile open the linked file / title `ref`? Fails closed on errors."""
    try:
        par = _ctx["srv"].nimbus_parental
        return bool(par.ref_allowed(h, ref, url=urllib.parse.urlparse(h.path)))
    except Exception:
        return False


def _deny_parental(h):
    try:
        h.send_json({"error": "Not available on this profile", "restricted": True}, 403)
    except (BrokenPipeError, ConnectionResetError):
        pass
    return True


_stream_refs = {}        # (peer id, stream session) -> the linked video it converts
_STREAM_SID = re.compile(r"/api/stream/([A-Za-z0-9_-]{16,40})/[A-Za-z0-9.-]{1,24}")


def _ref_of_url(pid, rest, query):
    """The linked ref a /linked/<peer><rest>?query request is about, or None when it names no file.
    A conversion's playlists and segments are about the video it was started for ('' = a stream this device
    doesn't know any more, which a restricted profile is refused: its player starts the stream again)."""
    m = _STREAM_SID.fullmatch(rest)
    if m:
        return _stream_refs.get((pid, m.group(1)), "")
    for head in ("/media/", "/subs/"):
        if rest.startswith(head):
            return ID_PREFIX + pid + "/" + rest[len(head):]
    q = urllib.parse.parse_qs(query or "")
    for k in _FORWARD_PARAMS:
        if q.get(k) and q[k][0]:
            return ID_PREFIX + pid + "/" + q[k][0]
    return None


# ---------------------------------------------------------------- HTTP: after sign-in (people using this server)
def _split_id(v):
    """linked:<peer>/<rest> -> (peer id, rest) or None."""
    if isinstance(v, str) and v.startswith(ID_PREFIX):
        pid, _, rest = v[len(ID_PREFIX):].partition("/")
        if pid and rest:
            return pid, rest
    return None


def _can_admin(h):
    fn = getattr(h, "can_admin", None) or h.can_manage
    return bool(fn())


def route(h, url, path):
    """After the sign-in gate, in do_GET / do_POST. True = answered here."""
    method = "GET" if h.command == "HEAD" else h.command
    if getattr(h, "link_ok", False):
        return False
    try:
        if path.startswith(URL_PREFIX):
            a = getattr(h, "auth", None)     # the sign-in gate only knows /media and /subs: hold linked files to the same rule
            if a is not None and getattr(a, "active", False) and not getattr(a, "user", None) and not getattr(a, "local", False):
                h.send_response(401)
                h.send_header("WWW-Authenticate", 'Bearer realm="nimbus"')
                h.send_header("Content-Length", "0")
                h.end_headers()
                return True
            pid, _, rest = path[len(URL_PREFIX):].partition("/")
            ref = _ref_of_url(pid, "/" + rest, url.query)
            if ref is not None and not _parental_ok(h, ref):      # same limits as files on this device
                return _deny_parental(h)
            return _proxy(h, pid, "/" + rest, url.query, method)
        if path.startswith("/api/link/"):
            return _user_api(h, method, path, url)
        if method == "GET" and (path in _FORWARD_GET):
            q = urllib.parse.parse_qsl(url.query, keep_blank_values=True)
            for i, (k, v) in enumerate(q):
                hit = _split_id(v) if k in _FORWARD_PARAMS else None
                if hit:
                    if not _parental_ok(h, v):        # e.g. /api/stream/qualities, which has no gate of its own
                        return _deny_parental(h)
                    q[i] = (k, hit[1])
                    return _proxy(h, hit[0], path, urllib.parse.urlencode(q), method)
        if method == "POST" and path in _FORWARD_POST:
            return _forward_post(h, path)
    except PeerError as e:
        h.send_error_json(502, "Couldn't reach the server that has this file (%s)." % e)
        return True
    return False


def _forward_post(h, path):
    """POST about one video: if it lives on a peer, pass it on. The body has to be read to find out, so when it
    isn't a peer's video it is handed back to the normal handler through h._link_body."""
    try:
        n = int(h.headers.get("Content-Length") or 0)
    except ValueError:
        n = 0
    if n <= 0 or n > 256 * 1024:
        return False
    raw = h.rfile.read(n)
    try:
        body = json.loads(raw.decode("utf-8") or "{}")
    except ValueError:
        body = None
    pid = None
    if isinstance(body, dict):
        for k in _FORWARD_PARAMS:
            hit = _split_id(body.get(k))
            if hit:
                pid, body[k] = hit[0], hit[1]
        ses = body.get("session")
        if not pid and isinstance(ses, str) and ses.startswith(ID_PREFIX):
            hit = _split_id(ses)
            if hit:
                pid, body["session"] = hit[0], hit[1]
    if not pid:
        import io
        h.rfile = io.BufferedReader(io.BytesIO(raw))     # give the body back to the normal handler
        h.close_connection = True
        return False
    peer = _peer(pid)
    if not peer or peer.get("status") != "active":
        h.send_error_json(404, "That server isn't linked any more.")
        return True
    for k in _FORWARD_PARAMS:       # parental limits apply to a linked device's files exactly as to this one's
        if isinstance(body.get(k), str) and body[k] and not _parental_ok(h, ID_PREFIX + pid + "/" + body[k]):
            return _deny_parental(h)
    st, j = _call(peer, "POST", path, body, timeout=40, cap=4 * 1024 * 1024)
    if isinstance(j, dict) and isinstance(j.get("session"), str) and j.get("session"):
        if path == "/api/stream/start" and isinstance(body.get("video"), str):
            if len(_stream_refs) > 400:
                _stream_refs.clear()
            _stream_refs[(pid, j["session"])] = ID_PREFIX + pid + "/" + body["video"]
        j["session"] = ID_PREFIX + pid + "/" + j["session"]
    _send(h, _xform_urls(pid, j), st)
    return True


def _xform_urls(pid, o):
    if isinstance(o, dict):
        return {k: _xform_urls(pid, v) for k, v in o.items()}
    if isinstance(o, list):
        return [_xform_urls(pid, v) for v in o]
    if isinstance(o, str) and o.startswith(_URL_HEADS):
        return URL_PREFIX + pid + o
    return o


_PASS_REQ = ("Range", "If-Range", "If-None-Match", "If-Modified-Since")
_PASS_RES = ("Content-Type", "Content-Length", "Content-Range", "Accept-Ranges", "ETag", "Last-Modified", "Cache-Control")


_SAFE_TYPES = ("video/", "audio/")
_SAFE_EXACT = {"image/jpeg", "image/png", "image/webp", "image/gif", "image/avif", "image/bmp", "text/vtt",
               "application/vnd.apple.mpegurl", "application/x-mpegurl", "audio/mpegurl", "application/octet-stream"}


def _safe_ctype(ctype):
    """A linked server's Content-Type, unless it is something a browser would render with scripts (HTML, SVG, XML...)."""
    base = (ctype or "").split(";")[0].strip().lower()
    if base.startswith(_SAFE_TYPES) or base in _SAFE_EXACT:
        return ctype
    return "application/octet-stream"


def _proxy(h, pid, path, query, method):
    peer = _peer(pid)
    if not peer or peer.get("status") != "active":
        h.send_error_json(404, "That server isn't linked any more.")
        return True
    if not _peer_allowed(method, path):
        h.send_error_json(403, "Linked servers can't do that.")
        return True
    q = urllib.parse.parse_qsl(query or "", keep_blank_values=True)
    token = next((v for (k, v) in q if k == "t" and v), "")
    q = [(k, v) for (k, v) in q if k not in ("t", "p", "lt")]      # this server's own token / profile stay here
    pathq = urllib.parse.quote(path, safe="/%:@!$&'()*+,;=~-._") + (("?" + urllib.parse.urlencode(q)) if q else "")
    hd = {k: h.headers[k] for k in _PASS_REQ if h.headers.get(k)}
    c, r = _open(peer, "GET", pathq, headers=hd, timeout=30)
    try:
        ctype = r.getheader("Content-Type") or ""
        if ctype.startswith("application/json"):
            data = r.read(8 * 1024 * 1024)
            try:
                j = _xform_urls(pid, json.loads(data.decode("utf-8")))
            except ValueError:
                j = {"error": "Bad answer from the linked server."}
            _send(h, j, r.status)
            return True
        if token and r.status == 200 and "mpegurl" in ctype.lower():
            # a playlist: players that sign in with ?t= (mpv) need it on every address inside it
            text = r.read(8 * 1024 * 1024).decode("utf-8", "replace")
            add = "t=" + urllib.parse.quote(token, safe="")
            data = "\n".join((ln + ("&" if "?" in ln else "?") + add) if ln.strip() and not ln.startswith("#") else ln
                             for ln in text.split("\n")).encode("utf-8")
            h.send_response(200)
            h.send_header("Content-Type", ctype)
            h.send_header("Content-Length", str(len(data)))
            h.send_header("Cache-Control", "no-store")
            h.send_header("X-Nimbus-Linked", pid)
            h.end_headers()
            if h.command != "HEAD":
                h.wfile.write(data)
            return True
        h.send_response(r.status)
        safe = _safe_ctype(ctype)
        for k in _PASS_RES:
            v = r.getheader(k)
            if k == "Content-Type":
                v = safe if v else v
            if v:
                h.send_header(k, v)
        # another server's bytes on THIS server's origin: never a page that could run scripts as the viewer
        h.send_header("Content-Security-Policy", "sandbox; default-src 'none'")
        if safe == "application/octet-stream" and ctype and ctype.split(";")[0].strip().lower() != safe:
            h.send_header("Content-Disposition", "attachment")
        h.send_header("X-Nimbus-Linked", pid)
        h.end_headers()
        if h.command != "HEAD":
            try:
                while True:
                    chunk = r.read(256 * 1024)
                    if not chunk:
                        break
                    h.wfile.write(chunk)
            except (BrokenPipeError, ConnectionResetError, socket.timeout, OSError):
                h.close_connection = True
        return True
    finally:
        c.close()


def play(h, video):
    """Where an app can fetch a linked video: through this server (always works) and straight from the peer."""
    hit = _split_id(video)
    if not hit:
        raise ValueError("That video isn't on a linked server.")
    peer = _peer(hit[0])
    if not peer or peer.get("status") != "active":
        raise ValueError("That server isn't linked any more.")
    if not _parental_ok(h, video):
        raise PermissionError("Not available on this profile")
    path = "/media/" + hit[1]
    quoted = urllib.parse.quote(path)
    user = ""
    try:
        u = _ctx["accounts"].current_user(h)
        user = str(u.get("id") or "") if isinstance(u, dict) else ""
    except Exception:
        pass
    ticket = make_ticket(peer, path, user)
    direct = [{"url": "%s%s?lt=%s" % (b, quoted, ticket), "tls": b.startswith("https://"), "fingerprint": peer.get("fingerprint", "")}
              for b in peer.get("urls", []) if not re.match(r"https?://(127\.|localhost|\[::1\])", b)]
    return {"server": {"id": peer["id"], "name": peer.get("name")}, "online": online(peer["id"]),
            "proxy": URL_PREFIX + peer["id"] + quoted, "direct": direct, "expires": int(time.time() + TICKET_MAX)}


def _user_api(h, method, path, url):
    if path == "/api/link/play" and method == "GET":
        try:
            h.send_json(play(h, (urllib.parse.parse_qs(url.query).get("video") or [""])[0]))
        except ValueError as e:
            h.send_error_json(404, str(e))
        except PermissionError:
            _deny_parental(h)
        return True
    try:      # things every signed-in person may do: hide linked titles from their own view, pick where downloads go
        if path == "/api/link/hidden" and method == "GET":
            h.send_json(hidden_view(_who(h), _can_admin(h)))
            return True
        if path in ("/api/link/hide", "/api/link/unhide") and method == "POST":
            body = _body(h)
            scope = "all" if body.get("everyone") else _who(h)
            if scope == "all" and not _can_admin(h):
                h.send_error_json(403, "Only the owner can hide things for everyone.")
                return True
            set_hidden(scope, body, path.endswith("/hide"))
            h.send_json(hidden_view(_who(h), _can_admin(h)))
            return True
        if path == "/api/link/targets" and method == "GET":
            h.send_json(targets(h))
            return True
        if path == "/api/link/send" and method == "POST":
            h.send_json(send_grab(h, _body(h)))
            return True
    except ValueError as e:
        h.send_error_json(400, str(e))
        return True
    except PermissionError as e:
        h.send_error_json(403, str(e))
        return True
    if not _can_admin(h):
        h.send_error_json(403, "Only the owner of this device can link devices.")
        return True
    try:
        if method == "GET":
            if path == "/api/link/status":
                h.send_json(status())
                return True
            if path == "/api/link/sharing":
                h.send_json(sharing_view())
                return True
            if path == "/api/link/selftest":
                h.send_json(selftest())
                return True
            h.send_error_json(404, "Unknown endpoint")
            return True
        if method != "POST":
            h.send_error_json(405, "Not allowed")
            return True
        body = _body(h)
        if path == "/api/link/code":
            out = new_code()
        elif path == "/api/link/join":
            out = join(body)
        elif path == "/api/link/connect":
            out = connect(str(body.get("id") or ""))
        elif path == "/api/link/approve":
            out = approve(str(body.get("id") or ""))
        elif path in ("/api/link/remove", "/api/link/decline"):
            out = remove(str(body.get("id") or ""))
        elif path == "/api/link/settings":
            out = set_settings(body)
        elif path == "/api/link/sharing":
            out = set_sharing(body)
        elif path == "/api/link/grant":
            out = set_grant(body)
        elif path == "/api/link/rekey":
            try:
                out = rekey(str(body.get("id") or ""))
            except PeerError as e:
                raise ValueError("Couldn't reach that device (%s)." % e)
        elif path == "/api/link/refresh":
            refresh()
            nearby(wait=True)
            out = status()
        else:
            h.send_error_json(404, "Unknown endpoint")
            return True
        h.send_json(out)
    except ValueError as e:
        h.send_error_json(400, str(e))
    return True


# ---------------------------------------------------------------- hiding linked titles (receiving side)
def _who(h):
    try:
        u = _ctx["accounts"].current_user(h)
        if isinstance(u, dict) and u.get("id"):
            return "u:" + str(u["id"])
    except Exception:
        pass
    return "local"


def hidden(scope):
    with _lock:
        hd = _load().get("hidden")
        v = hd.get(scope) if isinstance(hd, dict) else None
        return list(v) if isinstance(v, list) else []


def set_hidden(scope, body, on):
    key = ""
    if isinstance(body.get("peer"), str) and body["peer"]:
        key = "peer:" + body["peer"][:80]
    elif isinstance(body.get("id"), str) and body["id"].startswith(ID_PREFIX):
        key = body["id"][:700]
    with _lock:
        hd = _load().setdefault("hidden", {})
        cur = [k for k in (hd.get(scope) or []) if isinstance(k, str)]
        if not on and body.get("all"):
            cur = []
        elif not key:
            raise ValueError("Only titles from linked devices can be hidden this way.")
        elif on and key not in cur:
            cur.append(key)
        elif not on:
            cur = [k for k in cur if k != key]
        hd[scope] = cur[-3000:]
        _save()
    _invalidate()


def hidden_view(scope, admin):
    names = {}
    pn = {p["id"]: p.get("name") for p in peers()}
    for pid, lib in list(_libs.items()):
        for t in lib.get("x", []):
            names[t["id"]] = {"title": t.get("title"), "type": t.get("type"), "year": t.get("year")}

    def view(keys):
        out = []
        for k in keys:
            if k.startswith("peer:"):
                out.append({"key": k, "peer": k[5:], "title": "Everything on " + (pn.get(k[5:]) or "a device that's no longer linked"), "type": "device"})
            else:
                pid = (_split_id(k) or ("", ""))[0]
                out.append(dict(names.get(k) or {"title": k.rsplit("/", 1)[-1]}, key=k, id=k, device=pn.get(pid, "")))
        return out
    return {"mine": view(hidden(scope)), "everyone": view(hidden("all")) if admin else []}


def _hide_filter(h, path, obj):
    """Runs on every JSON answer: drop linked titles this person has hidden from their own view."""
    if not path.startswith("/api/") or path.startswith("/api/link/"):
        return obj
    hs = set(hidden(_who(h)))
    if not hs:
        return obj

    def gone(t):
        return isinstance(t, dict) and (t.get("id") in hs or (t.get("linked") and "peer:" + str(t["linked"]) in hs))

    def walk(o, depth):
        if depth > 5:
            return o
        if isinstance(o, list):
            return [walk(x, depth + 1) for x in o if not gone(x)]
        if isinstance(o, dict):
            return {k: (walk(v, depth + 1) if isinstance(v, (list, dict)) else v) for k, v in o.items()}
        return o
    return walk(obj, 0)


# ---------------------------------------------------------------- downloading onto another linked device
_target_cache = {}        # peer id -> {"at", "add", "free", "users", "name"}


def _free():
    try:
        return shutil.disk_usage(str(_ctx["srv"].LIB)).free
    except Exception:
        return None


def set_grant(body):
    """Who on a linked device may save downloads onto THIS device: always named people, never the whole device."""
    body = body if isinstance(body, dict) else {}
    with _lock:
        p = _load()["peers"].get(str(body.get("id") or ""))
        if not p or p.get("status") != "active":
            raise ValueError("That device isn't linked.")
        g = p.get("grants") if isinstance(p.get("grants"), dict) else {}
        if isinstance(body.get("users"), list):
            seen = []
            for u in body["users"]:
                u = re.sub(r"[\x00-\x1f<>]", "", str(u)).strip()[:60]
                if u and u.lower() not in [x.lower() for x in seen]:
                    seen.append(u)
            g["users"] = seen[:50]
        g["add"] = bool(g.get("users"))
        if isinstance(body.get("requests"), bool):   # may people on that device ask for titles here? (on by default)
            g["requests"] = body["requests"]
        g["delete"] = False          # linked people can never delete or change files here
        p["grants"] = g
        _save()
    return {"ok": True, "peer": public_peer(_peer(body["id"]))}


def target_info(peer):
    g = peer.get("grants") if isinstance(peer.get("grants"), dict) else {}
    st = settings()
    return {"name": my_info()["name"], "add": bool(g.get("users")) and not st["noDownloads"], "delete": False,
            "users": list(g.get("users") or []), "free": _free(), "noDownloads": st["noDownloads"],
            "requests": _takes_requests(peer)}


def _takes_requests(peer):
    """People on a linked device may ask for titles here unless this device's owner switched that off for it.
    A request is only a question: nothing reaches the library until someone here approves it."""
    g = peer.get("grants") if isinstance(peer.get("grants"), dict) else {}
    return peer.get("status") == "active" and g.get("requests") is not False


def _log(kind, **kw):
    with _lock:
        log = _load().setdefault("activity", [])
        log.append(dict(kw, kind=kind, at=int(time.time())))
        del log[:-200]
        _save()


def activity():
    with _lock:
        return list(reversed((_load().get("activity") or [])[-30:]))


_MAGNET = re.compile(r"magnet:\?xt=urn:bt(?:ih|mh):[A-Za-z0-9]{20,80}(?:&[^\s\x00-\x1f]{0,4000})?$")


def _hand_over(magnet=None, torrent=None, name=""):
    """Give a download to this computer's own torrent app (the same way the Download button does here)."""
    test = os.environ.get("NIMBUS_LINK_OPEN_LOG")
    target = magnet
    if torrent is not None:
        if not torrent.startswith(b"d") or b"4:info" not in torrent or len(torrent) > 5 * 1024 * 1024:
            raise ValueError("That isn't a valid .torrent file.")
        folder = _ctx["data"] / "torrents"
        folder.mkdir(parents=True, exist_ok=True)
        f = folder / ("linked-" + hashlib.sha1(torrent).hexdigest()[:16] + ".torrent")
        f.write_bytes(torrent)
        target = str(f)
    elif not (isinstance(magnet, str) and _MAGNET.match(magnet)):
        raise ValueError("That isn't a magnet link.")
    if test:
        with open(test, "a", encoding="utf-8") as fh:
            fh.write(target + "\n")
        return
    import sys
    cmd = ["open", target] if sys.platform == "darwin" else ["xdg-open", target]
    try:
        subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        raise ValueError("Couldn't open the torrent app on %s." % my_info()["name"])


def receive_grab(peer, body):
    """Signed by a linked device: one of its people wants a download saved HERE. Allowed only when this device's
    owner granted that device "can add" (optionally just for named people) and this device takes downloads."""
    g = peer.get("grants") if isinstance(peer.get("grants"), dict) else {}
    user = body.get("user") if isinstance(body.get("user"), dict) else {}
    uname = re.sub(r"[\x00-\x1f<>]", "", str(user.get("name") or "someone"))[:60]
    title = re.sub(r"[\x00-\x1f<>]", "", str(body.get("title") or ""))[:200]
    if peer.get("status") != "active" or not g.get("users"):
        _log("add-refused", device=peer.get("name"), user=uname, title=title, why="not allowed")
        return 403, {"error": "%s hasn't allowed downloads from this device." % my_info()["name"]}
    if settings()["noDownloads"]:
        return 403, {"error": "%s doesn't store downloads." % my_info()["name"]}
    allowed = [u.lower() for u in g.get("users") or []]
    if uname.lower() not in allowed:
        _log("add-refused", device=peer.get("name"), user=uname, title=title, why="person not allowed")
        return 403, {"error": "%s only takes downloads from certain people on %s." % (my_info()["name"], peer.get("name"))}
    torrent = None
    if body.get("torrent"):
        try:
            torrent = base64.b64decode(str(body["torrent"]), validate=True)
        except Exception:
            raise ValueError("That isn't a valid .torrent file.")
    _hand_over(body.get("magnet") if torrent is None else None, torrent, title)
    _log("add", device=peer.get("name"), user=uname, role=str(user.get("role") or "")[:20], title=title)
    return 200, {"ok": True, "device": my_info()["name"]}


def _peer_target(peer, fresh=False):
    pid = peer["id"]
    hit = _target_cache.get(pid)
    if hit and not fresh and time.time() - hit["at"] < 30:
        return hit
    try:
        st, j = _call(peer, "GET", "/api/link/target", timeout=6)
    except PeerError:
        st, j = 0, {}
    val = {"at": time.time(), "add": st == 200 and bool(j.get("add")), "free": j.get("free") if st == 200 else None,
           "users": [str(u).lower() for u in (j.get("users") or [])] if st == 200 else [], "delete": bool(j.get("delete")) if st == 200 else False,
           "requests": (j.get("requests") is not False) if st == 200 else (hit or {}).get("requests", True), "reached": st == 200 or bool((hit or {}).get("reached"))}
    _target_cache[pid] = val
    return val


def _user_name(h):
    try:
        u = _ctx["accounts"].current_user(h)
        if isinstance(u, dict) and u.get("name"):
            return {"id": str(u.get("id") or ""), "name": str(u["name"]), "role": str(u.get("role") or "")}
    except Exception:
        pass
    return {"id": "", "name": "owner", "role": "owner"}


def targets(h):
    """Where this person may save a new download: this device (if they may add here) and every linked device whose
    owner allowed it."""
    st = settings()
    me = my_info()
    who = _user_name(h)
    out = []
    a = getattr(h, "auth", None)   # saving a download here needs the "download" permission on this device
    here = _ctx["accounts"].can(h, "download", h.can_manage()) if a is not None and getattr(a, "active", False) else h.can_manage()
    if here and not st["noDownloads"]:
        out.append({"id": "local", "name": me["name"], "here": True, "free": _free()})
    for p in peers("active"):
        if not online(p["id"]):
            continue
        t = _peer_target(p)
        if t["add"] and who["name"].lower() in t["users"]:
            out.append({"id": p["id"], "name": p.get("name"), "here": False, "free": t["free"]})
    default = st["defaultTarget"] if any(t["id"] == st["defaultTarget"] for t in out) else (out[0]["id"] if out else "")
    return {"targets": out, "default": default, "noDownloads": st["noDownloads"]}


def request_targets(h):
    """Linked servers this person may send a title request to (this server is added by titlerequests). Offline
    ones are listed too: the request waits and goes when they're back."""
    out = []
    for p in peers("active"):
        on = online(p["id"])
        t = _peer_target(p) if on else (_target_cache.get(p["id"]) or {"requests": True})
        if t.get("requests", True):
            out.append({"id": p["id"], "name": p.get("name") or "Linked server", "online": on})
    return out


def peer_call(pid, method, path, body=None):
    """(status, json) from a linked server; (0, {}) when it can't be reached."""
    p = _peer(pid)
    if not p or p.get("status") != "active":
        return 403, {"error": "That device isn't linked any more."}
    try:
        return _call(p, method, path, body, timeout=10)
    except Exception:
        return 0, {}


def send_grab(h, body):
    pid = str(body.get("target") or "")
    if not any(t["id"] == pid for t in targets(h)["targets"]) or pid == "local":
        raise ValueError("You can't save downloads to that device. Its owner has to allow you by name first.")
    peer = _peer(pid)
    out = {"user": _user_name(h), "title": str(body.get("title") or "")[:200]}
    if isinstance(body.get("magnet"), str) and body["magnet"]:
        if not _MAGNET.match(body["magnet"]):
            raise ValueError("That isn't a magnet link.")
        out["magnet"] = body["magnet"]
    elif isinstance(body.get("grab"), str) and body["grab"]:
        srv = _ctx["srv"]
        got = {}
        folder = str(_ctx["data"] / "torrents")
        res = srv.prowlarr.grab(srv.load_config(), body["grab"], folder, opener=lambda path: got.update(path=path))
        if isinstance(res, dict) and res.get("magnet"):
            out["magnet"] = res["magnet"]
        elif got.get("path"):
            with open(got["path"], "rb") as fh:
                out["torrent"] = base64.b64encode(fh.read()).decode("ascii")
        else:
            raise ValueError("Couldn't fetch that release.")
    else:
        raise ValueError("Nothing to download.")
    try:
        st, j = _call(peer, "POST", "/api/link/grab", out, timeout=30)
    except PeerError as e:
        raise ValueError("Couldn't reach %s." % (peer.get("name") or "that device"))
    if st != 200:
        if st == 403:
            _target_cache.pop(pid, None)
            raise PermissionError(j.get("error") or "That device didn't allow it.")
        raise ValueError(j.get("error") or "That device couldn't take the download.")
    _log("sent", device=peer.get("name"), user=out["user"]["name"], title=out["title"])
    return {"ok": True, "device": peer.get("name")}


# ---------------------------------------------------------------- start
def init(srv, data_dir, accounts, remote, port):
    """Called once from server.py after its functions exist. Wraps scan_library so every feature sees the merged library."""
    _ctx.update(srv=srv, data=data_dir, accounts=accounts, remote=remote, port=port)
    try:   # title requests can go to linked servers too
        import titlerequests
        titlerequests.connect_linked(targets=request_targets, call=peer_call, name=lambda: my_info()["name"])
    except Exception:
        pass
    if _orig_scan[0] is None:
        _orig_scan[0] = srv.scan_library
        srv.scan_library = _wrap_scan(srv.scan_library)
        try:
            accounts.add_json_filter(_hide_filter)
        except Exception:
            pass
    return srv.scan_library


def start():
    if _started[0]:
        return
    _started[0] = True
    for p in peers("active"):
        _load_lib(p["id"])
    threading.Thread(target=_loop, daemon=True, name="linked-servers").start()
