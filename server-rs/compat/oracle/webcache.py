"""The web app's own files (server/static), served so a second visit costs almost nothing.

* index.html names every script and stylesheet with ?v=<fingerprint of that file>, so those answers can be cached for
  a year ("immutable"): an update changes the fingerprint, so a new version is never hidden behind a stale copy.
* Everything else gets an ETag and is revalidated (304 Not Modified) instead of downloaded again.
* Text files (js, css, html, svg, json) are gzipped once per version and kept in memory, when the client accepts gzip.
Range requests and HEAD keep going through the ordinary file path (send_file)."""
import gzip
import hashlib
import mimetypes
import os
import re
import threading

_LOCK = threading.Lock()
_FILES = {}        # path -> (mtime_ns, size, etag, raw, gz or None)
_INDEX = {}        # "index" -> (signature, html bytes)
_TEXT = (".js", ".css", ".html", ".svg", ".json", ".txt", ".webmanifest")
_ASSET = re.compile(r'((?:src|href)=")(/[A-Za-z0-9_\-./]+\.(?:js|css))(")')
MAX_CACHE = 24 * 1024 * 1024


def _entry(path):
    st = os.stat(path)
    key = str(path)
    with _LOCK:
        e = _FILES.get(key)
        if e and e[0] == st.st_mtime_ns and e[1] == st.st_size:
            return e
    with open(path, "rb") as f:
        raw = f.read()
    etag = '"%s"' % hashlib.sha1(raw).hexdigest()[:16]
    gz = gzip.compress(raw, 6) if str(path).endswith(_TEXT) and len(raw) > 1024 else None
    e = (st.st_mtime_ns, st.st_size, etag, raw, gz)
    with _LOCK:
        if sum(len(v[3]) + len(v[4] or b"") for v in _FILES.values()) > MAX_CACHE:
            _FILES.clear()
        _FILES[key] = e
    return e


def fingerprint(path):
    """Short content hash of a static file (changes whenever the file does)."""
    try:
        return _entry(path)[2].strip('"')[:10]
    except OSError:
        return "0"


def index_html(static_dir):
    """index.html with ?v=<fingerprint> on every local script and stylesheet."""
    idx = os.path.join(str(static_dir), "index.html")
    e = _entry(idx)
    names = _ASSET.findall(e[3].decode("utf-8", "replace"))
    sig = (e[2],) + tuple(fingerprint(os.path.join(str(static_dir), n[1].lstrip("/"))) for n in names)
    with _LOCK:
        hit = _INDEX.get("index")
        if hit and hit[0] == sig:
            return hit[1]
    fp = dict((n[1], s) for n, s in zip(names, sig[1:]))
    html = _ASSET.sub(lambda m: m.group(1) + m.group(2) + "?v=" + fp.get(m.group(2), "0") + m.group(3),
                      e[3].decode("utf-8", "replace")).encode("utf-8")
    with _LOCK:
        _INDEX["index"] = (sig, html)
    return html


# The web app's Content-Security-Policy (index.html only). Scripts come only from this server, so even if some text
# from TMDB, a file name or another person ever slipped into the page unescaped it could not run. Pictures, video and
# requests may go anywhere (TMDB images, linked devices, Prowlarr results); trailers are YouTube iframes; `ipc:` and
# ipc.localhost are the Windows/Linux app's bridge.
CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src * data: blob:; "
       "media-src * data: blob:; connect-src * data: blob: ipc: http://ipc.localhost; font-src 'self' data:; "
       "frame-src 'self' https://www.youtube-nocookie.com https://www.youtube.com; worker-src 'self' blob:; "
       "object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'self'")


def _accepts_gzip(h):
    h = (h or "").lower()
    return "gzip" in h and "gzip;q=0" not in h.replace(" ", "")


def send(handler, path, query, static_dir, is_index):
    """Answer a GET for a web-app file. Returns False when the caller should use the ordinary path instead."""
    if handler.command != "GET" or handler.headers.get("Range"):
        return False
    try:
        if is_index:
            raw = index_html(static_dir)
            etag = '"%s"' % hashlib.sha1(raw).hexdigest()[:16]
            gz = gzip.compress(raw, 6)
            ctype = "text/html; charset=utf-8"
            cache = "no-cache"
        else:
            _m, _s, etag, raw, gz = _entry(path)
            ctype = mimetypes.guess_type(str(path))[0] or "application/octet-stream"
            if ctype.startswith("text/") or ctype in ("application/javascript", "image/svg+xml", "application/json"):
                if "charset" not in ctype:
                    ctype += "; charset=utf-8"
            versioned = "v=" in (query or "")
            cache = "public, max-age=31536000, immutable" if versioned else "no-cache"
    except OSError:
        return False
    if handler.headers.get("If-None-Match") == etag:
        handler.send_response(304)
        handler.send_header("ETag", etag)
        handler.send_header("Cache-Control", cache)
        if is_index:
            handler.send_header("Content-Security-Policy", CSP)
        handler.end_headers()
        return True
    body, enc = raw, None
    if gz is not None and len(gz) < len(raw) and _accepts_gzip(handler.headers.get("Accept-Encoding")):
        body, enc = gz, "gzip"
    handler.send_response(200)
    handler.send_header("Content-Type", ctype)
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("ETag", etag)
    handler.send_header("Cache-Control", cache)
    handler.send_header("Vary", "Accept-Encoding")
    if enc:
        handler.send_header("Content-Encoding", enc)
    if is_index:
        handler.send_header("Content-Security-Policy", CSP)
    handler.end_headers()
    handler.wfile.write(body)
    return True
