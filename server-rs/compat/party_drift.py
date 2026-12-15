"""Watch party sync in two real headless Chromium clients against the Rust server.

Client A hosts from the profile menu, client B joins with the 6-digit code, A plays a film: it must start for B on its
own, then the two playheads are sampled on the shared clock. Also checks that pause and seek reach B.
Fails when the median drift is over 100 ms or any sample after settling is over 600 ms (hard seeks only past 1 s; speed nudges do the rest) (CI machines are noisy).

    NIMBUS_SERVER_BIN=../target/release/nimbus-server python3 party_drift.py
"""
import asyncio, os, re, shutil, statistics, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "bench"))
import bench as B   # noqa: E402
import e2e as E     # noqa: E402

WORK = B.WORK / "party-drift"
SAMPLE = """() => { const v = typeof P !== 'undefined' && P.video; return v ? { pos: v.currentTime, paused: v.paused, t: Date.now() + NimbusParty.offset, d: NimbusParty.drift, r: v.playbackRate,
  state: NimbusParty.state && NimbusParty.state.play.state } : null; }"""


async def wait(pg, code, timeout=30, arg=None):
    for _ in range(int(timeout * 4)):
        try:
            if await pg.evaluate(code, arg) if arg is not None else await pg.evaluate(code):
                return True
        except Exception:
            pass
        await asyncio.sleep(0.25)
    return False


async def local_only(route):
    u = route.request.url
    if re.match(r"https?://(127\.0\.0\.1|localhost)[:/]", u) or u.startswith(("data:", "blob:")):
        await route.continue_()
    else:
        await route.abort()


async def run(port):
    from playwright.async_api import async_playwright
    pid = E.profile(port)
    film = E.title_id(port, "Party Film")
    base = "http://127.0.0.1:%d/" % port
    fails, errs = [], []
    async with async_playwright() as p:
        b = await p.chromium.launch(args=["--autoplay-policy=no-user-gesture-required"])
        pages = []
        for name in "AB":
            ctx = await b.new_context(viewport={"width": 1280, "height": 800})
            await ctx.add_init_script(E.INIT % pid)
            await ctx.route("**/*", local_only)   # nothing outside this machine (the trailer player throws when half-blocked)
            pg = await ctx.new_page()
            pg.on("pageerror", lambda e, n=name: errs.append("%s PAGEERROR %s" % (n, e)))
            await pg.goto(base)
            await wait(pg, "() => typeof LIB !== 'undefined' && LIB.length > 0 && !!window.NimbusParty")
            pages.append(pg)
        A, Bp = pages
        # host from the profile menu
        await A.click(".avatar")
        await A.click("#profileMenu button:has-text('Watch party')")
        await A.click(".pd-host")
        ok = await wait(A, "() => NimbusParty.active && NimbusParty.state && NimbusParty.state.code.length === 6")
        if not ok: fails.append("host: no code"); return fails, errs
        code = await A.evaluate("NimbusParty.state.code")
        await A.keyboard.press("Escape"); await A.evaluate("document.getElementById('partyDlg')?.remove()")
        await Bp.click(".avatar")
        await Bp.click("#profileMenu button:has-text('Watch party')")
        await Bp.fill(".pd-code", code)
        if not await wait(Bp, "() => NimbusParty.active && NimbusParty.state && NimbusParty.state.members.length === 2"):
            fails.append("join by code failed"); return fails, errs
        await Bp.evaluate("document.getElementById('partyDlg')?.remove()")
        if not await A.evaluate("document.querySelectorAll('#partyStrip .pt-av').length") == 2:
            fails.append("host doesn't show 2 avatars")
        # A plays the film → B must start on its own
        await A.evaluate("(id) => playTitle(LIB.find((t) => t.id === id), null, 0)", film)
        for n, pg in (("A", A), ("B", Bp)):
            if not await wait(pg, "() => typeof P !== 'undefined' && P.video && !P.video.paused && P.video.currentTime > 0.5", 45):
                fails.append("%s never started playing" % n)
        if fails: return fails, errs
        await asyncio.sleep(3)   # let the drift loop settle

        async def drift_samples(n=40):
            out, own = [], {"A": [], "B": []}
            for _ in range(n):
                a, bb = await asyncio.gather(A.evaluate(SAMPLE), Bp.evaluate(SAMPLE))
                if a and bb and not a["paused"] and not bb["paused"]:
                    # bring both to the same server instant (rate 1)
                    out.append(abs((a["pos"] + (bb["t"] - a["t"]) / 1000) - bb["pos"]))
                    own["A"].append((a.get("d") or 0, a["r"])); own["B"].append((bb.get("d") or 0, bb["r"]))
                await asyncio.sleep(0.25)
            for k, xs in own.items():   # each client's own view: drift from the party clock and the speed it plays at
                if xs: print("    %s: own drift median %+.0f ms, speeds %s" % (k, statistics.median(x[0] for x in xs) * 1000, sorted({round(x[1], 3) for x in xs})))
            return out
        d = await drift_samples()
        if len(d) < 20: fails.append("too few samples while playing (%d)" % len(d))
        else:
            med, mx = statistics.median(d), max(d)
            print("  drift while playing: median %.0f ms, max %.0f ms over %d samples" % (med * 1000, mx * 1000, len(d)))
            if med > 0.1: fails.append("median drift %.0f ms > 100 ms" % (med * 1000))
            if mx > 0.6: fails.append("max drift %.0f ms > 600 ms" % (mx * 1000))
        # pause on A → B pauses at the same position
        await A.evaluate("P.video.pause()")
        if not await wait(Bp, "() => P.video.paused && NimbusParty.state.play.state === 'paused'", 8): fails.append("pause didn't reach B")
        await asyncio.sleep(1)
        a, bb = await A.evaluate(SAMPLE), await Bp.evaluate(SAMPLE)
        print("  paused at A %.3f / B %.3f" % (a["pos"], bb["pos"]))
        if abs(a["pos"] - bb["pos"]) > 0.15: fails.append("paused positions differ by %.0f ms" % (abs(a["pos"] - bb["pos"]) * 1000))
        # seek on A while paused, then play
        await A.evaluate("P.video.currentTime = 30")
        if not await wait(Bp, "() => Math.abs(P.video.currentTime - 30) < 0.3 && NimbusParty.state.play.state === 'paused'", 15): fails.append("seek didn't reach B")
        await A.evaluate("P.video.play()")
        if not await wait(Bp, "() => !P.video.paused && P.video.currentTime > 30.2", 10): fails.append("play after seek didn't reach B")
        await asyncio.sleep(2)
        d = await drift_samples(20)
        if d:
            print("  drift after seek: median %.0f ms, max %.0f ms" % (statistics.median(d) * 1000, max(d) * 1000))
            if statistics.median(d) > 0.1: fails.append("median drift after seek %.0f ms" % (statistics.median(d) * 1000))
        # seek on A while playing: a sync point — both hold at 60 until buffered, then start together, in step
        await A.evaluate("P.video.currentTime = 60")
        if not await wait(Bp, "() => !P.video.paused && P.video.currentTime > 60.2 && P.video.currentTime < 64", 15): fails.append("seek while playing didn't reach B")
        if not await wait(A, "() => !P.video.paused && P.video.currentTime > 60.2", 15): fails.append("A didn't play on after its seek")
        await asyncio.sleep(2)
        d = await drift_samples(20)
        if d:
            print("  drift after a seek while playing: median %.0f ms, max %.0f ms" % (statistics.median(d) * 1000, max(d) * 1000))
            if statistics.median(d) > 0.1: fails.append("median drift after a seek while playing %.0f ms" % (statistics.median(d) * 1000))
        else: fails.append("no samples after a seek while playing")
        # leader ends the party → B is told
        await A.evaluate("NimbusParty.open()")
        await A.click(".pd-end")
        if not await wait(Bp, "() => !NimbusParty.active", 25): fails.append("B wasn't told the party ended")
        await b.close()
    return fails, errs


def main():
    if not B.BIN.exists():
        print("needs the Rust server (NIMBUS_SERVER_BIN)"); return 2
    if WORK.exists(): shutil.rmtree(WORK)
    WORK.mkdir(parents=True)
    lib = WORK / "library"
    B.make_library(lib, 10, 2)
    # a light film (360p, 2 min) so two software decoders on a small CI machine measure sync, not a struggling CPU
    d = lib / "movies" / "Party Film (2020)"; d.mkdir(parents=True, exist_ok=True)
    E.ffmpeg("-f", "lavfi", "-i", "testsrc2=size=640x360:rate=24:duration=120", "-f", "lavfi", "-i", "sine=f=440:duration=120",
             "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-g", "24", "-c:a", "aac", "-movflags", "+faststart", str(d / "Party Film (2020).mp4"))
    B.start_mock(0)
    try:
        app = B.app_dir("rust", "party")
        p, _ = B.launch("rust", app, lib)
        try:
            B.settle(B.PORTS["rust"], "/api/library")
            fails, errs = asyncio.run(run(B.PORTS["rust"]))
        finally:
            B.stop(p)
    finally:
        for p in list(B.PROCS): B.stop(p)
    for e in errs: print("  " + e); fails.append(e)
    for f in fails: print("  FAIL " + f)
    print("party drift: %s" % ("FAIL" if fails else "PASS"))
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
