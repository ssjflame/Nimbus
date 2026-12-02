"""Recorded answers from the Python server, so the differential suites keep working once Python is gone.

The diff suites start the Python server as the reference ("py" side) and the Rust core as the side under test, send
both the same requests and compare. `py_cmd()` decides what the "py" side really is:

    NIMBUS_ORACLE unset / python   the Python server (as before)
    NIMBUS_ORACLE=record           the Python server behind a recording proxy: every exchange is written to
                                   compat/goldens/<suite>.<n>.json.gz (n = which Python server of that suite run)
    NIMBUS_ORACLE=replay           no Python at all: a small server answers from those golden files

Replay picks, for each request, the next unused recorded exchange with the same method, path, body and identity
headers (Authorization, Cookie, Host without its port), falling back to same method + path. Tokens and ids the
reference handed out at record time are replayed too, so requests that carry them match the recording. The port the
reference listened on is stored as {{PORT}} and swapped for the live port.

Re-record after a deliberate change to the reference (only while the Python server still exists):
    NIMBUS_ORACLE=record NIMBUS_SERVER_BIN=../target/release/nimbus-server python3 <suite>.py
Check a recording reproduces the reference (the "rust" side is then Python itself):
    NIMBUS_ORACLE=replay NIMBUS_SERVER_BIN=$PWD/fakebin/python-as-rust python3 <suite>.py
"""
import base64, gzip, hashlib, http.client, json, os, re, socket, subprocess, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

Q = Path(__file__).resolve().parent
GOLD = Q / "goldens"
MODE = os.environ.get("NIMBUS_ORACLE", "python").strip().lower() or "python"
_count = {}
_SKIP_RESP = {"date", "server", "connection", "transfer-encoding", "content-length", "keep-alive"}
_ID_HEADERS = ("authorization", "cookie", "x-nimbus-device", "x-forwarded-for", "origin")


def _suite():
    # a suite run several times with different arguments (sync_diff's seeds) names each recording itself
    return os.environ.get("NIMBUS_ORACLE_SUITE") or Path(sys.argv[0]).stem or "suite"


def golden_path(suite, n):
    return GOLD / ("%s.%d.json.gz" % (suite, n))


def py_cmd(server_py, py=None):
    """The command for the 'py' side of a diff suite. `server_py` is the path to server.py (run as the reference)."""
    py = py or os.environ.get("QA_PY", sys.executable)
    real = [py, str(server_py), "--no-browser"]
    if MODE == "python":
        return real
    suite = _suite()
    n = _count[suite] = _count.get(suite, 0) + 1
    gp = golden_path(suite, n)
    if MODE == "record":
        return [sys.executable, str(Path(__file__).resolve()), "record", str(gp), "--"] + real
    if MODE == "replay":
        if not gp.is_file():
            print("oracle: no recording %s (record it while the Python server exists)" % gp.name, file=sys.stderr)
            sys.exit(2)
        return [sys.executable, str(Path(__file__).resolve()), "replay", str(gp)]
    raise SystemExit("NIMBUS_ORACLE must be python, record or replay")


def available():
    """True when a diff suite can run its reference: Python present (python/record) or a recording (replay)."""
    if MODE != "replay":
        return True
    return golden_path(_suite(), 1).is_file()


# ------------------------------------------------------------------ shared helpers
def _free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


def _host_sans_port(h):
    h = (h or "").strip().lower()
    if h.startswith("["):
        return h.split("]")[0] + "]"
    return h.rsplit(":", 1)[0] if h.count(":") == 1 else h


def _ports_out(b, ports):
    for p in ports:
        if p:
            b = b.replace(str(p).encode(), b"{{PORT}}")
    return b


_LOCALPORT = re.compile(rb"(127\.0\.0\.1|localhost)(:|%3A|%3a)(\d{2,5})")


def _np(x):
    """Ports of other local helpers (fake TMDB, mocks) change every run: match without them."""
    if isinstance(x, str):
        return _LOCALPORT.sub(rb"\1\2P", x.encode()).decode()
    return _LOCALPORT.sub(rb"\1\2P", x or b"")


def _ports(x):
    return [m.group(3) for m in _LOCALPORT.finditer(x.encode() if isinstance(x, str) else x)]   # bytes


def _key(method, path, body, headers):
    path, body = _np(path), _np(body)
    ident = [method, path, hashlib.sha256(body or b"").hexdigest()]
    ident.append(_host_sans_port(headers.get("host", "")))
    for h in _ID_HEADERS:
        ident.append(headers.get(h, ""))
    return json.dumps(ident)


def _key_loose(method, path, headers):
    path = _np(path)
    ident = [method, path, _host_sans_port(headers.get("host", ""))] + [headers.get(h, "") for h in ("authorization", "cookie")]
    return json.dumps(ident)


# ------------------------------------------------------------------ files the reference writes
# Many suites also compare the files each server leaves behind (state JSON, thumbnails, trash). The recorder notes,
# after every exchange, which files changed under the reference's folders; replay writes the same changes after
# answering the same request, so those checks see what the Python server would have left.
_SKIP_FILES = (".log", ".tmp", "run.json", ".pyc")
_BIG = 1 << 20


def _roots():
    # the compat folder too: suites build their fixture libraries under compat/env, outside the reference's own folders
    roots = {"CWD": os.getcwd(), "COMPAT": str(Q)}
    for k in ("NIMBUS_DATA_DIR", "NIMBUS_LIBRARY", "NIMBUS_TRASH_DIR"):
        v = os.environ.get(k)
        if v:
            roots[k] = os.path.abspath(v)
    c = os.environ.get("NIMBUS_CONFIG")
    if c:
        roots["NIMBUS_CONFIG"] = os.path.abspath(c)
    return roots


def _paths_out(b, roots):
    # whole path components only: "/x/server" must not match inside "/x/server-rs/..." (the recording would then
    # replay as "<new root>-rs/..." wherever the reference's folder moved, e.g. compat/oracle after python-free)
    for tok, path in sorted(roots.items(), key=lambda kv: -len(kv[1])):
        b = re.sub(re.escape(path.encode()) + rb"(?![^/\\\"'\s&?#)\],}])", ("{{%s}}" % tok).encode(), b)
    return b


def _paths_in(b, roots):
    for tok, path in roots.items():
        b = b.replace(("{{%s}}" % tok).encode(), path.encode())
    return b


def _scan(roots):
    out = {}
    for tok, root in roots.items():
        if os.path.isfile(root):
            try:
                st = os.stat(root); out[tok + "|"] = (st.st_mtime_ns, st.st_size)
            except OSError:
                pass
            continue
        for dp, dn, fn in os.walk(root):
            dn[:] = [d for d in dn if d != "__pycache__"]
            for f in fn:
                if f.endswith(_SKIP_FILES):
                    continue
                full = os.path.join(dp, f)
                try:
                    st = os.stat(full)
                except OSError:
                    continue
                out[tok + "|" + os.path.relpath(full, root)] = (st.st_mtime_ns, st.st_size)
    # the same file seen through two roots (data inside CWD): keep the most specific
    return out


def _abs(roots, k):
    tok, rel = k.split("|", 1)
    return roots[tok] if rel == "" else os.path.join(roots[tok], rel)


def _changes(before, after, roots):
    ch = []
    for k, v in after.items():
        if before.get(k) != v:
            p = _abs(roots, k)
            try:
                if v[1] > _BIG:
                    ch.append({"f": k, "size": v[1]})
                else:
                    ch.append({"f": k, "b64": base64.b64encode(_paths_out(open(p, "rb").read(), roots)).decode()})
            except OSError:
                pass
    for k in before:
        if k not in after:
            ch.append({"f": k, "gone": True})
    return ch


def _apply(changes, roots):
    for c in changes:
        p = _abs(roots, c["f"])
        try:
            if c.get("gone"):
                if os.path.isfile(p):
                    os.remove(p)
                continue
            os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
            if "size" in c:
                with open(p, "wb") as f:
                    f.truncate(c["size"])
            else:
                with open(p, "wb") as f:
                    f.write(_paths_in(base64.b64decode(c["b64"]), roots))
        except OSError:
            pass


# ------------------------------------------------------------------ record
def _write(gp, log):
    GOLD.mkdir(exist_ok=True)
    tmp = Path(str(gp) + ".tmp")
    with gzip.open(str(tmp), "wt", encoding="utf-8", compresslevel=9) as f:
        json.dump({"exchanges": log}, f, indent=0)
    os.replace(str(tmp), str(gp))


def record(gp, cmd):
    port = int(os.environ.get("PORT", "8080"))
    up = _free_port()
    env = dict(os.environ, PORT=str(up))
    proc = subprocess.Popen(cmd, env=env)
    end = time.time() + 60
    while time.time() < end:
        try:
            c = http.client.HTTPConnection("127.0.0.1", up, timeout=2); c.request("GET", "/api/status"); c.getresponse().read(); break
        except Exception:
            if proc.poll() is not None:
                sys.exit(proc.returncode or 1)
            time.sleep(0.2)
    lock = threading.Lock()
    log = []
    roots = _roots()
    snap = {"files": _scan(roots)}
    start = {"files": snap["files"]}

    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):
            pass

        def _any(self):
            n = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(n) if n else b""
            hdrs = {k: v for k, v in self.headers.items() if k.lower() not in ("connection", "keep-alive")}
            hdrs = {k: (v.replace(":%d" % port, ":%d" % up) if k.lower() in ("host", "origin", "referer") else v) for k, v in hdrs.items()}
            try:
                c = http.client.HTTPConnection("127.0.0.1", up, timeout=120)
                c.request(self.command, self.path, body=body or None, headers=hdrs)
                r = c.getresponse(); rb = r.read(); st = r.status; rh = r.getheaders(); c.close()
            except Exception as e:
                st, rh, rb = 502, [("Content-Type", "text/plain")], ("oracle proxy: %s" % e).encode()
            lower = {k.lower(): v for k, v in self.headers.items()}
            ent = {"method": self.command, "path": self.path,
                   "key": _key(self.command, self.path, _ports_out(body, (port, up)), {k: (_host_sans_port(v) if k == "host" else v) for k, v in lower.items()}),
                   "loose": _key_loose(self.command, self.path, {k: (_host_sans_port(v) if k == "host" else v) for k, v in lower.items()}),
                   "status": st, "headers": [[k, v.replace(str(up), "{{PORT}}").replace(str(port), "{{PORT}}")] for k, v in rh if k.lower() not in _SKIP_RESP],
                   "body": base64.b64encode(_paths_out(_ports_out(rb, (up, port)), roots)).decode()}
            with lock:
                now = _scan(roots)
                ent["files"] = _changes(snap["files"], now, roots)
                snap["files"] = now
                log.append(ent)
                _write(gp, log)        # every exchange, so a suite that SIGKILLs its servers still leaves a recording
            self.send_response(st)
            for k, v in rh:
                if k.lower() not in _SKIP_RESP:
                    self.send_header(k, v.replace(str(up), str(port)))
            self.send_header("Content-Length", str(len(rb)))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(rb)

        do_GET = do_POST = do_PUT = do_DELETE = do_PATCH = do_HEAD = do_OPTIONS = _any

    boot = _changes(start["files"], _scan(roots), roots)
    snap["files"] = _scan(roots)
    log.append({"method": "", "path": "", "key": "", "loose": "", "status": 0, "headers": [], "body": "", "files": boot, "boot": True})
    srv = ThreadingHTTPServer(("127.0.0.1", port), H)
    srv.daemon_threads = True

    def save(*_):
        with lock:
            if log:
                now = _scan(roots)
                log[-1].setdefault("after", _changes(snap["files"], now, roots))
            _write(gp, log)
        try:
            proc.terminate(); proc.wait(5)
        except Exception:
            proc.kill()
        os._exit(0)

    import signal
    signal.signal(signal.SIGTERM, save)
    signal.signal(signal.SIGINT, save)
    threading.Thread(target=lambda: (proc.wait(), save()), daemon=True).start()
    srv.serve_forever()


# ------------------------------------------------------------------ replay
def replay(gp):
    port = int(os.environ.get("PORT", "8080"))
    with gzip.open(str(gp), "rt", encoding="utf-8") as f:
        ex = json.load(f)["exchanges"]
    roots = _roots()
    for e in ex:
        if e.get("boot"):
            _apply(e.get("files", []), roots)
    ex = [e for e in ex if not e.get("boot")]
    used = [False] * len(ex)
    last_by = {}
    lock = threading.Lock()

    def pick(key, loose):
        with lock:
            for want, field in ((key, "key"), (loose, "loose")):
                for i, e in enumerate(ex):
                    if not used[i] and e[field] == want:
                        used[i] = True; last_by[want] = i; return e
            for want in (key, loose):
                if want in last_by:
                    return ex[last_by[want]]
            m, p = json.loads(loose)[:2]
            for i in range(len(ex) - 1, -1, -1):
                if ex[i]["method"] == m and ex[i]["path"] == p:
                    return ex[i]
        return None

    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):
            pass

        def _any(self):
            n = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(n) if n else b""
            lower = {k.lower(): (_host_sans_port(v) if k.lower() == "host" else v) for k, v in self.headers.items()}
            e = pick(_key(self.command, self.path, _ports_out(body, (port,)), lower), _key_loose(self.command, self.path, lower))
            if e is None:
                rb = json.dumps({"error": "oracle: no recorded answer for %s %s" % (self.command, self.path)}).encode()
                self.send_response(599); self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(rb))); self.end_headers(); self.wfile.write(rb); return
            rb = _paths_in(base64.b64decode(e["body"]).replace(b"{{PORT}}", str(port).encode()), roots)
            for old, new in zip(_ports(e["path"]), _ports(self.path)):   # a mock's port as the request named it
                if old != new:
                    rb = rb.replace(old, new)
            with lock:
                _apply(e.get("files", []) + e.get("after", []), roots)
            self.send_response(e["status"])
            for k, v in e["headers"]:
                self.send_header(k, v.replace("{{PORT}}", str(port)))
            self.send_header("Content-Length", str(len(rb)))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(rb)

        do_GET = do_POST = do_PUT = do_DELETE = do_PATCH = do_HEAD = do_OPTIONS = _any

    srv = ThreadingHTTPServer(("127.0.0.1", port), H)
    srv.daemon_threads = True
    srv.serve_forever()


if __name__ == "__main__":
    if len(sys.argv) >= 4 and sys.argv[1] == "record" and sys.argv[3] == "--":
        record(sys.argv[2], sys.argv[4:])
    elif len(sys.argv) == 3 and sys.argv[1] == "replay":
        replay(sys.argv[2])
    else:
        print(__doc__); sys.exit(2)
