"""Black-bar scan over HTTP (the Python server's own it_bars.py, with the clips generated here). Needs ffmpeg + ffprobe.
    python3 bars_test.py                                                       # the Python server
    NIMBUS_SERVER_BIN=../target/release/nimbus-server python3 bars_test.py     # the Rust port
The scan only starts 90 s after the last "playing" heartbeat, so this takes about two minutes."""
import json, os, shutil, socket, subprocess, sys, time, urllib.request, urllib.parse, urllib.error
from pathlib import Path
Q = Path(__file__).resolve().parent
W = Q / "env" / "bars"
BIN = os.environ.get("NIMBUS_SERVER_BIN", "")
SRV = Path(os.environ.get("NIMBUS_SERVER_DIR", str(Q.parent.parent / "server")))
def server_cmd():
    return [str(Path(BIN).resolve())] if BIN else [os.environ.get("QA_PY", sys.executable), str(SRV / "server.py"), "--no-browser"]
_k = socket.socket(); _k.bind(("127.0.0.1", 0)); PORT = _k.getsockname()[1]; _k.close()
if W.exists(): shutil.rmtree(W)
film = W / "library" / "movies" / "Lb (2024)"; film.mkdir(parents=True); (W / "data").mkdir(); (W / "config.json").write_text("{}")
# a 10-bit letterboxed film (960x400 picture inside 960x540) and a full-frame one, both longer than two minutes
subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=960x400:r=24:d=130", "-vf", "pad=960:540:0:70:black",
                "-c:v", "libx265", "-preset", "ultrafast", "-x265-params", "log-level=error", "-pix_fmt", "yuv420p10le", str(film / "Lb.2024.mkv")], check=True)
full = W / "library" / "movies" / "Full (2023)"; full.mkdir(parents=True)
subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=960x540:r=24:d=130", "-c:v", "libx264", "-preset", "ultrafast", str(full / "Full.2023.mkv")], check=True)
env = dict(os.environ, PORT=str(PORT), NIMBUS_LIBRARY=str(W / "library"), NIMBUS_DATA_DIR=str(W / "data"), NIMBUS_CONFIG=str(W / "config.json"),
           TMDB_BASE="http://127.0.0.1:1/3", NIMBUS_P2P="0")
p = subprocess.Popen(server_cmd(), cwd=str(W), env=env, stdout=open(W / "server.log", "w"), stderr=subprocess.STDOUT)
ok = fail = 0
def check(n, c, info=""):
    global ok, fail
    if c: ok += 1; print("  PASS", n)
    else: fail += 1; print("  FAIL", n, info)
def get(path, data=None):
    req = urllib.request.Request("http://127.0.0.1:%d%s" % (PORT, path), data=data, method="POST" if data is not None else "GET")
    try:
        return json.loads(urllib.request.urlopen(req, timeout=10).read())
    except urllib.error.HTTPError as e:
        return {"_status": e.code}
try:
    for _ in range(100):
        try: get("/api/status"); break
        except Exception: time.sleep(0.2)
    vid = urllib.parse.quote("movies/Lb (2024)/Lb.2024.mkv")
    vid2 = urllib.parse.quote("movies/Full (2023)/Full.2023.mkv")
    for _ in range(60):          # the library scan runs in the background right after start-up
        if get("/api/bars?video=" + vid).get("_status") != 404: break
        time.sleep(0.5)
    check("unknown video 404", get("/api/bars?video=movies/nope.mkv").get("_status") == 404)
    check("traversal 404", get("/api/bars?video=" + urllib.parse.quote("../../etc/passwd")).get("_status") == 404)
    check("heartbeat", get("/api/bars/playing", b"").get("ok") is True)     # heartbeat first: the scan must wait
    j = get("/api/bars?video=" + vid)
    check("first call unknown+queued", j.get("known") is False and j.get("crop") is None and j["status"].get("queued") is True, j)
    time.sleep(6)
    j = get("/api/bars?video=" + vid)
    check("waits while playing", j.get("known") is False and "waiting" in j["status"].get("state", ""), j)
    t0 = time.time()
    while time.time() - t0 < 200:
        j = get("/api/bars?video=" + vid)
        if j.get("known"): break
        time.sleep(3)
    check("scanned after idle", j.get("known") is True and j.get("crop") == "960x400+0+70", j)
    print("   scanned after %.0f s" % (time.time() - t0))
    j2 = get("/api/bars?video=" + vid2)
    t0 = time.time()
    while time.time() - t0 < 120 and not j2.get("known"):
        time.sleep(3); j2 = get("/api/bars?video=" + vid2)
    check("full frame -> known, crop null", j2.get("known") is True and j2.get("crop") is None, j2)
    check("cache file", "960x400+0+70" in (W / "data" / "bars.json").read_text())
finally:
    p.terminate()
    try: p.wait(5)
    except Exception: p.kill()
print("\n%d passed, %d failed" % (ok, fail)); sys.exit(1 if fail else 0)
