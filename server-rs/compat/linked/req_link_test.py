"""Title requests across linked servers: pick which servers a request goes to, cancel it on some or all of them,
statuses coming back, offline servers catching up, a server that doesn't take requests, and who may cancel what."""
import sys
import rig
from rig import get, post, req, wait
P = F = 0
def ok(name, cond, extra=""):
    global P, F
    if cond: P += 1; print("  PASS", name)
    else: F += 1; print("  FAIL", name, str(extra)[:400])

def mine(n, pid, tid):
    return next((r for r in get(n, "/api/requests?p=" + pid)[1].get("requests", []) if r["tmdbId"] == tid and r.get("mine")), None)
def on(n, tid):
    return next((r for r in get(n, "/api/requests")[1].get("requests", []) if r["tmdbId"] == tid), None)
def tstat(row, tid_):
    return next((t["status"] for t in (row or {}).get("targets", []) if t["id"] == tid_), None)

rig.build()
X = {"NIMBUS_REQ_SYNC": "1"}
try:
    for n in "AB": rig.start(n, X)
    idA, idB = get("A", "/api/link/info")[1]["id"], get("B", "/api/link/info")[1]["id"]
    code = post("B", "/api/link/code")[1]["code"]
    ok("A and B link", post("A", "/api/link/join", {"code": code})[0] == 200)
    ok("both active", wait(lambda: get("B", "/api/link/status")[1]["peers"][0]["status"] == "active"))
    j = post("A", "/api/profiles", {"action": "create", "name": "Ann", "color": 1, "face": 1})[1]
    j = post("A", "/api/profiles", {"action": "create", "name": "Bob", "color": 2, "face": 2})[1]
    ann, bob = [p["id"] for p in j["profiles"]][-2:]

    print("== where can I send it?")
    st, j = get("A", "/api/requests/targets?p=" + ann)
    ids = [t["id"] for t in j.get("targets", [])]
    ok("targets: this server first, then the linked one", st == 200 and ids[:1] == ["local"] and idB in ids, j)
    ok("this server is named and marked here", j["targets"][0].get("here") is True and j["targets"][0].get("name"), j)

    print("== send to both, cancel on one")
    st, j = post("A", "/api/requests?p=" + ann, {"kind": "movie", "tmdbId": 777, "title": "Wanted", "targets": ["local", idB]})
    ok("request to A and B accepted", st == 200 and j.get("sent", {}).get(idB) == "pending", (st, j))
    rb = on("B", 777)
    ok("B's approvers see it, with who and where from", rb and rb["status"] == "pending" and any("Ann" in b["name"] for b in rb["by"]), rb)
    row = mine("A", ann, 777)
    ok("My requests: one row, a status per server", row and tstat(row, "local") == "pending" and tstat(row, idB) == "pending", row)
    st, j = post("A", "/api/requests/%s/cancel?p=%s" % (row["id"], bob), {"targets": [idB]})
    ok("someone else can't cancel it", st in (403, 404) and on("B", 777), (st, j))
    st, j = post("A", "/api/requests/%s/cancel?p=%s" % (row["id"], ann), {"targets": [idB]})
    ok("cancel on B only", st == 200 and j.get("cancelled") == [idB], (st, j))
    ok("gone from B's queue", wait(lambda: on("B", 777) is None, 8))
    row = mine("A", ann, 777)
    ok("still asked on A, B dropped from the row", row and tstat(row, "local") == "pending" and tstat(row, idB) is None, row)
    st, j = post("A", "/api/requests/%s/cancel?p=%s" % (row["id"], ann), {"all": True})
    ok("cancel everywhere", st == 200 and mine("A", ann, 777) is None and on("A", 777) is None, (st, j))

    print("== only to the linked server; status comes back")
    st, j = post("A", "/api/requests?p=" + ann, {"kind": "movie", "tmdbId": 778, "title": "Elsewhere", "targets": [idB]})
    ok("request to B only", st == 200 and j["request"].get("remote") and on("A", 778) is None, (st, j))
    ok("A's own queue doesn't show it", all(r["tmdbId"] != 778 or r.get("mine") for r in get("A", "/api/requests")[1]["requests"]))
    rb = on("B", 778)
    st, j = req("B", "PATCH", "/api/requests/" + rb["id"], {"status": "approved"})
    ok("B approves", st == 200, (st, j))
    ok("A sees 'approved' for B", wait(lambda: tstat(mine("A", ann, 778), idB) == "approved", 10), mine("A", ann, 778))

    print("== cancel while the other server is off")
    rig.stop("B")
    row = mine("A", ann, 778)
    st, j = post("A", "/api/requests/%s/cancel?p=%s" % (row["id"], ann), {"all": True})
    row = mine("A", ann, 778)
    ok("shows as cancelled, still syncing", st == 200 and row and tstat(row, idB) == "cancelled" and row["targets"][0]["syncing"], (st, row))
    rig.start("B", X)
    ok("B drops it once it's back", wait(lambda: on("B", 778) is None, 20), on("B", 778))
    ok("...and A's row is gone", wait(lambda: mine("A", ann, 778) is None, 10), mine("A", ann, 778))

    print("== a server that doesn't take requests from that device")
    ok("B switches requests off for A", post("B", "/api/link/grant", {"id": idA, "requests": False})[0] == 200)
    st, j = post("A", "/api/requests?p=" + ann, {"kind": "movie", "tmdbId": 779, "title": "Nope", "targets": [idB]})
    ok("refused, said plainly", st == 200 and j["sent"].get(idB) == "declined" and on("B", 779) is None, (st, j))
    ok("B no longer offered as a target", wait(lambda: idB not in [t["id"] for t in get("A", "/api/requests/targets?p=" + ann)[1]["targets"]], 40))
    st, j = post("A", "/api/requests?p=" + ann, {"kind": "movie", "tmdbId": 780, "title": "Nope 2", "targets": [idB]})
    ok("sending there anyway -> 403", st == 403, (st, j))
    st, j = post("A", "/api/requests?p=" + ann, {"kind": "movie", "tmdbId": 781, "title": "Nope 3", "targets": ["made-up"]})
    ok("unknown server -> 403", st == 403, (st, j))
    st, j = post("A", "/api/requests?p=" + ann, {"kind": "movie", "tmdbId": 782, "title": "Old app"})
    ok("no targets (older apps) = this server only", st == 200 and on("A", 782) and not j.get("sent"), (st, j))
finally:
    rig.stop_all()
print("%d passed, %d failed" % (P, F))
sys.exit(1 if F else 0)
