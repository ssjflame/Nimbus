"""Library folders (POST /api/folders in server.py / src/admin.rs): add, refuse duplicates and nesting, update, rescan,
remove (files never touched), and a folder tidy job on add. Same contract on both servers:
    python3 folders_test.py                                                   # the Python server
    NIMBUS_SERVER_BIN=../target/release/nimbus-server python3 folders_test.py  # the Rust port"""
import http.client, json, os, shutil, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import harness as H
MP, SP = 9973, 8973
PASS = FAIL = 0
def ok(name, cond, extra=""):
    global PASS, FAIL
    if cond: PASS += 1; print("  PASS", name)
    else: FAIL += 1; print("  FAIL", name, str(extra)[:400])
def req(method, path, body=None):
    h = http.client.HTTPConnection("127.0.0.1", SP, timeout=60)
    hd = {}; data = None
    if body is not None: data = json.dumps(body).encode(); hd["Content-Type"] = "application/json"
    elif method != "GET": data = b""
    h.request(method, path, body=data, headers=hd); r = h.getresponse(); b = r.read(); h.close()
    try: j = json.loads(b or b"null")
    except Exception: j = {"_raw": b[:200]}
    return r.status, j
def F(body): return req("POST", "/api/folders", body)
def ids(rows): return [f["id"] for f in rows]

def main():
    H.start_mock(MP)
    lib = H.ENV / "folderslib"; ext = H.ENV / "folders_ext"
    for d in (lib, ext):
        if d.exists(): shutil.rmtree(d)
    (lib / "movies").mkdir(parents=True); (lib / "shows").mkdir(parents=True)
    (ext / "movies/Some.Film.2010").mkdir(parents=True)
    (ext / "movies/Some.Film.2010/Some.Film.2010.mkv").write_bytes(b"x" * 2048)
    (ext / "inner").mkdir()
    app, env = H.make_app("folders", MP)
    H.start_server(app, env, SP, library=lib, extra_env={"NIMBUS_NO_WARM": "1"})
    try:
        st, j = req("GET", "/api/folders")
        ok("GET lists only the main library", st == 200 and ids(j if isinstance(j, list) else j.get("folders", j)) == ["main"], j)
        st, j = F({"action": "add", "path": ""})
        ok("add without a path refused", st == 400 and j.get("error") == "Pick a folder first", (st, j))
        st, j = F({"action": "add", "path": str(ext / "nope")})
        ok("add a missing folder refused", st == 400 and j.get("error") == "That folder doesn't exist", (st, j))
        st, j = F({"action": "add", "path": str(ext), "name": "My Films!!", "kind": "movies"})
        ok("add: ok, slug id, folder listed", st == 200 and j.get("ok") and j.get("id") == "my-films" and "my-films" in ids(j["folders"]), j)
        row = next((f for f in j.get("folders", []) if f["id"] == "my-films"), {})
        ok("row: name, kind, rename off, not main", row.get("name") == "My Films!!" and row.get("kind") == "movies" and row.get("rename") is False and row.get("main") is False, row)
        ok("add answer carries job (a TMDB key is set: a folder tidy starts)", "job" in j and j["job"], j.get("job"))
        cfg = json.loads((app / "config.json").read_text())
        ok("saved in config.json", [f["id"] for f in cfg.get("library_folders", [])] == ["my-films"] and cfg["library_folders"][0]["path"] == str(ext), cfg.get("library_folders"))
        st, j = F({"action": "add", "path": str(ext)})
        ok("same folder twice refused", st == 400 and "already in" in j.get("error", ""), (st, j))
        st, j = F({"action": "add", "path": str(ext / "inner")})
        ok("folder inside another refused", st == 400 and "already inside" in j.get("error", ""), (st, j))
        lb = req("GET", "/api/library")[1]
        ok("its film shows up in the library", any(t["id"].startswith("@my-films/") for t in lb.get("titles", [])), [t["id"] for t in lb.get("titles", [])])
        st, j = F({"action": "update", "id": "my-films", "name": "Films", "rename": 1})
        row = next((f for f in j.get("folders", []) if f["id"] == "my-films"), {})
        ok("update name + rename", st == 200 and row.get("name") == "Films" and row.get("rename") is True, (st, row))
        st, j = F({"action": "update", "id": "main", "rename": False})
        ok("main: rename switch saved as auto_rename", st == 200 and json.loads((app / "config.json").read_text()).get("auto_rename") is False, (st, j))
        st, j = F({"action": "rescan", "id": "my-films"})
        ok("rescan answers ok + folders", st == 200 and j.get("ok") and "job" in j and "my-films" in ids(j["folders"]), j)
        st, j = F({"action": "remove", "id": "main"})
        ok("main can't be removed", st == 400 and j.get("error") == "The main library can't be removed", (st, j))
        st, j = F({"action": "remove", "id": "zzz"})
        ok("unknown folder", st == 400 and j.get("error") == "Unknown folder", (st, j))
        st, j = F({"action": "frob", "id": "my-films"})
        ok("unknown action", st == 400 and j.get("error") == "Unknown action", (st, j))
        time.sleep(1.5)   # let the folder tidy job finish before the folder goes away
        st, j = F({"action": "remove", "id": "my-films"})
        ok("remove: only forgotten", st == 200 and ids(j["folders"]) == ["main"] and any(ext.rglob("*.mkv")), j)
    finally:
        H.stop_all()
    print("\n%d passed, %d failed" % (PASS, FAIL))
    sys.exit(1 if FAIL else 0)

main()
