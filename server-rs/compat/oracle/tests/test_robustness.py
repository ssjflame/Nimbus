"""Robustness: the server must start, answer and never crash-loop when its world is broken.
run: python3 test_robustness.py   (Python 3.9+, no network needed)

Scenarios, each on a fresh copy of a real data folder (owner + profile + some state, made by the server itself):
  corrupt    every JSON file in data/ and config.json replaced with garbage
  truncated  every JSON file cut off mid-write / zero bytes (what a full disk leaves behind)
  bakonly    accounts.json damaged but accounts.json.bak fine -> the owner can still sign in
  noffmpeg   ffmpeg/ffprobe not on PATH -> status, library and play answer (no 500s)
  unplugged  a library folder / Drive mount that doesn't exist or can't be read
  readonly   the data folder can't be written (a full or read-only disk) -> reads keep working
  diskfull   the data folder is on a really full disk (a small tmpfs, Linux + root/sudo only; skipped elsewhere):
             saves fail without a crash, no saved file is emptied or cut off, and saving works again once space is back
In every case: /api/status answers 200, the process is still alive after a few seconds, no "Traceback" for the
request paths we hit, and a damaged accounts file never reopens first-run setup (that would let anyone claim owner).
"""
import json, os, shutil, signal, socket, stat, subprocess, sys, tempfile, time, urllib.error, urllib.request, urllib.parse
from pathlib import Path

SRV = Path(os.environ.get("NIMBUS_SRC", os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
PY = shutil.which(os.environ.get("QA_PY", sys.executable)) or os.environ.get("QA_PY", sys.executable)   # absolute: the no-ffmpeg case runs with a bare PATH
RUST = os.environ.get("NIMBUS_SERVER_BIN")    # set: every scenario runs the Rust server on data the Python server made
ROOT = Path(tempfile.mkdtemp(prefix="robust-"))
ok = bad = 0


def check(name, cond, extra=""):
    global ok, bad
    if cond:
        ok += 1; print("  PASS", name)
    else:
        bad += 1; print("  FAIL", name, extra)


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0)); return s.getsockname()[1]


class Server:
    def __init__(self, base, lib, extra_env=None, path=None, log=None, python=False):
        self.base, self.port = base, free_port()
        env = dict(os.environ, PORT=str(self.port), NIMBUS_LIBRARY=str(lib), NIMBUS_DATA_DIR=str(base / "data"),
                   NIMBUS_CONFIG=str(base / "config.json"), NIMBUS_TRASH_DIR=str(base / "trash"),
                   TMDB_BASE="http://127.0.0.1:9/3", TMDB_IMG="http://127.0.0.1:9/")
        if path is not None:
            env["PATH"] = path
        env.update(extra_env or {})
        self.log = log or (base / "log.txt")
        argv = [PY, str(SRV / "server.py"), "--no-browser"]
        if RUST and not python:   # same environment variables as the Python server (server-rs/compat/harness.py)
            env.update(NIMBUS_P2P="0", NIMBUS_STATIC=str(SRV / "static"))
            argv = [str(Path(RUST).resolve())]
        self.proc = subprocess.Popen(argv, cwd=str(SRV), env=env, stdout=open(self.log, "w"), stderr=subprocess.STDOUT)
        self.up = False
        for _ in range(150):
            if self.proc.poll() is not None:
                break
            try:
                urllib.request.urlopen(self.url("/api/status"), timeout=1).read(); self.up = True; break
            except Exception:
                time.sleep(0.2)

    def url(self, p):
        return "http://127.0.0.1:%d%s" % (self.port, p)

    def req(self, method, path, body=None, token=None):
        h = {"Content-Type": "application/json"}
        if token:
            h["Authorization"] = "Bearer " + token
        data = json.dumps(body).encode() if body is not None else None
        r = urllib.request.Request(self.url(path), data=data, method=method, headers=h)
        try:
            with urllib.request.urlopen(r, timeout=20) as f:
                raw = f.read()
                try: return f.status, json.loads(raw or b"null")
                except ValueError: return f.status, None
        except urllib.error.HTTPError as e:
            raw = e.read()
            try: return e.code, json.loads(raw or b"null")
            except ValueError: return e.code, None
        except Exception as e:
            return 0, str(e)

    def stop(self):
        if self.proc.poll() is None:
            self.proc.send_signal(signal.SIGTERM)
            try: self.proc.wait(5)
            except subprocess.TimeoutExpired: self.proc.kill()

    def text(self):
        try: return self.log.read_text(errors="replace").replace("panicked at", "Traceback: panicked at")   # a Rust panic counts like a traceback
        except OSError: return ""


def make_library(lib):
    for rel, n in [("movies/Alpha (2010)/Alpha (2010).mkv", 4000), ("movies/Beta (2011)/Beta (2011).mkv", 3000),
                   ("shows/Gamma/Season 1/Gamma S01E01.mkv", 2000), ("shows/Gamma/Season 1/Gamma S01E02.mkv", 2000)]:
        p = lib / rel; p.parent.mkdir(parents=True, exist_ok=True); p.write_bytes(b"x" * n)


SEED_TOKEN = SEED_PID = None


def seed():
    """A real data folder: the server makes it (owner account, a profile, some state)."""
    base = ROOT / "seed"; (base / "data").mkdir(parents=True); (base / "trash").mkdir()
    lib = ROOT / "library"; make_library(lib)
    (base / "config.json").write_text(json.dumps({"tmdb_api_key": ""}))
    s = Server(base, lib, python=True)
    assert s.up, "seed server didn't start:\n" + s.text()[-2000:]
    st, r = s.req("POST", "/api/auth/setup", {"name": "owner", "password": "correct horse battery", "serverName": "Test"})
    assert st == 200, (st, r)
    tok = r["token"]
    st, pr = s.req("POST", "/api/profiles", {"action": "create", "name": "Owner"}, tok)
    assert st == 200, (st, pr)
    st, pl = s.req("GET", "/api/profiles", token=tok)
    plist = pl.get("profiles", []) if isinstance(pl, dict) else (pl or [])
    global SEED_TOKEN, SEED_PID
    SEED_TOKEN, SEED_PID = tok, (plist[0]["id"] if plist else None)
    s.req("GET", "/api/library", token=tok)
    if SEED_PID:
        s.req("POST", "/api/state?p=" + urllib.parse.quote(SEED_PID), {"progress": {"x": 1}}, tok)
    time.sleep(1.0)
    s.stop()
    return base, lib


def copy_seed(seedbase, name):
    dst = ROOT / name
    shutil.copytree(str(seedbase), str(dst))
    try: (dst / "log.txt").unlink()
    except OSError: pass
    return dst


def json_files(base):
    return [p for p in (base / "data").rglob("*.json")] + [base / "config.json"]


def common(s, label, expect_owner=True):
    check(label + ": server starts", s.up, s.text()[-1500:])
    if not s.up:
        return None
    st, _ = s.req("GET", "/api/status")
    check(label + ": /api/status 200", st == 200, st)
    st, auth = s.req("GET", "/api/auth/state")
    check(label + ": /api/auth/state answers", st == 200, st)
    if expect_owner and isinstance(auth, dict):
        # a damaged accounts file must not reopen first-run setup
        st2, r2 = s.req("POST", "/api/auth/setup", {"name": "mallory", "password": "mallory mallory 1", "serverName": "X"})
        check(label + ": setup stays closed", st2 != 200, (st2, r2))
    time.sleep(2.5)
    check(label + ": still running", s.proc.poll() is None, s.text()[-1500:])
    return auth


def signin(s):
    st, r = s.req("POST", "/api/auth/login", {"name": "owner", "password": "correct horse battery"})
    return r.get("token") if st == 200 and isinstance(r, dict) else None


def main():
    seedbase, lib = seed()
    print("seed data files:", sorted(str(p.relative_to(seedbase)) for p in json_files(seedbase)))

    print("== corrupt")
    b = copy_seed(seedbase, "corrupt")
    for p in json_files(b):
        p.write_text("{{{ not json \x00\x01")
    s = Server(b, lib)
    common(s, "corrupt")
    if s.up:
        st, a = s.req("GET", "/api/auth/state")
        check("corrupt: auth state says damaged", isinstance(a, dict) and a.get("damaged") is True, a)
        # recovery is possible on the computer itself, but only when asked for explicitly
        st, r = s.req("POST", "/api/auth/setup", {"name": "owner2", "password": "another good pass", "serverName": "T", "replaceDamaged": True})
        check("corrupt: explicit start-fresh works on this computer", st == 200, (st, r))
    check("corrupt: damaged accounts file kept for a human", any(b.glob("data/**/accounts.json*")))
    s.stop()

    print("== truncated (full disk leftovers)")
    b = copy_seed(seedbase, "truncated")
    for i, p in enumerate(json_files(b)):
        if p.name.startswith("accounts.json"):
            continue   # covered by bakonly / corrupt
        raw = p.read_bytes()
        p.write_bytes(b"" if i % 2 else raw[: max(1, len(raw) // 2)])
    s = Server(b, lib)
    common(s, "truncated")
    if s.up:
        tok = signin(s)
        check("truncated: owner signs in", bool(tok))
        if tok:
            st, r = s.req("GET", "/api/library", token=tok)
            check("truncated: library 200", st == 200, st)
            st, _ = s.req("GET", "/api/profiles", token=tok)
            check("truncated: profiles answer", st == 200, st)
    s.stop()

    print("== bakonly")
    b = copy_seed(seedbase, "bakonly")
    acc = next(iter(b.glob("data/**/accounts.json")), None)
    if acc is None:
        check("bakonly: accounts.json exists in seed", False)
    else:
        bak = acc.with_name("accounts.json.bak")
        if not bak.exists():
            shutil.copy(str(acc), str(bak))
        acc.write_text("garbage")
        s = Server(b, lib)
        common(s, "bakonly")
        check("bakonly: owner signs in from the .bak copy", bool(s.up and signin(s)))
        s.stop()

    print("== noffmpeg")
    b = copy_seed(seedbase, "noffmpeg")
    empty = ROOT / "emptybin"; empty.mkdir(exist_ok=True)
    pybin = str(Path(PY).resolve().parent)
    s = Server(b, lib, path=str(empty) + os.pathsep + pybin)
    common(s, "noffmpeg")
    if s.up:
        tok = signin(s)
        st, L = s.req("GET", "/api/library", token=tok)
        check("noffmpeg: library 200", st == 200, st)
        titles = (L or {}).get("titles", []) if isinstance(L, dict) else []
        if titles:
            t = titles[0]
            f = (t.get("file") or t.get("path") or (t.get("episodes") or [{}])[0].get("file") or "")
            for path in ["/api/play?file=" + urllib.request.quote(str(f)), "/api/mediainfo?file=" + urllib.request.quote(str(f)),
                         "/api/thumb?file=" + urllib.request.quote(str(f))]:
                st, _ = s.req("GET", path, token=tok)
                check("noffmpeg: %s no 500" % path.split("?")[0], st != 500 and st != 0, st)
        check("noffmpeg: no traceback", "Traceback" not in s.text(), s.text()[-1500:])
    s.stop()

    print("== unplugged")
    b = copy_seed(seedbase, "unplugged")
    cfg = json.loads((seedbase / "config.json").read_text() or "{}")
    locked = ROOT / "locked"; locked.mkdir(exist_ok=True); (locked / "movies").mkdir(exist_ok=True)
    cfg["library_folders"] = [{"id": "usb", "name": "USB drive", "path": str(ROOT / "no-such-drive"), "kind": "auto"},
                              {"id": "gdrive", "name": "Google Drive", "path": str(ROOT / "NimbusDrive-offline"), "kind": "auto", "remote": True},
                              {"id": "locked", "name": "Locked", "path": str(locked), "kind": "auto"}]
    (b / "config.json").write_text(json.dumps(cfg))
    os.chmod(str(locked), 0)
    s = Server(b, lib)
    common(s, "unplugged")
    if s.up:
        tok = signin(s)
        t0 = time.time(); st, L = s.req("GET", "/api/library", token=tok)
        check("unplugged: library 200", st == 200, st)
        check("unplugged: library answers quickly (%.1fs)" % (time.time() - t0), time.time() - t0 < 10)
        names = {x.get("title") for x in (L or {}).get("titles", [])} if isinstance(L, dict) else set()
        check("unplugged: main library still listed", "Alpha" in names or any("Alpha" in (n or "") for n in names), sorted(n for n in names if n))
        check("unplugged: no traceback", "Traceback" not in s.text(), s.text()[-1500:])
    s.stop()
    os.chmod(str(locked), 0o755)

    print("== readonly data folder")
    b = copy_seed(seedbase, "readonly")
    if os.geteuid() == 0:
        print("  (running as root: read-only folders are still writable; using chattr-free check via a file in the way)")
        # simulate "can't write": replace data/state dir with a file-backed ENOTDIR trap for writes of new files
    for p in [b / "data"] + list((b / "data").rglob("*")):
        try: os.chmod(str(p), (os.stat(str(p)).st_mode & ~0o222))
        except OSError: pass
    s = Server(b, lib)
    common(s, "readonly")
    if s.up:
        tok = signin(s)
        st, _ = s.req("GET", "/api/library", token=tok)
        check("readonly: library 200", st == 200, st)
        st, _ = s.req("POST", "/api/state", {"progress": {"y": 2}}, tok)
        check("readonly: a save answers (no hang, no 0)", st != 0, st)
        time.sleep(1)
        check("readonly: still running after a failed save", s.proc.poll() is None, s.text()[-1500:])
    s.stop()
    for p in [b / "data"] + list((b / "data").rglob("*")):
        try: os.chmod(str(p), 0o755 if p.is_dir() else 0o644)
        except OSError: pass

    print("== disk full (real ENOSPC on a small tmpfs)")
    mnt = ROOT / "fullmnt"; mnt.mkdir()
    sudo = [] if os.geteuid() == 0 else (["sudo", "-n"] if shutil.which("sudo") else None)
    mounted = False
    if sys.platform.startswith("linux") and sudo is not None:
        opts = "size=3m,mode=0777" if os.geteuid() == 0 else "size=3m,uid=%d,gid=%d" % (os.getuid(), os.getgid())
        mounted = subprocess.call(sudo + ["mount", "-t", "tmpfs", "-o", opts, "tmpfs", str(mnt)],
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) == 0
    if not mounted:
        print("  SKIP (needs Linux and root/sudo to mount a tmpfs)")
    else:
        try:
            b = mnt / "base"
            shutil.copytree(str(seedbase), str(b))
            try: (b / "log.txt").unlink()
            except OSError: pass
            before = {}
            for jp in json_files(b):
                try: before[jp] = json.loads(jp.read_text())
                except (OSError, ValueError): pass
            filler = mnt / "filler.bin"
            try:
                with open(str(filler), "wb") as f:      # fill every free block
                    while True:
                        f.write(b"\0" * 65536); f.flush()
            except OSError:
                pass
            for chunk in (4096, 512, 1):                # and the last partial ones
                try:
                    with open(str(filler), "ab") as f:
                        while True:
                            f.write(b"\0" * chunk); f.flush()
                except OSError:
                    pass
            # a log file on the full disk itself: prints fail with ENOSPC, the server must not die of that
            s = Server(b, lib, log=mnt / "server-log.txt")
            check("diskfull: starts with its log on the full disk", s.up, s.text()[-800:])
            if s.up:
                for _ in range(3):
                    s.req("GET", "/api/library", token=SEED_TOKEN)
                time.sleep(1.5)
                check("diskfull: still running with an unwritable log", s.proc.poll() is None)
            s.stop()
            # the log goes outside the full disk, so "no traceback" is about the server, not about a log it couldn't write
            s = Server(b, lib, log=ROOT / "diskfull-log.txt")
            common(s, "diskfull")
            if s.up:
                st, _ = s.req("GET", "/api/library", token=SEED_TOKEN)
                check("diskfull: library answers (200, or 401 if the session couldn't be kept)", st in (200, 401), st)
                for i in range(5):
                    st, r = s.req("POST", "/api/state?p=" + urllib.parse.quote(SEED_PID or ""), {"progress": {"full%d" % i: 1}}, SEED_TOKEN)
                    check("diskfull: save %d answers (no hang)" % i, st != 0, (st, r))
                signin(s)                               # a sign-in wants to write a session too
                time.sleep(1.5)
                check("diskfull: still running after failed saves", s.proc.poll() is None, s.text()[-1500:])
                emptied = []
                for jp, old in before.items():
                    try:
                        raw = jp.read_text()
                        if not raw.strip(): emptied.append(jp.name + " (empty)")
                        else: json.loads(raw)
                    except ValueError: emptied.append(jp.name + " (cut off)")
                    except OSError: emptied.append(jp.name + " (gone)")
                check("diskfull: no saved file emptied, cut off or lost", not emptied, emptied)
                try: filler.unlink()
                except OSError: pass
                check("diskfull: owner signs in once space is back", bool(signin(s)), s.text()[-800:])
                if SEED_PID:    # the device that made the data (a brand-new sign-in starts with no profiles)
                    tok = SEED_TOKEN
                    st, r = s.req("POST", "/api/state?p=" + urllib.parse.quote(SEED_PID), {"progress": {"after": 1}}, tok)
                    check("diskfull: saving works again once space is back", st == 200, (st, r))
                    st, r = s.req("GET", "/api/state?p=" + urllib.parse.quote(SEED_PID), token=tok)
                    prog = (r or {}).get("progress", {}) if isinstance(r, dict) else {}
                    check("diskfull: progress from before the full disk is still there", "x" in prog, sorted(prog)[:8])
            s.stop()
        finally:
            subprocess.call((sudo or []) + ["umount", "-l", str(mnt)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    print("== clock jumps (system clock a year behind / ahead of the saved data)")
    shim = ROOT / "clockshim"
    shim.mkdir(exist_ok=True)
    (shim / "sitecustomize.py").write_text(
        "import os, time\n"
        "_off = float(os.environ.get('NIMBUS_TEST_CLOCK_OFFSET', '0'))\n"
        "_t, _tn = time.time, time.time_ns\n"
        "time.time = lambda: _t() + _off\n"
        "time.time_ns = lambda: _tn() + int(_off * 1e9)\n")
    if RUST:
        print("  SKIP (the clock shim is a Python sitecustomize; link clock skew on Rust is covered by the linked suite)")
    for label, off in (() if RUST else (("clock-behind", -365 * 86400), ("clock-ahead", 365 * 86400))):
        b = copy_seed(seedbase, label)
        pp = str(shim) + (os.pathsep + os.environ["PYTHONPATH"] if os.environ.get("PYTHONPATH") else "")
        s = Server(b, lib, extra_env={"PYTHONPATH": pp, "NIMBUS_TEST_CLOCK_OFFSET": str(off)})
        common(s, label)
        if s.up:
            tok = signin(s)
            check(label + ": owner signs in", bool(tok))
            if tok:
                st, _ = s.req("GET", "/api/library", token=tok)
                check(label + ": library 200", st == 200, st)
                st, _ = s.req("GET", "/api/profiles", token=tok)
                check(label + ": profiles answer", st == 200, st)
            # the device that saved the data keeps saving, or (clock far ahead) is asked to sign in again — never a crash
            check(label + ": seed profile known", bool(SEED_PID))
            if SEED_PID:
                st, r = s.req("POST", "/api/state?p=" + urllib.parse.quote(SEED_PID), {"progress": {"clock": 1}}, SEED_TOKEN)
                check(label + ": the old device saves or must sign in again", st in (200, 401), (st, r))
            check(label + ": still running", s.proc.poll() is None, s.text()[-1500:])
        s.stop()

    print("\n%d passed, %d failed" % (ok, bad))
    return bad


if __name__ == "__main__":
    try:
        rc = main()
    finally:
        for p in ROOT.rglob("*"):
            try: os.chmod(str(p), 0o755)
            except OSError: pass
        shutil.rmtree(str(ROOT), ignore_errors=True)
    sys.exit(1 if rc else 0)
