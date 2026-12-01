"""Parental controls against the catalogue: walk every title-returning endpoint as a restricted profile and assert
nothing above the limit leaks (from the Python server's parental test). Endpoints a server does not have yet are
listed and skipped, so the same file runs against the Python server and the Rust port (NIMBUS_SERVER_BIN)."""
import http.client, json, sys, time
import harness as H
MP, SP = 9595, 8595
R = []
def ok(name, cond, extra=""): R.append(bool(cond)); print(("PASS " if cond else "FAIL ") + name, "" if cond else str(extra)[:400], flush=True)
def req(method, path, body=None, headers=None):
    h = http.client.HTTPConnection("127.0.0.1", SP, timeout=60)
    hd = dict(headers or {}); data = None
    if body is not None: data = json.dumps(body).encode(); hd["Content-Type"] = "application/json"
    elif method == "POST": data = b""
    h.request(method, path, body=data, headers=hd)
    r = h.getresponse(); b = r.read(); h.close()
    try: j = json.loads(b or b"null")
    except Exception: j = {"_raw": b[:200]}
    return r.status, j
LEVEL = {"U": 0, "PG": 1, "12A": 2, "12": 2, "15": 3, "18": 4}
def titles_in(obj, out=None):
    out = [] if out is None else out
    if isinstance(obj, dict):
        if obj.get("type") in ("movie", "show") and isinstance(obj.get("id"), str) and "title" in obj: out.append(obj)
        for v in obj.values(): titles_in(v, out)
    elif isinstance(obj, list):
        for v in obj: titles_in(v, out)
    return out
def key(t):
    if t["id"].startswith("tmdb:"): return t["id"][5:]
    return "%s:%s" % (t["type"], t["tmdbId"]) if t.get("tmdbId") else "lib:" + t["id"]
WALK = ["/api/library", "/api/catalog/rows?page=home", "/api/catalog/rows?page=shows", "/api/catalog/rows?page=movies",
        "/api/catalog/rows?page=new", "/api/catalog/hero?page=home", "/api/catalog/hero?page=movies", "/api/catalog/search?q=the",
        "/api/catalog/search?q=a", "/api/catalog/filter?type=all&sort=popular&page=1", "/api/catalog/filter?type=movie&genres=Action&page=1",
        "/api/catalog/filter?type=show&page=2", "/api/catalog/available-rows?page=home", "/api/catalog/person?id=1",
        "/api/library/filter?type=all", "/api/franchises", "/api/recs?row=for-you"]
try:
    if H.start_mock(MP) is None:
        print("no mock TMDB here (compat/mock/mock.py): nothing to walk"); print("\n0 passed, 0 failed"); sys.exit(0)
    app, env = H.make_app("pwalk", MP, extra_cfg={"auto_rename": False, "library_folders": []})
    H.start_server(app, env, SP)
    s, j = req("POST", "/api/profiles", {"action": "create", "name": "Grown", "color": 1, "face": 1})
    s, j = req("POST", "/api/profiles", {"action": "create", "name": "Kid", "color": 2, "face": 2, "kids": True})
    grown, kid = [p["id"] for p in j["profiles"]][-2:]
    have = [p for p in WALK if req("GET", p)[0] == 200]
    missing = [p for p in WALK if p not in have]
    print("endpoints this server answers: %d of %d%s" % (len(have), len(WALK), (" (not here: %s)" % ", ".join(missing)) if missing else ""))
    ok("the catalogue pages are there", {"/api/library", "/api/catalog/rows?page=home", "/api/catalog/search?q=the", "/api/catalog/hero?page=home"} <= set(have), missing)
    cert, seen = {}, {}
    def learn(path):
        s, j = req("GET", path)
        for t in titles_in(j):
            seen[key(t)] = t
            ar = t.get("ageRating")
            if isinstance(ar, dict) and ar.get("cert"): cert[key(t)] = ar["cert"]
    for _ in range(3):
        for p in have: learn(p)
        time.sleep(1.5)     # let the background rating warmer run
    def details(k_):
        kind, tid = k_.split(":")
        return req("GET", "/api/catalog/details?type=%s&id=%s" % ("show" if kind == "show" else "movie", tid))
    for k_ in list(seen):
        if k_ not in cert and not k_.startswith("lib:"):
            s, d = details(k_)
            if s == 200 and isinstance(d.get("ageRating"), dict) and d["ageRating"].get("cert"): cert[k_] = d["ageRating"]["cert"]
    levels = sorted({LEVEL[c] for c in cert.values() if c in LEVEL})
    ok("fixture: catalogue has titles on several rating steps", len(levels) >= 3 and len(seen) > 30, (levels, len(seen)))
    KLV = levels[0]; KL = {0: "U", 1: "PG", 2: "12", 3: "15", 4: "18"}[KLV]
    over = [k_ for k_, c in cert.items() if LEVEL.get(c, 9) > KLV]; under = [k_ for k_, c in cert.items() if LEVEL.get(c, 9) <= KLV]
    ok("fixture: some titles over and under %s" % KL, over and under, (len(over), len(under)))
    s, j = req("GET", "/api/catalog/search?q=the&p=" + kid)
    ok("Kids default (PG) hides everything above PG", s == 200 and all(LEVEL.get(cert.get(key(t)), 9) <= 1 for t in titles_in(j)), s)
    s, j = req("POST", "/api/parental/profile", {"profile": kid, "maxRating": KL})
    ok("kid limit set to %s" % KL, s == 200 and j["profile"]["rules"]["limit"] == KL, j)
    def walk_as(name, limit, getter, allow=(), block=(), hide_unrated=False):
        lim = LEVEL[limit] if limit else 99
        leaks, total, allowed_seen = [], 0, set()
        for p in have:
            s, j = getter(p)
            if s != 200: leaks.append((p, "status %s" % s)); continue
            for t in titles_in(j):
                total += 1; k_ = key(t)
                if k_ in allow: allowed_seen.add(k_); continue
                if k_ not in cert and not k_.startswith("lib:"):
                    s2, d2 = details(k_)
                    if s2 == 200 and isinstance(d2.get("ageRating"), dict) and d2["ageRating"].get("cert"): cert[k_] = d2["ageRating"]["cert"]
                c = cert.get(k_)
                if k_ in block or (c and LEVEL.get(c, 9) > lim) or (c is None and hide_unrated and not k_.startswith("lib:")):
                    leaks.append((p, k_, c))
        ok("%s: nothing over the limit in %d endpoints (%d titles returned)" % (name, len(have), total), not leaks and total > 0, leaks[:6])
        return allowed_seen
    kid_get = lambda p: req("GET", p + ("&" if "?" in p else "?") + "p=" + kid)
    walk_as("kid profile via ?p=", KL, kid_get, hide_unrated=True)
    walk_as("kid profile via the X-Nimbus-Profile header", KL, lambda p: req("GET", p, headers={"X-Nimbus-Profile": kid}), hide_unrated=True)
    s, d = req("GET", "/api/catalog/details?type=%s&id=%s&p=%s" % (("show" if over[0].split(":")[0] == "show" else "movie"), over[0].split(":")[1], kid))
    ok("details of a title over the limit: 403", s == 403, (s, over[0]))
    s, d = req("GET", "/api/catalog/details?type=%s&id=%s&p=%s" % (("show" if under[0].split(":")[0] == "show" else "movie"), under[0].split(":")[1], kid))
    ok("details of a title under the limit: 200", s == 200, (s, under[0]))
    # the grown-up profile: a 15 limit with one title blocked and one over-limit title allowed
    mid = [k_ for k_, c in cert.items() if LEVEL.get(c, 9) <= 3 and not k_.startswith("lib:")]
    high = [k_ for k_, c in cert.items() if LEVEL.get(c, 9) > 3 and not k_.startswith("lib:")]
    if mid and high:
        s, j = req("POST", "/api/parental/profile", {"profile": grown, "maxRating": "15", "block": [{"key": mid[0], "title": "Blocked one"}], "allow": [{"key": high[0], "title": "Allowed one"}]})
        ok("grown profile: limit 15 + block + allow saved", s == 200 and j["profile"]["rules"]["limit"] == "15" and j["profile"]["rules"]["allow"][0]["key"] == high[0], j)
        seen_allowed = walk_as("grown profile (15, one blocked, one allowed)", "15", lambda p: req("GET", p + ("&" if "?" in p else "?") + "p=" + grown), allow=(high[0],), block=(mid[0],))
        s, d = details(high[0] + "&p=" + grown)
        ok("an allowed title opens although it is over the limit", s == 200, s)
        s, d = details(mid[0] + "&p=" + grown)
        ok("a blocked title is refused although it is under the limit", s == 403, s)
    else:
        print("no 18-rated title in the mock catalogue: block / allow walk skipped")
    walk_as("the host without a profile sees everything", None, lambda p: req("GET", p))
finally:
    H.stop_all()
print(f"\n{sum(R)} passed, {len(R) - sum(R)} failed"); sys.exit(0 if all(R) else 1)
