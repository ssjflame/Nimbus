"""Prowlarr filters in the web app: the title search and the episode / season / complete-series finder share one
filter bar (Resolution, Source, HDR, Audio, Pack, Sort, More filters), every group in the finder follows it, and the
choices are remembered. Headless Chromium against the server NIMBUS_SERVER_BIN names (unset = the Python server),
with the fake TMDB show and the fake Prowlarr the episode-finder tests use.

    python3 prow_filters_ui.py            # Python server
    NIMBUS_SERVER_BIN=../target/release/nimbus-server python3 prow_filters_ui.py
"""
import json, os, shutil, subprocess, sys, http.client
import harness as H
from playwright.sync_api import sync_playwright

PORT, TMDB, PROW = 8591, 9591, 9592
R = []
def rec(n, ok, info=""):
    R.append(bool(ok)); print(("PASS " if ok else "FAIL ") + n, "" if ok else info, flush=True)
def req(method, path, body=None):
    c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=60); h = {"Host": "localhost:%d" % PORT}
    if body is not None: h["Content-Type"] = "application/json"
    c.request(method, path, body=json.dumps(body).encode() if body is not None else None, headers=h); r = c.getresponse(); d = r.read()
    try: return r.status, json.loads(d or b"null")
    except Exception: return r.status, d[:200]

lib = H.ENV / "prowf_library"
shutil.rmtree(lib, ignore_errors=True)
for s, eps in ((1, (1, 2, 4)), (3, (1,))):
    d = lib / "shows" / "Fool Night" / ("Season %d" % s); d.mkdir(parents=True)
    for e in eps: (d / ("Fool.Night.S%02dE%02d.mkv" % (s, e))).write_bytes(os.urandom(4096))
(lib / "shows" / "Fool Night" / "info.json").write_text(json.dumps({"tmdb_id": 900, "title": "Fool Night", "year": 2024}))
(lib / "movies").mkdir()
for name, port in (("fake_tmdb_show.py", TMDB), ("fake_prowlarr_finder.py", PROW)):
    H.PROCS.append(subprocess.Popen([sys.executable, str(H.Q / name), str(port)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
H.wait_url("http://127.0.0.1:%d/3/tv/900" % TMDB); H.wait_url("http://127.0.0.1:%d/log" % PROW)
APP, env = H.make_app("prowf", TMDB)
H.start_server(APP, env, PORT, library=lib)

SHOW = {"id": "shows/Fool Night", "type": "show", "title": "Fool Night", "year": 2024, "tmdbId": 900}
JS_SHOW = json.dumps(SHOW)

def visible_titles(page, scope):
    return page.eval_on_selector_all(scope + " .prow-result:not(.prow-sk) .prow-name", "els => els.filter(e => e.getClientRects().length).map(e => e.textContent)")

def pick(page, scope, name, value):
    page.select_option(f"{scope} .prow-filters select[name={name}]", value)

try:
    s, x = req("POST", "/api/prowlarr/config", {"url": "http://127.0.0.1:%d" % PROW, "key": "testkey"})
    rec("connect fake Prowlarr", s == 200 and x.get("configured"), x)
    if H.BIN:
        # the Rust core parses each release name once (row.tags), for every client and for series completion
        s, e = req("GET", "/api/prowlarr/episode?id=%s&season=3&episode=3" % "shows%2FFool%20Night")
        rows = {r["title"]: r for r in (e or {}).get("results", [])} if s == 200 else {}
        t4 = (rows.get("Fool.Night.S03E03.2160p.WEB.H265-GRP") or {}).get("tags") or {}
        rec("episode rows carry tags (4K, WEB, HEVC, single episode)", t4.get("resolution") == ["2160p / 4K"] and "WEB (unspecified)" in t4.get("source", [])
            and t4.get("codec") == ["HEVC / H.265"] and t4.get("pack") == "Single episodes" and t4.get("remux") is False, (s, t4))
        s, c = req("GET", "/api/prowlarr/complete?id=%s" % "shows%2FFool%20Night")
        allrows = [r for g in ((c or {}).get("groups") or []) for r in (g.get("results") or [])] if s == 200 else []
        allrows += (c or {}).get("results") or []
        packs = {r["title"]: (r.get("tags") or {}).get("pack") for r in allrows}
        rec("complete rows: packs read from the name", packs.get("Fool.Night.S03.1080p.WEB-PACK") == "Season pack"
            and packs.get("Fool.Night.S01-S03.COMPLETE.1080p.BluRay.x265") == "Complete series"
            and packs.get("Fool.Night.Complete.Series.720p") == "Complete series", (s, packs))
        s, x = req("GET", "/api/prowlarr/search?q=Fool%20Night&kind=show")
        rec("title search rows carry tags too", s == 200 and all(isinstance(r.get("tags"), dict) for r in x.get("results", [])) and x.get("results"), (s, str(x)[:300]))
    with sync_playwright() as p:
        b = p.chromium.launch()
        page = b.new_page(viewport={"width": 1440, "height": 1000})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto("http://localhost:%d/" % PORT)
        page.wait_for_function("!!(window.NimbusProwlarr && window.NimbusProwlarr.openFinder)", timeout=30000)
        page.evaluate("localStorage.clear()")
        # the first-run welcome sheet sits over everything on a server with no accounts; this test is about Prowlarr
        page.evaluate("document.getElementById('acct')?.remove()")

        # --- ordering: what you picked comes before the chosen sort (a real search: Project Hail Mary, 4K + Blu-ray + HDR10+, Most seeders)
        phm = page.evaluate("""() => {
          const rows = [["Project Hail Mary (2026) [1080p] [WEBRip] [5.1]", 3758], ["Project Hail Mary 2026 1080p WEB Line AC3 H264-DJT", 1221],
            ["Project.Hail.Mary.(2026)[DUAL ESP-ENG][HDR10 HEVC][Bluray 1080p]-Mang0z4", 1057], ["Project.Hail.Mary.2026.PROPER.HDR.2160p.WEB.h265-GRACE", 760],
            ["Project Hail Mary 2026 1080p WEB-DL HEVC x265 5.1 BONE", 758], ["Project.Hail.Mary.2026.2160p.WEB-DL.DDP5.1.Atmos.H.265-RDNYB", 738],
            ["Project.Hail.Mary.2026.2160p.UHD.BluRay.Remux.DV.P7.HDR.MULTi.TrueHD.Atmos-BTM", 479]].map(([title, seeders]) => ({ title, seeders }));
          const out = NimbusProwlarr.rankRows(rows, { resolution: "2160p / 4K", source: "Blu-ray", range: "HDR10+", sort: "seeds" });
          return out.map((r) => [r.title, r._miss]);
        }""")
        rec("4K Blu-ray HDR release leads despite fewer seeders; DV counts as HDR, remux as Blu-ray",
            phm and phm[0][0].endswith("Remux.DV.P7.HDR.MULTi.TrueHD.Atmos-BTM") and phm[0][1] == [], phm[:2])
        rec("1080p releases come after every 4K one and say why",
            all("2160p" in t for t, _ in phm[:3]) and "1080p instead of 4K" in phm[-1][1], phm)

        # --- finder: Complete seasons
        page.evaluate(f"NimbusProwlarr.openFinder({JS_SHOW}, 'complete')")
        F = ".prow-finder"
        page.wait_for_selector(F + " .prow-group .prow-result:not(.prow-sk)", timeout=60000)
        pills = page.eval_on_selector_all(F + " .prow-filters .prow-pill-k", "els => els.map(e => e.textContent)")
        rec("finder has the same filter pills + Pack", pills[:6] == ["Resolution", "Source", "HDR", "Audio", "Pack", "Sort"], pills)
        before = visible_titles(page, F)
        pick(page, F, "pack", "Season pack")
        after = visible_titles(page, F)
        rec("Pack: Season pack keeps only single-season packs", after and all(t in ("Fool.Night.S03.1080p.WEB-PACK", "Fool.Night.S02.1080p.BluRay.x264") for t in after), after)
        pick(page, F, "pack", "Complete series")
        after = visible_titles(page, F)
        rec("Pack: Complete series keeps ranges / complete", after and all(("S01-S0" in t) or ("Complete" in t) or ("COMPLETE" in t) for t in after), after)
        pick(page, F, "pack", "")
        pick(page, F, "sort", "best")
        pick(page, F, "resolution", "720p")
        after = visible_titles(page, F)
        nb = page.eval_on_selector_all(F + " .prow-result:not(.prow-sk)", "els => els.map(e => [e.querySelector('.prow-name')?.textContent, !!e.querySelector('.prow-nextbest')])")
        # every release that isn't 720p says why it's only an alternative ("1080p instead of 720p"); the 720p one doesn't
        rec("Resolution 720p is a preference: 720p first, everything else kept, alternatives say why",
            len(after) == len(before) and "Fool.Night.Complete.Series.720p" in after and all(b == ("720p" not in (t or "")) for t, b in nb), nb)
        firsts = page.eval_on_selector_all(F + " .prow-group", "gs => gs.map(g => g.querySelector('.prow-result:not(.prow-sk) .prow-name')?.textContent).filter(Boolean)")
        rec("the 720p release leads its group", "Fool.Night.Complete.Series.720p" in firsts, firsts)
        page.click(F + " .prow-more-f")
        page.check(F + " [data-strict=resolution]")
        page.wait_for_timeout(200)
        after = visible_titles(page, F)
        rec("Must match exactly: Resolution 720p applies to every group", after == ["Fool.Night.Complete.Series.720p"], after)
        hidden = page.eval_on_selector_all(F + " .prow-gempty", "els => els.map(e => e.textContent)")
        rec("groups emptied by filters say so, with Reset", any("hidden by your filters" in t for t in hidden), hidden)
        page.click(F + " .prow-greset")
        page.wait_for_timeout(200)
        rec("Reset brings everything back", len(visible_titles(page, F)) == len(before), (visible_titles(page, F), before))
        pick(page, F, "sort", "largest")
        first = page.eval_on_selector(F + " .prow-group .prow-name", "e => e.textContent")
        rec("Sort applies inside groups (largest first)", first == "Fool.Night.S01-S03.COMPLETE.1080p.BluRay.x265", first)

        # --- finder: Missing episodes, 2160p only
        page.click(F + " .prow-modes [data-mode=episodes]")
        page.wait_for_selector(F + " .prow-group .prow-result:not(.prow-sk)", timeout=60000)
        page.wait_for_timeout(1500)
        pick(page, F, "sort", "best")
        pick(page, F, "resolution", "2160p / 4K")
        after = visible_titles(page, F)
        rec("episodes: 4K preferred puts the 4K S03E03 first in its group", after and after[0] == "Fool.Night.S03E03.2160p.WEB.H265-GRP" if after else False, after)
        if not page.is_visible(F + " [data-strict=resolution]"): page.click(F + " .prow-more-f")
        page.check(F + " [data-strict=resolution]")
        page.wait_for_timeout(200)
        after = visible_titles(page, F)
        rec("episodes: 4K must-match leaves only the 4K S03E03", after == ["Fool.Night.S03E03.2160p.WEB.H265-GRP"], after)
        page.uncheck(F + " [data-strict=resolution]")
        pick(page, F, "sort", "largest")
        page.click(F + " [data-x]")

        # --- remembered + same bar in the title search
        page.evaluate(f"NimbusProwlarr.open({JS_SHOW})")
        page.wait_for_selector(".prow-sheet:not(.prow-finder) .prow-filters:not([hidden])", timeout=30000)
        T = ".prow-sheet:not(.prow-finder)"
        res = page.eval_on_selector(T + " select[name=resolution]", "e => e.value")
        srt = page.eval_on_selector(T + " select[name=sort]", "e => e.value")
        rec("choices remembered across dialogs", res == "2160p / 4K" and srt == "largest", (res, srt))
        page.wait_for_selector(T + " .prow-result:not(.prow-sk), " + T + " .prow-status.is-empty", timeout=60000)
        after = visible_titles(page, T)
        nb = page.eval_on_selector_all(T + " .prow-result:not(.prow-sk)", "els => els.map(e => [e.querySelector('.prow-name')?.textContent || '', !!e.querySelector('.prow-nextbest')])")
        rec("title search uses the remembered 4K preference (others marked Next best)", nb and all(b == (not ("2160p" in t or "4k" in t.lower())) for t, b in nb), nb)
        page.set_viewport_size({"width": 390, "height": 844})
        page.wait_for_timeout(300)
        page.screenshot(path=os.environ.get("PROWF_SHOTS", "/tmp") + "/prowf_title_390.png")
        page.click(T + " [data-x]")
        page.evaluate(f"NimbusProwlarr.openFinder({JS_SHOW}, 'complete')")
        page.wait_for_selector(F + " .prow-group .prow-result:not(.prow-sk), " + F + " .prow-gempty", timeout=60000)
        page.screenshot(path=os.environ.get("PROWF_SHOTS", "/tmp") + "/prowf_finder_390.png")
        page.set_viewport_size({"width": 1440, "height": 1000})
        page.wait_for_timeout(300)
        page.screenshot(path=os.environ.get("PROWF_SHOTS", "/tmp") + "/prowf_finder_1440.png")
        over = page.evaluate("""() => { const w = document.querySelector('.prow-finder'); return w.scrollWidth > w.clientWidth + 2; }""")
        rec("finder doesn't scroll sideways", not over)
        rec("no page errors", not errors, errors)
        b.close()
finally:
    H.stop_all() if hasattr(H, "stop_all") else [pr.terminate() for pr in H.PROCS]
print("%d/%d passed" % (sum(R), len(R)))
sys.exit(0 if all(R) else 1)
