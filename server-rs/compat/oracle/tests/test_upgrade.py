"""Upgrade path: data written by every earlier release must work on this server.
run: python3 test_upgrade.py            (needs the release tags: in CI checkout with fetch-depth 0)
     UPGRADE_TAGS="v0.1.4 v0.2.3" python3 test_upgrade.py
     NIMBUS_SERVER_BIN=/path/to/nimbus-server python3 test_upgrade.py   # the new side is the Rust server

For each tag: run that release's own server.py (from `git archive`) on a fresh data folder, make an owner account
(releases with accounts), a profile, watch progress, a rating and a list entry, stop it; then start THIS server on the
same data folder and check everything is still there, the owner can sign in, and first-run setup stays closed.
Releases before accounts (0.1.x) must keep their profiles: the new owner gets them after setting up.
"""
import io, json, os, shutil, signal, socket, subprocess, sys, tarfile, tempfile, time, urllib.error, urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]   # tests -> oracle -> compat -> server-rs -> the repo
SRV = Path(os.environ.get("NIMBUS_SRC", HERE.parent))
PY = os.environ.get("QA_PY", sys.executable)
RUST = os.environ.get("NIMBUS_SERVER_BIN")
ROOT = Path(tempfile.mkdtemp(prefix="upgrade-"))
PW = "correct horse battery"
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
    def __init__(self, cmd, cwd, base, lib, data=None, cfg=None, extra=None):
        self.port = free_port()
        env = dict(os.environ, PORT=str(self.port), NIMBUS_LIBRARY=str(lib), NIMBUS_DATA_DIR=str(data or base / "data"),
                   NIMBUS_CONFIG=str(cfg or base / "config.json"), NIMBUS_TRASH_DIR=str(base / "trash"),
                   TMDB_BASE="http://127.0.0.1:9/3", TMDB_IMG="http://127.0.0.1:9/")
        env.update(extra or {})
        self.log = base / ("log-%d.txt" % self.port)
        if RUST and cmd is None:   # same environment variables as the Python server (server-rs/compat/harness.py)
            env.update(NIMBUS_P2P="0", NIMBUS_STATIC=str(SRV / "static"))
            argv = [str(Path(RUST).resolve())]
        else:
            argv = cmd
        self.proc = subprocess.Popen(argv, cwd=str(cwd), env=env, stdout=open(self.log, "w"), stderr=subprocess.STDOUT)
        self.up = False
        for _ in range(200):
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
        try:
            with urllib.request.urlopen(urllib.request.Request(self.url(path), data=data, method=method, headers=h), timeout=20) as f:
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
            try: self.proc.wait(8)
            except subprocess.TimeoutExpired: self.proc.kill()

    def text(self):
        try: return self.log.read_text(errors="replace")[-2000:]
        except OSError: return ""


def tags():
    """Every release from v0.1.4 (the first that kept its data in the app's data folder) to the newest."""
    if os.environ.get("UPGRADE_TAGS"):
        return os.environ["UPGRADE_TAGS"].split()
    try:
        out = subprocess.run(["git", "-C", str(REPO), "tag", "-l", "v*", "--sort=v:refname"], capture_output=True, text=True, check=True).stdout
    except Exception:
        return []
    def key(t):
        try: return tuple(int(x) for x in t.lstrip("v").split("."))
        except ValueError: return (0,)
    return [t for t in out.split() if key(t) >= (0, 1, 4)]


def extract(tag):
    dst = ROOT / ("src-" + tag)
    blob = subprocess.run(["git", "-C", str(REPO), "archive", tag, "server"], capture_output=True, check=True).stdout
    with tarfile.open(fileobj=io.BytesIO(blob)) as tf:
        tf.extractall(str(dst))
    return dst / "server"


def make_library(lib):
    for rel in ["movies/Alpha (2010)/Alpha (2010).mkv", "shows/Gamma/Season 1/Gamma S01E01.mkv"]:
        p = lib / rel; p.parent.mkdir(parents=True, exist_ok=True); p.write_bytes(b"x" * 3000)


def check_migrated(tag, base, lib, pid, tok, has_accounts):
    """The Mac app's first start after an install that ran from a Nimbus folder: a fresh data folder (Application
    Support) plus NIMBUS_MIGRATE_FROM=<old folder>. The server copies data/ + config.json over before it reads them."""
    new_data = ROOT / ("appsupport-" + tag)
    new = Server(None if RUST else [PY, str(SRV / "server.py"), "--no-browser"], SRV, base, lib, data=new_data,
                 cfg=new_data / "config.json", extra={"NIMBUS_MIGRATE_FROM": str(base)})
    check(tag + " -> migrate: server starts and copies the old folder", new.up, new.text())
    if not new.up:
        new.stop(); return
    marker = new_data / ".migrated.json"
    check(tag + " -> migrate: marker written", marker.is_file(), new.text())
    check(tag + " -> migrate: config.json copied", (new_data / "config.json").is_file())
    check(tag + " -> migrate: old folder untouched", (base / "data" / "profiles.json").exists() or not has_accounts)
    if has_accounts:
        st, r = new.req("POST", "/api/auth/login", {"name": "owner", "password": PW})
        check(tag + " -> migrate: owner signs in", st == 200 and isinstance(r, dict) and bool(r.get("token")), (st, r))
        st, r = new.req("GET", "/api/profiles", token=tok)
        names = [p.get("name") for p in ((r or {}).get("profiles") if isinstance(r, dict) else r) or [] if isinstance(p, dict)]
        check(tag + " -> migrate: profile kept", "Sam" in names, (st, names))
        if pid and "Sam" in names:
            st, after = new.req("GET", "/api/state?p=" + pid, token=tok)
            prog = (after or {}).get("progress", {}) if isinstance(after, dict) else {}
            check(tag + " -> migrate: watch progress kept", "movie:alpha" in prog, (st, after))
    new.stop()
    # a second start never copies again (the old folder may have moved on since)
    again = Server(None if RUST else [PY, str(SRV / "server.py"), "--no-browser"], SRV, base, lib, data=new_data,
                   cfg=new_data / "config.json", extra={"NIMBUS_MIGRATE_FROM": str(base)})
    before = marker.read_text() if marker.is_file() else ""
    time.sleep(0.5)
    check(tag + " -> migrate: second start copies nothing", again.up and marker.read_text() == before, again.text())
    again.stop()


def run_tag(tag):
    print("== upgrade from", tag)
    try:
        old_src = extract(tag)
    except Exception as e:
        check(tag + ": release sources available", False, e); return
    base = ROOT / tag; (base / "data").mkdir(parents=True); (base / "trash").mkdir()
    lib = ROOT / ("lib-" + tag); make_library(lib)
    (base / "config.json").write_text(json.dumps({"tmdb_api_key": ""}))
    old = Server([PY, str(old_src / "server.py"), "--no-browser"], old_src, base, lib)
    if not old.up:
        check(tag + ": old release starts", False, old.text()); old.stop(); return
    has_accounts = (old_src / "accounts.py").exists()
    tok = None
    if has_accounts:
        st, r = old.req("POST", "/api/auth/setup", {"name": "owner", "password": PW, "serverName": "Upgrade test"})
        if st != 200 and "scrypt" in json.dumps(r) + old.text():
            # v0.2.0/v0.2.1 couldn't make accounts on LibreSSL Pythons (no hashlib.scrypt): nobody has such data
            print("  SKIP %s: that release can't create accounts on this Python (no scrypt)" % tag)
            old.stop(); return
        check(tag + ": old release makes an owner", st == 200, (st, r))
        tok = (r or {}).get("token") if isinstance(r, dict) else None
    st, r = old.req("POST", "/api/profiles", {"action": "create", "name": "Sam"}, tok)
    profs = (r or {}).get("profiles") if isinstance(r, dict) else None
    if not profs:
        st, r = old.req("GET", "/api/profiles", token=tok); profs = (r or {}).get("profiles") if isinstance(r, dict) else r
    pid = next((p["id"] for p in (profs or []) if isinstance(p, dict) and p.get("name") == "Sam"), None)
    check(tag + ": old release has the profile", bool(pid), (st, r))
    if pid:
        old.req("POST", "/api/state?p=" + pid, {"progress": {"movie:alpha": {"t": 1234, "d": 6000}}, "ratings": {"tmdb:42": 9}}, tok)
        old.req("POST", "/api/lists?p=" + pid, {"action": "add", "id": "mylist", "key": "tmdb:42"}, tok)
        st, before = old.req("GET", "/api/state?p=" + pid, token=tok)
    else:
        before = None
    old.stop()
    snapshot = ROOT / ("old-" + tag)   # the old folder as it was, for the migration check below
    shutil.copytree(str(base), str(snapshot))
    had_list = "tmdb:42" in json.dumps((before or {}).get("lists", "")) if isinstance(before, dict) else False

    new = Server(None if RUST else [PY, str(SRV / "server.py"), "--no-browser"], SRV, base, lib)
    check(tag + " -> now: server starts on the old data", new.up, new.text())
    if not new.up:
        new.stop(); return
    st, auth = new.req("GET", "/api/auth/state")
    if has_accounts:
        st2, r2 = new.req("POST", "/api/auth/setup", {"name": "mallory", "password": "mallory mallory 1", "serverName": "X"})
        check(tag + " -> now: setup stays closed", st2 != 200, (st2, r2))
    else:
        st2, r2 = new.req("POST", "/api/auth/setup", {"name": "owner", "password": PW, "serverName": "Upgrade test"})
        check(tag + " -> now: a pre-accounts server can be set up", st2 == 200, (st2, r2))
    st, r = new.req("POST", "/api/auth/login", {"name": "owner", "password": PW})
    check(tag + " -> now: owner signs in", st == 200 and isinstance(r, dict) and bool(r.get("token")), (st, r))
    # look from the device that made the data (a brand-new sign-in starts with no profiles by design)
    if not has_accounts:
        tok = (r2 or {}).get("token") if isinstance(r2, dict) else None
    st, r = new.req("GET", "/api/profiles", token=tok)
    profs = (r or {}).get("profiles") if isinstance(r, dict) else r
    names = [p.get("name") for p in (profs or []) if isinstance(p, dict)]
    check(tag + " -> now: profile kept", "Sam" in names, (st, names))
    if pid and "Sam" in names:
        st, after = new.req("GET", "/api/state?p=" + pid, token=tok)
        prog = (after or {}).get("progress", {}) if isinstance(after, dict) else {}
        check(tag + " -> now: watch progress kept", "movie:alpha" in prog, (st, after))
        rat = (after or {}).get("ratings", {}) if isinstance(after, dict) else {}
        check(tag + " -> now: rating kept", str(rat.get("tmdb:42")) == "9", rat)
        lists = json.dumps((after or {}).get("lists", {})) if isinstance(after, dict) else ""
        if had_list:
            check(tag + " -> now: list entry kept", "tmdb:42" in lists, lists[:300])
    st, _ = new.req("GET", "/api/library", token=tok)
    check(tag + " -> now: library answers", st == 200, st)
    time.sleep(1.5)
    check(tag + " -> now: still running", new.proc.poll() is None, new.text())
    check(tag + " -> now: no traceback", "Traceback" not in new.text(), new.text())
    new.stop()
    check_migrated(tag, snapshot, lib, pid, tok, has_accounts)


def main():
    ts = tags()
    if not ts:
        print("no release tags here (shallow clone?) - nothing to test")
        print("\n0 passed, 0 failed"); return 0
    print("tags:", " ".join(ts), "| new side:", RUST or "python server.py")
    for t in ts:
        run_tag(t)
    print("\n%d passed, %d failed" % (ok, bad))
    return bad


if __name__ == "__main__":
    try:
        rc = main()
    finally:
        shutil.rmtree(str(ROOT), ignore_errors=True)
    sys.exit(1 if rc else 0)
