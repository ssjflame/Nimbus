"""Prowlarr search + grab, the episode / complete finder, /api/shows/missing and the VPN guard, over HTTP.
The Python server's own tests for these (episode finder, torrent grab, VPN guard), run against whichever server
NIMBUS_SERVER_BIN names (unset = the Python server), with a fake TMDB, two fake Prowlarrs and fake
scutil / route / open / xdg-open commands on PATH."""
import json, os, time, http.client, shutil, sys, subprocess, urllib.parse, urllib.request, stat
import harness as H
PORT, TMDB, PROW_EF, PROW_TB = 8581, 9581, 9582, 9583
Q = H.Q
F = "/tmp/nimbus_vpnfake_%d" % os.getpid(); APPS = F + "/Applications"
os.makedirs(APPS, exist_ok=True)
FAKEBIN = Q / "fakebin"
R = []
def rec(n, ok, info=""): R.append(bool(ok)); print(("PASS " if ok else "FAIL ") + n, "" if ok else info, flush=True)
def req(method, path, body=None, host="localhost:%d" % PORT, origin=None, ctype="application/json"):
    c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=90); h = {"Host": host}
    if body is not None: h["Content-Type"] = ctype
    if origin: h["Origin"] = origin
    c.request(method, path, body=json.dumps(body).encode() if body is not None else None, headers=h); r = c.getresponse(); d = r.read()
    try: return r.status, json.loads(d or b"null")
    except Exception: return r.status, d[:200]
def plog(): return json.loads(urllib.request.urlopen("http://127.0.0.1:%d/log" % PROW_EF).read())
NC = '* (Disconnected)   2A2B3C4D-1111-2222-3333-444455556666 VPN (com.protonvpn.mac) "ProtonVPN"   [VPN:com.protonvpn.mac]\n'
def reset(nc="", iface=None, apps=(), **flags):
    for n in os.listdir(F):
        p = os.path.join(F, n)
        if os.path.isfile(p): os.remove(p)
    shutil.rmtree(APPS, ignore_errors=True); os.makedirs(APPS)
    open(F + "/nc_list", "w").write(nc)
    if iface: open(F + "/iface", "w").write(iface)
    for a in apps: os.makedirs(os.path.join(APPS, a + ".app"))
    for k, v in flags.items():
        if v: open(os.path.join(F, k), "w").write("1")
def calls():
    try: return open(F + "/calls").read().splitlines()
    except OSError: return []
opened = lambda: [c for c in calls() if c.startswith("open ") and c.endswith(".torrent")]

# ---- setup: a show with gaps, linked to the fake TMDB's show 900 through info.json
lib = H.ENV / "prow_library"
shutil.rmtree(lib, ignore_errors=True)
for s, eps in ((1, (1, 2, 4)), (3, (1,))):
    d = lib / "shows" / "Fool Night" / ("Season %d" % s); d.mkdir(parents=True)
    for e in eps: (d / ("Fool.Night.S%02dE%02d.mkv" % (s, e))).write_bytes(os.urandom(4096))
(lib / "shows" / "Fool Night" / "info.json").write_text(json.dumps({"tmdb_id": 900, "title": "Fool Night", "year": 2024}))
(lib / "movies").mkdir()
for name, port in (("fake_tmdb_show.py", TMDB), ("fake_prowlarr_finder.py", PROW_EF), ("fake_prowlarr_grab.py", PROW_TB)):
    H.PROCS.append(subprocess.Popen([sys.executable, str(Q / name), str(port)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
H.wait_url("http://127.0.0.1:%d/3/tv/900" % TMDB); H.wait_url("http://127.0.0.1:%d/log" % PROW_EF)
for f in FAKEBIN.iterdir(): f.chmod(f.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
APP, env = H.make_app("prow", TMDB)
reset()
H.start_server(APP, env, PORT, library=lib, extra_env={"PATH": str(FAKEBIN) + os.pathsep + os.environ.get("PATH", ""), "VPNFAKE": F,
               "NIMBUS_VPN_PLATFORM": "mac", "NIMBUS_APPS_DIRS": APPS})
try:
    print("=== episode finder"); sys.stdout.flush()
    ID=urllib.parse.quote("shows/Fool Night")
    s,m=req("GET",f"/api/shows/missing?id={ID}")
    rec("missing endpoint", s==200 and m.get("matched"), (s,m))
    rec("missing = gap + new after newest", [(x["season"],x["episode"]) for x in m["missing"]]==[(3,3),(3,2),(1,3)], m.get("missing"))
    rec("new flags", m["newCount"]==2 and [x["new"] for x in m["missing"]]==[True,True,False])
    rec("unaired S03E04 not missing; next episode reported", m["next"]["episode"]==4 and all(x["episode"]!=4 or x["season"]!=3 for x in m["missing"]))
    rec("whole season 2 counted as earlier, not missing", m["earlierSeasons"]==[2])
    rec("banner label", m["label"]=="S03E02–E03", m["label"])
    s,x=req("GET",f"/api/shows/missing?id=nope"); rec("unknown id -> 400", s==400, s)
    s,x=req("GET",f"/api/shows/missing?id={ID}", host="192.168.1.9:8581"); rec("missing info readable from other devices", s==200)
    # Prowlarr not configured
    s,x=req("GET",f"/api/prowlarr/episode?id={ID}&season=3&episode=3"); rec("episode search before connecting -> 400", s==400 and "Connect" in x.get("error",""), (s,x))
    s,x=req("POST","/api/prowlarr/config",{"url":"http://127.0.0.1:%d" % PROW_EF,"key":"testkey"}); rec("connect fake Prowlarr", s==200 and x.get("configured"), x)
    s,e=req("GET",f"/api/prowlarr/episode?id={ID}&season=3&episode=3")
    titles=[r["title"] for r in e.get("results",[])]
    rec("episode search ok", s==200, (s,e))
    rec("only exact S03E03 releases of this show", titles and all(".S03E03." in t and t.startswith("Fool.Night.S03E03") for t in titles), titles)
    rec("other show + sample dropped", not any("Returns" in t or "SAMPLE" in t for t in titles), titles)
    rec("ranked: 1080p live first", titles[0]=="Fool.Night.S03E03.1080p.WEB.H264-GRP", titles)
    rec("queries SxxEyy + NxEE", e["queries"][:2]==["Fool Night S03E03","Fool Night 3x03"], e.get("queries"))
    rec("results carry download info, no raw urls", all(r.get("magnet") or r.get("grab") is not None for r in e["results"]) and all("_dl" not in r for r in e["results"]))
    n0=len(plog())
    s,e2=req("GET",f"/api/prowlarr/episode?id={ID}&season=3&episode=3"); rec("repeat search served from cache (no new Prowlarr hits)", s==200 and len(plog())==n0 and len(e2["results"])==len(e["results"]), (len(plog()),n0))
    s,p=req("GET",f"/api/prowlarr/episode?id={ID}&season=3&episode=3&packs=1")
    pt=[r["title"] for r in p.get("results",[])]
    rec("packs: season 3 pack and S01-S03 range found", "Fool.Night.S03.1080p.WEB-PACK" in pt and "Fool.Night.S01-S03.COMPLETE.1080p.BluRay.x265" in pt, pt)
    rec("packs: no single episodes, no S01-S02", not any("E0" in t for t in pt) and "Fool.Night.S01-S02.1080p.BluRay" not in pt, pt)
    s,c=req("GET",f"/api/prowlarr/complete?id={ID}")
    keys=[g["key"] for g in c.get("groups",[])]
    rec("complete ok", s==200 and c["seasons"]==3, (s,c))
    rec("complete groups ordered: all, partial range, seasons", keys[0]=="all" and "r1-2" in keys and keys.index("r1-2")<keys.index("s2") and "s3" in keys, keys)
    allg=[g for g in c["groups"] if g["key"]=="all"][0]
    rec("complete series group has S01-S03 COMPLETE first + Complete.Series", allg["results"][0]["title"].startswith("Fool.Night.S01-S03") and any("Complete.Series" in r["title"] for r in allg["results"]), [r["title"] for r in allg["results"]])
    rng=[g for g in c["groups"] if g["key"]=="r1-2"][0]
    rec("partial range flagged", rng["full"] is False and "partial" in rng["results"][0]["chip"], rng)
    rec("no single-episode releases in complete finder", all("E0" not in r["title"] for g in c["groups"] for r in g["results"]))
    rec("complete queries include complete + range + per season", {"Fool Night complete","Fool Night S01-S03","Fool Night S01","Fool Night S03"} <= set(c["queries"]), c["queries"])
    s,c1=req("GET",f"/api/prowlarr/complete?id={ID}&season=2"); rec("complete for one season", s==200 and any(g["key"]=="s2" for g in c1["groups"]), c1)
    s,x=req("GET",f"/api/prowlarr/complete?id={ID}", host="192.168.1.9:8581"); rec("complete: non-localhost refused", s==403, s)
    s,x=req("GET",f"/api/prowlarr/episode?id={ID}&season=3&episode=3", origin="http://evil.example"); rec("episode: foreign Origin refused", s==403, s)
    s,x=req("GET",f"/api/prowlarr/episode?id={ID}&season=x&episode=3"); rec("bad season -> 400", s==400, s)

    print("=== grab"); reset()
    req("POST","/api/prowlarr/config",{"clear":True})
    req("POST","/api/vpn/settings",{"mode":"off"})   # VPN guard has its own tests (qa-vpn)
    s,j=req("POST","/api/prowlarr/config",{"url":"http://127.0.0.1:%d" % PROW_TB,"key":"testkey"}); rec("connect fake Prowlarr", s==200 and j.get("configured"), j)
    s,j=req("GET","/api/prowlarr/search?q=Movie&kind=movie&year=2025"); rec("search ok", s==200 and len(j.get("results",[]))>=5, s)
    rows={r["title"].split("-")[-1]: r for r in j.get("results",[])}
    rec("torrent with same-host downloadUrl gets grab id", bool(rows.get("AAA",{}).get("grab")))
    rec("magnet result keeps magnet and gets a grab id too", rows.get("BBB",{}).get("magnet","").startswith("magnet:") and bool(rows["BBB"].get("grab")))   # prowlarr.py _attach: a device can ask a server to open it
    rec("foreign-host downloadUrl gets no grab id", rows.get("FOREIGN",{}).get("grab")=="", rows.get("FOREIGN"))
    rec("usenet result gets no grab id", rows.get("USENET",{}).get("grab")=="", rows.get("USENET"))
    rec("raw downloadUrl never sent to the page", all("_dl" not in r and "downloadUrl" not in r for r in j.get("results",[])))
    s,g=req("POST","/api/prowlarr/grab",{"id":rows["AAA"]["grab"]}); time.sleep(0.5)
    opened_now=opened()
    rec("grab ok -> opened", s==200 and g.get("opened") is True, g)
    rec(".torrent saved in data/torrents and opened with default app", len(opened_now)==1 and "/data/torrents/" in opened_now[0] and os.path.getsize(opened_now[0][5:])>50, opened_now)
    s,g=req("POST","/api/prowlarr/grab",{"id":rows["MAG"]["grab"]}); rec("Prowlarr redirect to magnet -> returns magnet", s==200 and g.get("magnet","").startswith("magnet:?xt=urn:btih:"), g)
    s,g=req("POST","/api/prowlarr/grab",{"id":rows["BIG"]["grab"]}); rec("oversize torrent rejected", s==502 and "large" in g.get("error",""), (s,g))
    s,g=req("POST","/api/prowlarr/grab",{"id":rows["BAD"]["grab"]}); rec("non-torrent body rejected", s==502 and "valid" in g.get("error",""), (s,g))
    s,g=req("POST","/api/prowlarr/grab",{"id":"nope"}); rec("unknown id rejected (400)", s==400 and "expired" in g.get("error",""), (s,g))
    s,g=req("POST","/api/prowlarr/grab",{"id":rows["AAA"]["grab"]}, host="192.168.1.5:8581"); rec("non-localhost Host refused", s==403, s)
    s,g=req("POST","/api/prowlarr/grab",{"id":rows["AAA"]["grab"]}, origin="http://evil.example"); rec("foreign Origin refused", s==403, s)
    s,g=req("POST","/api/prowlarr/grab","x", ctype="text/plain"); rec("non-JSON refused", s==400, s)
    s,g=req("POST","/api/prowlarr/grab",{"url":"http://127.0.0.1:%d/1/download?link=ok" % PROW_TB}); rec("arbitrary URL not accepted", s==400, (s,g))
    n=len(opened())
    rec("only the one valid grab opened anything", n==1, n)

    print("=== VPN guard")
    req("POST","/api/prowlarr/config",{"clear":True})
    reset()
    s, j = req("POST", "/api/vpn/settings", {"mode": "auto", "target": "", "wait": 6, "qbt": {"clear": True}}); rec("settings reset", s == 200, (s, j))
    s, j = req("GET", "/api/vpn/status"); rec("status: nothing found -> off, ask by default", s == 200 and j["active"] is False and j["mode"] == "ask" and j["canConnect"] is False and j["platform"] == "mac", j)
    reset(nc=NC, apps=("Mullvad VPN",))
    s, j = req("GET", "/api/vpn/status"); rec("status lists services + apps, default becomes require", j["mode"] == "require" and [x["name"] for x in j["services"]] == ["ProtonVPN"] and j["apps"] == ["Mullvad VPN"] and j["target"] == {"kind": "service", "name": "ProtonVPN"}, j)
    reset(nc=NC, iface="utun4")
    s, j = req("GET", "/api/vpn/status"); rec("status: active with interface", j["active"] and j["interface"] == "utun4", j)

    # Prowlarr + guard on grab
    s, j = req("POST", "/api/prowlarr/config", {"url": "http://127.0.0.1:%d" % PROW_TB, "key": "testkey"}); rec("connect fake Prowlarr", s == 200 and j.get("configured"), j)
    def search():
        s, j = req("GET", "/api/prowlarr/search?q=Movie&kind=movie&year=2025"); return {r["title"].split("-")[-1]: r for r in j.get("results", [])}
    rows = search(); rec("search gives a grab id", bool(rows.get("AAA", {}).get("grab")), rows.get("AAA"))
    s, e = req("POST", "/api/vpn/ensure", {"kind": "grab"}); rec("ensure ok while VPN is on", s == 200 and e["ok"] and e["active"], e)
    n = len(opened()); s, g = req("POST", "/api/prowlarr/grab", {"id": rows["AAA"]["grab"]}); time.sleep(0.4)
    rec("VPN on: grab opens the .torrent", s == 200 and g.get("opened") and len(opened()) == n + 1, (s, g, opened()))

    reset(nc=NC); req("POST", "/api/vpn/settings", {"wait": 5}); rows = search()
    t = time.time(); s, e = req("POST", "/api/vpn/ensure", {"kind": "grab"})
    rec("require: VPN won't connect -> ensure says no after the wait", s == 200 and not e["ok"] and e["applies"] and e["started"] and e["tried"]["name"] == "ProtonVPN" and 3 < time.time() - t < 12, (e, time.time() - t))
    rec("scutil --nc start was used", "scutil --nc start ProtonVPN" in calls())
    s, g = req("POST", "/api/prowlarr/grab", {"id": rows["AAA"]["grab"]}); time.sleep(0.3)
    rec("VPN off: grab refused with 409 + vpn flag, nothing opened", s == 409 and g.get("vpn") is True and not opened(), (s, g, opened()))
    s, g = req("POST", "/api/prowlarr/grab", {"id": rows["AAA"]["grab"], "anyway": True}); time.sleep(0.4)
    rec("'Download anyway once' opens it", s == 200 and g.get("opened") and len(opened()) == 1, (s, g))
    s, g = req("POST", "/api/prowlarr/grab", {"id": rows["AAA"]["grab"], "anyway": "yes"}); rec("anyway must be a real true", s == 409, s)

    reset(nc=NC, start_connects=True); rows = search()
    s, e = req("POST", "/api/vpn/ensure", {"kind": "magnet"}); rec("require: auto-connect succeeds -> ok", s == 200 and e["ok"] and e["active"] and e["name"] == "ProtonVPN", e)
    s, g = req("POST", "/api/prowlarr/grab", {"id": rows["AAA"]["grab"]}); rec("then grab goes through without 'anyway'", s == 200 and g.get("opened"), (s, g))

    reset(apps=("ProtonVPN",), app_connects=True)
    s, e = req("POST", "/api/vpn/connect", {}); rec("Connect now with only an app: opened in background, becomes active", s == 200 and e["active"] and e["tried"] == {"kind": "app", "name": "ProtonVPN"} and "open -g -a ProtonVPN" in calls(), (e, calls()[-3:]))

    reset(nc=NC, start_connects=True); req("POST", "/api/vpn/settings", {"mode": "ask"}); rows = search()
    s, e = req("POST", "/api/vpn/ensure", {"kind": "grab"}); rec("ask: reports ask, starts nothing", not e["ok"] and e.get("ask") and not any("start" in c for c in calls()), (e, calls()))
    s, g = req("POST", "/api/prowlarr/grab", {"id": rows["AAA"]["grab"]}); rec("ask + VPN off: grab still needs the person's answer", s == 409, s)
    s, e = req("POST", "/api/vpn/ensure", {"kind": "grab", "connect": True}); rec("ask: Connect VPN & retry", e["ok"] and e["active"], e)

    reset(nc=NC); req("POST", "/api/vpn/settings", {"mode": "off"}); rows = search()
    s, e = req("POST", "/api/vpn/ensure", {"kind": "grab"}); rec("off: ensure ok, not applicable", e["ok"] and not e["applies"], e)
    s, g = req("POST", "/api/prowlarr/grab", {"id": rows["AAA"]["grab"]}); rec("off: grab unguarded", s == 200 and g.get("opened"), (s, g))
    req("POST", "/api/vpn/settings", {"mode": "auto"})

    # who may call what (no accounts: this computer only)
    for path, m, body in (("/api/vpn/status", "GET", None), ("/api/vpn/qbt", "GET", None), ("/api/vpn/ensure", "POST", {"kind": "grab"}), ("/api/vpn/settings", "POST", {"mode": "off"}),
                          ("/api/vpn/connect", "POST", {}), ("/api/vpn/qbt/bind", "POST", {})):
        s, j = req(m, path, body, host="192.168.1.5:8581"); rec(f"LAN Host refused: {m} {path}", s == 403, (s, j))
        s, j = req(m, path, body, origin="http://evil.example"); rec(f"foreign Origin refused: {m} {path}", s == 403, (s, j))
    s, j = req("GET", "/api/vpn/status"); rec("refused calls changed nothing", j["mode"] == "require", j["mode"])
    s, j = req("POST", "/api/vpn/nope", {}); rec("unknown endpoint 404", s == 404, s)
    s, j = req("POST", "/api/vpn/settings", {"mode": "weird"}); rec("bad settings -> 400 with a message", s == 400 and "Require" in j.get("error", ""), (s, j))
    s, j = req("POST", "/api/vpn/settings", {"qbt": {"url": "http://example.com:8080"}}); rec("qBittorrent must be on this computer (400)", s == 400 and "this computer" in j.get("error", ""), (s, j))
    s, j = req("POST", "/api/vpn/qbt/bind", {}); rec("bind without qBittorrent set up -> 400", s == 400, (s, j))
    s, j = req("POST", "/api/vpn/settings", {"qbt": {"url": "http://localhost:9", "user": "a", "pass": "secret-pw"}})
    rec("qbt saved, password not echoed", s == 200 and j["qbt"]["hasPassword"] and "secret-pw" not in json.dumps(j), j.get("qbt"))
    cfg = json.load(open(APP / "config.json")); rec("config: password at top level for backup redaction", cfg.get("qbt_password") == "secret-pw" and "pass" not in cfg["vpn"]["qbt"], cfg.get("vpn"))
    s, j = req("GET", "/api/vpn/qbt"); rec("qbt status: unreachable is a friendly error", s == 200 and j["configured"] and not j["reachable"] and j.get("error"), j)
    reset(nc=NC, iface="utun4"); s, j = req("POST", "/api/vpn/qbt/bind", {}); rec("bind with qBittorrent closed -> 502 friendly", s == 502 and "qBittorrent" in j.get("error", ""), (s, j))
    req("POST", "/api/vpn/settings", {"qbt": {"clear": True}, "wait": 25})

finally:
    H.stop_all(); shutil.rmtree(F, ignore_errors=True)
print(f"\n{sum(R)} passed, {len(R) - sum(R)} failed"); sys.exit(0 if all(R) else 1)
