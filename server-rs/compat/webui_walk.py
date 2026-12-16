"""Walk the real web app in headless Chromium against the Python server and the Rust server, and compare what broke.

    python3 webui_walk.py            # python, and rust when NIMBUS_SERVER_BIN (or target/release/nimbus-server) exists

For each server it opens every page, the settings groups, a title window, plays a film the browser can play and one the
server has to convert, changes quality, opens the subtitle menu, toggles My List, saves a setting, makes and cancels a
request. Everything the browser complains about is collected:
  page errors (uncaught exceptions, unhandled rejections), console.error lines, requests answered 4xx/5xx, requests
  that never got an answer.
Fails when: any page error, any 5xx, a playback that never starts, or the Rust server shows a problem the Python
server doesn't (same request, different class of answer). Needs: playwright + chromium, ffmpeg.
"""
import asyncio, json, os, re, shutil, sys, urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "bench"))
import bench as B   # noqa: E402
import e2e as E     # noqa: E402

WORK = B.WORK / "walk"
ROUTES = ["#/", "#/movies", "#/shows", "#/new", "#/mylist", "#/ratings", "#/downloads", "#/requests",
          "#/search?q=direct", "#/search?q=inception", "#/search?q=zzzzqqq", "#/manage", "#/manage?tab=settings",
          "#/settings", "#/browse?row=popular-movie", "#/person/31"]
# answers that are fine on either server (asked on purpose, or the mock TMDB doesn't know the thing)
OK_4XX = [r"/api/catalog/.*", r" /img", r"/api/thumb.*", r"/api/trailer.*", r"/api/epthumb.*", r"/favicon.*", r" /t/p/", r" /embed/",
          r"POST /api/limits/open",    # 404 = "no profile PINs here" (no accounts yet): pinlock.js reads it that way
          r"GET /api/mediainfo",       # the synthetic library's files are random bytes
          r"GET /api/comments",        # Rust-only (comments.rs): the Python fallback answers 404 and the app hides comments
          r"GET /api/storage",         # Rust core only: the Python fallback answers 404 and the card says "needs the Rust core"
          r"GET /api/previews",        # Rust core only (previews.rs): the Python fallback answers 404, the bar shows just the time
          r"POST /api/cast/",          # Rust core only (cast.rs)
          r"GET /api/live"]            # Rust core only (livetv.rs): the Live tab stays hidden on the Python fallback


def norm(url):
    u = re.sub(r"^https?://[^/]+", "", url)
    u = re.sub(r"([?&](t|v|_|ts|at|cb|sid|session|token|p|id|path|src|u|url|q|start|seq)=)[^&]*", r"\1*", u)
    u = re.sub(r"/[0-9a-f]{8,}(?=[/?.]|$)", "/*", u)
    u = re.sub(r"\d{3,}", "#", u)
    return u[:160]


async def js(pg, code, arg=None):
    try:
        return await pg.evaluate(code, arg)
    except Exception as e:   # navigation in the middle of an evaluate: not a finding
        return {"__err": str(e)[:200]}


async def click_all(pg, selector, pause=250, limit=40):
    n = await js(pg, "s=>document.querySelectorAll(s).length", selector) or 0
    if not isinstance(n, int): return 0
    for i in range(min(n, limit)):
        await js(pg, "([s,i])=>{const e=document.querySelectorAll(s)[i]; if(e&&e.offsetParent!==null) e.click()}", [selector, i])
        await pg.wait_for_timeout(pause)
    return n


SEEK_MS_JS = """(frac)=>new Promise(res=>{const vs=()=>[...document.querySelectorAll('#player video')];
  const v=vs().find(x=>!x.paused)||vs()[0];if(!v||!isFinite(v.duration)||v.duration<4)return res(null);
  const to=Math.max(0.5,Math.min(v.duration-2,v.duration*frac));const t0=performance.now();v.currentTime=to;v.play().catch(()=>{});
  const tick=()=>{if(vs().some(x=>!x.paused&&x.readyState>=3&&x.currentTime>to+0.15&&x.currentTime<to+20))return res(performance.now()-t0);
  if(performance.now()-t0>30000)return res(null);setTimeout(tick,10)};tick()})"""


async def play(pg, base, tid, notes, label, seeks=None):
    await pg.goto(base + "/#/"); await pg.wait_for_timeout(400)
    await js(pg, "id=>{location.hash='#/watch/'+encodeURIComponent(id)}", tid)
    t = await E.video_moving(pg, 90)
    if t is None:
        err = await js(pg, """(()=>{const p=document.querySelector('#player'), e=p&&p.querySelector('.pl-error');
            return JSON.stringify({hash:location.hash, open:!!(p&&p.classList.contains('open')), error:e&&getComputedStyle(e).display!=='none'?e.innerText.trim().slice(0,160):'',
              videos:[...document.querySelectorAll('video')].map(v=>[v.currentTime,v.paused,v.readyState,v.error&&v.error.message])})})()""")
        notes.append("PLAY %s never started %s" % (label, err))
        return
    # quality: open the menu, try every choice, the picture must keep moving
    for q in ("480p", "saver", "auto", "max"):
        await js(pg, "document.querySelector('#player .pl-qbadge')?.click()"); await pg.wait_for_timeout(300)
        had = await js(pg, "q=>{const b=document.querySelector('#player [data-q=\"'+q+'\"]'); if(b){b.click(); return true} return false}", q)
        await pg.wait_for_timeout(2500)
        if had is True:
            moving = await E.video_moving(pg, 45)
            if moving is None:
                notes.append("QUALITY %s -> %s: picture stopped" % (label, q))
        await js(pg, "document.body.click()")
    # subtitles menu and its sub-pages
    await js(pg, "document.querySelector('#player [data-a=subs]')?.click()"); await pg.wait_for_timeout(400)
    for sel in ("#player .pl-menu [data-style]", "#player .pl-menu [data-back]", "#player .pl-menu [data-tech]", "#player .pl-menu [data-back]"):
        await js(pg, "s=>document.querySelector(s)?.click()", sel); await pg.wait_for_timeout(400)
    await js(pg, "document.querySelector('#player [data-a=speed]')?.click()"); await pg.wait_for_timeout(200)
    # seek forward and back; it has to play on. Timed (click to picture moving again) so a seek that becomes much
    # slower on one server than the other fails the suite (a 3x regression was once reported from a bench run).
    for to in (0.6, 0.2, 0.75):
        ms = await js(pg, SEEK_MS_JS, to)
        if os.environ.get("WALK_DEBUG"): print("seek", label, to, ms)
        if seeks is not None and isinstance(ms, (int, float)):
            seeks.setdefault(label, []).append(ms)
    await pg.wait_for_timeout(1500)
    if await E.video_moving(pg, 45) is None:
        notes.append("SEEK %s: picture stopped after seeking" % label)
    await pg.wait_for_timeout(2500)   # let a progress save go out
    await js(pg, "document.querySelector('#player [data-a=close]')?.click()"); await pg.wait_for_timeout(600)


async def walk(kind, port):
    from playwright.async_api import async_playwright
    pid = E.profile(port)
    # an owner account, like a real install: Settings then shows People, devices, sharing, PINs, hand-off, limits
    E.http(port, "POST", "/api/auth/setup", {"name": "Walker", "password": "correct horse battery", "serverName": "Walk"})
    direct = E.title_id(port, "Direct Play Film"); conv = E.title_id(port, "Convert Me Film")
    base = "http://127.0.0.1:%d" % port
    bad, errs, notes, seeks = {}, [], [], {}
    where = {"at": "start"}

    def on_response(r):
        if r.status >= 400:
            key = "%s %s -> %dxx" % (r.request.method, norm(r.url), r.status // 100)
            bad.setdefault(key, {"status": r.status, "at": where["at"], "url": r.url[:200]})

    def on_failed(rq):
        f = (rq.failure or "")
        if "ERR_ABORTED" in f or "ERR_FAILED" in f and "127.0.0.1" not in rq.url or "/media/" in rq.url or "/api/stream" in rq.url or "/hls/" in rq.url: return
        bad.setdefault("%s %s -> failed" % (rq.method, norm(rq.url)), {"status": 0, "at": where["at"], "url": rq.url[:200], "why": f})

    async with async_playwright() as p:
        b = await p.chromium.launch(args=["--autoplay-policy=no-user-gesture-required"])
        ctx = await b.new_context(viewport={"width": 1440, "height": 900})
        await ctx.add_init_script(E.INIT % pid)
        # nothing outside this machine (YouTube's trailer player throws its own errors when half-blocked on a CI runner)
        async def local_only(route):
            if re.match(r"https?://(127\.0\.0\.1|localhost)[:/]", route.request.url) or route.request.url.startswith(("data:", "blob:")):
                await route.continue_()
            else:
                await route.abort()
        await ctx.route("**/*", local_only)
        pg = await ctx.new_page()
        pg.on("response", on_response); pg.on("requestfailed", on_failed)
        pg.on("pageerror", lambda e: errs.append("PAGEERROR @%s: %s" % (where["at"], str(e)[:300])))
        pg.on("console", lambda m: m.type == "error" and "Failed to load resource" not in m.text and errs.append("console.error @%s: %s" % (where["at"], m.text[:300])))
        await pg.add_init_script("addEventListener('unhandledrejection',e=>console.error('UNHANDLED '+((e.reason&&(e.reason.stack||e.reason.message))||e.reason)))")
        for r in ROUTES:
            where["at"] = r
            await pg.goto(base + "/" + r); await pg.wait_for_timeout(1200)
            await js(pg, "scrollTo(0, document.documentElement.scrollHeight)"); await pg.wait_for_timeout(500)
        # every settings group, every disclosure in it
        where["at"] = "settings groups"
        await pg.goto(base + "/#/settings"); await pg.wait_for_timeout(1500)
        n = await js(pg, "document.querySelectorAll('.set-chips button').length") or 0
        for i in range(n if isinstance(n, int) else 0):
            await js(pg, "i=>document.querySelectorAll('.set-chips button')[i]?.click()", i); await pg.wait_for_timeout(500)
            await js(pg, "document.querySelectorAll('#app details:not([open]) > summary').forEach(s=>{try{s.click()}catch(e){}})")
            await pg.wait_for_timeout(700)
        # settings search
        await js(pg, "(()=>{const i=document.querySelector('.set-search input'); if(i){i.value='quality'; i.dispatchEvent(new Event('input',{bubbles:true}))}})()")
        await pg.wait_for_timeout(500)
        # save a setting: flip every plain checkbox in Playback and flip it back (settings saves round-trip)
        where["at"] = "settings save"
        await js(pg, """(()=>{const i=document.querySelector('.set-search input'); if(i){i.value=''; i.dispatchEvent(new Event('input',{bubbles:true}))}
            const sels=[...document.querySelectorAll('#app select')].filter(s=>s.offsetParent!==null&&s.options.length>1).slice(0,12);
            sels.forEach(s=>{const o=s.selectedIndex; s.selectedIndex=(o+1)%s.options.length; s.dispatchEvent(new Event('change',{bubbles:true}));
              setTimeout(()=>{s.selectedIndex=o; s.dispatchEvent(new Event('change',{bubbles:true}))},900)})})()""")
        await pg.wait_for_timeout(2500)
        # library manager tabs
        where["at"] = "manage"
        await pg.goto(base + "/#/manage"); await pg.wait_for_timeout(1200)
        await click_all(pg, "#app .tabs button, #app [data-tab]", 500, 12)
        # a title window: actions and tabs
        where["at"] = "title window"
        await pg.goto(base + "/#/"); await pg.wait_for_timeout(1500)
        await js(pg, "id=>openModal(BYID.get(id))", direct); await pg.wait_for_timeout(1200)
        await js(pg, "document.querySelector('#modalWrap.open .md-actions [data-a=list]')?.click()"); await pg.wait_for_timeout(600)
        await js(pg, "(()=>{const p=document.querySelector('.ls-pop'); if(p){document.body.click()}})()")
        await click_all(pg, "#modalWrap.open .md-tabs button, #modalWrap.open [data-mtab]", 500, 8)
        await js(pg, "document.querySelector('#modalWrap.open .md-close')?.click()"); await pg.wait_for_timeout(400)
        # a show's window (episodes list)
        where["at"] = "show window"
        await js(pg, "(()=>{const t=LIB.find(t=>t.type==='show'); if(t) openModal(t)})()"); await pg.wait_for_timeout(1500)
        await js(pg, "document.querySelector('#modalWrap.open .md-close')?.click()"); await pg.wait_for_timeout(400)
        # something that isn't in the library: open it from search, request it, cancel the request
        where["at"] = "request"
        await pg.goto(base + "/#/search?q=inception"); await pg.wait_for_timeout(2000)
        await js(pg, "(()=>{const c=[...document.querySelectorAll('#app .card')].find(c=>!c.classList.contains('sk')&&/inception/i.test(c.textContent||c.getAttribute('aria-label')||'')); (c||document.querySelector('#app .card:not(.sk)'))?.click()})()")
        await pg.wait_for_timeout(1800)
        await js(pg, "(()=>{const b=[...document.querySelectorAll('#modalWrap.open button')].find(b=>/^\\s*request/i.test(b.textContent)); b&&b.click()})()")
        await pg.wait_for_timeout(1500)
        await js(pg, "(()=>{const b=[...document.querySelectorAll('.rq-send button, .rq-dialog button, dialog button')].find(b=>/send|request/i.test(b.textContent)); b&&b.click()})()")
        await pg.wait_for_timeout(1200)
        await pg.goto(base + "/#/requests"); await pg.wait_for_timeout(1500)
        await js(pg, "(()=>{const b=[...document.querySelectorAll('#app button')].find(b=>/cancel/i.test(b.textContent)); b&&b.click()})()"); await pg.wait_for_timeout(600)
        await js(pg, "(()=>{const b=[...document.querySelectorAll('#app button, dialog button')].find(b=>/cancel (request|everywhere)|yes/i.test(b.textContent)); b&&b.click()})()"); await pg.wait_for_timeout(1200)
        # playback
        where["at"] = "play direct"
        await play(pg, base, direct, notes, "direct", seeks)
        where["at"] = "play convert"
        await play(pg, base, conv, notes, "convert", seeks)
        where["at"] = "end"
        await pg.goto(base + "/#/"); await pg.wait_for_timeout(2500)   # continue watching row after playing
        await ctx.close(); await b.close()
    return {"bad": bad, "errs": errs, "notes": notes, "seeks": seeks}


def allowed(key):
    return any(re.search(p, key) for p in OK_4XX) and ("-> 4xx" in key or "-> failed" in key)


def main():
    kinds = [a for a in sys.argv[1:] if a in ("python", "rust")] or ["python"] + (["rust"] if B.BIN.exists() else [])
    if WORK.exists(): shutil.rmtree(WORK)
    WORK.mkdir(parents=True)
    lib = WORK / "library"
    B.make_library(lib, 40, 6)
    E.make_media(lib)
    B.start_mock(0)
    res = {}
    try:
        for kind in kinds:
            app = B.app_dir(kind, "walk")
            p, _ = B.launch(kind, app, lib)
            try:
                B.settle(B.PORTS[kind], "/api/library")
                res[kind] = asyncio.run(walk(kind, B.PORTS[kind]))
            finally:
                B.stop(p)
    finally:
        for p in list(B.PROCS): B.stop(p)
    fails = []
    for kind, r in res.items():
        print("\n===== %s =====" % kind)
        for k, v in sorted(r["bad"].items()):
            print("  %-9s %s   (at %s; %s)" % ("ok-4xx" if allowed(k) else "BAD", k, v["at"], v.get("status")))
        for e in r["errs"]: print("  " + e)
        for n in r["notes"]: print("  " + n)
        for e in r["errs"]:
            if e.startswith("PAGEERROR") or "UNHANDLED" in e: fails.append("%s: %s" % (kind, e))
        for k in r["bad"]:
            if "-> 5xx" in k: fails.append("%s: %s" % (kind, k))
        for n in r["notes"]: fails.append("%s: %s" % (kind, n))
    if "python" in res and "rust" in res:
        only_rs = sorted(set(res["rust"]["bad"]) - set(res["python"]["bad"]))
        only_py = sorted(set(res["python"]["bad"]) - set(res["rust"]["bad"]))
        print("\n===== differences =====")
        for k in only_rs: print("  only on rust:   " + k + "   " + json.dumps(res["rust"]["bad"][k]))
        for k in only_py: print("  only on python: " + k + "   " + json.dumps(res["python"]["bad"][k]))
        fails += ["rust only: " + k for k in only_rs if not allowed(k)]
        fails += ["python only: " + k for k in only_py if not allowed(k)]
    if "python" in res and "rust" in res:
        # seek latency: Rust may not be much slower than Python (median of 3 seeks per kind of playback)
        import statistics
        print("\n===== seek ms (median) =====")
        for lab in ("direct", "convert"):
            py, rs = res["python"].get("seeks", {}).get(lab), res["rust"].get("seeks", {}).get(lab)
            if not py or not rs: continue
            mp, mr = statistics.median(py), statistics.median(rs)
            print("  %-8s python %6.0f   rust %6.0f" % (lab, mp, mr))
            # direct play is cheap and steady, so it is held tight; a converted seek waits on the encoder, so only a
            # gross gap counts there
            k, extra = (2.0, 1500) if lab == "direct" else (3.0, 5000)
            if mr > max(k * mp, mp + extra):
                fails.append("seek %s: rust %.0f ms vs python %.0f ms (more than %.0fx and %.1f s slower)" % (lab, mr, mp, k, extra / 1000))
    for kind, r in res.items():
        if len(res) == 1: fails += ["%s: %s" % (kind, k) for k in r["bad"] if not allowed(k) and "-> 5xx" not in k]
    if os.environ.get("WALK_OUT"): Path(os.environ["WALK_OUT"]).write_text(json.dumps(res, indent=1))
    shutil.rmtree(WORK, ignore_errors=True)
    print("\n%d problem(s)" % len(fails))
    for f in fails: print("FAIL " + f)
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
