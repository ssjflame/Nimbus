"""Linked devices whose clocks disagree (a TV or NAS that never set its clock): the link must still work.
B runs an hour ahead (NIMBUS_TEST_CLOCK_SKEW, which only moves the clock link signatures and tickets use)."""
import json, time, urllib.parse
import rig
from rig import get, post, req, wait
P = F = 0
def ok(name, cond, extra=""):
    global P, F
    if cond: P += 1; print("  PASS", name)
    else: F += 1; print("  FAIL", name, str(extra)[:300])
def titles(n): return get(n, "/api/library")[1].get("titles", [])
def by(n, title): return next((t for t in titles(n) if t["title"] == title), None)

rig.build()
try:
    rig.start("A"); rig.start("B", {"NIMBUS_TEST_CLOCK_SKEW": "3600"})
    idA = get("A", "/api/link/info")[1]["id"]; idB = get("B", "/api/link/info")[1]["id"]
    code = post("B", "/api/link/code")[1]["code"]
    st, j = post("A", "/api/link/join", {"code": code})
    ok("link with a code although B's clock is an hour ahead", st == 200, (st, j))
    ok("both ends active", wait(lambda: get("A", "/api/link/status")[1]["peers"][0]["status"] == "active" and get("B", "/api/link/status")[1]["peers"][0]["status"] == "active", 20))
    ok("A gets B's titles", wait(lambda: by("A", "Beta") is not None, 25))
    ok("B gets A's titles", wait(lambda: by("B", "Alpha") is not None, 25))
    be = by("A", "Beta")
    if be:
        st, b, h = req("A", "GET", be["video"], raw=True, headers={"Range": "bytes=0-99"})
        ok("A streams B's film through itself", st == 206 and len(b) == 100, (st, len(b)))
        st, j = get("A", "/api/link/play?video=" + urllib.parse.quote(be["videoPath"]))
        direct = [u for u in (j.get("direct") or []) if u.get("url")] if isinstance(j, dict) else []
        if direct:
            u = urllib.parse.urlsplit(direct[0]["url"])
            st2, b2, h2 = req("B", "GET", u.path + "?" + u.query, raw=True, headers={"Range": "bytes=0-9"})
            ok("a direct ticket from A works on B despite the clocks", st2 == 206, st2)
        else:
            ok("A offers a direct link to B's copy", False, j)
    secretA = json.loads((rig.Q / "env/A/data/linked.json").read_text())["peers"][idB]["secret"]
    st, b, h = req("B", "GET", "/api/link/hello", headers=rig.link_headers(idA, secretA, "GET", "/api/link/hello", ts=int(time.time()) - 4000), raw=True)
    ok("a request that is only off in time says so, with B's time", st == 401 and h.get("X-Nimbus-Server-Time") and json.loads(b).get("link") == "clock", (st, b[:200], dict(h)))
    st, b, h = req("B", "GET", "/api/link/hello", headers=rig.link_headers(idA, "wrong" + secretA, "GET", "/api/link/hello", ts=int(time.time()) + 3600), raw=True)
    ok("a bad signature is still just 'not linked'", st == 401 and json.loads(b).get("link") == "unknown", (st, b[:200]))
finally:
    rig.stop_all()
print("\n%d passed, %d failed" % (P, F))
raise SystemExit(1 if F else 0)
