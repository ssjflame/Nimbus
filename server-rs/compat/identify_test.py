"""Fix match (src/tidy.rs, POST /api/identify, Rust core only) against the fake TMDB:
    NIMBUS_SERVER_BIN=../target/release/nimbus-server python3 identify_test.py
A film relinked to another film (files stay put), a "film" that is really a series refiled as season 1, a folder of a
series' season whose names don't say the season refiled into that season, the wrong old answer forgotten, undo, and a
read-only folder refusing to turn a film into a series."""
import http.client, json, os, shutil, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import harness as H
MP, SP = 9973, 8973
PASS = FAIL = 0
def ok(name, cond, extra=""):
    global PASS, FAIL
    if cond: PASS += 1; print("  PASS", name)
    else: FAIL += 1; print("  FAIL", name, str(extra)[:500])
def req(method, path, body=None):
    h = http.client.HTTPConnection("127.0.0.1", SP, timeout=60)
    hd = {}; data = None
    if body is not None: data = json.dumps(body).encode(); hd["Content-Type"] = "application/json"
    elif method != "GET": data = b""
    h.request(method, path, body=data, headers=hd); r = h.getresponse(); b = r.read(); h.close()
    try: j = json.loads(b or b"null")
    except Exception: j = {"_raw": b[:200]}
    return r.status, j
def put(p):
    p.parent.mkdir(parents=True, exist_ok=True); p.write_bytes(b"x" * 2048)
def titles(): return req("GET", "/api/library")[1]["titles"]
def find(pred): return next((t for t in titles() if pred(t)), None)

def main():
    H.start_mock(MP)
    lib = H.ENV / "identlib"; ro = H.ENV / "ident_ro"
    for d in (lib, ro):
        if d.exists(): shutil.rmtree(d)
    put(lib / "movies/Inception (2010)/Inception (2010).mkv")
    put(lib / "movies/The Office (2005)/The Office (2005).mkv")
    put(lib / "shows/BB Season 2/bb 201.mkv")
    put(lib / "shows/BB Season 2/bb 202.mkv")
    put(ro / "Spirited Away (2001).mkv")
    app, env = H.make_app("identify", MP, extra_cfg={"library_folders": [{"id": "ro", "path": str(ro), "name": "RO", "kind": "auto", "rename": False}]})
    H.start_server(app, env, SP, library=lib, extra_env={"NIMBUS_NO_WARM": "1"})
    try:
        print("== same kind: relink only")
        inc = find(lambda t: t["id"].startswith("movies/Inception"))
        st, j = req("POST", "/api/identify", {"id": inc["id"], "tmdb_id": 603, "kind": "movie", "title": "The Matrix"})
        ok("relinked", st == 200 and j.get("ok") and j.get("moved") == 0, (st, j))
        ok("file stayed put", (lib / "movies/Inception (2010)/Inception (2010).mkv").exists())
        info = json.loads((lib / "movies/Inception (2010)/info.json").read_text())
        ok("info.json now The Matrix", info.get("tmdb_id") == 603, info)

        print("== a 'film' that is really a series")
        # an earlier wrong answer Nimbus learnt for files named like this (planted now, so no tidy acts on it first)
        mf = app / "data/match_memory.json"
        mem0 = json.loads(mf.read_text())["matches"] if mf.exists() else {}
        mem0["movie|office|2005"] = {"tmdb_id": 27205, "kind": "movie", "title": "Inception", "at": 1}
        mf.parent.mkdir(parents=True, exist_ok=True); mf.write_text(json.dumps({"matches": mem0}))
        off = find(lambda t: t["id"].startswith("movies/The Office"))
        st, j = req("POST", "/api/identify", {"id": off["id"], "tmdb_id": 2316, "kind": "show", "title": "The Office", "season": 1})
        ok("refiled", st == 200 and j.get("ok") and j.get("moved") == 1 and j.get("canUndo"), (st, j))
        eps = list((lib / "shows").rglob("*S01E01*.mkv"))
        ok("now a season 1 episode under shows/", len(eps) == 1 and "Season 1" in str(eps[0]), [str(p) for p in (lib / "shows").rglob("*.mkv")])
        ok("film folder gone", not (lib / "movies/The Office (2005)/The Office (2005).mkv").exists())
        ok("library shows it as a series", find(lambda t: t["type"] == "show" and t.get("tmdbId") == 2316) is not None)
        mem = json.loads((app / "data/match_memory.json").read_text())["matches"]
        ok("old wrong answer forgotten, new one remembered", "movie|office|2005" not in mem and any(v.get("tmdb_id") == 2316 for v in mem.values()), mem)

        print("== a season folder whose names don't say the season")
        bb = find(lambda t: t["id"].startswith("shows/BB"))
        ok("seen as a show first", bb is not None and bb["type"] == "show", bb)
        st, j = req("POST", "/api/identify", {"id": bb["id"], "tmdb_id": 1396, "kind": "show", "title": "Breaking Bad", "season": 2})
        ok("refiled both", st == 200 and j.get("moved") == 2, (st, j))
        names = sorted(p.name for p in (lib / "shows").rglob("*.mkv") if "Season 2" in str(p))
        ok("S02E01 and S02E02", len(names) == 2 and "S02E01" in names[0] and "S02E02" in names[1], names)

        print("== undo")
        st, j = req("POST", "/api/tidy/undo")
        ok("undo the last fix", st == 200 and j.get("ok"), j)
        ok("season files back", (lib / "shows/BB Season 2/bb 201.mkv").exists() and (lib / "shows/BB Season 2/bb 202.mkv").exists())

        print("== read-only folder / bad requests")
        sp = find(lambda t: t["id"].startswith("@ro/"))
        st, j = req("POST", "/api/identify", {"id": sp["id"], "tmdb_id": 1396, "kind": "show"})
        ok("can't turn a film into a series where files never move", st == 400 and "never move files" in j.get("error", ""), (st, j))
        ok("file untouched", (ro / "Spirited Away (2001).mkv").exists())
        st, j = req("POST", "/api/identify", {"id": sp["id"], "tmdb_id": 129, "kind": "movie"})
        ok("…but relinking it to another film works", st == 200 and j.get("ok"), (st, j))
        st, j = req("POST", "/api/identify", {"id": "movies/Nope", "tmdb_id": 603, "kind": "movie"})
        ok("unknown title", st == 400 and "Unknown" in j.get("error", ""), (st, j))
        st, j = req("POST", "/api/identify", {"id": sp["id"], "kind": "movie"})
        ok("nothing picked", st == 400, (st, j))
    finally:
        H.stop_all()
    print("\n%d passed, %d failed" % (PASS, FAIL))
    sys.exit(1 if FAIL else 0)

main()
