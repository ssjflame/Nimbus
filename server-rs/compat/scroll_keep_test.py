"""Closing a title window must leave you exactly where you were.

    python3 scroll_keep_test.py [python] [rust]      # engines: chromium, plus webkit when Playwright has it

For each server and browser engine (WebKit is what the Mac app's window runs on), on Home and on the Films grid: scroll
down, move a row along a page, click a card with the mouse, then close the title window each way (click outside, the
✕ button, Escape, the browser's Back) and check:
  - the page's scroll position is unchanged,
  - the card you clicked is in the same place on screen (so the row kept its position too),
  - focus is back on that card (reported, not failed: engines differ on whether a mouse click focuses a card).
Also redraws the page in place (what happens when fresh library data arrives) and checks the row at the top of the
screen stays where it was on screen, still showing the same card.
"""
import asyncio, os, shutil, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "bench"))
import bench as B   # noqa: E402
import e2e as E     # noqa: E402

WORK = B.WORK / "scrollkeep"
WAYS = ("outside", "x", "esc", "back")
PAGES = ("#/", "#/movies")

# The card's own hover/press transform (motion.css) moves its box a few px; that isn't the page or row moving.
REST = "window.rest=window.rest||function(c){const t=c.style.transform,tr=c.style.transition;c.style.transition='none';c.style.transform='none';const r=c.getBoundingClientRect();c.style.transform=t;c.style.transition=tr;return r};"
PICK = """(scrollTo)=>{window.scrollTo(0,scrollTo);
  const vis=e=>{const r=e.getBoundingClientRect();return r.width>0&&r.top>90&&r.bottom<innerHeight-40&&r.left>8&&r.right<innerWidth-8};
  const row=[...document.querySelectorAll('#app section.row')].find(r=>{const t=r.getBoundingClientRect();return t.top>90&&t.top<innerHeight-260&&r.querySelector('.slider-btn.right:not(.hidden)')});
  return {row: row ? (row.dataset.row || '') : null, y: scrollY}}"""
CARD = """()=>{const vis=e=>{const r=e.getBoundingClientRect();return r.width>0&&r.top>90&&r.bottom<innerHeight-40&&r.left>8&&r.right<innerWidth-8};
  const c=[...document.querySelectorAll('#app .card:not(.sk)')].find(e=>vis(e)&&!e.closest('.clone'));
  if(!c) return null; document.querySelectorAll('[data-sk-probe]').forEach(x=>x.removeAttribute('data-sk-probe')); c.setAttribute('data-sk-probe','1');
  const r=rest(c); return {x:r.left+r.width/2, y:r.top+r.height/2, left:r.left, top:r.top, label:c.getAttribute('aria-label')}}"""
STATE = """()=>{const c=document.querySelector('[data-sk-probe]');const r=c?rest(c):null;
  return {y:scrollY, open:!!document.querySelector('#modalWrap.open'), left:r?r.left:null, top:r?r.top:null,
          focusOnCard: !!c && document.activeElement===c, locked: document.body.classList.contains('no-scroll')}}"""


async def settle_rows(pg):
    for _ in range(40):
        n = await pg.evaluate("document.querySelectorAll('#app .card:not(.sk)').length")
        if n >= 12: break
        await pg.wait_for_timeout(150)
    await pg.wait_for_timeout(500)


async def one(b, base, pid, page, way, engine):
    ctx = await b.new_context(viewport={"width": 1440, "height": 900})
    await ctx.add_init_script(E.INIT % pid)
    await ctx.add_init_script(REST)
    pg = await ctx.new_page()
    try:
        await pg.goto(base + "/" + page)
        await settle_rows(pg)
        info = await pg.evaluate(PICK, 1200)
        if info["row"] is not None:   # move one row along so the row's own position is part of the check
            await pg.evaluate("""(k)=>{const r=[...document.querySelectorAll('#app section.row')].find(r=>(r.dataset.row||'')===k&&r.querySelector('.slider-btn.right:not(.hidden)'));if(r)r.querySelector('.slider-btn.right').click()}""", info["row"])
            await pg.wait_for_timeout(900)
        card = await pg.evaluate(CARD)
        if not card: return "no visible card on %s" % page
        await pg.wait_for_timeout(400)
        before = await pg.evaluate(STATE)
        await pg.mouse.click(card["x"], card["y"])
        for _ in range(30):
            if (await pg.evaluate(STATE))["open"]: break
            await pg.wait_for_timeout(100)
        else:
            return "title window didn't open (%s)" % page
        await pg.wait_for_timeout(700)
        if way == "outside": await pg.mouse.click(12, 450)
        elif way == "x": await pg.evaluate("document.querySelector('#modal .md-close')?.click()")
        elif way == "esc": await pg.keyboard.press("Escape")
        else: await pg.go_back()
        await pg.wait_for_timeout(1300)
        await pg.mouse.move(720, 30)
        await pg.wait_for_timeout(400)
        after = await pg.evaluate(STATE)
        bad = []
        if after["open"]: bad.append("window still open")
        if after["locked"]: bad.append("page still locked")
        if abs(after["y"] - before["y"]) > 2: bad.append("scroll %s -> %s" % (round(before["y"]), round(after["y"])))
        if after["top"] is None or abs(after["top"] - before["top"]) > 2 or abs(after["left"] - before["left"]) > 2:
            bad.append("card moved (%s,%s) -> (%s,%s)" % (before["left"], before["top"], after["left"], after["top"]))
        note = "" if after["focusOnCard"] else " (focus not on the card)"
        return ("; ".join(bad) or "ok") + note
    finally:
        await ctx.close()


async def redraw(b, base, pid, engine):
    ctx = await b.new_context(viewport={"width": 1440, "height": 900})
    await ctx.add_init_script(E.INIT % pid)
    pg = await ctx.new_page()
    try:
        await pg.goto(base + "/#/")
        await settle_rows(pg)
        info = await pg.evaluate(PICK, 1200)
        if info["row"]:
            await pg.evaluate("""(k)=>{const r=document.querySelector('#app section.row[data-row="'+k+'"]');r&&r.querySelector('.slider-btn.right').click()}""", info["row"])
            await pg.wait_for_timeout(900)
        KEY = "(r.dataset.row||((r.querySelector('.row-title')||{}).firstChild||{}).textContent||'').trim()"
        ROWS = "[...document.querySelectorAll('#app section.row')].filter(r=>!r.classList.contains('skeleton')&&" + KEY + ")"
        ANCH = "()=>{const r=" + ROWS + ".find(r=>r.getBoundingClientRect().bottom>80);return r?{k:" + KEY + ",top:r.getBoundingClientRect().top}:null}"
        AT = "(k)=>{const r=" + ROWS + ".find(r=>" + KEY + "===k);return r?r.getBoundingClientRect().top:null}"
        a0 = await pg.evaluate(ANCH)
        y0 = await pg.evaluate("scrollY")
        pos0 = await pg.evaluate("(k)=>{const r=k&&document.querySelector('#app section.row[data-row=\"'+k+'\"]');return r&&r._pos?r._pos():null}", info["row"])
        await pg.evaluate("redrawInPlace()")
        t1 = None
        for _ in range(40):   # rows may still be filling in: the page follows its height for a few seconds
            await pg.wait_for_timeout(150)
            t1 = await pg.evaluate(AT, a0["k"]) if a0 else None
            if a0 and t1 is not None and abs(t1 - a0["top"]) <= 2: break
        y1 = await pg.evaluate("scrollY")
        pos1 = await pg.evaluate("(k)=>{const r=k&&document.querySelector('#app section.row[data-row=\"'+k+'\"]');return r&&r._pos?r._pos():null}", info["row"])
        bad = []
        if not a0: bad.append("no row on screen to follow")
        elif t1 is None or abs(t1 - a0["top"]) > 2:
            bad.append("row %s moved on screen %s -> %s (scroll %s -> %s)" % (a0["k"], round(a0["top"]), t1 if t1 is None else round(t1), round(y0), round(y1)))
        if pos0 is not None and pos1 != pos0: bad.append("row %s card %s -> %s" % (info["row"], pos0, pos1))
        return "; ".join(bad) or "ok"
    finally:
        await ctx.close()


async def guarded(co):
    try:
        return await asyncio.wait_for(co, 90)
    except Exception as e:
        return "error: %s" % (str(e).splitlines()[0][:160] if str(e) else type(e).__name__)


async def run(kind, port):
    from playwright.async_api import async_playwright
    pid = E.profile(port)
    base = "http://127.0.0.1:%d" % port
    out = {}
    async with async_playwright() as p:
        for engine in ("chromium", "webkit"):
            try:
                b = await getattr(p, engine).launch()
            except Exception as e:
                out["%s: (not installed)" % engine] = "skipped: " + str(e).splitlines()[0][:80]
                continue
            try:
                for page in PAGES:
                    for way in WAYS:
                        out["%s %s close by %s" % (engine, page, way)] = await guarded(one(b, base, pid, page, way, engine))
                out["%s redraw in place" % engine] = await guarded(redraw(b, base, pid, engine))
            finally:
                await b.close()
    return out


def main():
    kinds = [a for a in sys.argv[1:] if a in ("python", "rust")] or ["python"] + (["rust"] if B.BIN.exists() else [])
    if WORK.exists(): shutil.rmtree(WORK)
    WORK.mkdir(parents=True)
    lib = WORK / "library"
    B.make_library(lib, 120, 12)
    E.make_media(lib)
    B.start_mock(0)
    fails = []
    try:
        for kind in kinds:
            app = B.app_dir(kind, "scrollkeep")
            p, _ = B.launch(kind, app, lib)
            try:
                B.settle(B.PORTS[kind], "/api/library")
                res = asyncio.run(run(kind, B.PORTS[kind]))
            finally:
                B.stop(p)
            print("\n===== %s =====" % kind)
            for k, v in res.items():
                print("  %-44s %s" % (k, v))
                if not (v.startswith("ok") or v.startswith("skipped")): fails.append("%s %s: %s" % (kind, k, v))
    finally:
        for p in list(B.PROCS): B.stop(p)
        shutil.rmtree(WORK, ignore_errors=True)
    print("\n%d failure(s)" % len(fails))
    for f in fails: print("  FAIL " + f)
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
