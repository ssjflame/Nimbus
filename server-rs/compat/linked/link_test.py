import json, sys, time, hashlib, hmac, urllib.parse
import rig
from rig import get, post, req, wait
P = F = 0
def ok(name, cond, extra=""):
    global P, F
    if cond: P += 1; print("  PASS", name)
    else: F += 1; print("  FAIL", name, extra)
def titles(n): return get(n, "/api/library")[1].get("titles", [])
def by(n, title): return next((t for t in titles(n) if t["title"] == title), None)

rig.build()
try:
    for n in "ABC": rig.start(n)
    print("== before linking")
    ok("A sees only its own 4 titles", len(titles("A")) == 4, str([t["title"] for t in titles("A")]))
    st, s = get("A", "/api/link/status")
    ok("status lists nearby servers by name, no peers", st == 200 and len(s["nearby"]) == 2 and not s["peers"], str(s))
    st, info = get("B", "/api/link/info")
    idB = info["id"]; idA = get("A", "/api/link/info")[1]["id"]; idC = get("C", "/api/link/info")[1]["id"]

    print("== link A-B with a code")
    st, code = post("B", "/api/link/code")
    ok("B shows a 6-digit code + QR + link", st == 200 and len(code["code"].replace(" ", "")) == 6 and "<svg" in code.get("qr", "") and code["link"].startswith("nimbus://link"), str(code)[:200])
    st, j = post("A", "/api/link/join", {"code": "000000" if code["code"].replace(" ", "") != "000000" else "111111"})
    ok("wrong code refused with a clear message", st == 400 and "code" in j.get("error", "").lower(), str(j))
    st, j = post("A", "/api/link/join", {"code": code["code"]})
    ok("right code links (no address typed)", st == 200 and j.get("ok") and j["peer"]["id"] == idB, str(j))
    st, j2 = post("A", "/api/link/join", {"code": code["code"]})
    ok("code is single use", st == 400, str(j2))
    ok("both sides list each other as active", wait(lambda: get("A", "/api/link/status")[1]["peers"][0]["status"] == "active" and get("B", "/api/link/status")[1]["peers"][0]["id"] == idA))
    ok("A shows B online on the home network", wait(lambda: get("A", "/api/link/status")[1]["peers"][0]["via"] == "lan"), str(get("A", "/api/link/status")[1]["peers"]))

    print("== merged library")
    ok("A now has B's titles", wait(lambda: by("A", "Beta") is not None))
    ta = {t["title"]: t for t in titles("A")}
    ok("merged count: Alpha, Shared Film, Split Show, Beta, No Id Film, Peer Show", sorted(ta) == ["Alpha", "Beta", "Gamma", "No Id Film", "Peer Show", "Shared Film", "Split Show"], str(sorted(ta)))
    sf = ta["Shared Film"]
    ok("same film on both = one title with two sources", len(sf.get("sources", [])) == 2 and sf["sources"][0]["server"] == "local" and sf["sources"][1]["server"] == idB, str(sf.get("sources")))
    ok("local copy is the default source", sf["video"].startswith("/media/") and not sf["videoPath"].startswith("linked:"))
    ok("peer source carries quality (4K) and size", sf["sources"][1]["quality"] == "4K" and sf["sources"][1]["size"] > 1000000, str(sf["sources"][1]))
    vs = sf.get("versions", [])
    ok("versions: this device's copy is the default, labelled", len(vs) == 2 and vs[0]["selected"] and vs[0]["here"] and vs[0]["label"].startswith("720p · ") and vs[1]["label"].startswith("4K · ") and not vs[1]["selected"], str([(v.get("label"), v.get("selected")) for v in vs]))
    ok("servers chip data on the shared film", [s["name"] for s in sf.get("servers", [])] and len(sf["servers"]) == 2, str(sf.get("servers")))
    ss = ta["Split Show"]
    eps = [(e["season"], e["episode"], e.get("server")) for e in ss["episodes"]]
    ok("split show merged: S1E1,S1E2 local + S2E1,S2E2 from B, no duplicate", eps == [(1, 1, None), (1, 2, None), (2, 1, idB), (2, 2, idB)], str(eps))
    ok("split show seasons [1,2]", ss["seasons"] == [1, 2])
    be = ta["Beta"]
    ok("peer-only film: linked id + proxied urls", be["id"].startswith("linked:%s/" % idB) and be["video"].startswith("/linked/%s/media/" % idB) and be.get("linked") == idB, str(be["id"]) + " " + str(be["video"]))
    ok("peer-only film subtitles are proxied urls", be["subtitles"] and all(str(s.get("url", s.get("src", ""))).startswith("/linked/") for s in be["subtitles"]), str(be["subtitles"]))
    wait(lambda: any(t["title"] == "Alpha" for t in titles("B")), 15)
    tb = {t["title"]: t for t in titles("B")}
    ok("B sees A's titles too (Alpha) and its own once", "Alpha" in tb and len(tb) == 7, str(sorted(tb)))
    ok("find by linked id works (title lookups)", get("A", "/api/markers?id=" + urllib.parse.quote(be["videoPath"]))[0] in (200, 404))

    print("== streaming through the home server")
    st, b, h = req("A", "GET", be["video"], raw=True, headers={"Range": "bytes=0-99"})
    ok("proxied range 0-99 -> 206 + 100 bytes", st == 206 and len(b) == 100 and h.get("Content-Range", "").startswith("bytes 0-99/"), "%s %s %s" % (st, len(b), h))
    src = (rig.Q / "env/B/lib/movies/Beta (2002)/Beta (2002).mkv").read_bytes()
    st, b2, h2 = req("A", "GET", be["video"], raw=True, headers={"Range": "bytes=1000-5999"})
    ok("proxied bytes match the file on B", st == 206 and b2 == src[1000:6000])
    st, b3, h3 = req("A", "GET", be["video"], raw=True)
    ok("proxied full file identical", st == 200 and b3 == src)
    st, b4, _ = req("A", "HEAD", be["video"], raw=True)
    ok("HEAD works", st == 200 and b4 == b"")
    sub = be["subtitles"][0]; surl = sub.get("url") or sub.get("src")
    st, b5, _ = req("A", "GET", surl, raw=True)
    ok("subtitle through the home server", st == 200 and b"Hello from Beta" in b5, str(b5[:80]))
    st, j = get("A", "/api/subs/list?video=" + urllib.parse.quote(be["videoPath"]))
    ok("/api/subs/list for a linked video is answered by B with proxied urls", st == 200 and j.get("subtitles") and str(j["subtitles"][0].get("url", j["subtitles"][0].get("src"))).startswith("/linked/"), str(j)[:200])
    st, j = get("A", "/api/bars?video=" + urllib.parse.quote(be["videoPath"]))
    ok("/api/bars for a linked video is forwarded", st == 200 and "known" in j, str(j)[:200])
    ep = [e for e in ss["episodes"] if e.get("server")][0]
    st, b6, _ = req("A", "GET", ep["video"], raw=True, headers={"Range": "bytes=0-9"})
    ok("episode from B plays through A", st == 206 and len(b6) == 10)

    print("== direct play ticket")
    st, pl = get("A", "/api/link/play?video=" + urllib.parse.quote(be["videoPath"]))
    ok("play info: proxy url + ticket", st == 200 and pl["proxy"] == be["video"] and pl["server"]["id"] == idB, str(pl)[:300])
    path = "/media/" + be["videoPath"].split("/", 1)[1]
    secretA = json.loads((rig.Q / "env/A/data/linked.json").read_text())["peers"][idB]["secret"]
    def ticket(exp, p=path, secret=secretA, frm=idA):
        uh = "abcdef0123"
        sig = hmac.new(secret.encode(), ("ticket|%s|%s|%s" % (p, exp, uh)).encode(), hashlib.sha256).hexdigest()[:40]
        return "%s.%s.%s.%s" % (frm, exp, uh, sig)
    q = urllib.parse.quote(path)
    st, b7, _ = req("B", "GET", q + "?lt=" + ticket(int(time.time()) + 600), raw=True, headers={"Range": "bytes=0-49"})
    ok("valid ticket streams straight from B (Range)", st == 206 and b7 == src[:50], str(st))
    ok("expired ticket refused", req("B", "GET", q + "?lt=" + ticket(int(time.time()) - 5), raw=True)[0] == 403)
    good = ticket(int(time.time()) + 600)
    bad = good[:-2] + ("11" if good.endswith("00") else "00")   # 1 signature in 256 ends in 00 already
    ok("tampered ticket refused", req("B", "GET", q + "?lt=" + bad, raw=True)[0] == 403)
    other = "/media/movies/Shared%20Film%20%282010%29/Shared.Film.2010.2160p.mkv"
    ok("ticket for one file doesn't open another", req("B", "GET", other + "?lt=" + ticket(int(time.time()) + 600), raw=True)[0] == 403)
    ok("ticket signed with the wrong secret refused", req("B", "GET", q + "?lt=" + ticket(int(time.time()) + 600, secret="x" * 40), raw=True)[0] == 403)
    ok("ticket too far in the future refused", req("B", "GET", q + "?lt=" + ticket(int(time.time()) + 30 * 86400), raw=True)[0] == 403)
    ok("ticket can't be used on API paths", req("B", "GET", "/api/library?lt=" + ticket(int(time.time()) + 600, p="/api/library"), raw=True)[0] == 403)

    print("== what a linked server may ask for (signed requests)")
    def signed(to, method, pathq, secret=secretA, frm=idA, ts=None, body=None):
        return req(to, method, pathq, body=body, headers=rig.link_headers(frm, secret, method, pathq, body, ts), raw=True)
    allowed = [("GET", "/api/link/hello"), ("GET", "/api/link/library"), ("GET", q), ("GET", "/api/subs/list?video=" + urllib.parse.quote(path[7:])),
               ("GET", "/api/bars?video=" + urllib.parse.quote(path[7:])), ("GET", "/api/stream/qualities?video=" + urllib.parse.quote(path[7:]))]
    for m, pq in allowed:
        st = signed("B", m, pq)[0]
        ok("allowed %s %s" % (m, pq.split("?")[0][:40]), st in (200, 206), str(st))
    denied = [("GET", "/api/library"), ("GET", "/api/profiles"), ("GET", "/api/state?p=x"), ("GET", "/api/lists?p=x"), ("GET", "/api/auth/state"),
              ("GET", "/api/users"), ("GET", "/api/devices"), ("GET", "/api/link/status"), ("POST", "/api/link/code"), ("POST", "/api/link/remove"),
              ("GET", "/api/backup"), ("GET", "/api/remote/status"), ("GET", "/api/prowlarr/config"), ("POST", "/api/config"), ("POST", "/api/library/delete"),
              ("POST", "/api/upload"), ("POST", "/api/subs/delete"), ("POST", "/api/markers"), ("GET", "/api/activity"), ("GET", "/linked/%s/media/x" % idC),
              ("GET", "/api/catalog/home"), ("POST", "/api/tidy/run"), ("POST", "/api/profiles"), ("GET", "/api/sync?p=x"), ("POST", "/api/remote/settings"),
              ("POST", "/api/encode/add"), ("GET", "/api/encode/status"), ("GET", "/"), ("GET", "/app.js")]
    for m, pq in denied:
        st = signed("B", m, pq, body={} if m == "POST" else None)[0]
        ok("denied %s %s" % (m, pq[:40]), st == 403, str(st))
    ok("bad signature -> 401", signed("B", "GET", "/api/link/hello", secret="y" * 43)[0] == 401)
    ok("unknown server id -> 401", signed("B", "GET", "/api/link/hello", frm="deadbeefdeadbeef")[0] == 401)
    ok("old timestamp -> 401", signed("B", "GET", "/api/link/hello", ts=int(time.time()) - 4000)[0] == 401)
    hd = rig.link_headers(idA, secretA, "GET", "/api/link/hello")
    ok("signed request works once", req("B", "GET", "/api/link/hello", headers=hd, raw=True)[0] == 200)
    ok("the same signed request played again -> 401 (nonce already used)", req("B", "GET", "/api/link/hello", headers=hd, raw=True)[0] == 401)
    keyB = json.loads((rig.Q / "env/B/data/linked.json").read_text())["peers"][idA]["secret"]
    hd = rig.link_headers(idA, secretA, "POST", "/api/link/rekey", {"x": "AAAA"})
    ok("a body swapped under a valid signature -> 401", req("B", "POST", "/api/link/rekey", body={"x": "BBBB"}, headers=hd, raw=True)[0] == 401)
    ok("...and B's link key is unchanged", json.loads((rig.Q / "env/B/data/linked.json").read_text())["peers"][idA]["secret"] == keyB)
    hd = rig.link_headers(idA, secretA, "POST", "/api/link/rekey", {"x": "AAAA"}, v1_only=True)
    ok("once a peer signs bodies, an old-style signature (no body) -> 401", req("B", "POST", "/api/link/rekey", body={"x": "BBBB"}, headers=hd, raw=True)[0] == 401)
    ok("...and B's link key is still unchanged", json.loads((rig.Q / "env/B/data/linked.json").read_text())["peers"][idA]["secret"] == keyB)
    libB = json.loads(signed("B", "GET", "/api/link/library")[1])
    ok("B's export holds only B's own titles (no transitive sharing)", sorted(t["title"] for t in libB["titles"]) == ["Beta", "No Id Film", "Peer Show", "Shared Film", "Split Show"], str([t["title"] for t in libB["titles"]]))
    ok("export has no linked ids", "linked:" not in json.dumps(libB))
    ok("etag unchanged answer", json.loads(signed("B", "GET", "/api/link/library?etag=" + libB["etag"])[1]).get("unchanged") is True)
    ok("traversal through the proxy is refused", req("A", "GET", "/linked/%s/media/../../config.json" % idB, raw=True)[0] in (403, 404))
    ok("proxy only reaches allowed paths", get("A", "/linked/%s/api/library" % idB)[0] == 403 and get("A", "/linked/%s/api/auth/state" % idB)[0] == 403)
    ok("proxy to an unknown server -> 404", get("A", "/linked/nobody/media/x")[0] == 404)

    print("== link B-C by clicking a nearby server + approve")
    nb = wait(lambda: next(x for x in get("C", "/api/link/status")[1]["nearby"] if x["id"] == idB))
    ok("C lists B as a nearby server by name", bool(nb) and nb["name"], str(nb))
    st, j = post("C", "/api/link/connect", {"id": idB})
    ok("C asks B: waiting for approval", st == 200 and j["peer"]["status"] == "pending-out", str(j))
    st, sb = get("B", "/api/link/status")
    ok("B shows the request with C's name", len(sb["requests"]) == 1 and sb["requests"][0]["id"] == idC, str(sb["requests"]))
    ok("nothing shared before approval", by("C", "Beta") is None and signed("B", "GET", "/api/link/library", secret=json.loads((rig.Q / "env/C/data/linked.json").read_text())["peers"][idB]["secret"], frm=idC)[0] == 403)
    st, j = post("B", "/api/link/approve", {"id": idC})
    ok("B approves", st == 200)
    ok("C becomes active and gets B's titles", wait(lambda: by("C", "Beta") is not None, 20))
    tc = {t["title"]: t for t in titles("C")}
    ok("no transitive sharing: C doesn't get A's Alpha through B", "Alpha" not in tc, str(sorted(tc)))
    ok("name+year match without TMDB id: one 'No Id Film' on C with two sources", len([t for t in titles("C") if t["title"] == "No Id Film"]) == 1 and len(tc["No Id Film"].get("sources", [])) == 2, str(tc["No Id Film"].get("sources")))
    ta = {t["title"]: t for t in titles("A")}
    ok("A (not linked to C) keeps its single Gamma version", len((ta["Gamma"].get("versions") or [1])) == 1)
    gb = wait(lambda: (lambda g: g if g and len(g.get("versions") or []) == 2 else None)(by("B", "Gamma")), 20)
    ok("B has no Gamma itself: one title, two versions, best quality (1080p on A) is the default", bool(gb) and [v["label"].split(" · ")[0] for v in gb["versions"] if v["selected"]] == ["1080p"] and gb["video"].startswith("/linked/%s/" % idA), str(gb and [(v["label"], v["selected"]) for v in gb["versions"]]))
    nf = by("C", "No Id Film")
    ok("still one title, never two", len([t for t in titles("C") if t["title"] == "No Id Film"]) == 1 and len(nf["versions"]) == 2)
    ok("B merges both A and C", wait(lambda: {"Alpha", "Gamma"} <= {t["title"] for t in titles("B")}) and len([t for t in titles("B") if t["title"] == "Gamma"]) == 1)

    print("== a server goes offline and comes back")
    rig.stop("B")
    ok("A marks B offline", wait(lambda: get("A", "/api/link/status")[1]["peers"][0]["online"] is False, 30))
    be = by("A", "Beta")
    ok("B-only film stays visible, marked 'server offline', not playable", be is not None and be.get("serverOffline") and not be.get("available") and not be.get("video"), str({k: be.get(k) for k in ("serverOffline", "available", "video")}) if be else "gone")
    ss = by("A", "Split Show")
    ok("split show keeps only local episodes while B is off", [(e["season"], e["episode"]) for e in ss["episodes"]] == [(1, 1), (1, 2)])
    ok("shared film still plays locally", by("A", "Shared Film")["available"] and by("A", "Shared Film")["video"].startswith("/media/"))
    st, j = get("A", "/linked/%s/media/movies/x.mkv" % idB)
    ok("stream from an offline server: clear 502", st == 502 and "reach" in j.get("error", ""), str(j))
    post("A", "/api/link/settings", {"hideOffline": True})
    ok("hide-offline setting removes them", by("A", "Beta") is None)
    post("A", "/api/link/settings", {"hideOffline": False})
    rig.start("B")
    ok("B back: online + playable again", wait(lambda: (by("A", "Beta") or {}).get("available") is True, 30))
    ok("link survived B's restart (still active both sides)", get("B", "/api/link/status")[1]["peers"] and all(p["status"] == "active" for p in get("B", "/api/link/status")[1]["peers"]))

    print("== library change on a peer shows up")
    rig.movie(rig.Q / "env/B/lib", "Delta (2004)", 104)
    ok("new film on B appears on A", wait(lambda: by("A", "Delta") is not None, 40))

    print("== unlink")
    st, j = post("A", "/api/link/remove", {"id": idB})
    ok("A unlinks B", st == 200)
    ok("B's titles leave A", wait(lambda: by("A", "Beta") is None))
    ok("B drops A too (told, or noticed)", wait(lambda: all(p["id"] != idA for p in get("B", "/api/link/status")[1]["peers"]), 20))
    ok("old secret no longer works on B", signed("B", "GET", "/api/link/library")[0] == 401)
    ok("old ticket no longer works on B", req("B", "GET", q + "?lt=" + ticket(int(time.time()) + 600), raw=True)[0] == 403)
    ok("A's own library is intact", sorted(t["title"] for t in titles("A")) == ["Alpha", "Gamma", "Shared Film", "Split Show"])
    ok("B-C link unaffected", any(p["id"] == idC for p in get("B", "/api/link/status")[1]["peers"]))

    print("== guessing codes")
    post("B", "/api/link/code")
    for i in range(12): st, j = post("A", "/api/link/join", {"code": "%06d" % (100 + i)})
    st, j = req("B", "POST", "/api/link/claim", {"code": "123123", "peer": {"id": "zzzzzzzz", "name": "x", "urls": []}})
    ok("old-style claim (code in the clear) is refused", st in (400, 429) and (st == 429 or j.get("update")), str(st))
    st, j = req("B", "POST", "/api/link/claim", {"code": "1", "peer": "nope"})
    ok("bad claim body doesn't crash", st in (400, 403, 429))
finally:
    rig.stop_all()
print("\n%d passed, %d failed" % (P, F))
sys.exit(1 if F else 0)
