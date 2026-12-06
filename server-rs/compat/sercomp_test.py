""""Complete this series" (Rust core only): plan the fewest downloads for every missing episode of a show, matching
the filters, with relaxation suggestions, then add them all to qBittorrent (Web UI) or the default torrent app.
Runs against NIMBUS_SERVER_BIN with a fake TMDB (show 900), a fake Prowlarr with series releases, a fake
qBittorrent Web UI and fake open / xdg-open commands on PATH."""
import json, os, time, http.client, shutil, sys, subprocess, urllib.parse, urllib.request, stat
import harness as H
if not H.BIN:
    print("sercomp is Rust-only: set NIMBUS_SERVER_BIN"); sys.exit(2)
PORT, TMDB, PROW, QBT, PROWB, PROWC = 8591, 9591, 9592, 9593, 9594, 9595
F = "/tmp/nimbus_sercomp_%d" % os.getpid(); os.makedirs(F, exist_ok=True)
R = []
def rec(n, ok, info=""): R.append(bool(ok)); print(("PASS " if ok else "FAIL ") + n, "" if ok else info, flush=True)
def req(method, path, body=None, host="localhost:%d" % PORT, origin=None, ctype="application/json"):
    c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=90); h = {"Host": host}
    if body is not None: h["Content-Type"] = ctype
    if origin: h["Origin"] = origin
    c.request(method, path, body=json.dumps(body).encode() if body is not None else None, headers=h); r = c.getresponse(); d = r.read()
    try: return r.status, json.loads(d or b"null")
    except Exception: return r.status, d[:200]
def get(port, path): return json.loads(urllib.request.urlopen("http://127.0.0.1:%d%s" % (port, path)).read())
def calls():
    try: return open(F + "/calls").read().splitlines()
    except OSError: return []
def wait(job, phases=("ready", "done", "cancelled"), t=60):
    end = time.time() + t; s = None
    while time.time() < end:
        _, s = req("GET", "/api/sercomp/job?job=" + job)
        if s and s.get("phase") in phases: return s
        time.sleep(0.3)
    return s
def titles(st): return sorted(p["title"] for p in st["plan"]["picks"])

lib = H.ENV / "sercomp_library"
shutil.rmtree(lib, ignore_errors=True)
for s, eps in ((1, (1, 2)), (3, (1,))):
    d = lib / "shows" / "Fool Night" / ("Season %d" % s); d.mkdir(parents=True)
    for e in eps: (d / ("Fool.Night.S%02dE%02d.mkv" % (s, e))).write_bytes(os.urandom(4096))
(lib / "shows" / "Fool Night" / "info.json").write_text(json.dumps({"tmdb_id": 900, "title": "Fool Night", "year": 2024}))
(lib / "movies").mkdir()
for name, port in (("fake_tmdb_show.py", TMDB), ("fake_prowlarr_series.py", PROW), ("fake_qbt.py", QBT)):
    H.PROCS.append(subprocess.Popen([sys.executable, str(H.Q / name), str(port)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
# scenario b on its own port: the server caches searches per Prowlarr URL, so a fresh URL means fresh searches
H.PROCS.append(subprocess.Popen([sys.executable, str(H.Q / "fake_prowlarr_series.py"), str(PROWB), "b"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
H.wait_url("http://127.0.0.1:%d/log" % PROWB)
H.PROCS.append(subprocess.Popen([sys.executable, str(H.Q / "fake_prowlarr_series.py"), str(PROWC), "titles"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
H.wait_url("http://127.0.0.1:%d/log" % PROWC)
H.wait_url("http://127.0.0.1:%d/3/tv/900" % TMDB); H.wait_url("http://127.0.0.1:%d/log" % PROW); H.wait_url("http://127.0.0.1:%d/added" % QBT)
FAKEBIN = H.Q / "fakebin"
for f in FAKEBIN.iterdir(): f.chmod(f.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
APP, env = H.make_app("sercomp", TMDB, extra_cfg={"vpn": {"mode": "off", "qbt": {"url": "http://127.0.0.1:%d" % QBT, "category": "tv"}}})
H.start_server(APP, env, PORT, library=lib, extra_env={"PATH": str(FAKEBIN) + os.pathsep + os.environ.get("PATH", ""), "VPNFAKE": F,
               "NIMBUS_VPN_PLATFORM": "mac"})
ID = "shows/Fool Night"
try:
    s, o = req("GET", "/api/sercomp/options")
    rec("options: filter labels + pack kinds", s == 200 and "2160p / 4K" in o["labels"]["resolution"] and "Dolby Vision" in o["labels"]["range"] and "Season pack" in o["packs"], (s, o))
    s, x = req("POST", "/api/sercomp/start", {"id": ID})
    rec("start before Prowlarr is connected -> 400", s == 400 and "Prowlarr" in x.get("error", ""), (s, x))
    s, x = req("POST", "/api/prowlarr/config", {"url": "http://127.0.0.1:%d" % PROW, "key": "testkey"}); rec("connect fake Prowlarr", s == 200 and x.get("configured"), x)
    s, x = req("POST", "/api/sercomp/start", {"id": ID}, host="192.168.1.9:%d" % PORT); rec("another device (no accounts) refused", s == 403, s)
    s, x = req("POST", "/api/sercomp/start", {"id": ID}, origin="http://evil.example"); rec("foreign Origin refused", s == 403, s)
    s, x = req("POST", "/api/sercomp/start", "x", ctype="text/plain"); rec("non-JSON refused", s == 400, s)
    s, x = req("POST", "/api/sercomp/start", {"id": "shows/Nope"}); rec("unknown show -> 400", s == 400, (s, x))

    print("=== plan with 4K"); sys.stdout.flush()
    s, st = req("POST", "/api/sercomp/start", {"id": ID, "filter": {"resolution": "2160p / 4K", "strict": ["resolution"]}})
    rec("start -> job searching", s == 200 and st.get("job") and st["phase"] in ("searching", "ready"), (s, st))
    job = st["job"]
    st = wait(job)
    rec("search finishes -> ready", st and st["phase"] == "ready", st and st.get("phase"))
    p = st["plan"]
    rec("9 missing episodes (gaps, a whole season, new ones; unaired not counted)", p["counts"]["missing"] == 9, p["counts"])
    rec("already downloading in qBittorrent counted, not planned again", p["counts"]["busy"] == 1 and p["busy"][0]["title"].startswith("Fool.Night.S03E03.2160p"), p["busy"])
    rec("picks: S02 4K pack + S01E03 + S03E02 (4K only)", titles(st) == ["Fool.Night.S01E03.2160p.WEB-DL.H265-GRP", "Fool.Night.S02.2160p.WEB-DL.DDP5.1.HDR.H265-GRP", "Fool.Night.S03E02.2160p.WEB-DL.H265-GRP"], titles(st))
    pk = [x for x in p["picks"] if x["kind"] == "Season 2"]
    rec("season pack fills all 5 of season 2, labelled", pk and pk[0]["fills"] == 5 and pk[0]["covers"] == "S02E01–E05" and "2160p / 4K" in pk[0]["tags"]["resolution"], pk)
    rec("other show and sample never planned", not any("Returns" in t or "SAMPLE" in t for t in titles(st)))
    rec("totals: torrents + size", p["torrents"] == 3 and p["totalSize"] == 28_000_000_000, (p["torrents"], p["totalSize"]))
    rec("S01E04 has no 4K release -> unmatched (searched)", [(u["season"], u["episode"], u["searched"]) for u in p["unmatched"]] == [(1, 4, True)], p["unmatched"])
    log = get(PROW, "/log")
    rec("searched complete, range, each season, then only the uncovered episode", {"Fool Night complete", "Fool Night S01-S03", "Fool Night S01", "Fool Night S02", "Fool Night S03", "Fool Night S01E04"} <= set(log) and not any(t in log for t in ("Fool Night S02E01", "Fool Night S01E03")), log)
    sg = p["suggestions"]
    rec("strict 4K: first suggestion is to take the next best for this episode", sg and sg[0]["key"] == "prefer" and sg[0]["value"] == "resolution" and sg[0]["finds"] == 1 and "resolution" not in sg[0]["filter"].get("strict", []), sg)
    sg = [x for x in sg if x["key"] == "resolution" and x["value"] == "1080p"]
    rec("suggestion: allow 1080p for this episode -> finds it", sg and sg[0]["finds"] == 1 and sg[0]["filter"]["resolution"] == "1080p" and "1080p" in sg[0]["text"], sg)
    rec("no download links in the answer", "magnet:" not in json.dumps(st) and "/download" not in json.dumps(st))
    s, again = req("GET", "/api/sercomp/job?id=" + urllib.parse.quote(ID)); rec("job found again by show (closing the page doesn't lose it)", s == 200 and again.get("job") == job, again.get("job"))
    n0 = len(get(PROW, "/log"))
    s, st2 = req("POST", "/api/sercomp/plan", {"job": job, "overrides": [{"eps": sg[0]["episodes"], "filter": sg[0]["filter"]}]})
    rec("accept the suggestion: re-planned instantly, nothing unmatched", s == 200 and st2["plan"]["counts"]["unmatched"] == 0 and st2["plan"]["torrents"] == 4 and "Fool.Night.S01E04.1080p.WEB-DL.H264-GRP" in titles(st2), (s, st2.get("plan", {}).get("counts")))
    rec("re-plan ran no new searches", len(get(PROW, "/log")) == n0)
    s, st3 = req("POST", "/api/sercomp/plan", {"job": job, "filter": {"resolution": "2160p / 4K", "pack": "Single episodes", "strict": ["resolution"]}, "overrides": []})
    sg3 = st3["plan"]["suggestions"]
    rec("singles only: season 2 has no single releases -> suggestion to allow packs finds 5", st3["plan"]["counts"]["unmatched"] == 6 and any(x["key"] == "pack" and x["finds"] == 5 for x in sg3), (st3["plan"]["counts"], sg3))
    s, st4 = req("POST", "/api/sercomp/plan", {"job": job, "filter": {"resolution": "2160p / 4K", "strict": ["resolution"]}, "overrides": [{"eps": [[1, 4]], "filter": {"resolution": "1080p"}}], "skip": [[3, 2]]})
    rec("skip an episode", st4["plan"]["counts"]["skipped"] == 1 and "Fool.Night.S03E02.2160p.WEB-DL.H265-GRP" not in titles(st4), st4["plan"]["counts"])
    req("POST", "/api/sercomp/plan", {"job": job, "skip": []})

    print("=== add all to qBittorrent")
    s, sent = req("POST", "/api/sercomp/send", {"job": job})
    rec("send accepted", s == 200 and sent.get("phase") in ("sending", "done"), (s, sent))
    st = wait(job, ("done", "ready"))
    rec("send done: 4 added, none failed", st["phase"] == "done" and st["send"]["sent"] == 4 and st["send"]["failed"] == [] and st["send"]["via"] == "qbittorrent", st.get("send"))
    added = get(QBT, "/added")
    rec("qBittorrent got 3 magnets in one call + the .torrent file as multipart, category kept", len([u for u in added["urls"] if u.startswith("magnet:")]) == 3 and added["files"] and added["files"][0] > 50 and "tv" in added["category"], added)
    s, x = req("POST", "/api/sercomp/send", {"job": job}); rec("sending twice refused", s == 409, s)
    rec("nothing opened in the default app while the Web UI works", not calls(), calls())

    print("=== no Web UI: the default torrent app")
    s, x = req("POST", "/api/vpn/settings", {"qbt": {"clear": True}}); rec("qBittorrent Web UI removed", s == 200, (s, x))
    s, st = req("POST", "/api/sercomp/start", {"id": ID, "filter": {"resolution": "1080p", "source": "WEB-DL", "strict": ["resolution", "source"]}})
    job2 = st["job"]; rec("a new plan for the same show", job2 and job2 != job, st.get("job"))
    st = wait(job2)
    rec("1080p WEB-DL: only S01E04 matches; S02 BluRay pack suggested as another source", titles(st) == ["Fool.Night.S01E04.1080p.WEB-DL.H264-GRP"] and any(x["key"] == "source" and x["value"] == "Blu-ray" and x["finds"] == 5 for x in st["plan"]["suggestions"]), (titles(st), st["plan"]["suggestions"]))
    s, x = req("POST", "/api/sercomp/send", {"job": job2}); st = wait(job2, ("done", "ready"))
    rec("opened in the default torrent app", st["send"]["sent"] == 1 and st["send"]["via"] == "app" and any(c.startswith("open ") and c.endswith(".torrent") for c in calls()), (st.get("send"), calls()))


    print("=== best available: a 720p season pack loses to 4K singles; prefer vs strict; total-size limit")
    s, x = req("POST", "/api/prowlarr/config", {"url": "http://127.0.0.1:%d" % PROWB, "key": "testkey"})
    s, x = req("POST", "/api/sercomp/cancel", {"job": job2})
    s, st = req("POST", "/api/sercomp/start", {"id": ID, "filter": {}}); jb = st["job"]; st = wait(jb)
    p = st["plan"]; t = titles(st)
    rec("default = highest: season 2 as five 4K singles, not the 720p pack", sum(1 for x in t if x.startswith("Fool.Night.S02E") and "2160p" in x) == 5 and "Fool.Night.S02.720p.WEB-DL.x264-PACK" not in t, t)
    rec("the 4K singles were found by single-episode searches (pack looked worse than other episodes)", any(q.startswith("Fool Night S02E0") for q in get(PROWB, "/log")), get(PROWB, "/log"))
    rec("nothing unmatched; S01E04 in 1080p (the best there is)", p["counts"]["unmatched"] == 0 and "Fool.Night.S01E04.1080p.WEB-DL.H264-GRP" in t, p["counts"])
    q = p.get("quality") or {}
    rec("summary groups by picture, no 'short' without an asked target", q.get("text", "").startswith("8 episodes in 2160p / 4K") and not any(g["short"] for g in q.get("groups", [])), q)
    s, st = req("POST", "/api/sercomp/plan", {"job": jb, "filter": {"resolution": "2160p / 4K"}})
    q = st["plan"]["quality"]
    rec("4K preferred: summary '8 in 4K, 1 in 1080p (no 4K found)', nothing unmatched", st["plan"]["counts"]["unmatched"] == 0 and "1 in 1080p (no 2160p / 4K found)" in q["text"] and any(g["short"] and g["label"] == "1080p" for g in q["groups"]), q)
    rec("the short pick is badged in the plan", any(x.get("short") == ["resolution"] for x in st["plan"]["picks"] if x["title"].startswith("Fool.Night.S01E04")), [x.get("short") for x in st["plan"]["picks"]])
    s, st = req("POST", "/api/sercomp/plan", {"job": jb, "filter": {"resolution": "2160p / 4K", "strict": ["resolution"]}})
    rec("4K strict: S01E04 left unmatched instead", st["plan"]["counts"]["unmatched"] == 1, st["plan"]["counts"])
    s, st = req("POST", "/api/sercomp/plan", {"job": jb, "filter": {"resolution": "720p"}})
    rec("720p asked: the season pack is the best fit now", "Fool.Night.S02.720p.WEB-DL.x264-PACK" in titles(st), titles(st))
    s, st = req("POST", "/api/sercomp/plan", {"job": jb, "filter": {"maxTotal": 20}})
    p = st["plan"]
    rec("total-size limit 20 GB: plan kept under it, and it says what changed", p["totalSize"] <= 20_000_000_000 and p.get("limited") and "size limit" in p["limited"]["text"], (p["totalSize"], p.get("limited")))
    s, st = req("POST", "/api/sercomp/plan", {"job": jb, "filter": {}})
    rec("no limit: back to the best quality (34 GB), nothing silently dropped", st["plan"]["totalSize"] == 34_000_000_000 and not st["plan"].get("limited"), st["plan"]["totalSize"])
    rec("plenty of space: storage block says it fits and offers nothing", st["plan"]["storage"] is None or (st["plan"]["storage"]["fits"] and not st["plan"]["storage"]["options"]), st["plan"].get("storage"))
    req("POST", "/api/prowlarr/config", {"url": "http://127.0.0.1:%d" % PROW, "key": "testkey"})

    print("=== VPN guard, cancel")
    s, x = req("POST", "/api/vpn/settings", {"mode": "require"})
    s, st = req("POST", "/api/sercomp/start", {"id": ID, "filter": {}}); job3 = st["job"]; st = wait(job3)
    s, x = req("POST", "/api/sercomp/send", {"job": job3}); rec("VPN required and off -> 409 with vpn flag", s == 409 and x.get("vpn") is True, (s, x))
    s, x = req("POST", "/api/sercomp/cancel", {"job": job3}); rec("cancel a finished plan forgets it", s == 200 and x.get("forgotten"), x)
    s, x = req("GET", "/api/sercomp/job?job=" + job3); rec("forgotten job is gone", s == 200 and x.get("job") is None, x)
    s, x = req("POST", "/api/sercomp/plan", {"job": "nope"}); rec("unknown job -> 404", s == 404, s)
    req("POST", "/api/vpn/settings", {"mode": "off"})
    print("=== search title spelling and alias override")
    req("POST", "/api/prowlarr/config", {"url": "http://127.0.0.1:%d" % PROWC, "key": "testkey"})
    manual = urllib.parse.urlencode({"q": "The Queen’s Gambit", "kind": "show"})
    s, found = req("GET", "/api/prowlarr/search?" + manual)
    rec("manual search reports the spelling that found the release", s == 200 and found["query"] == "Queens Gambit" and len(found["results"]) == 1, found)
    s, started = req("POST", "/api/sercomp/start", {"id": ID, "searchTitle": "Fóol Night’s Story"})
    st = wait(started["job"])
    tried = get(PROWC, "/log")
    rec("planner tries the override, then its normalized spelling", any(q.startswith("Fóol Night’s Story ") for q in tried) and any(q.startswith("Fool Nights Story ") for q in tried), tried)
    rec("override is saved and can match an alternate title for the same episodes",
        st["searchTitle"] == "Fóol Night’s Story" and "Fool.Nights.Story.S02.1080p.WEB-DL" in titles(st) and st["recentQueries"], st)
    saved = os.listdir(APP / "data" / "sercomp")
    rec("plans saved on disk without download links", saved and not any("magnet:" in open(APP / "data" / "sercomp" / n).read() or "/download" in open(APP / "data" / "sercomp" / n).read() for n in saved), saved)
finally:
    H.stop_all(); shutil.rmtree(F, ignore_errors=True)
print(f"\n{sum(R)} passed, {len(R) - sum(R)} failed"); sys.exit(0 if all(R) else 1)
