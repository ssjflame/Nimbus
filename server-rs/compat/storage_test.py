"""Storage (copy / move titles to cloud storage, drives and folders) on a temp library with a fake rclone.
Rust core only (NIMBUS_SERVER_BIN); the Python fallback doesn't have Storage."""
import json, os, shutil, subprocess, sys, tempfile, time, urllib.request, urllib.error
from pathlib import Path
HERE = Path(__file__).resolve().parent
SRV = Path(os.environ.get("NIMBUS_SERVER_DIR", str(HERE.parent.parent / "server")))
BIN = os.environ.get("NIMBUS_SERVER_BIN", "")
if not BIN:
    sys.exit("storage_test: set NIMBUS_SERVER_BIN (Storage is Rust-only)")
P39 = os.environ.get("QA_PY", sys.executable)
PORT = int(os.environ.get("ST_PORT", "8671"))
T = Path(tempfile.mkdtemp(prefix="st-"))
LIB, EXTRA, DRIVE, DATA, OUT, RCH = T/"library", T/"extra", T/"NimbusDrive", T/"data", T/"Films Drive", T/"rclone"
ok = bad = 0


def check(name, cond, extra=""):
    global ok, bad
    if cond:
        ok += 1; print("  PASS", name)
    else:
        bad += 1; print("  FAIL", name, str(extra)[:600])


def w(p, n=1000, ch=b"x"):
    p.parent.mkdir(parents=True, exist_ok=True); p.write_bytes(ch * n)


def build():
    for d in (LIB/"movies", LIB/"shows", EXTRA, DRIVE, DATA, OUT, RCH):
        d.mkdir(parents=True, exist_ok=True)
    w(LIB/"movies/Alpha (2010)/Alpha (2010).mkv", 50000); w(LIB/"movies/Alpha (2010)/Alpha (2010).en.srt", 50)
    w(LIB/"movies/Beta (2011)/Beta (2011).mkv", 30000, b"b")
    w(LIB/"movies/Zeta (2014)/Zeta (2014).mkv", 400000, b"z")
    for s in (1, 2):
        for e in (1, 2):
            w(LIB/f"shows/Gamma/Season {s}/Gamma S0{s}E0{e}.mkv", 1000 * s + e)
    w(LIB/"shows/Overlap/Season 1/Overlap S01E01.mkv", 2000, b"a")
    w(DRIVE/"shows/Overlap/Season 1/Overlap S01E02.mkv", 2100, b"b")
    w(EXTRA/"Delta.2015.1080p.mkv", 6000)
    cfg = {"library_folders": [{"id": "extra", "name": "Extra", "path": str(EXTRA), "kind": "auto"},
                               {"id": "gdrive", "name": "Google Drive", "path": str(DRIVE), "kind": "auto", "remote": True}],
           "drive_mount": str(DRIVE), "drive_remote": "gdrive:"}
    (T/"config.json").write_text(json.dumps(cfg))
    (RCH/"conf.json").write_text(json.dumps({"gdrive": {"type": "drive", "root": str(DRIVE), "token": "SECRET-TOKEN-123"}}))


def req(method, path, body=None, headers=None):
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request("http://127.0.0.1:%d%s" % (PORT, path), data=data, method=method,
                               headers=dict({"Content-Type": "application/json"}, **(headers or {})))
    try:
        with urllib.request.urlopen(r, timeout=60) as f:
            raw = f.read()
            return f.status, json.loads(raw or b"null")
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw or b"null")
        except ValueError:
            return e.code, {"raw": raw[:200].decode("utf-8", "replace")}


def lib():
    return {t["title"]: t for t in req("GET", "/api/library")[1]["titles"]}


def jobs(**k):
    return req("POST", "/api/storage/jobs", k)


def wait_job(jid, states=("done", "failed", "cancelled"), t=40):
    end = time.time() + t
    while time.time() < end:
        q = req("GET", "/api/storage")[1]["jobs"]
        allj = ([q["running"]] if q["running"] else []) + q["queue"] + q["history"]
        j = next((x for x in allj if x["id"] == jid), None)
        if j and j["state"] in states:
            return j
        time.sleep(0.3)
    return j


build()
env = dict(os.environ, PORT=str(PORT), NIMBUS_LIBRARY=str(LIB), NIMBUS_DATA_DIR=str(DATA), NIMBUS_CONFIG=str(T/"config.json"),
           TMDB_BASE="http://127.0.0.1:9/3", TMDB_IMG="http://127.0.0.1:9/", FAKE_RCLONE_HOME=str(RCH), NIMBUS_P2P="0", NIMBUS_TRASH_DIR=str(T/"Trash"),
           PATH=str(HERE/"fakerclone") + os.pathsep + os.environ.get("PATH", ""), HOME=str(T))
env.pop("NIMBUS_FFMPEG_DIR", None)
if BIN:
    env["NIMBUS_STATIC"] = str(SRV/"static")
cmd = [str(Path(BIN).resolve())] if BIN else [P39, str(SRV/"server.py"), "--no-browser"]


def start():
    p = subprocess.Popen(cmd, cwd=str(T if BIN else SRV), env=env, stdout=open(T/"log.txt", "a"), stderr=subprocess.STDOUT)
    for _ in range(150):
        try:
            urllib.request.urlopen("http://127.0.0.1:%d/api/status" % PORT, timeout=1).read(); break
        except Exception:
            time.sleep(0.2)
    return p


proc = start()
try:
    L = lib()
    A, B, G, D, Z = L.get("Alpha"), L.get("Beta"), L.get("Gamma"), L.get("Delta") or L.get("Delta 2015 1080p"), L.get("Zeta")
    check("fixtures scanned", all([A, B, G, D, Z]), sorted(L))

    print("== state + destinations")
    c, s = req("GET", "/api/storage")
    check("storage state", c == 200 and s["engine"]["rclone"] and "fake" in s["engine"]["version"], s)
    ids = {d["id"]: d for d in s["destinations"]}
    check("library folders are places", "lib:main" in ids and "lib:extra" in ids and ids["lib:main"]["kind"] == "library"
          and ids["lib:main"]["canKeepInLibrary"], list(ids))
    check("rclone remote detected", "rc:gdrive" in ids and ids["rc:gdrive"]["provider"] == "drive" and ids["rc:gdrive"]["target"] == "gdrive:"
          and ids["rc:gdrive"]["detected"], ids.get("rc:gdrive"))
    check("cloud mounted as a library folder -> can keep in library", ids["rc:gdrive"]["canKeepInLibrary"]
          and ids["rc:gdrive"]["libraryRoot"] == "gdrive", ids.get("rc:gdrive"))
    check("no rclone secrets reach clients", "SECRET-TOKEN" not in json.dumps(s))
    c, r = req("GET", "/api/storage", headers={"X-Forwarded-For": "203.0.113.5"})
    check("someone else (no accounts yet) is refused", c == 403, (c, r))
    c, r = req("POST", "/api/storage/plan", {"items": [{"id": A["id"]}], "dest": "lib:main"}, headers={"X-Forwarded-For": "203.0.113.5"})
    check("posts refused for someone else too", c == 403, (c, r))

    print("== adding places")
    c, r = req("POST", "/api/storage/destination", {"action": "add", "name": "Films drive", "target": str(OUT)})
    fd = next((d for d in r.get("destinations", []) if d.get("target") == str(OUT.resolve())), None) if c == 200 else None
    check("add a folder place", c == 200 and fd and fd["saved"] and fd["kind"] == "folder" and not fd["canKeepInLibrary"], (c, r))
    check("refuse system folder", req("POST", "/api/storage/destination", {"action": "add", "target": "/"})[0] == 400)
    check("refuse home folder", req("POST", "/api/storage/destination", {"action": "add", "target": str(T)})[0] == 400)
    check("refuse traversal in cloud path", req("POST", "/api/storage/destination", {"action": "add", "target": "gdrive:a/../../x"})[0] == 400)
    check("refuse unknown remote", req("POST", "/api/storage/destination", {"action": "add", "target": "nope:x"})[0] == 400)
    check("refuse missing folder", req("POST", "/api/storage/destination", {"action": "add", "target": str(T/"nothere")})[0] == 400)
    c, r = req("GET", "/api/storage/browse?id=%s&path=" % "rc:gdrive")
    check("browse cloud folders", c == 200 and isinstance(r.get("folders"), list), (c, r))
    check("browse refuses ..", req("GET", "/api/storage/browse?id=rc:gdrive&path=../..")[0] == 400)
    c, r = req("GET", "/api/storage/space?id=rc:gdrive")
    check("cloud free space", c == 200 and r.get("free") == 14 * 2 ** 30, r)
    c, r = req("GET", "/api/storage/space?id=" + fd["id"])
    check("folder free space", c == 200 and isinstance(r.get("free"), int) and r["free"] > 0, r)

    print("== plan + copy to a folder")
    c, p = req("POST", "/api/storage/plan", {"items": [{"id": A["id"]}], "dest": fd["id"], "op": "copy"})
    check("plan", c == 200 and p["files"] == 2 and p["bytes"] == 50050 and p["fits"] is True and p["titles"] == 1, p)
    c, r = jobs(action="add", items=[{"id": A["id"]}], dest=fd["id"], op="copy")
    check("job added", c == 200 and len(r["jobs"]) == 1, r)
    j = wait_job(r["jobs"][0])
    tgt = OUT/"movies/Alpha (2010)/Alpha (2010).mkv"
    check("copy done", j and j["state"] == "done" and j["bytesDone"] == 50050 and j["filesDone"] == 2, j)
    check("copied into movies/ with sidecar", tgt.is_file() and tgt.stat().st_size == 50000 and (OUT/"movies/Alpha (2010)/Alpha (2010).en.srt").is_file())
    check("copy keeps the original", (LIB/"movies/Alpha (2010)/Alpha (2010).mkv").is_file())
    check("no partial files left", not list(OUT.rglob("*.nimbus-part")))
    c, r = jobs(action="add", items=[{"id": A["id"]}], dest=fd["id"], op="copy")
    j = wait_job(r["jobs"][0])
    check("same files already there: done, nothing rewritten", j and j["state"] == "done", j)
    tgt.write_bytes(b"y" * 50000)
    # "Keep only the best copy" (on by default): an equally good copy is already there -> kept, job carries on
    c, r = jobs(action="add", items=[{"id": A["id"]}], dest=fd["id"], op="copy")
    j = wait_job(r["jobs"][0], t=60)
    check("a different copy there, best-copy on: done, the copy there is kept", j and j["state"] == "done"
          and tgt.read_bytes()[:1] == b"y" and any("kept" in x for x in (j.get("replaced") or [])), j)
    # a worse copy there (smaller, same name) -> replaced; the old one is set aside, never deleted
    tgt.write_bytes(b"z" * 100)
    c, r = jobs(action="add", items=[{"id": A["id"]}], dest=fd["id"], op="copy")
    j = wait_job(r["jobs"][0], t=60)
    aside = list(tgt.parent.glob(".nimbus-replaced/*")) + list((T/"Trash").rglob("*Alpha*")) if (T/"Trash").exists() else list(tgt.parent.glob(".nimbus-replaced/*"))
    check("a worse copy there: replaced by the better one, old copy set aside", j and j["state"] == "done"
          and tgt.stat().st_size == 50000 and (aside or any("replaced" in x for x in (j.get("replaced") or []))), (j, aside))
    # setting off: the old rule — stop, never overwrite
    c, _ = req("POST", "/api/library/bestcopy", {"on": False})
    check("best-copy setting off", c == 200)
    tgt.write_bytes(b"y" * 50000)
    c, r = jobs(action="add", items=[{"id": A["id"]}], dest=fd["id"], op="copy")
    j = wait_job(r["jobs"][0], t=60)
    check("a different file there, best-copy off: fails, never overwritten", j and j["state"] == "failed" and "overwrite" in (j.get("error") or "")
          and tgt.read_bytes()[:1] == b"y", j)
    req("POST", "/api/library/bestcopy", {"on": True})

    print("== move a season to a folder")
    c, r = jobs(action="add", items=[{"id": G["id"], "season": 1}], dest=fd["id"], op="move")
    j = wait_job(r["jobs"][0])
    check("season move done", j and j["state"] == "done" and j["files"] == 2, j)
    check("season 1 now on the drive", (OUT/"shows/Gamma/Season 1/Gamma S01E01.mkv").is_file() and (OUT/"shows/Gamma/Season 1/Gamma S01E02.mkv").is_file())
    check("originals removed, empty season folder pruned", not (LIB/"shows/Gamma/Season 1").exists())
    check("season 2 untouched", (LIB/"shows/Gamma/Season 2/Gamma S02E01.mkv").is_file())

    print("== move to cloud, kept in the library, progress follows")
    c, pr = req("POST", "/api/profiles", {"action": "create", "name": "Robin"})
    pid = (pr.get("profile") or {}).get("id") or next((x["id"] for x in (pr.get("profiles") or []) if x.get("name") == "Robin"), None)
    vid = B.get("videoPath")
    req("POST", "/api/state?p=%s" % pid, {"progress": {vid: {"t": 600, "d": 6000, "at": 1}}})
    c, p = req("POST", "/api/storage/plan", {"items": [{"id": B["id"]}], "dest": "rc:gdrive", "op": "move"})
    check("cloud plan", c == 200 and p["canKeepInLibrary"] and "Google Drive" in p["where"], p)
    c, r = jobs(action="add", items=[{"id": B["id"]}], dest="rc:gdrive", op="move", keepInLibrary=True)
    j = wait_job(r["jobs"][0], t=60)
    up = DRIVE/"movies/Beta (2011)/Beta (2011).mkv"
    check("cloud move done", j and j["state"] == "done" and j.get("keepInLibrary"), j)
    check("uploaded through rclone", up.is_file() and up.stat().st_size == 30000)
    check("original removed after the upload was checked", not (LIB/"movies/Beta (2011)").exists())
    st = req("GET", "/api/state?p=%s" % pid)[1]
    prog = st.get("progress") or {}
    newk = [k for k in prog if k.endswith("Beta (2011).mkv") and k != vid]
    check("watch progress moved to the new copy", vid not in prog and newk and prog[newk[0]]["t"] == 600, list(prog))
    L2 = lib()
    check("still in the library, now from the cloud folder", "Beta" in L2 and (L2["Beta"].get("videoPath") or vid) != vid, L2.get("Beta"))

    print("== move a merged show partly on its cloud destination")
    overlap = lib()["Overlap"]
    c, r = jobs(action="add", items=[{"id": overlap["id"]}], dest="rc:gdrive", op="move", keepInLibrary=False)
    j = wait_job(r["jobs"][0])
    cloud_season = DRIVE/"shows/Overlap/Season 1"
    check("move includes episodes from both folders", c == 200 and j["state"] == "done" and j["files"] == 2, j)
    check("already-uploaded episode stays at its original Drive path", (cloud_season/"Overlap S01E02.mkv").read_bytes() == b"b" * 2100)
    check("the remaining episode was copied and its source is recoverable", (cloud_season/"Overlap S01E01.mkv").read_bytes() == b"a" * 2000
          and (T/"Trash/Overlap S01E01.mkv").is_file()
          and not (LIB/"shows/Overlap/Season 1/Overlap S01E01.mkv").exists())

    print("== cancel and pause a slow upload")
    c, r = req("POST", "/api/storage/settings", {"bwlimit": "lots"})
    check("bad speed limit refused", c == 400, r)
    c, r = req("POST", "/api/storage/settings", {"bwlimit": "50M"})
    check("speed limit saved", c == 200 and r["settings"]["bwlimit"] == "50M", r)
    req("POST", "/api/storage/settings", {"bwlimit": "0"})
    proc.terminate(); proc.wait(10)
    env["FAKE_RCLONE_SLOW"] = "0.6"
    proc = start()
    c, r = jobs(action="add", items=[{"id": Z["id"]}], dest="rc:gdrive", op="move")
    jid = r["jobs"][0]
    j = wait_job(jid, states=("running",), t=20)
    time.sleep(1.5)
    q = req("GET", "/api/storage")[1]["jobs"]
    check("progress reported while uploading", q["running"] and q["running"]["id"] == jid and 0 < q["running"]["bytesDone"] < 400000, q["running"])
    jobs(action="pause", id=jid)
    j = wait_job(jid, states=("paused",), t=15)
    check("paused", j and j["state"] == "paused", j)
    jobs(action="resume", id=jid)
    j = wait_job(jid, states=("running",), t=15)
    time.sleep(1)
    jobs(action="cancel", id=jid)
    j = wait_job(jid, t=20)
    check("cancelled, originals untouched", j and j["state"] == "cancelled" and (LIB/"movies/Zeta (2014)/Zeta (2014).mkv").is_file()
          and "untouched" in (j.get("note") or ""), j)
    check("no half upload left", not (DRIVE/"movies/Zeta (2014)/Zeta (2014).mkv").exists())

    print("== quit during a multi-file move and reopen")
    gamma = lib()["Gamma"]
    c, r = jobs(action="add", items=[{"id": gamma["id"], "season": 2}], dest="rc:gdrive", op="move")
    interrupted = r["jobs"][0]
    original_season = LIB/"shows/Gamma/Season 2"
    end = time.time() + 25
    while time.time() < end:
        running = req("GET", "/api/storage")[1]["jobs"]["running"]
        if running and running["id"] == interrupted and running["filesDone"] == 1:
            break
        time.sleep(0.15)
    check("both originals exist after only one episode was copied",
          running and running["filesDone"] == 1 and len(list(original_season.glob("*.mkv"))) == 2, running)
    proc.terminate(); proc.wait(10)
    env["FAKE_RCLONE_SLOW"] = "0"
    proc = start()
    j = wait_job(interrupted)
    check("reopening completes the interrupted move with both episodes on Drive",
          j and j["state"] == "done" and len(list((DRIVE/"shows/Gamma/Season 2").glob("*.mkv"))) == 2, j)
    check("source episodes are recoverable in Trash", len(list((T/"Trash").glob("Gamma S02*.mkv"))) == 2)

    print("== the queue survives a restart")
    jobs(action="pauseAll")
    c, r = jobs(action="add", items=[{"id": D["id"]}], dest=fd["id"], op="copy")
    jid = r["jobs"][0]
    proc.terminate(); proc.wait(10)
    env["FAKE_RCLONE_SLOW"] = "0"
    proc = start()
    q = req("GET", "/api/storage")[1]["jobs"]
    check("queued job still there after restart", q["paused"] and any(x["id"] == jid and x["state"] == "queued" for x in q["queue"]), q)
    jobs(action="resumeAll")
    j = wait_job(jid)
    check("runs after resume", j and j["state"] == "done" and (OUT/"movies/Delta.2015.1080p.mkv").is_file(), j)

    print("== connecting cloud storage")
    c, pv = req("GET", "/api/storage/providers")
    check("providers listed", c == 200 and any(x["id"] == "drive" and x["oauth"] for x in pv["providers"]), pv)
    c, r = req("POST", "/api/storage/connect", {"action": "start", "provider": "webdav", "name": "nas",
                                                "fields": {"url": "https://nas.local/dav", "vendor": "nextcloud", "user": "me", "pass": "hunter2"}})
    check("password-based storage connects", c == 200 and r.get("done") and r.get("remote") == "nas", r)
    conf = json.loads((RCH/"conf.json").read_text())
    check("rclone config written by rclone", conf.get("nas", {}).get("type") == "webdav" and conf["nas"].get("url") == "https://nas.local/dav")
    c, s = req("GET", "/api/storage")
    check("new place shows, password never does", "hunter2" not in json.dumps(s) and any(d["target"] == "nas:Nimbus" for d in s["destinations"]), s)
    c, r = req("POST", "/api/storage/connect", {"action": "start", "provider": "webdav", "fields": {"vendor": "other"}})
    check("missing field explained", c == 400 and "Address" in (r.get("error") or ""), r)
    c, r = req("POST", "/api/storage/connect", {"action": "start", "provider": "drive", "name": "gd2"})
    check("sign-in started, provider page handed out", c == 200 and not r.get("done") and r.get("url", "").startswith("https://accounts.example.com/")
          and r.get("session"), r)
    sess = r.get("session")
    c, r2 = req("POST", "/api/storage/connect", {"action": "finish", "session": sess, "address": "http://evil.example/?code=1&state=2"})
    check("finish refuses other addresses", c == 400, r2)
    state = r["url"].split("state=")[1]
    c, st = req("GET", "/api/storage/connect?session=" + sess)
    check("sign-in waiting", c == 200 and st["state"] == "waiting", st)
    port = (RCH/"authorize.port").read_text().strip()
    c, r3 = req("POST", "/api/storage/connect", {"action": "finish", "session": sess, "address": "http://127.0.0.1:%d/?state=%s&code=abc" % (int(port) + 1, state)})
    check("finish refuses a different local port", c == 400, r3)
    c, r3 = req("POST", "/api/storage/connect", {"action": "finish", "session": sess, "address": "http://127.0.0.1:%s/?state=%s" % (port, state)})
    check("finish wants the code in the address", c == 400, r3)
    c, r3 = req("POST", "/api/storage/connect", {"action": "finish", "session": sess, "address": "http://127.0.0.1:%s/?state=%s&code=abc" % (port, state)})
    check("pasted address finishes the sign-in", c == 200 and r3.get("done") and r3.get("remote") == "gd2", r3)
    conf = json.loads((RCH/"conf.json").read_text())
    check("token handed to rclone's config", conf.get("gd2", {}).get("type") == "drive" and "tok-abc" in conf["gd2"].get("token", ""), conf.get("gd2"))
    c, st = req("GET", "/api/storage/connect?session=" + sess)
    check("session says done", c == 200 and st["state"] == "done", st)
    c, s2 = req("GET", "/api/storage")
    check("token never reaches clients", "tok-abc" not in json.dumps(s2) and any(d["target"] == "gd2:Nimbus" for d in s2["destinations"]), s2)

    print("== activity")
    c, act = req("GET", "/api/activity?kind=storage")
    evs = act.get("events") if isinstance(act, dict) else act
    check("storage events in the activity log", c == 200 and evs and any("Moved" in (e.get("detail") or "") for e in evs), act)
finally:
    proc.terminate()
    try:
        proc.wait(10)
    except Exception:
        proc.kill()
    print("\nstorage: %d passed, %d failed" % (ok, bad))
    if bad:
        print((T/"log.txt").read_text()[-3000:])
    shutil.rmtree(str(T), ignore_errors=True)
    sys.exit(1 if bad else 0)
