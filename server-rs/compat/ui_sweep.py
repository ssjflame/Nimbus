"""Layout sweep of the web app's dialogs and panels: oversized icons, overlapping controls, and text that wraps
inside pills and buttons. Opens the Prowlarr title search, the season finder, "Complete this series" (its API
answers are stubbed in the page when the server is the Python fallback), a request sheet, the title window,
every Settings group and the player's quality menu, at 1440 and 390 wide, and checks each.

    python3 ui_sweep.py [shots-dir]                                  # Python server
    NIMBUS_SERVER_BIN=../target/release/nimbus-server python3 ui_sweep.py

Exit status is the number of problems found (0 = clean)."""
import json, os, shutil, subprocess, sys, http.client
import harness as H
from playwright.sync_api import sync_playwright

SHOTS = sys.argv[1] if len(sys.argv) > 1 else ""
ENGINES = [e for e in os.environ.get("SWEEP_ENGINES", "chromium").split(",") if e]
PORT, TMDB, PROW = 8597, 9597, 9598
MAX_ICON = 48

def req(method, path, body=None):
    c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=60); h = {"Host": "localhost:%d" % PORT}
    if body is not None: h["Content-Type"] = "application/json"
    c.request(method, path, body=json.dumps(body).encode() if body is not None else None, headers=h); r = c.getresponse(); d = r.read()
    try: return r.status, json.loads(d or b"null")
    except Exception: return r.status, d[:200]

lib = H.ENV / "sweep_library"
shutil.rmtree(lib, ignore_errors=True)
for s, eps in ((1, (1, 2, 4)), (3, (1,))):
    d = lib / "shows" / "Fool Night" / ("Season %d" % s); d.mkdir(parents=True)
    for e in eps: (d / ("Fool.Night.S%02dE%02d.mkv" % (s, e))).write_bytes(os.urandom(4096))
(lib / "shows" / "Fool Night" / "info.json").write_text(json.dumps({"tmdb_id": 900, "title": "Fool Night", "year": 2024}))
film = lib / "movies" / "Test Film (2020)"; film.mkdir(parents=True)
(film / "Test Film (2020).mkv").write_bytes(os.urandom(4096))
for name, port in (("fake_tmdb_show.py", TMDB), ("fake_prowlarr_finder.py", PROW)):
    H.PROCS.append(subprocess.Popen([sys.executable, str(H.Q / name), str(port)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
H.wait_url("http://127.0.0.1:%d/3/tv/900" % TMDB); H.wait_url("http://127.0.0.1:%d/log" % PROW)
APP, env = H.make_app("sweep", TMDB)
H.start_server(APP, env, PORT, library=lib)

SHOW = {"id": "shows/Fool Night", "type": "show", "title": "Fool Night", "year": 2024, "tmdbId": 900}
FILM = {"id": "movies/Test Film (2020)", "type": "movie", "title": "Test Film", "year": 2020}

# --- "Complete this series" answers, shaped like server-rs/src/sercomp.rs (see sercomp_test.py)
TAGS4K = {"resolution": ["2160p / 4K"], "source": ["WEB-DL"], "range": ["HDR10"], "codec": ["HEVC / H.265"], "audio": ["DD+ 5.1"]}
PLAN = {
    "job": "sweepjob", "phase": "ready", "filter": {"resolution": "2160p / 4K"}, "specials": False, "freeSpace": 812_000_000_000,
    "qbt": {"ready": True}, "show": {"title": "Fool Night"}, "overrides": [], "skip": [], "searches": 7,
    "plan": {
        "counts": {"missing": 9, "planned": 7, "unmatched": 1, "busy": 1, "skipped": 0},
        "torrents": 3, "totalSize": 28_000_000_000, "unsearched": 0,
        "picks": [
            {"title": "Fool.Night.S02.2160p.WEB-DL.DDP5.1.HDR.H265-GRP-WITH-A-VERY-LONG-RELEASE-NAME-THAT-SHOULD-WRAP", "kind": "Season 2", "tier": 2, "covers": "S02E01–E05", "fills": 5, "tags": TAGS4K, "size": 24_000_000_000, "seeders": 412, "indexer": "The Pirate Bay"},
            {"title": "Fool.Night.S01E03.2160p.WEB-DL.H265-GRP", "kind": "Episode", "tier": 3, "covers": "S01E03", "fills": 1, "tags": TAGS4K, "size": 2_000_000_000, "seeders": 88, "indexer": "1337x"},
            {"title": "Fool.Night.S03E02.2160p.WEB-DL.H265-GRP", "kind": "Episode", "tier": 3, "covers": "S03E02", "fills": 1, "tags": TAGS4K, "size": 2_000_000_000, "seeders": 51, "indexer": "1337x"}],
        "seasons": [{"season": 1, "missing": 2, "filled": 1, "picks": [1]}, {"season": 2, "missing": 5, "filled": 5, "picks": [0]},
                    {"season": 3, "missing": 2, "filled": 1, "picks": [2]}],
        "busy": [{"title": "Fool.Night.S03E03.2160p.WEB-DL.H265-GRP", "covers": "S03E03"}],
        "unmatched": [{"season": 1, "episode": 4, "title": "The Long Night", "searched": True}],
        "suggestions": [{"key": "resolution", "value": "1080p", "text": "Allow 1080p for this episode", "finds": 1, "of": 1, "episodes": [[1, 4]], "filter": {"resolution": "1080p"}},
                        {"key": "source", "value": "Blu-ray", "text": "Allow Blu-ray as well as WEB-DL for this episode", "finds": 1, "of": 1, "episodes": [[1, 4]], "filter": {"source": "Blu-ray"}}]}}
OPTIONS = {"labels": {"resolution": ["2160p / 4K", "1080p", "720p", "480p"], "source": ["WEB-DL", "WEBRip", "Blu-ray", "Remux", "HDTV"],
                      "range": ["Dolby Vision", "HDR10+", "HDR10", "Any HDR", "SDR"], "audio": ["Atmos", "TrueHD", "DTS-HD MA", "DD+ 5.1", "AAC"],
                      "codec": ["HEVC / H.265", "AVC / H.264", "AV1"], "channels": ["7.1", "5.1", "2.0"], "language": ["English", "Multi"]},
           "packs": ["Complete series", "Season pack", "Single episodes"]}

CHECK = r"""(rootSel)=>{
const roots = rootSel ? [...document.querySelectorAll(rootSel)] : [document.body];
const out = []; const vw = innerWidth;
const vis = e => { const s = getComputedStyle(e); if (s.display==='none'||s.visibility==='hidden'||+s.opacity<0.05) return false;
  const r = e.getBoundingClientRect(); if (r.width < 1 || r.height < 1) return false;
  for (let x = e.parentElement; x && x !== document.body; x = x.parentElement) { const xs = getComputedStyle(x); if (xs.display==='none'||xs.visibility==='hidden'||+xs.opacity<0.05) return false;
    if (xs.overflow !== 'visible') { const a = x.getBoundingClientRect(); if (r.bottom <= a.top || r.top >= a.bottom || r.right <= a.left || r.left >= a.right) return false; } }
  return true; };
const path = e => { let p = []; for (let x = e; x && x !== document.body && p.length < 4; x = x.parentElement) { let s = x.tagName.toLowerCase(); if (x.id) s += '#' + x.id; else if (x.classList.length) s += '.' + [...x.classList].slice(0, 2).join('.'); p.unshift(s); } return p.join('>'); };
const txt = e => (e.textContent || e.getAttribute('aria-label') || '').trim().replace(/\s+/g, ' ').slice(0, 40);
for (const root of roots) {
  if (!vis(root)) continue;
  // 1 oversized icons
  root.querySelectorAll('svg').forEach(s => { if (!vis(s)) return; if (s.closest('.no-sweep,[data-big-icon]')) return; const r = s.getBoundingClientRect();
    if (r.width > MAX || r.height > MAX) out.push({k: 'big-icon', p: path(s), w: Math.round(r.width), h: Math.round(r.height), in: txt(s.parentElement)}); });
  // 2 text wrapping inside pills / buttons / badges (one-line controls)
  root.querySelectorAll('button, .prow-pill, .pill, .chip, .q-badge, .badge, .vpn-pill, [class*="-pill"], [class*="-chip"]').forEach(b => { if (!vis(b)) return;
    if (b.matches('.sc-sug, .rq-target, .card, .md-row, [data-multiline]') || b.closest('[data-multiline]')) return;
    const r = b.getBoundingClientRect(); if (r.width > Math.min(560, vw * 0.9)) return;   // full-width rows may wrap on purpose
    if (b.querySelector('button, .prow-pill, .pill, .chip, [class*="-pill"]')) return;   // a row of pills, not a pill
    const tops = new Set(); const tw = document.createTreeWalker(b, NodeFilter.SHOW_TEXT);
    for (let n = tw.nextNode(); n; n = tw.nextNode()) {
      if (!n.textContent.trim() || n.parentElement.closest('select, option, [hidden], .sr-only, .visually-hidden')) continue;
      if (!vis(n.parentElement)) continue;
      const rg = document.createRange(); rg.selectNodeContents(n);
      [...rg.getClientRects()].forEach(q => { if (q.width > 2 && q.height > 4) tops.add(Math.round((q.top + q.height / 2) / 6)); });
    }
    if (tops.size > 1 && txt(b).length > 1) out.push({k: 'wrapped', p: path(b), t: txt(b), w: Math.round(r.width), h: Math.round(r.height)}); });
  // 3 overlapping controls: two visible controls/icons/headings whose boxes intersect though neither contains the other
  const els = [...root.querySelectorAll('button, a[href], input, select, label.prow-pill, h1, h2, h3, svg, .prow-pill, .q-badge, .vpn-pill, [class*="-pill"]')].filter(vis)
    .filter(e => !e.closest('svg') || e.tagName.toLowerCase() === 'svg');
  const boxes = els.map(e => [e, e.getBoundingClientRect()]);
  for (let i = 0; i < boxes.length; i++) for (let j = i + 1; j < boxes.length; j++) {
    const [a, ra] = boxes[i], [b, rb] = boxes[j];
    if (a.contains(b) || b.contains(a)) continue;
    // a popup sitting over its sheet covers the sheet on purpose
    const la = a.closest('[role=alertdialog]'), lb = b.closest('[role=alertdialog]');
    if (la !== lb) continue;
    const ix = Math.min(ra.right, rb.right) - Math.max(ra.left, rb.left), iy = Math.min(ra.bottom, rb.bottom) - Math.max(ra.top, rb.top);
    if (ix > 3 && iy > 3) {
      // a select stretched over its pill, or a control and its own label/icon, is how pills are built
      const pa = a.closest('label,.prow-pill,button'), pb = b.closest('label,.prow-pill,button');
      if (pa && pa === pb) continue;
      if (getComputedStyle(a).opacity === '0' || getComputedStyle(b).opacity === '0') continue;
      out.push({k: 'overlap', a: path(a), at: txt(a), b: path(b), bt: txt(b), px: Math.round(ix) + 'x' + Math.round(iy)});
    }
  }
  // 4 dialog wider than the screen
  const rr = root.getBoundingClientRect(); if (rootSel && (rr.right > vw + 1 || rr.left < -1)) out.push({k: 'outside', p: path(root), l: Math.round(rr.left), r: Math.round(rr.right)});
}
return out; }""".replace("MAX", str(MAX_ICON))

problems = {}
def check(page, name, root):
    page.wait_for_timeout(500)
    r = page.evaluate(CHECK, root)
    if r: problems[name] = r
    if SHOTS:
        os.makedirs(SHOTS, exist_ok=True); page.screenshot(path=os.path.join(SHOTS, name + ".png"))
    print(("OK   " if not r else "BAD  ") + name + ("" if not r else "  " + json.dumps(r)[:600]), flush=True)

def close_all(page):
    page.keyboard.press("Escape"); page.wait_for_timeout(200)
    page.evaluate("document.querySelectorAll('.review-wrap,.rq-sheet,.sc-pop,.prow-wrap').forEach(e=>e.remove()); document.body.classList.remove('modal-open')")

try:
    s, x = req("POST", "/api/prowlarr/config", {"url": "http://127.0.0.1:%d" % PROW, "key": "testkey"})
    assert s == 200, (s, x)
    with sync_playwright() as p:
        for eng in ENGINES:
            b = getattr(p, eng).launch()
            for w in (1440, 390):
                tag = f"{eng}_{w}"
                ctx = b.new_context(viewport={"width": w, "height": 900 if w > 600 else 844})
                page = ctx.new_page(); errs = []
                page.on("pageerror", lambda e: errs.append(str(e)[:200]))
                if not H.BIN:   # the Python fallback has no /api/sercomp: answer it in the page so the sheet can be checked
                    def sercomp(route):
                        u = route.request.url
                        body = OPTIONS if "/options" in u else PLAN
                        route.fulfill(status=200, content_type="application/json", body=json.dumps(body))
                    page.route("**/api/sercomp/**", sercomp)
                page.goto("http://localhost:%d/" % PORT)
                page.wait_for_function("!!(window.NimbusProwlarr && window.NimbusSeries)", timeout=30000)
                page.evaluate("document.getElementById('acct')?.remove()")
                page.wait_for_timeout(1500)

                page.evaluate(f"NimbusProwlarr.open({json.dumps(SHOW)})")
                page.wait_for_selector(".prow-sheet", timeout=20000); page.wait_for_timeout(2500)
                check(page, f"vpnpill_prowlarr_search_{tag}", ".prow-sheet"); close_all(page)

                page.evaluate(f"NimbusProwlarr.openFinder({json.dumps(SHOW)}, 'complete')")
                page.wait_for_selector(".prow-finder .prow-group .prow-result:not(.prow-sk)", timeout=60000)
                check(page, f"vpnpill_finder_{tag}", ".prow-finder"); close_all(page)

                page.evaluate(f"NimbusSeries.open({json.dumps(SHOW)})")
                page.wait_for_selector(".sc-sheet .sc-summary, .sc-sheet .sc-empty", timeout=20000)
                if page.query_selector(".sc-sheet .sc-pop"):
                    check(page, f"sercomp_popup_{tag}", ".sc-sheet")
                    page.click(".sc-pop .sc-keep")
                check(page, f"sercomp_plan_{tag}", ".sc-sheet")
                page.click(".sc-sheet .prow-more-f"); check(page, f"sercomp_more_{tag}", ".sc-sheet")
                page.click(".sc-sheet .sc-send"); page.wait_for_selector(".sc-pop .sc-yes")
                check(page, f"sercomp_confirm_{tag}", ".sc-sheet"); close_all(page)

                page.evaluate(f"NimbusRequests.openSheet({json.dumps(SHOW)})")
                page.wait_for_selector(".rq-sheet", timeout=10000)
                check(page, f"vpnpill_request_{tag}", ".rq-sheet"); close_all(page)

                page.evaluate(f"openModal({json.dumps(FILM)})"); page.wait_for_timeout(2000)
                check(page, f"vpnpill_title_{tag}", "#modal .md, #modal, .modal")
                close_all(page)

                for g in ("you", "playback", "watching", "appearance", "people", "sharing", "library", "downloads", "server", "danger"):
                    page.evaluate(f"location.hash = '#/settings/{g}'"); page.wait_for_timeout(1300)
                    check(page, f"vpnpill_settings_{g}_{tag}", "main, #settings, body")

                if errs: problems[f"errors_{tag}"] = errs[:5]; print("page errors:", errs[:5])
                ctx.close()
            b.close()
finally:
    H.stop_all()
n = sum(len(v) for v in problems.values())
print(f"\n{n} problems in {len(problems)} views")
json.dump(problems, open(os.path.join(SHOTS or ".", "ui_sweep.json"), "w"), indent=1)
sys.exit(min(n, 100))
