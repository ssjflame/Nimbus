"""Start/stop helpers for the compatibility tests. The same tests run against either server:

    python3 acct_tests.py                                   # the Python server in ../../server
    NIMBUS_SERVER_BIN=../target/release/nimbus-server python3 acct_tests.py   # the Rust port

Each run gets a fresh app folder under compat/env/ (data/, config.json, a copy of the web UI)."""
import json, os, shutil, signal, subprocess, sys, time, urllib.request
from pathlib import Path
Q = Path(__file__).resolve().parent
ENV = Q / "env"
SERVER_DIR = Path(os.environ.get("NIMBUS_SERVER_DIR", str(Q.parent.parent / "server")))
MOCKDIR = Path(os.environ.get("NIMBUS_MOCK_DIR", str(Q / "mock")))
BIN = os.environ.get("NIMBUS_SERVER_BIN", "")
PY = os.environ.get("QA_PY", sys.executable)
PROCS = []
def wait_url(u, t=30):
    end = time.time() + t
    while time.time() < end:
        try:
            urllib.request.urlopen(u, timeout=2).read(); return True
        except Exception:
            time.sleep(0.2)
    raise RuntimeError("never came up: " + u)
def start_mock(port, latency=0):
    """The fake TMDB. Optional: the endpoints tested here never need it."""
    if not (MOCKDIR / "mock.py").exists():
        return None
    env = dict(os.environ, MOCK_PORT=str(port), MOCK_LATENCY=str(latency))
    p = subprocess.Popen([sys.executable, str(MOCKDIR / "mock.py")], env=env, cwd=str(MOCKDIR), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    PROCS.append(p); wait_url(f"http://127.0.0.1:{port}/__stats"); return p
def make_app(name, mock_port, subs_base=None, extra_cfg=None, fresh=True):
    app = ENV / name
    if fresh and app.exists(): shutil.rmtree(app)
    if not app.exists():
        shutil.copytree(SERVER_DIR, app, ignore=shutil.ignore_patterns("data", "__pycache__", "config.json", "library"))
    film = ENV / "library" / "movies" / "Test Film (2020)"
    film.mkdir(parents=True, exist_ok=True)
    if not (film / "Test Film (2020).mkv").exists():   # any bytes will do: these tests only stream ranges of it
        (film / "Test Film (2020).mkv").write_bytes(os.urandom(4096))
    show = ENV / "library" / "shows" / "Test Show" / "Season 1"
    show.mkdir(parents=True, exist_ok=True)
    if not (show / "Test.Show.S01E01.Pilot.720p.mkv").exists():
        (show / "Test.Show.S01E01.Pilot.720p.mkv").write_bytes(os.urandom(2048))
    mb = f"http://127.0.0.1:{mock_port}"
    cfg = {"tmdb_api_key": "qa-key", "sub_langs": "en"}
    cfg.update(extra_cfg or {})
    (app / "config.json").write_text(json.dumps(cfg))
    env = {"TMDB_BASE": mb + "/3", "TMDB_IMG": mb + "/t/p/", "FANART_BASE": mb + "/fanart/v3"}
    return app, env
REFERENCE = False   # diff suites set this while starting their Python side (see oracle.py)
def start_server(app, env, port, library=None, extra_env=None):
    e = dict(os.environ, PORT=str(port), NIMBUS_LIBRARY=str(library or (ENV / "library")), **env)
    e.pop("NIMBUS_P2P", None); e.update(extra_env or {})
    log = open(app / "qa_server.log", "a")
    if BIN:
        e.setdefault("NIMBUS_P2P", "0")              # iroh off unless a test asks for it (it talks to relay servers)
        e["NIMBUS_STATIC"] = str(app / "static")
        cmd = [str(Path(BIN).resolve())]
    elif REFERENCE:
        import oracle   # the reference side of a diff suite: the Python server or its recorded answers
        cmd = oracle.py_cmd(app / "server.py", PY)
    else:
        cmd = [PY, "server.py", "--no-browser"]
    if os.environ.get("QA_LAN"):   # tests that reach the server from another address on this machine
        cmd.append("--lan")
    p = subprocess.Popen(cmd, cwd=str(app), env=e, stdout=log, stderr=subprocess.STDOUT)
    PROCS.append(p); wait_url(f"http://127.0.0.1:{port}/api/status", 30); return p
def stop_all():
    for p in PROCS:
        try:
            p.send_signal(signal.SIGTERM); p.wait(5)
        except Exception:
            try: p.kill()
            except Exception: pass
    PROCS.clear()
