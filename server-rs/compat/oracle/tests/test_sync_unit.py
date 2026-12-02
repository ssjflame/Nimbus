"""Sync tests: reference client simulator + conflict scenarios + random interleavings (run with python3.9).
usage: python3.9 sync_unit.py [path to server dir]"""
import copy, json, os, random, sys
sys.path.insert(0, sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import sync as S

PASS = FAIL = 0
def ok(name, cond, extra=""):
    global PASS, FAIL
    if cond: PASS += 1
    else:
        FAIL += 1; print("  FAIL", name, extra)

def blank():
    return {"progress": {}, "ratings": {}, "ratedAt": {}, "likes": {}, "plays": {}, "prefs": {},
            "lists": [{"id": "mylist", "title": "My List", "subtitle": "", "showOnHome": False, "items": []}]}

class Server:
    """Stands in for server.py's _sync_run (state + sidecar)."""
    def __init__(s): s.state, s.meta = blank(), S.new_meta()
    def pull(s, since, now, limit=None): return json.loads(json.dumps(S.pull(s.state, s.meta, since, now, limit or S.MAX_PAGE)))
    def push(s, body, now): return json.loads(json.dumps(S.push(s.state, s.meta, json.loads(json.dumps(body)), now)[0]))
    def flat(s): return json.loads(json.dumps(S.flatten(s.state, s.meta)))
    # the classic endpoints write the state file directly:
    def web_progress(s, path, entry): s.state["progress"][path] = entry
    def web_rate(s, key, r, now): s.state["ratings"][key] = r; s.state["ratedAt"][key] = now // 1000
    def web_list_add(s, lid, key, now):
        l = next(l for l in s.state["lists"] if l["id"] == lid)
        l["items"] = [i for i in l["items"] if i["key"] != key]; l["items"].insert(0, {"key": key, "added": now // 1000})

class Device:
    """Reference client: optimistic local store, offline queue, cursor. This is what the phone app does."""
    def __init__(d, name, skew=0): d.name, d.skew, d.local, d.cursor, d.queue, d.n = name, skew, {}, "", [], 0
    def _q(d, c):
        d.n += 1; c["id"] = f"{d.name}-{d.n}"; d.queue.append(c)
    def set(d, k, v, t, reset=False):
        d.local[k] = v
        c = {"k": k, "v": v, "t": t + d.skew}
        if reset: c["reset"] = True
        d._q(c)
    def delete(d, k, t):
        d.local.pop(k, None); d._q({"k": k, "del": True, "t": t + d.skew})
    def _apply(d, c):
        if c.get("del"): d.local.pop(c["k"], None)
        else: d.local[c["k"]] = c["v"]
    def sync(d, srv, now, lose_reply=False, limit=None):
        if d.queue:
            r = srv.push({"device": d.name, "clientTime": now + d.skew, "changes": d.queue}, now)
            if lose_reply: return None                      # the answer never arrived: the queue is sent again next time
            for c in r["superseded"] + [x for x in r["rejected"] if "k" in x and ("v" in x or x.get("del"))]: d._apply(c)
            d.queue = []; d.last = r
        first = True
        while True:
            r = srv.pull(d.cursor, now, limit)
            if r.get("reset") and first: d.local = {}
            for c in r["changes"]: d._apply(c)
            d.cursor = r["cursor"]; first = False
            if not r["more"]: return r

def P(t, d=6000, at=0, **kw): return dict({"t": t, "d": d, "at": at, "title": "x"}, **kw)
T0 = 1_800_000_000_000

# ---------------------------------------------------------------- scenarios
print("== scenarios")
s, a, b = Server(), Device("A"), Device("B")
a.sync(s, T0); b.sync(s, T0)
a.set("item/mylist/tmdb:movie:1", {"added": 1, "pos": -1.0}, T0 + 10)
b.set("item/mylist/tmdb:movie:2", {"added": 2, "pos": -1.0}, T0 + 11)
a.sync(s, T0 + 100); b.sync(s, T0 + 100); a.sync(s, T0 + 101)
keys = [i["key"] for i in s.state["lists"][0]["items"]]
ok("two devices adding different titles offline: both survive", sorted(keys) == ["tmdb:movie:1", "tmdb:movie:2"], keys)
ok("devices converge after list adds", a.local == b.local == s.flat())

a.delete("item/mylist/tmdb:movie:1", T0 + 200); b.set("item/mylist/tmdb:movie:1", {"added": 1, "pos": 5.0, "prio": True}, T0 + 210)
a.sync(s, T0 + 300); b.sync(s, T0 + 300); a.sync(s, T0 + 301)
ok("remove vs newer edit of the same title: newer wins", any(i["key"] == "tmdb:movie:1" and i.get("prio") for i in s.state["lists"][0]["items"]))
b.set("item/mylist/tmdb:movie:2", {"added": 2, "pos": 0.0}, T0 + 400); a.delete("item/mylist/tmdb:movie:2", T0 + 410)
b.sync(s, T0 + 500); a.sync(s, T0 + 500); b.sync(s, T0 + 501)
ok("edit vs newer remove: removed", all(i["key"] != "tmdb:movie:2" for i in s.state["lists"][0]["items"]))
ok("converged", a.local == b.local == s.flat())

# progress
s, a, b = Server(), Device("A"), Device("B")
a.set("progress/m.mkv", P(2400), T0 + 10)                       # A offline, 40 min in
b.set("progress/m.mkv", P(1200), T0 + 12); b.sync(s, T0 + 13)   # B later but only 20 min in
a.sync(s, T0 + 50); b.sync(s, T0 + 51)
ok("progress: late offline change that is further ahead wins", s.state["progress"]["m.mkv"]["t"] == 2400)
ok("progress converged", a.local == b.local == s.flat())
b.set("progress/m.mkv", P(600), T0 + 60); b.sync(s, T0 + 61)
ok("progress: another device behind does not pull it back", s.state["progress"]["m.mkv"]["t"] == 2400 and b.local == s.flat())
b.set("progress/m.mkv", P(600), T0 + 70, reset=True); b.sync(s, T0 + 71)
ok("progress: explicit reset rewinds", s.state["progress"]["m.mkv"]["t"] == 600)
b.set("progress/m.mkv", P(300), T0 + 80); b.sync(s, T0 + 81)
ok("progress: the same device can rewind (its own history)", s.state["progress"]["m.mkv"]["t"] == 300)
a.set("progress/m.mkv", P(0, done=True, completedAt=T0 + 90), T0 + 90); a.sync(s, T0 + 91)
ok("progress: newer finish beats a position", s.state["progress"]["m.mkv"].get("done") is True)
b.sync(s, T0 + 92); b.set("progress/m.mkv", P(100), T0 + 95)
c = Device("C"); c.set("progress/m.mkv", P(5000), T0 + 85)      # older than the finish, queued offline
c.sync(s, T0 + 96)
ok("progress: stale position does not undo a finish", s.state["progress"]["m.mkv"].get("done") is True and c.local == s.flat())
b.sync(s, T0 + 97)
ok("progress: watching again after finishing keeps the watched mark", s.state["progress"]["m.mkv"]["t"] == 100 and s.state["progress"]["m.mkv"].get("watched") is True)
s.web_progress("e2.mkv", P(900, at=T0 + 100))
c.set("progress/e2.mkv", P(0, done=True), T0 + 50); c.sync(s, T0 + 110)
ok("progress: late 'finished' marks the newer position as watched", s.state["progress"]["e2.mkv"]["t"] == 900 and s.state["progress"]["e2.mkv"].get("watched") is True)
a.sync(s, T0 + 120); b.sync(s, T0 + 120); c.sync(s, T0 + 120)
ok("all three converge", a.local == b.local == c.local == s.flat())

# idempotent replay
s, a = Server(), Device("A")
a.set("rating/tmdb:movie:5", 9, T0 + 1); a.set("pref/theme", {"scheme": "plum"}, T0 + 2)
a.sync(s, T0 + 10, lose_reply=True)
seq = s.meta["seq"]; snap = copy.deepcopy(s.state)
r = a.sync(s, T0 + 20)
ok("replay after a lost reply changes nothing", s.meta["seq"] == seq and s.state == snap and a.last["duplicate"] == 2 and a.last["applied"] == 0, a.last)
ok("rating stored with ratedAt", s.state["ratings"] == {"tmdb:movie:5": 9} and s.state["ratedAt"]["tmdb:movie:5"] == (T0 + 1) // 1000)

# tombstones + LWW
b = Device("B"); b.sync(s, T0 + 30)
ok("new device gets everything on first pull", b.local == s.flat() and len(b.local) >= 3)
a.delete("rating/tmdb:movie:5", T0 + 40); a.sync(s, T0 + 41); b.sync(s, T0 + 42)
ok("delete reaches the other device as a tombstone", "rating/tmdb:movie:5" not in b.local and "tmdb:movie:5" not in s.state["ratings"] and "tmdb:movie:5" not in s.state["ratedAt"])
b.set("rating/tmdb:movie:5", 4, T0 + 35); b.sync(s, T0 + 50)
ok("older write does not resurrect a deleted key", "tmdb:movie:5" not in s.state["ratings"] and b.local == s.flat())
a.set("pref/x", 1, T0 + 60); b.set("pref/x", 2, T0 + 60)
a.sync(s, T0 + 70); b.sync(s, T0 + 70); a.sync(s, T0 + 71)
ok("equal timestamps: every order picks the same winner", a.local == b.local == s.flat())
s2, a2, b2 = Server(), Device("A"), Device("B")
a2.set("pref/x", 1, T0 + 60); b2.set("pref/x", 2, T0 + 60)
b2.sync(s2, T0 + 70); a2.sync(s2, T0 + 70)
ok("…regardless of arrival order", s2.state["prefs"]["x"] == s.state["prefs"]["x"])

# web writes are noticed
s.web_rate("tmdb:show:7", 7, T0 + 80); s.web_list_add("mylist", "tmdb:show:7", T0 + 80)
r = b.sync(s, T0 + 90)
ok("changes made through the classic endpoints are pulled", b.local.get("rating/tmdb:show:7") == 7 and "item/mylist/tmdb:show:7" in b.local)
r = s.pull(b.cursor, T0 + 91)
ok("nothing new -> empty pull, same cursor", r["changes"] == [] and r["cursor"] == b.cursor)

# clocks
s, a = Server(), Device("A", skew=3 * 3600 * 1000)              # phone clock 3 h fast
s.web_rate("k", 5, T0 + 5000)
a.set("rating/k", 2, T0 + 2000); a.sync(s, T0 + 9000)              # really older than the web change
ok("skewed clock corrected with clientTime", s.state["ratings"]["k"] == 5 and a.local == s.flat())
r = s.push({"changes": [{"id": "f1", "k": "pref/y", "v": 1, "t": T0 + 10 * 24 * 3600 * 1000}]}, T0 + 9300)
ok("absurd future timestamp rejected", r["applied"] == 0 and r["rejected"][0]["reason"] == "future")
r = s.push({"changes": [{"id": "f2", "k": "pref/y", "v": 1, "t": T0 + 9300 + 60000}]}, T0 + 9300)
ok("slightly-ahead timestamp is clamped to now", r["applied"] == 1 and s.meta["e"]["pref/y"]["t"] == T0 + 9300)

# validation
bad = [{"k": "evil/x", "v": 1, "t": T0}, {"k": "rating/x", "v": 11, "t": T0}, {"k": "rating/x", "v": True, "t": T0},
       {"k": "progress/x", "v": "nope", "t": T0}, {"k": "pref/z", "t": T0}, {"k": "pref/z", "v": 1}, "junk",
       {"k": "item/nolist/x", "v": {"added": 1}, "t": T0}, {"k": "list/mylist", "del": True, "t": T0 + 250},
       {"k": "pref/big", "v": "x" * 70000, "t": T0}, {"k": "progress/", "v": P(1), "t": T0}, {"k": "pref/a\nb", "v": 1, "t": T0}]
r = s.push({"changes": bad}, T0 + 9400)
ok("bad changes rejected one by one", r["applied"] == 0 and len(r["rejected"]) == len(bad), r)
try:
    s.push({"changes": [{}] * (S.MAX_PUSH + 1)}, T0); ok("too many changes refused", False)
except ValueError: ok("too many changes refused", True)

# lists: create / order / delete cascade
s, a, b = Server(), Device("A"), Device("B")
a.set("list/lA", {"title": "Watch soon", "subtitle": "", "showOnHome": True, "order": 1}, T0 + 1)
a.set("item/lA/t1", {"added": 1, "pos": 0.0}, T0 + 2); a.set("item/lA/t2", {"added": 1, "pos": 1.0}, T0 + 3); a.set("item/lA/t3", {"added": 1, "pos": 2.0, "prio": True}, T0 + 4)
a.sync(s, T0 + 10); b.sync(s, T0 + 11)
l = s.state["lists"][1]
ok("list created with titles in pos order", l["title"] == "Watch soon" and l["showOnHome"] is True and [i["key"] for i in l["items"]] == ["t1", "t2", "t3"] and l["items"][2].get("prio") is True)
b.set("item/lA/t3", {"added": 1, "pos": -1.0, "prio": True}, T0 + 20)      # B drags t3 to the front
a.set("item/lA/t4", {"added": 2, "pos": 0.5}, T0 + 21)                     # A adds t4 between t1 and t2
b.sync(s, T0 + 30); a.sync(s, T0 + 30); b.sync(s, T0 + 31)
ok("reorder on one device + add on another merge", [i["key"] for i in s.state["lists"][1]["items"]] == ["t3", "t1", "t4", "t2"], [i["key"] for i in s.state["lists"][1]["items"]])
ok("converged", a.local == b.local == s.flat())
b.set("list/lB", {"title": "Second", "order": 0.5}, T0 + 40); b.sync(s, T0 + 41); a.sync(s, T0 + 42)
ok("My List stays first; lists follow order", [l["id"] for l in s.state["lists"]] == ["mylist", "lB", "lA"])
a.delete("list/lA", T0 + 50); b.set("item/lA/t9", {"added": 3, "pos": 9.0}, T0 + 45)
a.sync(s, T0 + 60); b.sync(s, T0 + 60); a.sync(s, T0 + 61)
ok("deleting a list removes its titles everywhere", not any(k.startswith(("list/lA", "item/lA/")) for k in list(a.local) + list(b.local) + list(s.flat())), [k for k in b.local if "lA" in k])
ok("converged after list delete", a.local == b.local == s.flat())

# paging, cursors, compaction
s = Server(); d = Device("D")
for i in range(250): s.state["progress"][f"f{i}.mkv"] = P(i + 1, at=T0 + i)
r = s.pull("", T0 + 1000, limit=100)
ok("paged pull", len(r["changes"]) == 100 and r["more"] is True and r.get("reset") is True)
d.sync(s, T0 + 1000, limit=100)
ok("paged pull collects everything", d.local == s.flat() and len(d.local) == 251)
ok("unknown / garbage cursor -> start over", s.pull("nonsense", T0 + 1001).get("reset") is True and s.pull("deadbeef:3", T0 + 1001).get("reset") is True and s.pull(f"{s.meta['epoch']}:999999", T0 + 1001).get("reset") is True)
for i in range(250): del s.state["progress"][f"f{i}.mkv"]
old_cursor = d.cursor
S.reconcile(s.state, s.meta, T0 + 2000)
ok("deletes become tombstones", sum(1 for e in s.meta["e"].values() if e.get("d")) == 250)
later = T0 + 2000 + S.TOMB_KEEP_MS + 1
S.compact(s.meta, later)
ok("old tombstones are compacted away", not any(e.get("d") for e in s.meta["e"].values()) and s.meta["floor"] > 0)
r = d.sync(s, later + 1)
ok("a device behind the compaction point starts over and still converges", d.local == s.flat())
s = Server(); S.reconcile(s.state, s.meta, T0)
for i in range(S.SEEN_IDS + 500):
    s.meta["ids"].append(f"x{i}")
S.compact(s.meta, T0)
ok("seen change ids are bounded", len(s.meta["ids"]) == S.SEEN_IDS)
s.meta = {"junk": 1}
ok("a damaged sidecar is rebuilt", S._ok_meta(S.ensure_meta(s.meta)))

# ---------------------------------------------------------------- random interleavings
print("== random interleavings")
TITLES = [f"tmdb:movie:{i}" for i in range(8)]; FILES = [f"v{i}.mkv" for i in range(6)]; LISTS = ["mylist", "l1", "l2"]
def rnd_run(seed):
    R = random.Random(seed)
    s = Server(); devs = [Device("A"), Device("B", skew=R.choice([0, 7200_000, -3600_000])), Device("C")]
    now = T0
    for step in range(R.randint(20, 90)):
        now += R.randint(1, 5000)
        d = R.choice(devs); op = R.random()
        t = now - R.choice([0, 0, 0, 1000, 60000])
        if op < 0.22:
            pr = P(R.randint(0, 5000)); x = R.random()
            if x < 0.15: pr = P(0, done=True, completedAt=t)
            elif x < 0.2: pr = dict(pr, dismissed=True)
            d.set("progress/" + R.choice(FILES), pr, t, reset=R.random() < 0.1)
        elif op < 0.32: d.set("rating/" + R.choice(TITLES), R.randint(1, 10), t)
        elif op < 0.37: d.delete("rating/" + R.choice(TITLES), t)
        elif op < 0.45: d.set("pref/" + R.choice("abc"), R.choice([1, "x", {"n": R.randint(0, 3)}, [1, 2]]), t)
        elif op < 0.50: d.set("list/" + R.choice(LISTS), {"title": R.choice(["One", "Two"]), "showOnHome": R.random() < .5, "order": R.random() * 3}, t)
        elif op < 0.53: d.delete("list/" + R.choice(LISTS[1:]), t)
        elif op < 0.68:
            v = {"added": t // 1000, "pos": R.uniform(-3, 3)}
            if R.random() < .3: v["prio"] = True
            d.set(f"item/{R.choice(LISTS)}/{R.choice(TITLES)}", v, t)
        elif op < 0.74: d.delete(f"item/{R.choice(LISTS)}/{R.choice(TITLES)}", t)
        elif op < 0.80: s.web_progress(R.choice(FILES), P(R.randint(0, 5000), at=now))
        elif op < 0.84: s.web_rate(R.choice(TITLES), R.randint(1, 10), now)
        elif op < 0.88: s.web_list_add("mylist", R.choice(TITLES), now)
        else: d.sync(s, now, lose_reply=R.random() < 0.2, limit=R.choice([None, 3, 7]))
    for rnd in range(2):
        for d in devs:
            now += 10; d.sync(s, now)
    flat = s.flat()
    for d in devs:
        if d.local != flat:
            diff = {k: (d.local.get(k), flat.get(k)) for k in set(d.local) | set(flat) if d.local.get(k) != flat.get(k)}
            return f"seed {seed}: {d.name} differs: {diff}"
    for l in s.state["lists"]:
        keys = [i["key"] for i in l["items"]]
        if len(keys) != len(set(keys)): return f"seed {seed}: duplicate titles in {l['id']}"
        pos = [flat[f"item/{l['id']}/{k}"]["pos"] for k in keys]
        if any(y <= x for x, y in zip(pos, pos[1:])): return f"seed {seed}: pos not increasing in {l['id']}"
    if s.state["lists"][0]["id"] != "mylist": return f"seed {seed}: My List not first"
    seq = s.meta["seq"]; S.reconcile(s.state, s.meta, now + 5)
    if s.meta["seq"] != seq: return f"seed {seed}: sidecar not settled after sync"
    return None
bad = [e for e in (rnd_run(i) for i in range(600)) if e]
ok("600 random three-device runs (offline queues, lost replies, skewed clock, web writes) all converge", not bad, "\n   " + "\n   ".join(bad[:4]))

print(f"\n{PASS} passed, {FAIL} failed"); sys.exit(1 if FAIL else 0)
