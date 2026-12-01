"""HTTP test of /api/sync (from the Python server's qa-sync/sync_http.py). Runs against either server:
    python3 sync_http.py                                             # ../../server (Python)
    NIMBUS_SERVER_BIN=../target/release/nimbus-server python3 sync_http.py"""
import http.client, json, sys, time
import harness as H
PASS = FAIL = 0
def ok(n, c, x=""):
    global PASS, FAIL
    if c: PASS += 1; print("  PASS", n)
    else: FAIL += 1; print("  FAIL", n, str(x)[:600])
class C:
    def __init__(s, port): s.port = port
    def req(s, m, p, b=None):
        h = http.client.HTTPConnection("127.0.0.1", s.port, timeout=30)
        h.request(m, p, body=None if b is None else json.dumps(b), headers={"Content-Type": "application/json"} if b is not None else {})
        r = h.getresponse(); d = r.read(); h.close()
        try: return r.status, json.loads(d or b"null")
        except ValueError: return r.status, d
    def get(s, p): return s.req("GET", p)
    def post(s, p, b=None): return s.req("POST", p, {} if b is None else b)
if __name__ == "__main__":
    try:
        app, env = H.make_app("appsync", 9392, extra_cfg={"auto_rename": False})
        H.start_server(app, env, 8392)
        c = C(8392)
        st, j = c.post("/api/profiles", {"action": "create", "name": "Syncer", "color": 1, "face": 1})
        pid = j["profiles"][-1]["id"]
        now = int(time.time() * 1000)
        st, j = c.get(f"/api/sync?p={pid}")
        ok("first pull works on a new profile", st == 200 and j.get("reset") is True and any(x["k"] == "list/mylist" for x in j["changes"]), j)
        cur = j["cursor"]
        c.post(f"/api/state?p={pid}", {"progress": {"movies/A/a.mkv": {"t": 300, "d": 6000, "at": now, "title": "movies/A"}}, "ratings": {"tmdb:movie:1": 9}, "prefs": {"theme": {"scheme": "plum"}}})
        c.post(f"/api/lists?p={pid}", {"action": "add", "id": "mylist", "key": "tmdb:movie:1"})
        st, l = c.post(f"/api/lists?p={pid}", {"action": "create", "title": "Later"}); lid = l["created"]
        st, j = c.get(f"/api/sync?p={pid}&since={cur}")
        ks = {x["k"]: x for x in j["changes"]}
        ok("web/Mac writes show up in the next pull", {"progress/movies/A/a.mkv", "rating/tmdb:movie:1", "pref/theme", "item/mylist/tmdb:movie:1", "list/" + lid} <= set(ks), list(ks))
        cur = j["cursor"]
        body = {"device": "phone1", "clientTime": now + 2000, "changes": [
            {"id": "c1", "k": "progress/movies/A/a.mkv", "v": {"t": 1500, "d": 6000, "at": now + 1000, "title": "movies/A"}, "t": now + 1000},
            {"id": "c2", "k": "rating/tmdb:show:2", "v": 7, "t": now + 1000},
            {"id": "c3", "k": f"item/{lid}/tmdb:show:2", "v": {"added": now // 1000, "pos": 0, "prio": True}, "t": now + 1000},
            {"id": "c4", "k": "pref/subs", "v": {"size": 2}, "t": now + 1000},
            {"id": "c5", "k": "rating/tmdb:movie:1", "del": True, "t": now + 1500},
            {"id": "c6", "k": "bogus/x", "v": 1, "t": now}]}
        st, r = c.post(f"/api/sync?p={pid}", body)
        ok("push applied + bad one rejected", st == 200 and r["applied"] == 5 and len(r["rejected"]) == 1, r)
        st, s = c.get(f"/api/state?p={pid}")
        ok("pushed changes are in /api/state", s["progress"]["movies/A/a.mkv"]["t"] == 1500 and s["ratings"] == {"tmdb:show:2": 7} and s["prefs"]["subs"] == {"size": 2} and s["prefs"]["theme"] == {"scheme": "plum"}, s)
        L = next(x for x in s["lists"] if x["id"] == lid)
        ok("pushed list title is in /api/lists with its priority flag", L["items"] == [{"key": "tmdb:show:2", "added": now // 1000, "prio": True}], L)
        st, r2 = c.post(f"/api/sync?p={pid}", body)
        ok("replaying the same push is harmless", r2["applied"] == 0 and r2["duplicate"] == 5, r2)
        st, j = c.get(f"/api/sync?p={pid}&since={cur}")
        ks = {x["k"]: x for x in j["changes"]}
        ok("pull after push: changes + tombstone", ks.get("rating/tmdb:movie:1", {}).get("del") is True and ks["rating/tmdb:show:2"]["v"] == 7, list(ks))
        st, j2 = c.get(f"/api/sync?p={pid}&since={j['cursor']}")
        ok("then nothing new", j2["changes"] == [] and j2["cursor"] == j["cursor"])
        st, j = c.get(f"/api/sync?p={pid}&limit=2")
        ok("limit pages the answer", len(j["changes"]) == 2 and j["more"] is True)
        st, j = c.get("/api/sync?p=p999999")
        ok("unknown profile -> 400", st == 400, (st, j))
        st, j = c.post("/api/sync?p=../../etc", {"changes": []})
        ok("bad profile id -> 400", st == 400, (st, j))
        st, j = c.post(f"/api/sync?p={pid}", {"changes": "x"})
        ok("bad body -> 400", st == 400, (st, j))
        side = json.loads((app / "data" / "sync" / f"{pid}.json").read_text())
        ok("sidecar has the Python server's shape", side.get("v") == 1 and isinstance(side.get("e"), dict) and isinstance(side.get("seq"), int) and "sig" in side and all({"s", "t", "h"} <= set(e) for e in side["e"].values()), list(side)[:8])
        c.post("/api/profiles", {"action": "delete", "id": pid})
        ok("sidecar removed with the profile", not (app / "data" / "sync" / f"{pid}.json").exists())
        log = (app / "qa_server.log").read_text()
        ok("no tracebacks or panics in the server log", "Traceback" not in log and "panicked" not in log, log[-800:])
    finally:
        H.stop_all()
    print(f"\n{PASS} passed, {FAIL} failed"); sys.exit(1 if FAIL else 0)
