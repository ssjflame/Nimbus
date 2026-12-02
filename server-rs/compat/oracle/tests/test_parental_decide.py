"""Exhaustive unit tests for parental.decide / layers / scrub / PINs and activity. Run: python3.9 test_decide.py [server dir]"""
import itertools, json, sys, tempfile, os, time
sys.path.insert(0, sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import parental as P, activity as A

ok = bad = 0
def check(name, cond):
    global ok, bad
    if cond: ok += 1
    else:
        bad += 1; print("  FAIL", name)

# ---- ladder
check("levels", [P.level(c) for c in ("U", "PG", "12A", "12", "15", "18", "R18")] == [0, 1, 2, 2, 3, 4, 4])
check("level junk", P.level("TV-MA") is None and P.level(None) is None and P.level("") is None)
check("level spacing/case", P.level(" 12a ") == 2)
check("clean_limit", [P.clean_limit(x) for x in ("u", "PG", "12A", "12", "15", "18", "R18", None, "", "none")] ==
      ["U", "PG", "12", "12", "15", "18", "18", None, None, None])
for junk in ("TV-14", "13", "x", 7):
    try: P.clean_limit(junk); check("clean_limit rejects %r" % (junk,), False)
    except ValueError: check("clean_limit rejects", True)

# ---- exhaustive decide vs an independent oracle
CERTS = [None, "U", "PG", "12A", "12", "15", "18"]
LIMITS = [None, "U", "PG", "12", "15", "18"]
ORDER = {"U": 0, "PG": 1, "12A": 2, "12": 2, "15": 3, "18": 4}
def oracle(key, cert, known, limit, kids, hide, in_allow, in_block):
    if in_block: return False
    if in_allow: return True
    lim = limit or ("PG" if kids else None)
    hid = hide if hide is not None else kids
    if lim is None and not hid: return True
    if cert is None:
        if not known: return False
        return not hid
    return lim is None or ORDER[cert] <= ORDER[lim]
n = 0
for cert, limit, kids, hide, in_allow, in_block, known in itertools.product(CERTS, LIMITS, (False, True), (None, False, True), (False, True), (False, True), (True, False)):
    if cert is not None and not known: continue
    r = P.normalize({"maxRating": limit, "kids": kids, "hideUnrated": hide,
                     "allow": ["movie:1"] if in_allow else [], "block": ["movie:1"] if in_block else []})
    got = P.decide("movie:1", cert, r, known)[0]
    want = oracle("movie:1", cert, known, limit, kids, hide, in_allow, in_block)
    n += 1
    if got != want:
        check("decide cert=%s limit=%s kids=%s hide=%s allow=%s block=%s known=%s -> %s" % (cert, limit, kids, hide, in_allow, in_block, known, got), False)
check("exhaustive decide (%d cases)" % n, True)
# other titles are unaffected by lists
r = P.normalize({"maxRating": "12", "allow": ["movie:1"], "block": ["show:2"]})
check("allow only its key", P.decide("movie:9", "18", r) == (False, "rating") and P.decide("movie:1", "18", r) == (True, "allowed"))
check("block only its key", P.decide("show:2", "U", r) == (False, "blocked") and P.decide("show:3", "U", r)[0])
check("movie vs show ids differ", P.decide("show:1", "18", r)[0] is False)
check("block beats allow when posted on both", P.decide("movie:5", "U", P._merge(None, {"allow": ["movie:5"], "block": ["movie:5"]}, False))[0] is False)
check("no record = open", P.decide("movie:1", "18", None) == (True, "open"))
check("empty record = open", P.decide("movie:1", "18", P.normalize({}))[0])
check("reasons", P.decide("m", None, P.normalize({"kids": True}))[1] == "unrated" and P.decide("movie:1", None, P.normalize({"maxRating": "15"}), known=False)[1] == "pending")
check("kids default PG", P.effective_limit(P.normalize({"kids": True})) == "PG" and P.decide("movie:1", "12", P.normalize({"kids": True}))[0] is False and P.decide("movie:1", "PG", P.normalize({"kids": True}))[0])
check("kids + explicit limit", P.decide("movie:1", "12A", P.normalize({"kids": True, "maxRating": "12"}))[0])
check("kids hides unrated by default, can be switched off", P.hides_unrated(P.normalize({"kids": True})) and not P.hides_unrated(P.normalize({"kids": True, "hideUnrated": False})))
check("limit without hide lets unrated through", P.decide("lib:x", None, P.normalize({"maxRating": "PG"}))[0])
check("hide without limit", P.decide("lib:x", None, P.normalize({"hideUnrated": True}))[0] is False and P.decide("lib:x", "18", P.normalize({"hideUnrated": True}))[0])

# ---- layers: both must allow; an allow in one layer doesn't override the other layer
acct = P.normalize({"maxRating": "15"}); prof = P.normalize({"maxRating": "PG", "allow": ["movie:7"]})
for cert in CERTS[1:]:
    want = ORDER[cert] <= 1
    check("layers strictest wins %s" % cert, P.decide_all("movie:1", cert, [acct, prof])[0] == want)
check("profile allow can't beat account limit", P.decide_all("movie:7", "18", [acct, prof])[0] is False)
check("profile allow works under account limit", P.decide_all("movie:7", "15", [acct, prof])[0])
check("account allow + profile limit still limited", P.decide_all("movie:8", "18", [P.normalize({"maxRating": "12", "allow": ["movie:8"]}), prof])[0] is False)
check("account block always wins", P.decide_all("movie:7", "U", [P.normalize({"block": ["movie:7"]}), prof])[0] is False)
check("combined limit", P.combined_limit([acct, prof]) == "PG" and P.combined_limit([]) is None and P.combined_limit([P.normalize({"kids": True}), acct]) == "PG")
check("no layers = open", P.decide_all("movie:1", "18", [])[0] and not P.restricts([]) and not P.needs_rating([]))
check("needs_rating", P.needs_rating([prof]) and not P.needs_rating([P.normalize({"block": ["movie:1"]})]) and P.restricts([P.normalize({"block": ["movie:1"]})]))

# ---- keys
check("keys", P.title_key("movie", 603) == "movie:603" and P.title_key("tv", "1399") == "show:1399" and P.title_key("show", None, "shows/X") == "lib:shows/X" and P.title_key("movie") is None)
check("key_of", P.key_of({"id": "tmdb:show:5", "type": "show"}) == "show:5" and P.key_of({"id": "movies/Dune", "type": "movie", "tmdbId": 438631}) == "movie:438631" and P.key_of({"id": "movies/Home", "type": "movie"}) == "lib:movies/Home" and P.key_of("x") is None)

# ---- normalize is junk-proof
for junk in (None, 5, "x", [], {"maxRating": "banana", "allow": "x", "block": [1, {"key": "bad key"}, {"key": "movie:1", "title": "<b>A</b>\x00", "year": "nope"}], "pin": "1234"}):
    r = P.normalize(junk)
    check("normalize junk", r["maxRating"] is None and r["pin"] is None and all("key" in e for e in r["block"]))
check("normalize strips markup", P.normalize({"block": [{"key": "movie:1", "title": "<b>A</b>"}]})["block"][0]["title"] == "bA/b")
check("list cap", len(P.normalize({"allow": ["movie:%d" % i for i in range(900)]})["allow"]) == P.MAX_LIST)
check("dedupe", len(P.normalize({"allow": ["movie:1", "movie:1", {"key": "movie:1"}]})["allow"]) == 1)

# ---- scrub
T = lambda i, t="movie": {"id": "tmdb:%s:%d" % (t, i), "type": t, "tmdbId": i, "title": "T%d" % i}
doc = {"rows": [{"key": "a", "title": "Row A", "items": [T(1), T(2), T(3)]}, {"key": "b", "title": "Row B", "items": [T(2)]},
                {"key": "c", "title": "Empty already", "items": []}],
       "hero": T(2), "collection": {"prev": T(1), "next": T(2), "name": "X"}, "n": 3, "similar": [T(2), T(4)], "names": ["a"]}
snap = json.dumps(doc, sort_keys=True)
out = P.scrub(doc, lambda t: t["tmdbId"] != 2)
check("scrub doesn't mutate", json.dumps(doc, sort_keys=True) == snap)
check("scrub rows", [x["tmdbId"] for x in out["rows"][0]["items"]] == [1, 3])
check("scrub drops emptied row, keeps already-empty row", [r["key"] for r in out["rows"]] == ["a", "c"])
check("scrub dict values -> None", out["hero"] is None and out["collection"]["next"] is None and out["collection"]["prev"]["tmdbId"] == 1)
check("scrub lists + scalars", [x["tmdbId"] for x in out["similar"]] == [4] and out["n"] == 3 and out["names"] == ["a"])
check("scrub top-level title", P.scrub(T(2), lambda t: False) is None and P.scrub([T(1), T(2)], lambda t: t["tmdbId"] == 1) == [T(1)])
check("scrub nested title inside title", P.scrub(dict(T(1), similar=[T(2)]), lambda t: t["tmdbId"] != 2)["similar"] == [])
check("collect", len(P.collect_titles(doc)) == 9)
check("is_title", P.is_title(T(1)) and not P.is_title({"id": "x", "type": "person", "title": "a"}) and not P.is_title({"id": 5, "type": "movie", "title": "a"}) and not P.is_title({"key": "movie:1"}))

# ---- PINs
pin = P.hash_pin("4821")
check("pin ok/bad", P.check_pin("4821", pin) and not P.check_pin("4822", pin) and not P.check_pin("", pin) and not P.check_pin("4821", None))
for badpin in ("123", "abcd", "123456789", None):
    try: P.hash_pin(badpin); check("pin rejects %r" % (badpin,), False)
    except ValueError: check("pin rejects", True)
check("pin salted", P.hash_pin("4821")["hash"] != pin["hash"])

# ---- roles
# three roles: owner > admin (old name "coowner") > member; you control only roles strictly below you
check("control", P.can_control("owner", "admin") and P.can_control("owner", "coowner") and P.can_control("owner", "member")
      and P.can_control("admin", "member") and P.can_control("coowner", "member")
      and not P.can_control("admin", "admin") and not P.can_control("admin", "coowner") and not P.can_control("coowner", "admin")
      and not P.can_control("admin", "owner") and not P.can_control("owner", "owner") and not P.can_control("member", "member"))

# ---- store
d = tempfile.mkdtemp()
P.init(d)
check("store empty", not P.any_rules() and P.user_rules("u1") is None and P.profile_rules("p1") is None and P.profile_rules("p1", True)["kids"])
P.set_user_rules("u1", {"maxRating": "12A", "block": [{"key": "movie:5", "title": "Five"}]})
check("user rules saved", P.user_rules("u1")["maxRating"] == "12" and P.any_rules())
check("file mode 0600", (os.stat(os.path.join(d, "parental.json")).st_mode & 0o777) == 0o600)
check("user pin ignored", P.set_user_rules("u1", {"pin": "1234"})["pin"] is None)
P.set_profile_rules("p1", {"kids": True, "pin": "1234"})
check("profile pin stored hashed", P.profile_has_pin("p1") and '"1234"' not in open(os.path.join(d, "parental.json")).read() and P.verify_profile_pin("p1", "1234") and not P.verify_profile_pin("p1", "0000"))
check("public hides pin", "pin" not in P.public(P.profile_rules("p1")) and P.public(P.profile_rules("p1"))["hasPin"] and P.public(P.profile_rules("p1"))["limit"] == "PG")
P.init(d)
check("reload from disk", P.user_rules("u1")["block"][0]["title"] == "Five" and P.profile_has_pin("p1"))
P.lock("dev:1", "p1")
check("lock", P.locked_profile("dev:1") == "p1" and P.locked_profile("dev:2") is None)
check("unlock wrong pin", P.unlock("dev:1", "0000")[0] is False and P.locked_profile("dev:1") == "p1")
for _ in range(4): P.unlock("dev:1", "0000")
okk, err, retry = P.unlock("dev:1", "1234")
check("5 wrong pins -> locked out even with the right one", okk is False and retry and retry > 0)
P._fails.clear()
check("unlock right pin", P.unlock("dev:1", "1234")[0] and P.locked_profile("dev:1") is None)
P.set_profile_rules("p2", {"maxRating": "PG"}); P.lock("dev:3", "p2")
check("no pin = free to leave", P.unlock("dev:3")[0])
P.lock("dev:4", "p1"); P.forget_profile("p1")
check("forget profile drops rules + locks", P.profile_rules("p1") is None and P.locked_profile("dev:4") is None)
P.set_user_rules("u1", {"maxRating": None, "block": []})
check("cleared rules removed", P.user_rules("u1") is None)
try: P.set_profile_rules("p2", {"maxRating": "banana"}); check("bad limit rejected", False)
except ValueError: check("bad limit rejected", True)
try: P.set_profile_rules("p2", {"allow": "movie:1"}); check("bad list rejected", False)
except ValueError: check("bad list rejected", True)

# ---- activity
A.init(d)
t0 = 1_700_000_000
check("log", A.log("watch", user="u1", user_name="Ann", profile="p1", tid="movie:1", title="One", now=t0)["kind"] == "watch")
check("watch dedupe 30 min", A.log("watch", user="u1", profile="p1", tid="movie:1", now=t0 + 600) is None and A.log("watch", user="u1", profile="p1", tid="movie:1", now=t0 + 1900) is not None)
check("other profile not deduped", A.log("watch", user="u1", profile="p2", tid="movie:1", now=t0 + 601) is not None)
A.log("download", user="u2", profile="p9", tid="show:2", title="Two", now=t0 + 700)
A.log("request", user="u2", tid="movie:3", title="Three", now=t0 + 800)
A.log("add", user="u1", tid="movie:4", title="Four", detail="x" * 500, now=t0 + 900)
check("unknown kind", A.log("delete", user="u1") is None)
ev = A.query()
check("query newest first", [e["t"] for e in ev] == sorted([e["t"] for e in ev], reverse=True) and len(ev) == 6)
check("query filters", len(A.query(user="u2")) == 2 and len(A.query(kind="watch")) == 3 and len(A.query(profile="p1")) == 2 and len(A.query(user="u1", kind="add")) == 1)
check("since/before/limit", len(A.query(since=(t0 + 700) * 1000)) == 3 and len(A.query(before=(t0 + 700) * 1000)) == 2 and len(A.query(limit=2)) == 2)
check("detail clipped", len(A.query(kind="add")[0]["detail"]) == 200)
for bad_ in ({"kind": "nope"}, {"since": "x"}):
    try: A.query(**bad_); check("query rejects", False)
    except ValueError: check("query rejects", True)
A.MAX_EVENTS, A.KEEP_EVENTS = 50, 30
for i in range(60): A.log("add", user="u3", tid="movie:%d" % (100 + i), now=t0 + 2000 + i)
check("bounded", len(A._lines()) <= 50)
A.forget_user("u3")
check("forget user", not A.query(user="u3") and len(A.query(user="u2")) <= 2)
with open(os.path.join(d, "activity.jsonl"), "a") as fh: fh.write("not json\n{}\n")
check("junk lines ignored", all(e.get("kind") in A.KINDS for e in A.query(limit=1000)))

print("\n%d passed, %d failed" % (ok, bad))
sys.exit(1 if bad else 0)
