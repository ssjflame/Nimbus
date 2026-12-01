"""Linked devices, round 2: handshake without the key in the clear (SPAKE2 / DH + check number), re-keying,
parental limits on linked files, hidden list for members' Account page."""
import json, sys, time, hashlib, hmac, urllib.parse
import rig
from rig import get, post, req, wait
sys.path.insert(0, str(rig.SERVER))
import linkpake
P = F = 0
def ok(name, cond, extra=""):
    global P, F
    if cond: P += 1; print("  PASS", name)
    else: F += 1; print("  FAIL", name, str(extra)[:300])
def titles(n, hd=None): return get(n, "/api/library", headers=hd)[1].get("titles", [])
def by(n, title, hd=None): return next((t for t in titles(n, hd) if t["title"] == title), None)
def peers_file(n): return json.loads((rig.Q / ("env/%s/data/linked.json" % n)).read_text())["peers"]
def signed(to, frm_id, secret, method, pathq, body=None):
    ts, nonce = str(int(time.time())), "abcdef012345"
    sig = hmac.new(secret.encode(), ("req|%s|%s|%s|%s" % (method, pathq, ts, nonce)).encode(), hashlib.sha256).hexdigest()
    return req(to, method, pathq, body, headers={"X-Nimbus-Link": "%s.%s.%s.%s" % (frm_id, ts, nonce, sig)})

rig.build()
try:
    for n in "ABC": rig.start(n)
    idA, idB, idC = (get(n, "/api/link/info")[1]["id"] for n in "ABC")
    meA = {"id": idA, "name": "A", "urls": ["http://127.0.0.1:%d" % rig.PORTS["A"]], "fingerprint": ""}

    print("== code handshake: nothing useful on the wire")
    code = post("B", "/api/link/code")[1]["code"].replace(" ", "")
    st, j = req("B", "POST", "/api/link/claim", {"code": code, "peer": meA})
    ok("claim with the code in the clear is refused (update message)", st == 400 and j.get("update"), (st, j))
    ok("...and that didn't link anything", not get("B", "/api/link/status")[1]["peers"])
    fake = {"id": "zzzzzzzzzzzz", "name": "Mallory", "urls": ["http://127.0.0.1:9"], "fingerprint": ""}
    state, x = linkpake.spake_start_a("%06d" % ((int(code) + 1) % 1000000))
    st, j = req("B", "POST", "/api/link/claim", {"v": 2, "peer": fake, "x": x})
    ok("step 1 answers without revealing the key or the code", st == 200 and "secret" not in j and code not in json.dumps(j) and j.get("hid"), j)
    key = linkpake.spake_finish_a(state, x, j["y"], fake["id"], idB)
    bad = False
    try: linkpake.unseal(key, j["enc"], j["tag"])
    except ValueError: bad = True
    ok("a wrong guess can't open the sealed key", bad)
    st, j2 = req("B", "POST", "/api/link/claim", {"v": 2, "hid": j["hid"], "mac": linkpake.mac(key, "client", "x")})
    ok("step 2 with a wrong proof refused, nothing linked", st == 403 and not get("B", "/api/link/status")[1]["peers"], (st, j2))
    for bad_x in ("0", "1", "zz", "%x" % (linkpake.P - 1), "f" * 600):
        st, j = req("B", "POST", "/api/link/claim", {"v": 2, "peer": fake, "x": bad_x})
        if st not in (400, 403, 429): break
    ok("malformed public values refused", st in (400, 403, 429), st)
    st, j = post("A", "/api/link/join", {"code": code})
    ok("after 5 tries the code is dead even for the right code", st == 400, (st, j))
    code = post("B", "/api/link/code")[1]["code"]
    st, j = post("A", "/api/link/join", {"code": code})
    ok("fresh code links A-B", st == 200 and j.get("ok"), j)
    sa, sb = peers_file("A")[idB]["secret"], wait(lambda: peers_file("B").get(idA, {}).get("secret"))
    ok("both ends hold the same key", sa and sa == sb)
    old_code = post("B", "/api/link/code")[1]["code"]; new_code = post("B", "/api/link/code")[1]["code"]
    ok("asking for a new code retires the one before it", old_code != new_code and post("C", "/api/link/join", {"code": old_code})[0] == 400)

    print("== Link click (no code): key agreed by DH + same check number on both screens")
    st, j = post("C", "/api/link/connect", {"id": idB})
    ok("C asks B", st == 200, j)
    cb = next(p for p in get("C", "/api/link/status")[1]["peers"] if p["id"] == idB)
    rb = wait(lambda: next((p for p in get("B", "/api/link/status")[1]["requests"] if p["id"] == idC), None))
    ok("both show the same 4-digit check number", rb and cb.get("check") and cb["check"] == rb.get("check") and len(cb["check"]) == 4, (cb, rb))
    ok("B approves -> active both sides", post("B", "/api/link/approve", {"id": idC})[0] == 200 and wait(lambda: next(p for p in get("C", "/api/link/status")[1]["peers"] if p["id"] == idB)["status"] == "active"))
    ok("keys match and were never sent", peers_file("C")[idB]["secret"] == peers_file("B")[idC]["secret"])
    st, j = req("B", "POST", "/api/link/request", {"peer": meA, "secret": "s" * 43})
    ok("old-style link request (key in the clear) refused", st in (400, 409) and (st == 409 or j.get("update")), (st, j))

    print("== re-keying")
    ok("A sees B's films before", wait(lambda: by("A", "Beta") is not None))
    st, j = post("A", "/api/link/rekey", {"id": idB})
    ok("rekey ok", st == 200 and j.get("ok"), (st, j))
    na, nb = peers_file("A")[idB], peers_file("B")[idA]
    ok("new key on both ends, different from the old one", na["secret"] == nb["secret"] != sa and na["prev"]["secret"] == sa == nb["prev"]["secret"])
    ok("requests signed with the new key work", signed("B", idA, na["secret"], "GET", "/api/link/hello")[0] == 200)
    ok("the old key is still honoured for a while", signed("B", idA, sa, "GET", "/api/link/hello")[0] == 200)
    ok("a made-up key is not", signed("B", idA, "q" * 43, "GET", "/api/link/hello")[0] == 401)
    be = by("A", "Beta")
    st, b, h = req("A", "GET", be["video"], raw=True, headers={"Range": "bytes=0-9"})
    ok("streaming still works after the re-key", st == 206 and len(b) == 10, st)
    ok("member can't rekey a device that isn't linked", post("A", "/api/link/rekey", {"id": "nope"})[0] == 400)

    print("== parental limits reach linked files")
    st, j = post("A", "/api/profiles", {"action": "create", "name": "Grown", "color": 1, "face": 1})
    st, j = post("A", "/api/profiles", {"action": "create", "name": "Kid", "color": 2, "face": 2, "kids": True})
    grown, kid = [p["id"] for p in j["profiles"]][-2:]
    K = {"X-Nimbus-Profile": kid}; G = {"X-Nimbus-Profile": grown}
    vp = be["videoPath"]; rel = vp.split("/", 1)[1]
    ok("grown-up profile plays the linked film", req("A", "GET", be["video"], raw=True, headers=dict(G, Range="bytes=0-9"))[0] == 206)
    ok("kids profile doesn't see it in the library", by("A", "Beta", K) is None)
    st, b, h = req("A", "GET", be["video"], raw=True, headers=dict(K, Range="bytes=0-9"))
    ok("kids profile: /linked/<device>/media/... -> 403", st == 403, st)
    sub = "/linked/%s/subs/%s" % (idB, urllib.parse.quote(rel.rsplit(".", 1)[0] + ".en.srt"))
    ok("kids profile: linked subtitles -> 403", req("A", "GET", sub, raw=True, headers=K)[0] == 403 and req("A", "GET", sub, raw=True, headers=G)[0] in (200, 404))
    ok("kids profile: thumb via /linked/ -> 403", req("A", "GET", "/linked/%s/api/thumb?v=%s" % (idB, urllib.parse.quote(rel)), raw=True, headers=K)[0] == 403)
    ok("kids profile: forwarded calls about a linked video -> 403", get("A", "/api/mediainfo?id=" + urllib.parse.quote(vp), headers=K)[0] == 403 and get("A", "/api/mediainfo?id=" + urllib.parse.quote(vp), headers=G)[0] != 403)
    st, j = post("A", "/api/stream/start", {"video": vp, "quality": "480p"}, headers=K)
    ok("kids profile: converting a linked film -> 403", st == 403 and j.get("restricted"), (st, j))
    st, j = get("A", "/api/link/play?video=" + urllib.parse.quote(vp), headers=K)
    ok("kids profile: no direct-play ticket", st == 403, (st, j))
    st, j = get("A", "/api/link/play?video=" + urllib.parse.quote(vp), headers=G)
    ok("grown-up still gets a ticket", st == 200 and j.get("direct") is not None, (st, j))
    ok("unknown linked path fails closed for kids", req("A", "GET", "/linked/%s/media/movies/Nope/Nope.mkv" % idB, raw=True, headers=K)[0] == 403)
    key_ = "movie:%s" % be["tmdbId"]
    st, j = post("A", "/api/parental/profile", {"profile": kid, "allow": [{"key": key_, "title": "Beta"}]})
    ok("allow-listing the title lets the kids profile play it", st == 200 and wait(lambda: req("A", "GET", be["video"], raw=True, headers=dict(K, Range="bytes=0-9"))[0] == 206, 8), st)
    sf = by("A", "Shared Film")
    other = next(v for v in sf["versions"] if not v["here"])
    ok("another device's version of a film this profile can't open -> 403", req("A", "GET", other["video"], raw=True, headers=dict(K, Range="bytes=0-9"))[0] == 403 and req("A", "GET", other["video"], raw=True, headers=dict(G, Range="bytes=0-9"))[0] == 206)

    print("== troubleshooting + quiet polling")
    st, j = get("A", "/api/link/selftest")
    keys = [c["key"] for c in j.get("checks", [])]
    ok("selftest lists plain checks, each with a fix when it fails", st == 200 and {"lan", "address", "discovery", "others"} <= set(keys) and all(c["ok"] or c["fix"] for c in j["checks"]), j)

    print("== hidden list (what the Account page shows)")
    st, j = post("A", "/api/link/hide", {"id": be["id"]})
    ok("hide a linked title", st == 200 and [x["id"] for x in j["mine"]] == [be["id"]] and j["mine"][0]["title"] == "Beta", j)
    ok("it leaves the library, the file stays on B", by("A", "Beta") is None and by("B", "Beta") is not None)
    st, j = post("A", "/api/link/unhide", {"id": be["id"]})
    ok("restore brings it back", st == 200 and not j["mine"] and wait(lambda: by("A", "Beta") is not None))
    ok("local titles can't be hidden this way", post("A", "/api/link/hide", {"id": by("A", "Alpha")["id"]})[0] == 400)
finally:
    rig.stop_all()
print("\n%d passed, %d failed" % (P, F))
sys.exit(1 if F else 0)
