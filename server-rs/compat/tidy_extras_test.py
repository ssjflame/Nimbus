"""Tidy keeps bonus material together (Rust core only): Blu-ray extras — extras folders, Plex-style "-deleted"
suffixes, "making of"/featurette names — go into one "Extras" folder inside the tidy film/show folder, with their
subtitles; the scanner never lists them as titles or episodes; undo puts everything back.
    NIMBUS_SERVER_BIN=../target/release/nimbus-server python3 tidy_extras_test.py"""
import http.client, json, os, shutil, sys, time
from pathlib import Path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import harness as H
if not os.environ.get("NIMBUS_SERVER_BIN"):
    print("tidy extras are Rust only: set NIMBUS_SERVER_BIN to the Rust server"); sys.exit(2)
MP, SP = 9973, 8973
PASS = FAIL = 0
def ok(name, cond, extra=""):
    global PASS, FAIL
    if cond: PASS += 1; print("  PASS", name)
    else: FAIL += 1; print("  FAIL", name, str(extra)[:400])
def req(method, path, body=None, headers=None):
    h = http.client.HTTPConnection("127.0.0.1", SP, timeout=60)
    hd = dict(headers or {}); data = None
    if body is not None: data = json.dumps(body).encode(); hd["Content-Type"] = "application/json"
    elif method != "GET": data = b""
    h.request(method, path, body=data, headers=hd); r = h.getresponse(); b = r.read(); h.close()
    try: j = json.loads(b or b"null")
    except Exception: j = {"_raw": b[:200]}
    return r.status, j
def status(): return req("GET", "/api/tidy/status")[1]
def wait_job(jid, t=60):
    end = time.time() + t
    while time.time() < end:
        j = status().get("job") or {}
        if j.get("id") == jid and j.get("status") == "done": return j
        time.sleep(0.2)
    return status().get("job")
def put(p, data=b"x" * 2048):
    p.parent.mkdir(parents=True, exist_ok=True); p.write_bytes(data)


def main():
    H.start_mock(MP)
    lib = H.ENV / "tidyxlib"
    if lib.exists(): shutil.rmtree(lib)
    rel = lib / "movies/The.Matrix.1999.1080p.BluRay.x264-SPARKS"
    put(rel / "The.Matrix.1999.1080p.BluRay.x264-SPARKS.mkv")
    put(rel / "Featurettes/Making the Matrix.mkv")
    (rel / "Featurettes/Making the Matrix.en.srt").write_text("1\n00:00:01,000 --> 00:00:02,000\nhi\n")
    put(rel / "The.Matrix.1999-deleted.mkv")
    put(rel / "Behind The Scenes/Bullet Time.mkv")
    pack = lib / "shows/Breaking.Bad.S01.1080p.BluRay-GRP"
    put(pack / "Breaking.Bad.S01E02.1080p.BluRay-GRP.mkv")
    put(pack / "Extras/Gag Reel.mkv")
    put(pack / "Breaking.Bad.Season.1.Behind.The.Scenes.mkv")
    app, env = H.make_app("tidyx", MP)
    H.start_server(app, env, SP, library=lib, extra_env={"NIMBUS_NO_WARM": "1"})
    try:
        st, libj = req("GET", "/api/library")
        names = json.dumps(libj)
        ok("scanner: extras aren't titles or episodes", st == 200 and "Making the Matrix" not in names and "Gag Reel" not in names and "Bullet Time" not in names and "Behind.The.Scenes" not in names, names[:400])
        # the library may already be tidying itself (auto tidy at start): let that finish, then ask for the rest
        end = time.time() + 90
        while time.time() < end and (status().get("job") or {}).get("status") == "running": time.sleep(0.3)
        st, j = req("POST", "/api/tidy", {"all": True})
        ok("tidy ran (on its own or when asked)", st == 200 and ("job" in j), j)
        if j.get("job"): wait_job(j["job"], 90)
        m = lib / "movies/The Matrix (1999)"
        ok("film renamed into its folder", (m / "The Matrix (1999).mkv").exists())
        ok("featurette + its subtitle in Extras", (m / "Extras/Making the Matrix.mkv").exists() and (m / "Extras/Making the Matrix.en.srt").exists())
        ok("Plex -deleted suffix in Extras", (m / "Extras/The.Matrix.1999-deleted.mkv").exists())
        ok("Behind The Scenes folder contents in Extras", (m / "Extras/Bullet Time.mkv").exists())
        ok("old release folder gone", not rel.exists(), sorted(str(p) for p in lib.rglob("*")))
        b = lib / "shows/Breaking Bad"
        ok("episode in its season folder", any((b / "Season 1").glob("Breaking Bad - S01E02*")), sorted(str(p) for p in lib.rglob("*")))
        ok("show extras in the show's Extras", (b / "Extras/Gag Reel.mkv").exists() and (b / "Extras/Breaking.Bad.Season.1.Behind.The.Scenes.mkv").exists(), sorted(str(p) for p in lib.rglob("*")))
        st, libj = req("GET", "/api/library")
        names = json.dumps(libj)
        ok("after tidy: still no extras listed", "Gag Reel" not in names and "Making the Matrix" not in names, names[:400])
        print("== undo")
        st, j = req("POST", "/api/tidy/undo")
        ok("undo ok", st == 200, (st, j))
        ok("extras back where they were", (rel / "Featurettes/Making the Matrix.mkv").exists() and (rel / "The.Matrix.1999-deleted.mkv").exists() and (pack / "Extras/Gag Reel.mkv").exists(), sorted(str(p) for p in lib.rglob("*")))
    finally:
        H.stop_all()
    print("\n%d passed, %d failed" % (PASS, FAIL))
    sys.exit(1 if FAIL else 0)

main()
