"""What each server does by itself at start-up and in the background, compared on both: data/run.json (written, then
removed on SIGTERM), Google Drive registration (NIMBUS_DRIVE_PATH), the online flag (NIMBUS_OFFLINE / a dead TMDB),
fanart and picture-cache flags in /api/status, the automatic backup, a newly copied video showing up in the library
without a manual rescan, and the background TMDB probe flipping back online.

    NIMBUS_SERVER_BIN=../target/release/nimbus-server python3 workers_test.py"""
import json, os, shutil, signal, socket, subprocess, sys, threading, time, urllib.request, urllib.error
from pathlib import Path
Q = Path(__file__).resolve().parent
W = Q / "env" / "workers"
SRV = Path(os.environ.get("NIMBUS_SERVER_DIR", str(Q.parent.parent / "server")))
BIN = os.environ.get("NIMBUS_SERVER_BIN", "")
PY = os.environ.get("QA_PY", sys.executable)
if not BIN:
    print("set NIMBUS_SERVER_BIN to the Rust server"); sys.exit(2)
if W.exists(): shutil.rmtree(W)

def free_port():
    k = socket.socket(); k.bind(("127.0.0.1", 0)); p = k.getsockname()[1]; k.close(); return p

# a tiny TCP listener that stands in for TMDB's host for the online probe
TMDB_PORT = free_port()
_tmdb_on = threading.Event(); _tmdb_on.set()
def tmdb_stub():
    srv = socket.socket(); srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", TMDB_PORT)); srv.listen(50); srv.settimeout(0.5)
    while True:
        try: c, _ = srv.accept()
        except socket.timeout: continue
        if _tmdb_on.is_set():
            try: c.sendall(b"HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
            except OSError: pass
        c.close()
threading.Thread(target=tmdb_stub, daemon=True).start()

def setup(name, cfg=None):
    d = W / name; lib = d / "library"
    (lib / "movies" / "Film (2020)").mkdir(parents=True)
    with open(lib / "movies" / "Film (2020)" / "Film (2020).mkv", "wb") as f: f.truncate(1000)
    (d / "data").mkdir(parents=True); (d / "config.json").write_text(json.dumps(cfg or {}))
    (d / "drive").mkdir()
    return d

def start(core, d, extra=None):
    p = free_port()
    env = dict(os.environ, PORT=str(p), NIMBUS_LIBRARY=str(d / "library"), NIMBUS_DATA_DIR=str(d / "data"), NIMBUS_CONFIG=str(d / "config.json"),
               TMDB_BASE="http://127.0.0.1:%d/3" % TMDB_PORT, NIMBUS_P2P="0", NIMBUS_NO_WARM="1")
    env.update(extra or {})
    cmd = [str(Path(BIN).resolve())] if core == "rs" else [PY, str(SRV / "server.py"), "--no-browser"]
    pr = subprocess.Popen(cmd, cwd=str(d), env=env, stdout=open(d / "server.log", "a"), stderr=subprocess.STDOUT)
    for _ in range(200):
        try:
            if get(p, "/api/status")[0] == 200: return pr, p
        except Exception: pass
        time.sleep(0.15)
    raise SystemExit("%s didn't start: %s" % (core, (d / "server.log").read_text()[-800:]))

def get(port, path, headers=None):
    r = urllib.request.Request("http://127.0.0.1:%d%s" % (port, path), headers=headers or {})
    try:
        with urllib.request.urlopen(r, timeout=20) as resp: return resp.status, json.loads(resp.read() or b"null")
    except urllib.error.HTTPError as e:
        try: return e.code, json.loads(e.read() or b"null")
        except Exception: return e.code, None

def stop(pr):
    pr.send_signal(signal.SIGTERM)
    try: pr.wait(10)
    except subprocess.TimeoutExpired: pr.kill(); pr.wait()

ok = bad = 0
def check(label, a, b, cond=None):
    global ok, bad
    good = a == b and (cond is None or cond(a))
    if good: ok += 1; print("  PASS", label)
    else:
        bad += 1; print("  FAIL", label); print("     python:", json.dumps(a, sort_keys=True, default=str)[:600]); print("     rust:  ", json.dumps(b, sort_keys=True, default=str)[:600])

procs = []
try:
    print("== start-up: run.json, Google Drive, status flags")
    res = {}
    for core in ("py", "rs"):
        d = setup("boot-" + core, {"fanart_client_key": "abc", "img_cache": False})
        pr, port = start(core, d, {"NIMBUS_DRIVE_PATH": str(d / "drive")})
        procs.append(pr)
        run = json.loads((d / "data" / "run.json").read_text()) if (d / "data" / "run.json").exists() else None
        cfg = json.loads((d / "config.json").read_text())
        gd = [x for x in cfg.get("library_folders") or [] if x.get("id") == "gdrive"]
        st = get(port, "/api/status")[1]
        st_funnel = get(port, "/api/status", {"Tailscale-Funnel-Request": "1"})[1]
        folders = get(port, "/api/folders")[1]
        stop(pr)
        res[core] = {
            "run.json has pid+port": bool(run) and run.get("pid") == pr.pid and run.get("port") == port,
            "run.json gone after SIGTERM": not (d / "data" / "run.json").exists(),
            "gdrive folder": [{k: x.get(k) for k in ("id", "name", "kind", "rename", "remote")} for x in gd],
            "gdrive path": [Path(x.get("path", "")).name for x in gd],
            "gdrive listed": [f.get("id") for f in (folders or {}).get("folders", []) if f.get("id") == "gdrive"],
            "fanart flag": st.get("fanart"),
            "imgProxy off when img_cache is false": st.get("imgProxy"),
            "imgProxy for a funnel visitor": st_funnel.get("imgProxy"),
            "online (TMDB host answers)": st.get("online"),
        }
    print("     values:", json.dumps(res["py"], default=str)[:500])
    for k in res["py"]: check(k, res["py"][k], res["rs"][k])

    print("== offline flag")
    for core in ("py", "rs"):
        d = setup("off-" + core)
        pr, port = start(core, d, {"NIMBUS_OFFLINE": "1"}); procs.append(pr)
        time.sleep(1.5)
        res[core] = get(port, "/api/status")[1].get("online")
        stop(pr)
    check("NIMBUS_OFFLINE=1 -> online false", res["py"], res["rs"], lambda v: v is False)

    print("== offline flag file flips back")
    for core in ("py", "rs"):
        d = setup("flag-" + core)
        flag = d / "offline.flag"; flag.write_text("x")
        pr, port = start(core, d, {"NIMBUS_OFFLINE_FLAG": str(flag)}); procs.append(pr)
        time.sleep(1.5)
        first = get(port, "/api/status")[1].get("online")
        flag.unlink()
        back = None
        for _ in range(40):                      # offline re-checks every 15 s
            time.sleep(1)
            back = get(port, "/api/status")[1].get("online")
            if back: break
        res[core] = [first, back]
        stop(pr)
    check("offline while the flag file exists, back online within ~15 s", res["py"], res["rs"], lambda v: v == [False, True])

    print("== library picks up a new video and the automatic backup")
    for core in ("py", "rs"):
        d = setup("lib-" + core)
        (d / "data" / "state.json").write_text(json.dumps({"p1": {"progress": {}}}))
        pr, port = start(core, d); procs.append(pr)
        before = sorted(t.get("title") for t in get(port, "/api/library")[1].get("titles", []))
        m = d / "library" / "movies" / "Second (2021)"; m.mkdir()
        with open(m / "Second (2021).mkv", "wb") as f: f.truncate(1000)
        after = None
        for _ in range(30):
            time.sleep(0.5)
            after = sorted(t.get("title") for t in get(port, "/api/library")[1].get("titles", []))
            if len(after) > len(before): break
        time.sleep(1.0)
        b = get(port, "/api/backups")[1]
        import re as _re   # backup names carry a timestamp: compare what's left once the digits are blanked out
        kinds = sorted(_re.sub(r"\d", "#", x.get("name", "")) for x in (b or {}).get("backups", [])) if isinstance(b, dict) else b
        res[core] = {"before": before, "after": after, "backup kinds": kinds}
        stop(pr)
    check("new video shows up without a manual rescan", [res["py"]["before"], res["py"]["after"]], [res["rs"]["before"], res["rs"]["after"]],
          lambda v: len(v[1]) == len(v[0]) + 1)
    print("     values:", json.dumps(res["py"], default=str)[:400])
    check("automatic backup at start-up", res["py"]["backup kinds"], res["rs"]["backup kinds"])
finally:
    for pr in procs:
        if pr.poll() is None: pr.kill()
print("%d passed, %d failed" % (ok, bad))
sys.exit(1 if bad else 0)
