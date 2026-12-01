"""Bulk delete (plan, confirm, Trash / permanent, links, pruning, refusals) on a temp library. The Python server's
own test; runs against whichever server NIMBUS_SERVER_BIN names (unset = the Python server)."""
import json, os, shutil, subprocess, sys, tempfile, time, urllib.request, urllib.error
from pathlib import Path
SRV = Path(os.environ.get("NIMBUS_SERVER_DIR", str(Path(__file__).resolve().parent.parent.parent / "server")))
BIN = os.environ.get("NIMBUS_SERVER_BIN", "")
P39 = os.environ.get("QA_PY", sys.executable)
PORT = int(os.environ.get("LD_PORT", "8641"))
T = Path(tempfile.mkdtemp(prefix="ld-"))
LIB, EXTRA, DRIVE, DATA, TRASH, OUT = T/"library", T/"extra", T/"NimbusDrive", T/"data", T/"trash", T/"outside"
ok = bad = 0
def check(name, cond, extra=""):
    global ok, bad
    if cond: ok += 1; print("  PASS", name)
    else: bad += 1; print("  FAIL", name, extra)
def w(p, n=1000):
    p.parent.mkdir(parents=True, exist_ok=True); p.write_bytes(b"x" * n)
def build():
    for d in (LIB/"movies", LIB/"shows", EXTRA, DRIVE, DATA, TRASH, OUT): d.mkdir(parents=True, exist_ok=True)
    w(LIB/"movies/Alpha (2010)/Alpha (2010).mkv", 5000); w(LIB/"movies/Alpha (2010)/Alpha (2010).en.srt", 50); w(LIB/"movies/Alpha (2010)/poster.jpg", 70)
    w(LIB/"movies/Alpha (2010)/info.json", 2); (LIB/"movies/Alpha (2010)/info.json").write_text("{}")
    w(LIB/"movies/Beta (2011)/Beta (2011).mkv", 3000)
    w(LIB/"movies/Loose.Film.2012.mkv", 4000); w(LIB/"movies/Loose.Film.2012.en.srt", 40); w(LIB/"movies/Loose.Film.2012.json", 2); (LIB/"movies/Loose.Film.2012.json").write_text("{}")
    w(LIB/"movies/Loose.Film.2012.Part2.mkv", 4100)          # another video, must survive
    for s in (1, 2):
        for e in (1, 2, 3):
            w(LIB/f"shows/Gamma/Season {s}/Gamma S0{s}E0{e}.mkv", 1000 * s + e); w(LIB/f"shows/Gamma/Season {s}/Gamma S0{s}E0{e}.en.srt", 10)
    w(LIB/"shows/Gamma/poster.jpg", 30)
    w(EXTRA/"Delta.2015.1080p.mkv", 6000); w(EXTRA/"Delta.2015.1080p.srt", 60)
    w(DRIVE/"movies/Epsilon (2016)/Epsilon (2016).mkv", 7000)
    w(OUT/"secret.mkv", 9000); w(OUT/"Linked Film (2001)/Linked Film (2001).mkv", 8000)
    os.symlink(OUT/"Linked Film (2001)", LIB/"movies/Linked Film (2001)")
    os.symlink(OUT/"secret.mkv", LIB/"movies/Alpha (2010)/extra-link.mkv")
    cfg = {"library_folders": [{"id": "extra", "name": "Extra", "path": str(EXTRA), "kind": "auto"},
                               {"id": "gdrive", "name": "Google Drive", "path": str(DRIVE), "kind": "auto", "remote": True}]}
    (T/"config.json").write_text(json.dumps(cfg))
def req(method, path, body=None, headers=None):
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(f"http://127.0.0.1:{PORT}{path}", data=data, method=method, headers=dict({"Content-Type": "application/json"}, **(headers or {})))
    try:
        with urllib.request.urlopen(r, timeout=30) as f: return f.status, json.loads(f.read() or b"null")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"null")
def lib():
    return {t["title"]: t for t in req("GET", "/api/library")[1]["titles"]}
def plan(items, **k): return req("POST", "/api/library/delete", dict({"items": items}, **k))
def run(items, p, confirm=None, **k):
    return req("POST", "/api/library/delete", dict({"items": items, "dryRun": False, "confirm": confirm or p["phrase"], "token": p["token"]}, **k))
build()
env = dict(os.environ, PORT=str(PORT), NIMBUS_LIBRARY=str(LIB), NIMBUS_DATA_DIR=str(DATA), NIMBUS_CONFIG=str(T/"config.json"), NIMBUS_TRASH_DIR=str(TRASH),
           TMDB_BASE="http://127.0.0.1:9/3", TMDB_IMG="http://127.0.0.1:9/")
env["NIMBUS_P2P"] = "0"
if BIN: env["NIMBUS_STATIC"] = str(SRV/"static")
cmd = [str(Path(BIN).resolve())] if BIN else [P39, str(SRV/"server.py"), "--no-browser"]
proc = subprocess.Popen(cmd, cwd=str(T if BIN else SRV), env=env, stdout=open(T/"log.txt", "w"), stderr=subprocess.STDOUT)
try:
    for _ in range(100):
        try: urllib.request.urlopen(f"http://127.0.0.1:{PORT}/api/status", timeout=1).read(); break
        except Exception: time.sleep(0.2)
    L = lib()
    print("== titles:", sorted(L))
    if not L: print((T/"log.txt").read_text()[-1500:]); print(req("GET","/api/library")[1])
    A, B, G, D, E, LO, LK = L["Alpha"], L["Beta"], L["Gamma"], L.get("Delta") or L.get("Delta 2015 1080p"), L["Epsilon"], L.get("Loose Film"), L.get("Linked Film")
    check("fixtures scanned", all([A, B, G, D, E, LO, LK]), str(sorted(L)))
    print("== sizes")
    c, s = req("GET", "/api/library/sizes")
    check("sizes ok", c == 200 and s["sizes"][B["id"]]["bytes"] == 3000 and s["sizes"][E["id"]]["remote"] is True, str(s)[:300])
    check("show sizes per episode", len(s["sizes"][G["id"]]["files"]) == 6 and s["sizes"][G["id"]]["bytes"] == 1001+1002+1003+2001+2002+2003)
    print("== dry-run plans")
    c, p = plan([{"id": A["id"]}])
    check("dry run default; movie folder plan", c == 200 and p["totals"]["titles"] == 1 and p["phrase"] == "I am sure" and p["scope"] == "server", str(p)[:400])
    check("folder counted with sidecars + link", p["items"][0]["files"] == 5 and p["items"][0]["locations"][0]["mode"] == "trash" and not p["items"][0]["locations"][0]["remote"], str(p["items"][0]))
    check("nothing deleted by dry run", (LIB/"movies/Alpha (2010)/Alpha (2010).mkv").exists())
    check("no internal fields leak", "_entries" not in p["items"][0])
    c, p = plan([{"id": E["id"]}])
    check("remote root -> permanent + count phrase", c == 200 and p["items"][0]["locations"][0]["mode"] == "delete" and p["items"][0]["locations"][0]["remote"] and p["phrase"] == "delete 1 title" and p["totals"]["permanent"]["files"] == 1, str(p)[:400])
    c, p = plan([{"id": G["id"], "season": 2}])
    check("season plan", c == 200 and p["items"][0]["what"] == "season" and p["items"][0]["label"] == "Season 2" and p["items"][0]["files"] == 6 and p["totals"]["episodes"] == 3 and p["totals"]["titles"] == 0, str(p)[:400])
    ep = [e for e in G["episodes"] if e["key"] == "S01E02"][0]
    c, p = plan([{"id": G["id"], "episode": ep["videoPath"]}])
    check("episode plan", c == 200 and p["items"][0]["what"] == "episodes" and p["items"][0]["files"] == 2 and "S01E02" in p["items"][0]["label"], str(p)[:300])
    c, p = plan([{"id": G["id"], "season": 1}, {"id": G["id"], "season": 2}])
    check("all seasons -> whole title", c == 200 and p["items"][0]["what"] == "title" and p["totals"]["titles"] == 1, str(p)[:300])
    seven = [{"id": x["id"]} for x in (A, B, G, D, E, LO, LK)]
    c, p = plan(seven)
    check("7 titles phrase carries count", c == 200 and p["phrase"] == "delete 7 titles", p.get("phrase"))
    print("== refusals")
    for bad_id in ("../outside/secret.mkv", "movies/../../outside", "/etc/passwd", "@nope/x", "movies"):
        c, r = plan([{"id": bad_id}])
        check(f"traversal/unknown id refused: {bad_id}", c == 400, str((c, r)))
    c, r = plan([{"id": G["id"], "episode": "../outside/secret.mkv"}]); check("episode path outside refused", c == 400, str(r))
    c, r = plan([]); check("empty selection refused", c == 400)
    c, r = plan([{"id": A["id"]}], scope="device"); check("scope device is not the server's job", c == 400 and "device" in r["error"], str(r))
    c, r = plan([{"id": A["id"]}], scope="weird"); check("unknown scope refused", c == 400)
    c, r = req("POST", "/api/library/delete", {"items": [{"id": A["id"]}]}, headers={"Tailscale-Funnel-Request": "1"}); check("non-host refused (403)", c == 403, str(c))
    c, r = req("GET", "/api/library/sizes", headers={"Tailscale-Funnel-Request": "1"}); check("sizes non-host refused", c == 403)
    c, p = plan([{"id": B["id"]}])
    c2, r = run([{"id": B["id"]}], p, confirm="yes"); check("wrong phrase refused", c2 == 400 and (LIB/"movies/Beta (2011)").exists(), str(r))
    c2, r = run([{"id": B["id"]}], dict(p, token="0" * 32)); check("stale token -> 409 with fresh plan", c2 == 409 and r.get("changed") and r["plan"]["token"] == p["token"] and (LIB/"movies/Beta (2011)").exists(), str(r)[:200])
    print("== execute")
    c2, r = run([{"id": B["id"]}], p, confirm="  i AM   sure ")
    check("movie folder trashed (phrase case/space-insensitive)", c2 == 200 and r["ok"] and not (LIB/"movies/Beta (2011)").exists() and (TRASH/"Beta (2011)/Beta (2011).mkv").exists() and r["freed"] == 3000 and r["trashed"] == 1, str(r))
    check("movies/ folder kept", (LIB/"movies").is_dir())
    c, p = plan([{"id": A["id"]}]); c2, r = run([{"id": A["id"]}], p)
    check("folder with link inside trashed; link target untouched", r["ok"] and not (LIB/"movies/Alpha (2010)").exists() and (OUT/"secret.mkv").exists(), str(r))
    c, p = plan([{"id": LK["id"]}]); c2, r = run([{"id": LK["id"]}], p)
    check("linked title folder: only the link removed", c2 == 200 and not os.path.lexists(LIB/"movies/Linked Film (2001)") and (OUT/"Linked Film (2001)/Linked Film (2001).mkv").exists(), str(r))
    c, p = plan([{"id": LO["id"]}])
    check("loose film plan = video + sidecars only", p["items"][0]["files"] == 3, str(p["items"][0]))
    c2, r = run([{"id": LO["id"]}], p)
    check("loose film gone, neighbour video stays", not (LIB/"movies/Loose.Film.2012.mkv").exists() and not (LIB/"movies/Loose.Film.2012.en.srt").exists() and (LIB/"movies/Loose.Film.2012.Part2.mkv").exists(), str(r))
    w(TRASH/"Delta.2015.1080p.mkv", 1)     # name collision in the trash
    c, p = plan([{"id": D["id"]}]); c2, r = run([{"id": D["id"]}], p)
    check("extra-folder loose file trashed with a collision-safe name", r["ok"] and not (EXTRA/"Delta.2015.1080p.mkv").exists() and EXTRA.is_dir() and len([x for x in TRASH.iterdir() if x.name.startswith("Delta.2015.1080p") and x.suffix == ".mkv"]) == 2, str(r) + str(list(TRASH.iterdir())))
    c, p = plan([{"id": E["id"]}]); c2, r = run([{"id": E["id"]}], p)
    check("remote title deleted for good (not in trash)", r["ok"] and r["removed"] == 1 and not (DRIVE/"movies/Epsilon (2016)").exists() and not (TRASH/"Epsilon (2016)").exists() and (DRIVE/"movies").is_dir(), str(r))
    c, p = plan([{"id": G["id"], "season": 2}]); c2, r = run([{"id": G["id"], "season": 2}], p)
    check("season deleted, empty season folder pruned, rest kept", r["ok"] and not (LIB/"shows/Gamma/Season 2").exists() and (LIB/"shows/Gamma/Season 1/Gamma S01E01.mkv").exists() and (LIB/"shows/Gamma/poster.jpg").exists(), str(r))
    L = lib(); G = L["Gamma"]
    check("library reflects it", len(G["episodes"]) == 3 and "Beta" not in L and "Epsilon" not in L, str(sorted(L)))
    print("== partial failure")
    ep = G["episodes"]
    trash_keep = T/"trash_keep"; os.rename(TRASH, trash_keep); TRASH.write_text("not a folder")
    items = [{"id": G["id"], "episodes": [ep[0]["videoPath"], ep[1]["videoPath"]]}]
    c, p = plan(items); c2, r = run(items, p)
    check("failures reported per file, files left in place", c2 == 200 and not r["ok"] and len(r["failed"]) == 4 and r["failed"][0]["error"] and (LIB/"shows/Gamma/Season 1"/ep[0]["file"]).exists() and not r["deleted"], str(r))
    TRASH.unlink(); os.rename(trash_keep, TRASH)
    c, p = plan(items); c2, r = run(items, p)
    check("retry after fixing works", r["ok"] and not (LIB/"shows/Gamma/Season 1"/ep[0]["file"]).exists() and (LIB/"shows/Gamma/Season 1"/ep[2]["file"]).exists(), str(r))
    check("state/history untouched endpoint alive", req("GET", "/api/status")[0] == 200)
    log = (T/"log.txt").read_text()
    check("no tracebacks in server log", "Traceback" not in log, log[-800:])
finally:
    proc.terminate()
    shutil.rmtree(T, ignore_errors=True)
print(f"\n{ok} passed, {bad} failed")
sys.exit(1 if bad else 0)
