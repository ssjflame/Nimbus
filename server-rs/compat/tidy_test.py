"""Auto-match & tidy (server.py / src/tidy.rs) against the fake TMDB. Same contract on both servers:
    python3 tidy_test.py                                                   # the Python server
    NIMBUS_SERVER_BIN=../target/release/nimbus-server python3 tidy_test.py  # the Rust port
Preview, an automatic tidy (films and loose episodes renamed, subtitles moved along, info.json linked), the review
queue for an ambiguous name, applying a choice from it, keep-as-is, undo (twice), a read-only folder (overlay only)."""
import http.client, json, os, shutil, sys, time
from pathlib import Path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import harness as H
MP, SP = 9971, 8971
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
    lib = H.ENV / "tidylib"; ro = H.ENV / "tidy_ro"
    for d in (lib, ro):
        if d.exists(): shutil.rmtree(d)
    put(lib / "movies/The.Matrix.1999.1080p.BluRay.x264-SPARKS/The.Matrix.1999.1080p.BluRay.x264-SPARKS.mkv")
    (lib / "movies/The.Matrix.1999.1080p.BluRay.x264-SPARKS/The.Matrix.1999.1080p.BluRay.x264-SPARKS.en.srt").write_text("1\n00:00:01,000 --> 00:00:02,000\nhi\n")
    put(lib / "shows/Breaking.Bad.S01E02.720p.WEB-DL.mkv")
    put(lib / "movies/Halloween.mkv")
    put(lib / "movies/Inception.2010.mkv")
    put(ro / "Interstellar.2014.mkv")
    app, env = H.make_app("tidy", MP, extra_cfg={"library_folders": [{"id": "ro", "path": str(ro), "name": "RO", "kind": "auto", "rename": False}]})
    H.start_server(app, env, SP, library=lib, extra_env={"NIMBUS_NO_WARM": "1"})
    try:
        print("== status before anything")
        s = status()
        ok("idle job, nothing to review, no undo, key present", s["job"]["status"] == "idle" and s["review"] == [] and s["canUndo"] is False and s["tmdb"] is True, s)
        ok("settings: auto rename on, high threshold", s["settings"] == {"auto_rename": True, "threshold": 0.9, "level": "high"}, s["settings"])

        print("== preview (nothing moves)")
        st, j = req("POST", "/api/tidy", {"all": True, "preview": True})
        ok("preview job started for every untidy file", st == 200 and j.get("job") and j.get("count") == 5, j)
        job = wait_job(j["job"])
        pv = {p["video"]: p for p in job.get("preview", [])}
        mx = pv.get("movies/The.Matrix.1999.1080p.BluRay.x264-SPARKS/The.Matrix.1999.1080p.BluRay.x264-SPARKS.mkv") or {}
        ok("preview: Matrix picked (603) with its target path", (mx.get("pick") or {}).get("tmdb_id") == 603 and mx.get("to") == "movies/The Matrix (1999)/The Matrix (1999).mkv", mx)
        ok("preview: parsed name", mx.get("parsed") == {"kind": "movie", "title": "The Matrix", "year": 1999, "season": None, "episode": None, "hint": "The Matrix"}, mx.get("parsed"))
        bb = pv.get("shows/Breaking.Bad.S01E02.720p.WEB-DL.mkv") or {}
        ok("preview: episode target with the episode name (trailing dots dropped)", bb.get("to") == "shows/Breaking Bad/Season 1/Breaking Bad - S01E02 - Cat's in the Bag.mkv", bb.get("to"))
        hw = pv.get("movies/Halloween.mkv") or {}
        ok("preview: Halloween without a year is not picked (three films)", hw.get("pick") is None and len(hw.get("candidates", [])) == 3, hw)
        rr = pv.get("@ro/Interstellar.2014.mkv") or {}
        ok("preview: read-only folder is link-only, no target", rr.get("linkOnly") is True and rr.get("to") is None and (rr.get("pick") or {}).get("tmdb_id") == 157336, rr)
        ok("preview moved nothing", (lib / "shows/Breaking.Bad.S01E02.720p.WEB-DL.mkv").exists())
        ok("preview leaves the review queue alone", status()["review"] == [])

        print("== tidy for real")
        st, j = req("POST", "/api/tidy", {"all": True})
        job = wait_job(j["job"])
        ok("job done: 4 applied, 1 for review, no errors", job["applied"] == 4 and job["review"] == 1 and job["errors"] == [] and job["done"] == 5, job)
        m = lib / "movies/The Matrix (1999)"
        ok("Matrix renamed into its own folder", (m / "The Matrix (1999).mkv").exists() and not (lib / "movies/The.Matrix.1999.1080p.BluRay.x264-SPARKS").exists())
        ok("subtitle moved along, language kept", (m / "The Matrix (1999).en.srt").exists())
        info = json.loads((m / "info.json").read_text())
        ok("info.json linked to TMDB", info.get("tmdb_id") == 603 and info.get("title") == "The Matrix" and info.get("year") == 1999 and "added" in info, info)
        ok("loose episode filed under its show", (lib / "shows/Breaking Bad/Season 1/Breaking Bad - S01E02 - Cat's in the Bag.mkv").exists())
        sinfo = json.loads((lib / "shows/Breaking Bad/info.json").read_text())
        ok("show info.json linked", sinfo.get("tmdb_id") == 1396 and isinstance(sinfo.get("episodes"), dict), {k: sinfo.get(k) for k in ("tmdb_id", "title")})
        ok("Inception renamed", (lib / "movies/Inception (2010)/Inception (2010).mkv").exists())
        ok("read-only folder untouched", (ro / "Interstellar.2014.mkv").exists() and not any(p.name == "info.json" for p in ro.rglob("*")))
        lb = req("GET", "/api/library")[1]
        it = next((t for t in lb["titles"] if t["id"].startswith("@ro/")), {})
        ok("read-only title linked through Nimbus's own data", it.get("tmdbId") == 157336, {k: it.get(k) for k in ("id", "title", "tmdbId")})
        s = status()
        ok("review queue: Halloween with its candidates and group", len(s["review"]) == 1 and s["review"][0]["video"] == "movies/Halloween.mkv" and s["review"][0]["name"] == "Halloween.mkv"
           and len(s["review"][0]["candidates"]) == 3 and s["review"][0]["group"] == "movie|halloween||movies", s["review"])
        ok("can undo now", s["canUndo"] is True)
        ok("library counts the question", lb.get("reviewCount") == 1 and lb.get("reviewFiles") == 1, (lb.get("reviewCount"), lb.get("reviewFiles")))
        seen = json.loads((app / "data/tidy_seen.json").read_text() if (app / "data/tidy_seen.json").exists() else "{}")
        ok("files remembered as seen", len(seen.get("seen", [])) == 5, seen)

        print("== answer the review question")
        st, j = req("POST", "/api/tidy/apply", {"items": [{"video": "movies/Halloween.mkv", "tmdb_id": 948, "kind": "movie", "title": "Halloween"}]})
        ok("apply: moved to the 1978 film", st == 200 and j["results"] == [{"video": "movies/Halloween.mkv", "ok": True, "to": "movies/Halloween (1978)/Halloween (1978).mkv"}], j)
        ok("review queue empty", status()["review"] == [])
        mem = json.loads((app / "data/match_memory.json").read_text())["matches"]
        ok("match remembered", mem.get("movie|halloween", {}).get("tmdb_id") == 948, mem)
        st, j = req("POST", "/api/tidy/apply", {"items": [{"video": "movies/Nope.mkv", "tmdb_id": 948, "kind": "movie"}]})
        ok("apply for a missing file: per-item error", st == 200 and j["results"][0]["ok"] is False and j["results"][0]["error"], j)
        st, j = req("POST", "/api/tidy/apply", {"items": [{"video": "movies/Inception (2010)/Inception (2010).mkv", "action": "keep"}]})
        kept = json.loads((app / "data/tidy_kept.json").read_text())
        ok("keep as is: remembered", st == 200 and j["results"] == [{"video": "movies/Inception (2010)/Inception (2010).mkv", "ok": True}] and kept == {"kept": ["movies/Inception (2010)/Inception (2010).mkv"]}, (j, kept))

        print("== undo")
        st, j = req("POST", "/api/tidy/undo")
        ok("undo the manual choice", st == 200 and j["ok"] and j["undone"] == 2 and j["errors"] == [], j)
        ok("Halloween is back", (lib / "movies/Halloween.mkv").exists() and not (lib / "movies/Halloween (1978)").exists())
        st, j = req("POST", "/api/tidy/undo")
        ok("undo the tidy", st == 200 and j["ok"] and j["errors"] == [], j)
        ok("Matrix back where it was, subtitle too", (lib / "movies/The.Matrix.1999.1080p.BluRay.x264-SPARKS/The.Matrix.1999.1080p.BluRay.x264-SPARKS.mkv").exists()
           and (lib / "movies/The.Matrix.1999.1080p.BluRay.x264-SPARKS/The.Matrix.1999.1080p.BluRay.x264-SPARKS.en.srt").exists() and not m.exists())
        ok("episode back loose, the show folder it made is gone", (lib / "shows/Breaking.Bad.S01E02.720p.WEB-DL.mkv").exists() and not (lib / "shows/Breaking Bad").exists())
        st, j = req("POST", "/api/tidy/undo")
        ok("nothing left to undo", st == 400 and "undo" in j.get("error", "").lower(), (st, j))
        ok("canUndo off", status()["canUndo"] is False)

        print("== odd requests")
        st, j = req("POST", "/api/tidy", {"videos": ["movies/does-not-exist.mkv"]})
        ok("nothing to do -> message, no job", st == 200 and j == {"ok": True, "job": None, "message": "Everything already looks tidy"}, j)
        st, j = req("POST", "/api/tidy", {})
        ok("empty body -> nothing to do", st == 200 and j.get("job") is None, j)
    finally:
        H.stop_all()
    print("\n%d passed, %d failed" % (PASS, FAIL))
    sys.exit(1 if FAIL else 0)

main()
