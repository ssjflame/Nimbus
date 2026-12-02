"""End-to-end "how fast does it feel" benchmark: a real headless Chromium against the Python and/or Rust server.

usage:  python3 server-rs/bench/e2e.py [python] [rust]        (default: both that are available)
env:    NIMBUS_SERVER_BIN  Rust binary (default server-rs/target/release/nimbus-server)
        E2E_FILMS          synthetic library size (default 400 films + 40 shows)
        E2E_RUNS           repeats per measurement, median reported (default 3)
        E2E_OUT            write the markdown table here as well as to stdout
        E2E_PYSERVER       use this server/ folder for the "python" run (to measure before/after)

What it measures (all wall-clock, from the browser's point of view):
  home_cold_*     first visit: time to the first real row card / first card picture, requests and KB sent over the wire
  home_*_seen     time until real content (the hero's title or a row card) is actually visible, not behind the start splash
  home_*_blank    time an empty page / skeleton was on screen (no splash, no opening animation, no real card)
  home_warm_*     a second visit in the same browser (HTTP cache + anything the app kept)
  title_open      click a card -> the title window shows its title
  play_direct     press play on an H.264 MP4 -> the <video> clock is moving
  play_convert    press play on a 10-bit HEVC MKV the browser can't play -> the <video> clock is moving
  tap_list        title window "+" (My List) -> the button shows its new state
  tap_close       Escape in the title window -> the window is gone
  nav_page        click the "Movies" link -> the first real card of that page is on screen
  back_home       browser Back from Movies to a scrolled Home -> Home's cards are back at the same scroll position
  back_scroll_ok  1 when Back put Home back where you left it (scroll within 40 px), else 0
  save_retry_ok   1 when a My List change made while /api/state fails still reaches the server once it answers again
Needs: playwright (pip) + its chromium, ffmpeg (for the two playable files and for converting).
"""
import asyncio, json, os, shutil, statistics, subprocess, sys, time, urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import bench as B   # noqa: E402  (servers, mock, synthetic library)

RUNS = int(os.environ.get("E2E_RUNS", "3"))
FILMS = int(os.environ.get("E2E_FILMS", "400"))
WORK = B.WORK / "e2e"
if os.environ.get("E2E_PYSERVER"):   # compare another copy of the Python server (e.g. a checkout of an older commit)
    B.PYSERVER = Path(os.environ["E2E_PYSERVER"])


def ffmpeg(*args):
    subprocess.run(["ffmpeg", "-v", "error", "-y", *args], check=True)


def make_media(lib):
    """Two real, short, playable films next to the synthetic ones."""
    d1 = lib / "movies" / "Direct Play Film (2011)"; d1.mkdir(parents=True, exist_ok=True)
    d2 = lib / "movies" / "Convert Me Film (2012)"; d2.mkdir(parents=True, exist_ok=True)
    src = ["-f", "lavfi", "-i", "testsrc2=size=1920x1080:rate=24:duration=60", "-f", "lavfi", "-i", "sine=f=440:duration=60"]
    cache = B.WORK / "e2e-media"   # made once, kept between runs (the HEVC encode takes a minute)
    cache.mkdir(parents=True, exist_ok=True)
    c1, c2 = cache / "direct.mp4", cache / "convert.mkv"
    if not c1.exists():
        ffmpeg(*src, "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", "-movflags", "+faststart", str(c1))
    if not c2.exists():
        ffmpeg(*src, "-c:v", "libx265", "-preset", "ultrafast", "-x265-params", "log-level=error", "-pix_fmt", "yuv420p10le", "-c:a", "aac", str(c2))
    shutil.copyfile(c1, d1 / "Direct Play Film (2011).mp4")
    shutil.copyfile(c2, d2 / "Convert Me Film (2012).mkv")


def http(port, method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request("http://127.0.0.1:%d%s" % (port, path), data=data, method=method,
                               headers={"Content-Type": "application/json"} if data else {})
    with urllib.request.urlopen(r, timeout=60) as resp:
        return json.loads(resp.read() or b"null")


def profile(port):
    out = http(port, "POST", "/api/profiles", {"action": "create", "name": "Bench"})
    for k in ("id", "profile"):
        if isinstance(out, dict) and isinstance(out.get(k), str):
            return out[k]
    if isinstance(out, dict) and isinstance(out.get("profile"), dict):
        return out["profile"]["id"]
    profs = out.get("profiles") if isinstance(out, dict) else out
    return [p for p in profs if p.get("name") == "Bench"][-1]["id"]


def title_id(port, name):
    lib = http(port, "GET", "/api/library")
    items = (lib.get("titles") or lib.get("items")) if isinstance(lib, dict) else lib
    for t in items or []:
        if name.lower() in (t.get("title") or "").lower():
            return t["id"]
    raise RuntimeError("title not in library: " + name)


INIT = """try{localStorage.setItem('ember.profile',JSON.stringify('%s'));sessionStorage.setItem('ember.intro','1')}catch(e){}"""
PROBE = """(() => { const sp = document.getElementById('bootSplash'), up = !!(sp && !sp.classList.contains('lift'));
 const seen = !up && [...document.querySelectorAll('.track .card:not(.sk), .hero-title')].some((c) => { const r = c.getBoundingClientRect();
   return r.height > 0 && r.bottom > 0 && r.top < innerHeight && getComputedStyle(c).visibility === 'visible'; });
 return {row:document.querySelectorAll('.track .card:not(.sk)').length,
  img:document.querySelectorAll('.track .card .art-img.in, .track .card img.in').length,
  seen, splash: up, intro: !!document.getElementById('intro')}; })()"""


async def watch_net(ctx, pg):
    """Requests + bytes actually transferred (CDP encodedDataLength: 0 for a cache hit, small for a 304)."""
    cdp = await ctx.new_cdp_session(pg)
    await cdp.send("Network.enable")
    st = {"n": 0, "bytes": 0}
    cdp.on("Network.requestWillBeSent", lambda e: st.__setitem__("n", st["n"] + 1))
    cdp.on("Network.loadingFinished", lambda e: st.__setitem__("bytes", st["bytes"] + int(e.get("encodedDataLength") or 0)))
    return st


async def home_load(pg, base, st, reload=False):
    t0 = time.perf_counter(); marks = {}
    if reload:
        await pg.reload()
    else:
        await pg.goto(base + "/#/")
    blank = 0.0; last = 0.0
    for _ in range(300):
        try: s = await pg.evaluate(PROBE)
        except Exception: s = {"row": 0, "img": 0, "seen": False, "splash": False, "intro": False}   # mid-navigation
        now = time.perf_counter() - t0
        # "blank": neither the start splash, the opening animation nor a real card is on screen (an empty layout / skeleton)
        if "seen" not in marks and not (s["seen"] or s["splash"] or s["intro"]): blank += now - last
        last = now
        if s["row"] and "row" not in marks: marks["row"] = now
        if s["img"] and "img" not in marks: marks["img"] = now
        if s["seen"] and "seen" not in marks: marks["seen"] = now
        if len(marks) == 3 or now > 8: break
        await pg.wait_for_timeout(20)
    await pg.wait_for_timeout(800)   # let lazy pictures in view finish so bytes are comparable
    return {"row": marks.get("row"), "img": marks.get("img"), "seen": marks.get("seen"), "blank": blank,
            "n": st["n"], "kb": st["bytes"] / 1024}


async def video_moving(pg, timeout=60):
    t0 = time.perf_counter()
    while time.perf_counter() - t0 < timeout:
        ok = await pg.evaluate("(()=>{return [...document.querySelectorAll('video')].some(v=>v.currentTime>0.2&&!v.paused)})()")
        if ok: return time.perf_counter() - t0
        await pg.wait_for_timeout(25)
    return None


async def tap(pg, click_js, cond_js, timeout=15):
    """Seconds from the click to the first animation frame where cond_js is true, timed inside the page
    (the click runs in the same promise, so render work the click triggers is counted). None on timeout."""
    return await pg.evaluate("""([c,js,ms])=>new Promise(res=>{const f=new Function('return ('+js+')');const t0=performance.now();
      try{(new Function(c))()}catch(e){return res(null)}
      try{if(f()) return res((performance.now()-t0)/1000)}catch(e){}   // changed in the click's own task: headless draws ~10 fps, so waiting for a frame would add up to 100 ms that a real screen doesn't
      const tick=()=>{let ok=false;try{ok=f()}catch(e){}; if(ok) return res((performance.now()-t0)/1000);
      if(performance.now()-t0>ms) return res(null); requestAnimationFrame(tick)}; requestAnimationFrame(tick)})""",
                             [click_js, cond_js, timeout * 1000])


async def interactions(pg, R):
    """Click-to-visible-change for the everyday taps."""
    sel = "#modalWrap.open .md-actions [data-a=list]"
    await pg.wait_for_timeout(400)
    before = await pg.evaluate("(()=>{const b=document.querySelector(%s);return b?b.innerHTML:null})()" % json.dumps(sel))
    if before is None:
        R["tap_list"].append(None)
    else:
        R["tap_list"].append(await tap(pg, "document.querySelector(%s).click()" % json.dumps(sel),
                                       "document.querySelector('.ls-pop') || document.querySelector(%s).innerHTML!==%s" % (json.dumps(sel), json.dumps(before))))
        await pg.wait_for_timeout(300)
        await pg.evaluate("(()=>{const p=document.querySelector('.ls-pop'); if(p){document.body.click(); p.remove()} else document.querySelector(%s)?.click()})()" % json.dumps(sel))
        await pg.wait_for_timeout(300)
    R["tap_close"].append(await tap(pg, "document.querySelector('#modalWrap.open .md-close').click()",
                                    "!document.querySelector('#modalWrap.visible')"))
    await pg.wait_for_timeout(500)
    await pg.evaluate("scrollTo(0, Math.min(1400, document.documentElement.scrollHeight - innerHeight))")
    await pg.wait_for_timeout(400)
    y0 = await pg.evaluate("scrollY")
    R["nav_page"].append(await tap(pg, "(document.querySelector('.links a[data-route=movies]')||{click(){location.hash='#/movies'}}).click()",
                                   "location.hash.startsWith('#/movies') && document.querySelector('#app .card:not(.sk)')"))
    await pg.wait_for_timeout(600)
    t = await tap(pg, "history.back()", "(location.hash==='#/'||location.hash===''||location.hash==='#') && document.querySelector('#app .track .card:not(.sk)')")
    R["back_home"].append(t)
    await pg.wait_for_timeout(1500)   # give any scroll restore its chance
    y1 = await pg.evaluate("scrollY")
    R["back_scroll_ok"].append(1.0 if abs(y1 - y0) < 40 else 0.0)
    await pg.wait_for_timeout(200)


async def save_retry(pg, port, pid, R):
    """A change saved while the server can't be reached must not be lost (it used to be dropped on the first failure)."""
    tid = await pg.evaluate("(LIB.find(t=>!STATE.mylist.includes(t.id))||{}).id")
    if not tid:
        R["save_retry_ok"].append(None); return
    async def fail(route): await route.abort()
    await pg.route("**/api/state?*", fail)
    await pg.evaluate("id=>toggleList(LIB.find(t=>t.id===id))", tid)
    await pg.wait_for_timeout(2500)          # first flush (1.5 s) fails
    await pg.unroute("**/api/state?*", fail)
    ok = 0.0
    for _ in range(20):                      # retried after 3 s
        await pg.wait_for_timeout(500)
        st = http(port, "GET", "/api/state?p=" + pid) or {}
        if tid in (st.get("mylist") or []):
            ok = 1.0; break
    R["save_retry_ok"].append(ok)


async def run_kind(kind, port):
    from playwright.async_api import async_playwright
    pid = profile(port)
    direct = title_id(port, "Direct Play Film"); conv = title_id(port, "Convert Me Film")
    base = "http://127.0.0.1:%d" % port
    R = {k: [] for k in ("home_cold_seen", "home_cold_blank", "home_warm_seen", "home_warm_blank", "home_cold_row", "home_cold_img", "home_cold_n", "home_cold_kb", "home_warm_row", "home_warm_img",
                         "home_warm_n", "home_warm_kb", "title_open", "tap_list", "tap_close", "nav_page", "back_home",
                         "back_scroll_ok", "save_retry_ok", "play_direct", "play_convert")}
    async with async_playwright() as p:
        b = await p.chromium.launch(args=["--autoplay-policy=no-user-gesture-required"])
        for i in range(RUNS):
            ctx = await b.new_context(viewport={"width": 1440, "height": 900})
            await ctx.add_init_script(INIT % pid)
            pg = await ctx.new_page()
            st = await watch_net(ctx, pg)
            c = await home_load(pg, base, st)
            st["n"] = 0; st["bytes"] = 0
            w = await home_load(pg, base, st, reload=True)
            for k, v in (("cold", c), ("warm", w)):
                R["home_%s_row" % k].append(v["row"]); R["home_%s_img" % k].append(v["img"])
                R["home_%s_seen" % k].append(v["seen"]); R["home_%s_blank" % k].append(v["blank"])
                R["home_%s_n" % k].append(v["n"]); R["home_%s_kb" % k].append(v["kb"])
            # title window: click the first real card
            await pg.wait_for_timeout(300)
            R["title_open"].append(await tap(pg, "[...document.querySelectorAll('.track .card:not(.sk)')].find(e=>{const r=e.getBoundingClientRect();return r.width&&r.top>=0&&r.top<innerHeight-60&&r.left>=0&&r.left<innerWidth-60}).click()",
                                             "document.querySelector('#modalWrap.open .md-title')"))
            await interactions(pg, R)
            await save_retry(pg, port, pid, R)
            # playback straight from the watch route (what the Play button opens)
            for key, tid in (("play_direct", direct), ("play_convert", conv)):
                await pg.goto(base + "/#/")
                await pg.wait_for_timeout(300)
                t0 = time.perf_counter()
                await pg.evaluate("id=>{location.hash='#/watch/'+encodeURIComponent(id)}", tid)
                t = await video_moving(pg)
                R[key].append(None if t is None else t + 0)  # measured from the hash change
                await pg.goto(base + "/#/")
            await ctx.close()
        await b.close()
    return R


def med(v):
    v = [x for x in v if x is not None]
    return statistics.median(v) if v else None


def fmt(key, v):
    if v is None: return "n/a"
    if key.endswith("_n"): return "%d" % v
    if key.endswith("_ok"): return "yes" if v >= 0.5 else "no"
    if key.endswith("_kb"): return "%.0f KB" % v
    return "%.0f ms" % (v * 1000)


def main():
    kinds = [a for a in sys.argv[1:] if a in ("python", "rust")] or ["python"] + (["rust"] if B.BIN.exists() else [])
    if WORK.exists(): shutil.rmtree(WORK)
    WORK.mkdir(parents=True)
    lib = WORK / "library"
    B.make_library(lib, FILMS, FILMS // 10)
    make_media(lib)
    B.start_mock(0)
    res = {}
    try:
        for kind in kinds:
            app = B.app_dir(kind, "e2e")
            p, _ = B.launch(kind, app, lib)
            try:
                B.settle(B.PORTS[kind], "/api/library")
                res[kind] = {k: med(v) for k, v in asyncio.run(run_kind(kind, B.PORTS[kind])).items()}
            finally:
                B.stop(p)
    finally:
        for p in list(B.PROCS): B.stop(p)
    keys = list(next(iter(res.values())).keys())
    lines = ["| measure | " + " | ".join(kinds) + " |", "|---|" + "---|" * len(kinds)]
    for k in keys:
        lines.append("| %s | %s |" % (k, " | ".join(fmt(k, res[kd][k]) for kd in kinds)))
    md = "\n".join(lines)
    print(md)
    print(json.dumps(res))
    if os.environ.get("E2E_OUT"):
        Path(os.environ["E2E_OUT"]).write_text(md + "\n")
    shutil.rmtree(WORK, ignore_errors=True)


if __name__ == "__main__":
    main()
