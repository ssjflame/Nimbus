"""Rust-core test: a row's "View more" never runs dry. /api/catalog/row keeps paging past the row's own TMDB pages
(related sources: same kind/genre by popularity, votes, score, newest, then trending) with "more": true, every page
bringing new titles; and the web grid keeps loading as you scroll.

    NIMBUS_SERVER_BIN=../target/release/nimbus-server python3 endless_test.py"""
import json, os, shutil, socket, subprocess, sys, time, urllib.parse, urllib.request
from pathlib import Path
Q = Path(__file__).resolve().parent
W = Q / "env" / "endless"
BIN = os.environ.get("NIMBUS_SERVER_BIN", "")
if not BIN:
    print("set NIMBUS_SERVER_BIN to the Rust server"); sys.exit(2)
def port():
    k = socket.socket(); k.bind(("127.0.0.1", 0)); p = k.getsockname()[1]; k.close(); return p
if W.exists(): shutil.rmtree(W)
d = W / "rs"; (d / "data").mkdir(parents=True); (d / "library" / "movies").mkdir(parents=True)
(d / "config.json").write_text(json.dumps({"tmdb_api_key": "qa-key"}))
mp, p = port(), port()
procs = [subprocess.Popen([sys.executable, str(Q / "mock" / "mock.py")], env=dict(os.environ, MOCK_PORT=str(mp), MOCK_LATENCY="0", TZ="UTC", MOCK_SORT_SEED="1"),
                          cwd=str(Q / "mock"), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)]
mb = "http://127.0.0.1:%d" % mp
for _ in range(100):   # the TMDB stand-in must answer before the server's first "is TMDB reachable" check
    try: urllib.request.urlopen(mb + "/3/configuration?api_key=x", timeout=2).read(); break
    except Exception: time.sleep(0.1)
env = dict(os.environ, PORT=str(p), NIMBUS_DATA_DIR=str(d / "data"), NIMBUS_CONFIG=str(d / "config.json"), NIMBUS_LIBRARY=str(d / "library"),
           NIMBUS_STATIC=str(Q.parent.parent / "server" / "static"), NIMBUS_P2P="0", TZ="UTC", NIMBUS_NO_WARM="1",
           TMDB_BASE=mb + "/3", TMDB_IMG=mb + "/t/p/", FANART_BASE=mb + "/fanart/v3")
procs.append(subprocess.Popen([str(Path(BIN).resolve())], cwd=str(d), env=env, stdout=open(d / "server.log", "w"), stderr=subprocess.STDOUT))
def get(path):
    with urllib.request.urlopen("http://127.0.0.1:%d%s" % (p, path), timeout=30) as r: return json.loads(r.read())
for _ in range(150):
    try: get("/api/status"); break
    except Exception: time.sleep(0.1)
for _ in range(60):     # until the server has seen TMDB online
    try:
        if not get("/api/catalog/row?key=popular-movie&page=1").get("offline"): break
    except Exception: pass
    time.sleep(0.5)
ok = bad = 0
def check(label, cond, got=None):
    global ok, bad
    if cond: ok += 1; print("  PASS", label)
    else: bad += 1; print("  FAIL", label, json.dumps(got)[:300])
try:
    for key in ("hidden-gems", "genre-tv-18", "popular-movie", "trending-all"):
        seen, grew, ends = set(), 0, None
        for pg in range(1, 21):
            j = get("/api/catalog/row?key=%s&page=%d" % (key, pg))
            ids = [x["id"] for x in j.get("results", [])]
            new = set(ids) - seen
            if new: grew += 1
            seen |= set(ids)
            if not ids or (pg >= j.get("total_pages", 1) and not j.get("more")):
                ends = (pg, j); break
            if len(ids) != len(set(ids)): check(f"{key} page {pg} has no repeats within it", False, ids)
        check(f"{key}: 20 consecutive pages, none ends the row", ends is None, ends)
        check(f"{key}: every page brings new titles ({grew}/20)", grew == 20, grew)
    j = get("/api/catalog/row?key=top10-movie&page=2")
    check("numbered Top 10 rows stay finite (no 'more')", not j.get("more"), j)
    # the web grid keeps loading as you scroll
    from playwright.sync_api import sync_playwright
    req = urllib.request.Request("http://127.0.0.1:%d/api/profiles" % p, data=json.dumps({"action": "create", "name": "Endless"}).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    prof = json.loads(urllib.request.urlopen(req, timeout=20).read())
    pid = None
    for src in (prof, get("/api/profiles")):
        for x in (src.get("profiles") or []) if isinstance(src, dict) else []:
            if isinstance(x, dict) and x.get("name") == "Endless": pid = x.get("id")
        if not pid and isinstance(src, dict) and isinstance(src.get("id"), str): pid = src["id"]
        if pid: break
    print("profile:", pid)
    # For You sections on Android ask /api/recs again with everything shown in `exclude`: it never runs dry
    for row in ("for-you", "trending", "popular"):
        shown, fresh_pages = [], 0
        for i in range(20):
            ex = ",".join(shown[-400:])   # like the Android app: the last 400 ids, plus how many it shows
            q = "/api/recs?p=%s&row=%s&count=30&n=%d" % (urllib.parse.quote(str(pid)), row, len(shown)) + ("&exclude=" + urllib.parse.quote(ex) if ex else "")
            try:
                j = get(q)
            except Exception as e:
                j = {"items": [], "error": str(e)}
            ids = [x.get("id") for x in (j.get("items") or []) if isinstance(x, dict)]
            new = [x for x in ids if x and x not in shown]
            if new: fresh_pages += 1
            elif i < 3: print("  recs", row, "ask", i, "->", json.dumps(j)[:300])
            shown += new
        check(f"recs {row}: 20 asks in a row, each brings new titles ({fresh_pages}/20)", fresh_pages == 20, fresh_pages)
    with sync_playwright() as pw:
        b = pw.chromium.launch()
        ctx = b.new_context(viewport={"width": 1280, "height": 900})
        ctx.add_init_script("try{localStorage.setItem('ember.profile',JSON.stringify('%s'));sessionStorage.setItem('ember.intro','1')}catch(e){}" % pid)
        ctx.route("**/*", lambda r: r.continue_() if r.request.url.startswith(("http://127.0.0.1", "data:", "blob:")) else r.abort())
        pg = ctx.new_page()
        pg.goto("http://127.0.0.1:%d/#/browse?row=hidden-gems" % p)
        try:
            pg.wait_for_selector(".page-body .grid > *", timeout=40000)
        except Exception:
            pg.screenshot(path=str(W / "web_fail.png")); print("PAGE:", pg.evaluate("location.hash + ' | ' + document.body.innerText.slice(0, 400)")); raise
        counts = []
        for _ in range(14):
            pg.mouse.wheel(0, 20000); pg.wait_for_timeout(700)
            counts.append(pg.locator(".page-body .grid > *").count())
        ended = pg.locator(".inf-end").count()
        check(f"web grid keeps loading while scrolling ({counts[0]} -> {counts[-1]} tiles)", counts[-1] > 100 and counts[-1] > counts[0], counts)
        check("web grid never shows the end", ended == 0, ended)
        b.close()
finally:
    for pr in procs: pr.terminate()
print(f"endless: {ok} passed, {bad} failed")
sys.exit(1 if bad else 0)
