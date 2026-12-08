"""Rust-core test: season pills switch the episode list, for a show TMDB files as one giant season that an
episode group splits ("Dawnloop": one 66-episode season, group seasons 25/25/16) and for a normal show.

    NIMBUS_SERVER_BIN=../target/release/nimbus-server python3 seasons_test.py"""
import json, os, shutil, socket, subprocess, sys, time, urllib.request
from pathlib import Path
Q = Path(__file__).resolve().parent
W = Q / "env" / "seasons"
BIN = os.environ.get("NIMBUS_SERVER_BIN", "")
if not BIN:
    print("set NIMBUS_SERVER_BIN to the Rust server"); sys.exit(2)
def port():
    k = socket.socket(); k.bind(("127.0.0.1", 0)); p = k.getsockname()[1]; k.close(); return p
if W.exists(): shutil.rmtree(W)
d = W / "rs"; (d / "data").mkdir(parents=True)
lib = d / "library"
(lib / "shows" / "Dawnloop").mkdir(parents=True)
for k in range(1, 31):   # absolute numbering, like most fansub releases
    (lib / "shows" / "Dawnloop" / ("Dawnloop - %02d.mkv" % k)).write_bytes(b"\0" * 64)
for s, n in ((1, 3), (2, 5)):
    (lib / "shows" / "Breaking Bad" / ("Season %d" % s)).mkdir(parents=True)
    for e in range(1, n + 1):
        (lib / "shows" / "Breaking Bad" / ("Season %d" % s) / ("Breaking Bad S%02dE%02d.mkv" % (s, e))).write_bytes(b"\0" * 64)
(lib / "movies").mkdir()
(d / "config.json").write_text(json.dumps({"tmdb_api_key": "qa-key"}))
mp, p = port(), port()
procs = [subprocess.Popen([sys.executable, str(Q / "mock" / "mock.py")], env=dict(os.environ, MOCK_PORT=str(mp), MOCK_LATENCY="0", TZ="UTC"),
                          cwd=str(Q / "mock"), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)]
mb = "http://127.0.0.1:%d" % mp
for _ in range(100):
    try: urllib.request.urlopen(mb + "/3/configuration?api_key=x", timeout=2).read(); break
    except Exception: time.sleep(0.1)
env = dict(os.environ, PORT=str(p), NIMBUS_DATA_DIR=str(d / "data"), NIMBUS_CONFIG=str(d / "config.json"), NIMBUS_LIBRARY=str(lib),
           NIMBUS_STATIC=str(Q.parent.parent / "server" / "static"), NIMBUS_P2P="0", TZ="UTC", NIMBUS_NO_WARM="1",
           TMDB_BASE=mb + "/3", TMDB_IMG=mb + "/t/p/", FANART_BASE=mb + "/fanart/v3")
procs.append(subprocess.Popen([str(Path(BIN).resolve())], cwd=str(d), env=env, stdout=open(d / "server.log", "w"), stderr=subprocess.STDOUT))
def get(path):
    with urllib.request.urlopen("http://127.0.0.1:%d%s" % (p, path), timeout=30) as r: return json.loads(r.read())
for _ in range(150):
    try: get("/api/status"); break
    except Exception: time.sleep(0.1)
ok = bad = 0
def check(label, cond, got=None):
    global ok, bad
    if cond: ok += 1; print("  PASS", label)
    else: bad += 1; print("  FAIL", label, json.dumps(got)[:400])
def title(name):
    for t in get("/api/library").get("titles", []):
        if t.get("title") == name: return t
def wait(fn, secs=40):
    end = time.time() + secs
    while time.time() < end:
        try:
            v = fn()
            if v: return v
        except Exception: pass
        time.sleep(0.5)
try:
    dl = wait(lambda: (lambda t: t if t and t.get("tmdbId") else None)(title("Dawnloop")))
    check("Dawnloop matched to TMDB 88001", dl and int(dl["tmdbId"]) == 88001, dl and {k: dl.get(k) for k in ("title", "tmdbId")})
    det = get("/api/catalog/details?type=tv&id=88001")
    ts = [(x.get("season"), x.get("episodes")) for x in det.get("tmdbSeasons") or []]
    check("details: the group's 3 seasons (25/25/16)", ts == [(1, 25), (2, 25), (3, 16)], ts)
    for s, n, first in ((1, 25, "Loop Ep 1"), (2, 25, "Loop Ep 26"), (3, 16, "Loop Ep 51")):
        j = get("/api/catalog/season?id=88001&s=%d" % s)
        eps = j.get("episodes") or []
        check(f"catalog season {s}: {n} episodes from '{first}', numbered from 1", len(eps) == n and eps and eps[0].get("title") == first and eps[0].get("episode") == 1,
              [(e.get("episode"), e.get("title")) for e in eps[:3]] or j)
    split = wait(lambda: (lambda t: t if t and {e["season"] for e in t["episodes"]} == {1, 2} else None)(title("Dawnloop")))
    eps = (split or title("Dawnloop") or {}).get("episodes", [])
    by = {s: sorted(e["episode"] for e in eps if e["season"] == s) for s in {e["season"] for e in eps}}
    check("library: absolute 01-30 split into S1 1-25 + S2 1-5", by == {1: list(range(1, 26)), 2: list(range(1, 6))}, {k: v[:3] + ["..."] + v[-2:] for k, v in by.items()})
    bb = wait(lambda: (lambda t: t if t and t.get("tmdbId") else None)(title("Breaking Bad")))
    check("Breaking Bad matched", bool(bb), bb and bb.get("tmdbId"))

    from playwright.sync_api import sync_playwright
    req = urllib.request.Request("http://127.0.0.1:%d/api/profiles" % p, data=json.dumps({"action": "create", "name": "Seasons"}).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    prof = json.loads(urllib.request.urlopen(req, timeout=20).read())
    pid = None
    for src in (prof, get("/api/profiles")):
        for x in (src.get("profiles") or []) if isinstance(src, dict) else []:
            if isinstance(x, dict) and x.get("name") == "Seasons": pid = x.get("id")
        if not pid and isinstance(src, dict) and isinstance(src.get("id"), str): pid = src["id"]
        if pid: break
    with sync_playwright() as pw:
        b = pw.chromium.launch()
        ctx = b.new_context(viewport={"width": 1280, "height": 900})
        ctx.add_init_script("try{localStorage.setItem('ember.profile',JSON.stringify('%s'));sessionStorage.setItem('ember.intro','1')}catch(e){}" % pid)
        ctx.route("**/*", lambda r: r.continue_() if r.request.url.startswith(("http://127.0.0.1", "data:", "blob:")) else r.abort())
        pg = ctx.new_page()
        pg.goto("http://127.0.0.1:%d/" % p)
        for _ in range(160):   # (a polled loop: wait_for_function's string form trips the page's CSP)
            if pg.evaluate("() => typeof LIB !== 'undefined' && LIB.some(t => t.title === 'Dawnloop') && LIB.some(t => t.title === 'Breaking Bad')"): break
            pg.wait_for_timeout(250)

        def rows():
            return pg.evaluate("""[...document.querySelectorAll('#mdEpisodes .ep-list .episode')].map(r => ({
                n: r.querySelector('.ep-num')?.textContent.trim(), t: r.querySelector('.ep-top span')?.textContent.trim(), miss: r.classList.contains('unavailable') || r.classList.contains('missing')}))""")
        def pick(name, expect, label):
            pg.locator("#mdEpisodes .sp-pill", has_text=name).first.click()
            got = None
            for _ in range(40):
                pg.wait_for_timeout(250)
                got = rows()
                if expect(got): break
            check(label, expect(got), {"line": pg.locator("#mdEpisodes .md-season-line b").first.text_content(), "rows": got[:4], "count": len(got)})
            return got

        def open_show(name):
            pg.evaluate("n => openModal(LIB.find(t => t.title === n))", name)
            pg.wait_for_selector("#mdEpisodes .sp-pill", timeout=30000)
            pg.wait_for_timeout(800)
        open_show("Dawnloop")
        pills = pg.locator("#mdEpisodes .sp-pill").all_text_contents()
        check("Dawnloop shows 3 season pills", len(pills) == 3, pills)
        pick("Season 2", lambda r: len(r) >= 25 and r[0]["n"] == "1" and r[0]["t"] == "Loop Ep 26", "Dawnloop Season 2: list switches to Loop Ep 26..")
        pick("Season 3", lambda r: len(r) == 16 and r[0]["t"] == "Loop Ep 51" and all(x["miss"] for x in r), "Dawnloop Season 3: 16 'Not downloaded' rows from Loop Ep 51")
        pick("Season 1", lambda r: len(r) == 25 and r[0]["t"] == "Loop Ep 1", "Dawnloop Season 1: back to Loop Ep 1..25")
        pg.keyboard.press("Escape"); pg.wait_for_timeout(500)
        open_show("Breaking Bad")
        pick("Season 2", lambda r: len(r) >= 5 and r[0]["t"] == "Seven Thirty-Seven", "Breaking Bad Season 2: Seven Thirty-Seven first")
        pick("Season 1", lambda r: len(r) >= 3 and r[0]["t"] == "Pilot", "Breaking Bad Season 1: Pilot first")
        if bad: pg.screenshot(path=str(W / "web_fail.png"))
        b.close()
finally:
    for pr in procs: pr.terminate()
    if bad: print((d / "server.log").read_text()[-3000:])
print(f"seasons: {ok} passed, {bad} failed")
sys.exit(1 if bad else 0)
