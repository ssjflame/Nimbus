"""Diagnostics: build id, stale-code watchdog, server log with tracebacks, and the self-check report.

- build_id(): SHA-256 over this server's *.py files as loaded. /api/status and run.json carry it, and the Mac app
  compares it with the copy in its bundle, so an old server left running after an update is always replaced.
- watch_stale(): when the files on disk no longer match what this process loaded (the app was updated underneath
  it) the server exits, and the app starts the new one.
- init_log()/log_exception(): DATA/logs/server.log (rotated), with tracebacks for unexpected errors.
- selfcheck(): which interpreter / TLS library / tools this computer really has (the Mac's own Python is built on
  LibreSSL and lacks a few things other Pythons have).
Stdlib only, Python 3.9."""
import hashlib, logging, logging.handlers, os, platform, shutil, ssl, subprocess, sys, threading, time, traceback
from pathlib import Path

_ROOT = Path(__file__).resolve().parent
_log = logging.getLogger("nimbus")
_state = {"build": None, "sig": None, "log": None, "recent": []}


def _py_files():
    return sorted(p for p in _ROOT.glob("*.py") if p.is_file())


def _hash_files():
    h = hashlib.sha256()
    for p in _py_files():
        h.update(p.name.encode("utf-8") + b"\0")
        h.update(p.read_bytes() + b"\0")
    return h.hexdigest()[:16]


def _signature():
    out = []
    for p in _py_files():
        try:
            st = p.stat()
            out.append((p.name, st.st_size, int(st.st_mtime)))
        except OSError:
            pass
    return tuple(out)


def build_id():
    """Identity of the code this process loaded (call once at start-up, before anything can change on disk)."""
    if _state["build"] is None:
        try:
            _state["sig"] = _signature()
            _state["build"] = _hash_files()
        except Exception:
            _state["build"] = "unknown"
    return _state["build"]


def is_stale():
    """True when the server files on disk differ from what this process is running."""
    try:
        if _state["build"] in (None, "unknown") or _signature() == _state["sig"]:
            return False
        return _hash_files() != _state["build"]
    except Exception:
        return False


def watch_stale(on_stale, every=5.0):
    """Only used when the Mac app started us: after an app update replaces the files, stop so the new server starts."""
    def loop():
        while True:
            time.sleep(every)
            if is_stale():
                time.sleep(2.0)            # let a copy in progress finish
                if is_stale():
                    log("The Nimbus files changed on disk (an update) - stopping so the new version starts.")
                    try:
                        on_stale()
                    finally:
                        os._exit(0)
    threading.Thread(target=loop, daemon=True, name="stale-watch").start()


# ---------------------------------------------------------------- log file
def init_log(data_dir):
    try:
        d = Path(data_dir) / "logs"
        d.mkdir(parents=True, exist_ok=True)
        path = d / "server.log"
        h = logging.handlers.RotatingFileHandler(str(path), maxBytes=1500000, backupCount=3, encoding="utf-8")
        h.setFormatter(logging.Formatter("%(asctime)s %(message)s", "%Y-%m-%d %H:%M:%S"))
        _log.addHandler(h)
        _log.setLevel(logging.INFO)
        _log.propagate = False
        _state["log"] = str(path)
        try:
            os.chmod(str(path), 0o600)
        except OSError:
            pass
    except Exception as e:      # a read-only data folder must never stop the server
        print("  Server log unavailable:", e)

    def _hook(exc_type, exc, tb):
        log_exception("unhandled", exc, tb)
        sys.__excepthook__(exc_type, exc, tb)
    sys.excepthook = _hook
    if hasattr(threading, "excepthook"):
        def _thook(args):
            if args.exc_type is SystemExit:
                return
            log_exception("thread %s" % (args.thread.name if args.thread else "?"), args.exc_value, args.exc_traceback)
        threading.excepthook = _thook
    log("server start: build %s, python %s, %s" % (build_id(), platform.python_version(), ssl.OPENSSL_VERSION))


def log(msg):
    try:
        _log.info("%s", msg)
    except Exception:
        pass


def _scrub(text):
    """Keep tokens out of the log."""
    import re
    return re.sub(r"([?&](?:t|token|key|api_key|apikey)=)[^&\s\"']+", r"\1***", str(text))


def log_exception(where, exc, tb=None):
    """Record an unexpected error with its traceback; returns a short reference shown to the user."""
    ref = "E%05d" % (int(time.time() * 1000) % 100000)
    try:
        text = "".join(traceback.format_exception(type(exc), exc, tb if tb is not None else exc.__traceback__))
        text = _scrub(text)
        _log.error("[%s] %s\n%s", ref, _scrub(where), text.rstrip())
        _state["recent"].append({"ref": ref, "at": int(time.time()), "where": _scrub(where)[:200],
                                 "error": "%s: %s" % (type(exc).__name__, _scrub(exc)[:300])})
        del _state["recent"][:-20]
    except Exception:
        pass
    return ref


def friendly(exc):
    """Plain-English text for an unexpected error (the technical line travels separately as 'details')."""
    s = str(exc)
    if "scrypt" in s or "LibreSSL" in s or "minimum_version" in s:
        return "This Mac's built-in Python is missing a feature Nimbus needs. Update Nimbus; if it keeps happening, copy the details below."
    if isinstance(exc, PermissionError):
        return "Nimbus isn't allowed to read or write a file it needs. Check the folder's permissions."
    if isinstance(exc, (ConnectionError, TimeoutError)):
        return "A connection Nimbus needed didn't answer. Try again in a moment."
    if isinstance(exc, OSError) and getattr(exc, "errno", None) == 28:
        return "This computer's disk is full. Free some space and try again."
    return "Something went wrong on the server. Try again; if it keeps happening, copy the details below."


# ---------------------------------------------------------------- self-check
def _run(cmd, timeout=6):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return ((r.stdout or "") + (r.stderr or "")).strip().splitlines()[0][:160] if (r.stdout or r.stderr) else ""
    except Exception as e:
        return "unavailable (%s)" % type(e).__name__


def selfcheck(extra=None):
    ctx_min = True
    try:
        c = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        c.minimum_version = ssl.TLSVersion.TLSv1_2
    except Exception:
        ctx_min = False
    openssl = shutil.which("openssl") or ("/usr/bin/openssl" if os.access("/usr/bin/openssl", os.X_OK) else "")
    tools = {}
    for name in ("ffmpeg", "ffprobe", "scutil", "route", "dns-sd", "osascript", "lsof", "tailscale", "rclone"):
        tools[name] = shutil.which(name) or ""
    fi = (extra or {}).get("ffmpegInfo") or {}
    if fi.get("path"):       # the ffmpeg the server really uses (may be the one shipped with the app, not on PATH)
        tools["ffmpeg"], tools["ffprobe"] = fi["path"], fi.get("ffprobe") or tools["ffprobe"]
    out = {
        "build": build_id(), "stale": is_stale(),
        "python": {"version": platform.python_version(), "executable": sys.executable, "implementation": platform.python_implementation()},
        "os": {"system": platform.system(), "release": platform.release(), "machine": platform.machine(),
               "mac": platform.mac_ver()[0] if platform.system() == "Darwin" else ""},
        "tls": {"library": ssl.OPENSSL_VERSION, "libressl": "LibreSSL" in ssl.OPENSSL_VERSION,
                "tls13": bool(getattr(ssl, "HAS_TLSv1_3", False)), "minimumVersion": ctx_min},
        "features": {"scrypt": hasattr(hashlib, "scrypt"), "pbkdf2": hasattr(hashlib, "pbkdf2_hmac"),
                     "sendfile": hasattr(os, "sendfile"), "threadExcepthook": hasattr(threading, "excepthook")},
        "openssl": {"path": openssl, "version": _run([openssl, "version"]) if openssl else ""},
        "tools": tools,
        "log": _state["log"] or "",
        "recentErrors": list(_state["recent"][-10:]),
    }
    if extra:
        out.update(extra)
    problems = []
    if sys.version_info < (3, 8):
        problems.append("Python is older than 3.8.")
    if not openssl:
        problems.append("The openssl command is missing, so port forwarding (HTTPS) can't be set up.")
    if not tools["ffmpeg"] and not (extra or {}).get("ffmpeg"):
        problems.append("ffmpeg isn't installed: no quality conversion, thumbnails or black-bar scan.")
    out["problems"] = problems
    return out
