#!/usr/bin/env python3
"""Seek latency in the real web player, per server build: what "Seek to 0:30, plays as it is" in compare.py measures,
repeated with several seek targets, plus what Chromium waited on (each /api/stream and /media request: when it was
sent, when its headers came back, when its first and last bytes arrived).

    python3 server-rs/bench/seekbisect.py LABEL=BIN [LABEL=BIN ...] [python]

Every build is served with this checkout's web UI (the client is held constant: only the server changes). "python"
adds this checkout's Python server as a reference. Output: one SEEKJ:{...} line per server and a table.
env: SEEK_ROUNDS (default 3 launches per server), SEEK_TARGETS (default 30,10,45,20,50,5)."""
import asyncio, json, os, statistics, sys, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import bench as B      # noqa: E402
import compare as C    # noqa: E402
import e2e as E        # noqa: E402

ROUNDS = int(os.environ.get("SEEK_ROUNDS", "3"))
TARGETS = [float(x) for x in os.environ.get("SEEK_TARGETS", "30,10,45,20,50,5").split(",") if x.strip()]
LIB = int(os.environ.get("SEEK_LIB", "60"))
FLOW = os.environ.get("SEEK_FLOW", "short")   # "full": the compare.py e2e flow first (Home cold/warm/reload, a title, Films)
os.environ.setdefault("NIMBUS_REQLOG", "1")    # the Rust core logs every request with its time

SEEK_JS = """(to)=>new Promise(res=>{const v=[...document.querySelectorAll('video')].find(v=>!v.paused);if(!v)return res(null);
  const t0=performance.now();v.currentTime=to;const tick=()=>{if(v.currentTime>to+0.15&&!v.paused&&v.readyState>=3)return res(performance.now()-t0);
  if(performance.now()-t0>30000)return res(null);setTimeout(tick,10)};tick()})"""


async def one_round(port, tid):
    from playwright.async_api import async_playwright
    pid = E.profile(port)
    base = "http://127.0.0.1:%d" % port
    reqs = {}
    out = {"play": None, "seeks": [], "net": []}
    async with async_playwright() as pw:
        b = await pw.chromium.launch(args=["--autoplay-policy=no-user-gesture-required"])
        ctx = await b.new_context(viewport={"width": 1440, "height": 900})
        await ctx.add_init_script(E.INIT % pid)
        pg = await ctx.new_page()
        cdp = await ctx.new_cdp_session(pg)
        await cdp.send("Network.enable")
        t_base = time.perf_counter()
        now = lambda: (time.perf_counter() - t_base) * 1000

        def sent(e):
            u = e["request"]["url"]
            if "/api/stream" in u or "/media/" in u:
                reqs[e["requestId"]] = {"url": u.split("?")[0][-40:], "q": u.split("?", 1)[1][:160] if "?" in u else "",
                                        "range": e["request"].get("headers", {}).get("Range", ""), "sent": now()}
        def hdr(e):
            r = reqs.get(e["requestId"])
            if r: r["headers"] = now(); r["status"] = e["response"].get("status")
        def data(e):
            r = reqs.get(e["requestId"])
            if r and "first" not in r: r["first"] = now()
        def done(e):
            r = reqs.get(e["requestId"])
            if r: r["done"] = now(); r["bytes"] = int(e.get("encodedDataLength") or 0)
        def fail(e):
            r = reqs.get(e["requestId"])
            if r: r["failed"] = now(); r["err"] = e.get("errorText", "")
        cdp.on("Network.requestWillBeSent", sent)
        cdp.on("Network.responseReceived", hdr)
        cdp.on("Network.dataReceived", data)
        cdp.on("Network.loadingFinished", done)
        cdp.on("Network.loadingFailed", fail)

        if FLOW == "full":
            st = await E.watch_net(ctx, pg)
            for reload in (False, False, True):
                if not reload and out.get("_h"): await pg.goto("about:blank")
                h = await E.home_load(pg, base, st, reload=reload); out["_h"] = 1
                out.setdefault("home_row_ms", []).append(None if h["row"] is None else h["row"] * 1000)
            out.pop("_h", None)
            mark_flow = now()
            out["flow_done_at"] = mark_flow
        await pg.goto(base + "/#/"); await pg.wait_for_timeout(400)
        out["play_at"] = now()
        await pg.evaluate("id=>{location.hash='#/watch/'+encodeURIComponent(id)}", tid)
        t = await E.video_moving(pg, 90)
        out["play"] = None if t is None else t * 1000
        if t is not None:
            for to in TARGETS:
                mark = now()
                s = await pg.evaluate(SEEK_JS, to)
                out["seeks"].append({"to": to, "ms": s, "at": mark})
                await pg.wait_for_timeout(300)
        out["net"] = sorted(reqs.values(), key=lambda r: r["sent"])
        await ctx.close(); await b.close()
    return out


def run(label, cfg, binpath, lib):
    if binpath: B.BIN = Path(binpath)
    res = []
    for rnd in range(ROUNDS):
        app = C.app_dir(cfg, "seek-%s" % label)
        p, _ = C.launch(cfg, app, lib)
        try:
            B.req(C.PORTS[cfg], "GET", "/api/library", timeout=300); C.settle_lib(cfg, 60)
            if FLOW == "compare":   # exactly compare.py's e2e browser round (Home x3, a title, Films, then each clip)
                ids = {}
                for k, (name, _) in C.CLIPS.items():
                    try: ids[k] = E.title_id(C.PORTS[cfg], name[:-7])
                    except Exception: ids[k] = None
                R = C.Res()
                asyncio.run(C.browser_round(cfg, C.PORTS[cfg], ids, R, LIB))
                d = R.d.get(cfg, {})
                g = lambda k: (d.get("%s@%d" % (k, LIB)) or [None])[0]
                res.append({"play": g("play_direct_ms"), "seeks": [{"to": 30, "ms": g("seek_direct_ms")}],
                            "remux": [g("play_remux_ms"), g("seek_remux_ms")], "convert": [g("play_convert_ms"), g("seek_convert_ms")],
                            "errors": d.get("errors"), "net": []})
            else:
                tid = E.title_id(C.PORTS[cfg], C.CLIPS["direct"][0][:-7])
                res.append(asyncio.run(one_round(C.PORTS[cfg], tid)))
        except Exception as e:
            print("   !! %s round %d: %r" % (label, rnd, e), flush=True)
        finally:
            B.stop(p)
            try:
                lines = (app / "server.log").read_text(errors="replace").splitlines()
                keep = [l for l in lines if "/api/stream" in l or "/api/play" in l or "/media/" in l or "[slow]" in l or "[stuck]" in l]
                print("---- server log (%s): %d lines, %d about play/stream/slow\n%s" % (label, len(lines), len(keep), "\n".join(keep[-80:])), flush=True)
            except Exception: pass
    seeks = [s["ms"] for r in res for s in r["seeks"] if s["ms"] is not None]
    fails = sum(1 for r in res for s in r["seeks"] if s["ms"] is None)
    summ = {"label": label, "play_ms": [r["play"] for r in res], "seek_p50": statistics.median(seeks) if seeks else None,
            "seek_max": max(seeks) if seeks else None, "seek_fail": fails, "seeks": [[s["to"], s["ms"]] for r in res for s in r["seeks"]]}
    print("SEEKJ:" + json.dumps({"summary": summ, "rounds": res}), flush=True)
    return summ


def main():
    args = sys.argv[1:]
    lib = C.make_lib(LIB)
    C.start_mock(C.TMDB_MS)
    rows = []
    try:
        for a in args:
            if a == "python":
                rows.append(run("python-main", "pymain", None, lib))
            else:
                label, binpath = a.split("=", 1)
                rows.append(run(label, "rust", binpath, lib))
    finally:
        for p in list(B.PROCS): B.stop(p)
    print("\n| server | play ms | seek p50 ms | seek max ms | failed |\n|---|---|---|---|---|")
    for r in rows:
        print("| %s | %s | %s | %s | %d |" % (r["label"], ", ".join("%.0f" % x for x in r["play_ms"] if x),
                                           "%.0f" % r["seek_p50"] if r["seek_p50"] else "n/a", "%.0f" % r["seek_max"] if r["seek_max"] else "n/a", r["seek_fail"]))
    md = os.environ.get("GITHUB_STEP_SUMMARY")
    if md:
        with open(md, "a") as f:
            f.write("| server | play ms | seek p50 ms | seek max ms | failed |\n|---|---|---|---|---|\n")
            for r in rows:
                f.write("| %s | %s | %s | %s | %d |\n" % (r["label"], ", ".join("%.0f" % x for x in r["play_ms"] if x),
                        "%.0f" % r["seek_p50"] if r["seek_p50"] else "n/a", "%.0f" % r["seek_max"] if r["seek_max"] else "n/a", r["seek_fail"]))


if __name__ == "__main__":
    main()
