"""Differential test: the same random mix of web writes (/api/state, /api/lists) and device pushes (/api/sync) goes to
the Python server and the Rust server; every push answer, every pull and the final state must agree.
    NIMBUS_SERVER_BIN=../target/release/nimbus-server python3 sync_diff.py [seed] [steps]"""
import json, os, random, sys, time
import harness as H
from sync_http import C
SEED = int(sys.argv[1]) if len(sys.argv) > 1 else 7
STEPS = int(sys.argv[2]) if len(sys.argv) > 2 else 400
BIN = os.environ.get("NIMBUS_SERVER_BIN", "")
if not BIN:
    print("set NIMBUS_SERVER_BIN"); sys.exit(2)
PASS = FAIL = 0
def ok(n, c, x=""):
    global PASS, FAIL
    if c: PASS += 1
    else:
        FAIL += 1; print("  FAIL", n, str(x)[:4000])
def dd(a, b, path=""):
    """Short description of where two JSON values differ."""
    if a == b: return []
    if isinstance(a, dict) and isinstance(b, dict):
        out = []
        for k in sorted(set(a) | set(b), key=str):
            if k not in a: out.append(f"{path}/{k}: only rs = {json.dumps(b[k], ensure_ascii=False)[:200]}")
            elif k not in b: out.append(f"{path}/{k}: only py = {json.dumps(a[k], ensure_ascii=False)[:200]}")
            else: out += dd(a[k], b[k], f"{path}/{k}")
        return out[:12]
    if isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
        out = []
        for i, (x, y) in enumerate(zip(a, b)): out += dd(x, y, f"{path}[{i}]")
        return out[:12]
    return [f"{path}: py = {json.dumps(a, ensure_ascii=False)[:300]} | rs = {json.dumps(b, ensure_ascii=False)[:300]}"]
def norm_state(s):
    out = {"progress": s.get("progress"), "ratings": s.get("ratings"), "prefs": s.get("prefs"), "likes": s.get("likes"), "mylist": s.get("mylist"),
           "lists": [{"id": l["id"], "title": l.get("title"), "subtitle": l.get("subtitle"), "showOnHome": l.get("showOnHome"), "prioList": l.get("prioList"),
                      "items": [(i["key"], bool(i.get("prio"))) for i in l.get("items", [])]} for l in s.get("lists", [])]}
    return out
def norm_push(r):
    if not isinstance(r, dict) or "applied" not in r: return r
    def strip(x):
        x = dict(x); x.pop("t", None)
        if isinstance(x.get("v"), dict): x["v"] = {k: v for k, v in x["v"].items() if k != "added"}
        return x
    return {"applied": r["applied"], "duplicate": r["duplicate"], "rejected": [strip(x) for x in r["rejected"]], "superseded": [strip(x) for x in r["superseded"]]}
def norm_pull(j):
    if not isinstance(j, dict) or "changes" not in j: return j
    out = {}
    for c in j["changes"]:
        v = c.get("v")
        if isinstance(v, dict) and c["k"].startswith("item/"): v = {k: x for k, x in v.items() if k != "added"}
        out[c["k"]] = "DEL" if c.get("del") else v
    return {"changes": out, "more": j.get("more"), "reset": j.get("reset")}
try:
    H.BIN = ""
    appP, envP = H.make_app("diff_py", 9393)
    H.start_server(appP, envP, 8393)
    H.BIN = BIN
    appR, envR = H.make_app("diff_rs", 9393)
    H.start_server(appR, envR, 8394)
    S = [C(8393), C(8394)]
    pids = []
    for c in S:
        st, j = c.post("/api/profiles", {"action": "create", "name": "Diff", "color": 1, "face": 1}); pids.append(j["profiles"][-1]["id"])
    rnd = random.Random(SEED)
    base = int(time.time() * 1000) - 3 * 3600 * 1000
    tick = [0]
    def ts():
        tick[0] += rnd.choice([50, 50, 250, 1000, 5000]); return base + tick[0]   # 50 ms apart: a clock-corrected push lands a few ms off, which must not reorder anything
    videos = [f"movies/F{i}/f{i}.mkv" for i in range(6)]
    titles = [f"tmdb:movie:{i}" for i in range(8)]
    lids = ["mylist", "la", "lb", "lc"]
    sent = {"a": [], "b": [], "c": []}
    cursors = [{}, {}]
    idn = [0]
    def change(dev):
        idn[0] += 1
        c = {"id": f"{dev}{idn[0]}", "t": ts() - rnd.choice([0, 0, 0, 60000, 600000])}
        kind = rnd.choice(["progress"] * 5 + ["rating"] * 2 + ["item"] * 4 + ["pref", "list", "like", "bad"])
        if kind == "progress":
            c["k"] = "progress/" + rnd.choice(videos)
            if rnd.random() < 0.1: c["del"] = True
            else:
                v = {"t": rnd.randrange(0, 6000), "d": 6000, "at": c["t"], "title": "x"}
                r = rnd.random()
                if r < 0.15: v["done"] = True
                elif r < 0.2: v["dismissed"] = True
                elif r < 0.25: v["watched"] = True
                c["v"] = v
                if rnd.random() < 0.05: c["reset"] = True
        elif kind == "rating":
            c["k"] = "rating/" + rnd.choice(titles)
            if rnd.random() < 0.25: c["del"] = True
            else: c["v"] = rnd.choice([1, 5, 8, 10, 11, 0, 7.5, "9"])
        elif kind == "item":
            c["k"] = f"item/{rnd.choice(lids + ['nolist'])}/{rnd.choice(titles)}"
            if rnd.random() < 0.3: c["del"] = True
            else:
                v = {"added": 1700000000 + idn[0]}
                if rnd.random() < 0.5: v["pos"] = rnd.choice([0, 1, 2.5, -1, 10, rnd.random() * 5])
                if rnd.random() < 0.3: v["prio"] = True
                c["v"] = v
        elif kind == "pref":
            c["k"] = "pref/" + rnd.choice(["theme", "subs", "grid"])
            c["v"] = rnd.choice([{"scheme": "plum"}, {"size": 2}, 3, "x", [1, 2.5], {"a": {"b": 1e-7}}])
        elif kind == "list":
            lid = rnd.choice(lids)
            c["k"] = "list/" + lid
            if rnd.random() < 0.2: c["del"] = True
            else:
                v = {"title": rnd.choice(["Later", "Später ✓", "", "T" * 60]), "subtitle": rnd.choice(["", "sub"]), "showOnHome": rnd.random() < 0.5}
                if rnd.random() < 0.5: v["order"] = rnd.choice([1, 2, 3.5, 0])
                if rnd.random() < 0.2: v["prioList"] = True
                c["v"] = v
        elif kind == "like":
            c["k"] = "like/" + rnd.choice(titles); c["v"] = True
        else:
            c["k"] = rnd.choice(["bogus/x", "progress/", "item/la/", "rating/x\u0001"]); c["v"] = rnd.choice([1, None, {"t": "x"}])
            if rnd.random() < 0.3: c["t"] = rnd.choice([0, -5, "x", base + 10 ** 12])
        return c
    for step in range(STEPS):
        r = rnd.random()
        if r < 0.55:
            dev = rnd.choice("abc")
            if sent[dev] and rnd.random() < 0.15: chs = rnd.choice(sent[dev])          # replay (the reply got lost)
            else:
                chs = [change(dev) for _ in range(rnd.randrange(1, 6))]; sent[dev].append(chs)
            body = {"device": dev, "changes": chs}
            if rnd.random() < 0.1: body["clientTime"] = int(time.time() * 1000) - 7200000; body["changes"] = [dict(x, t=x["t"] - 7200000) if isinstance(x.get("t"), int) else x for x in chs]
            res = [norm_push(c.post(f"/api/sync?p={p}", body)[1]) for c, p in zip(S, pids)]
            ok(f"step {step}: push answers agree", res[0] == res[1], json.dumps({"body": body, "diff": dd(res[0], res[1])}, ensure_ascii=False))
        elif r < 0.7:
            v = rnd.choice(videos); t = ts()
            patch = rnd.choice([{"progress": {v: {"t": rnd.randrange(0, 6000), "d": 6000, "at": t, "title": "x"}}}, {"ratings": {rnd.choice(titles): rnd.choice([3, 9, None])}}, {"prefs": {"theme": {"scheme": rnd.choice("xyz")}}}])
            for c, p in zip(S, pids): c.post(f"/api/state?p={p}", patch)
        elif r < 0.8:
            act = {"action": rnd.choice(["add", "remove"]), "id": "mylist", "key": rnd.choice(titles)}
            res = [c.post(f"/api/lists?p={p}", act)[0] for c, p in zip(S, pids)]
            ok(f"step {step}: list action status agrees", res[0] == res[1], (act, res))
        else:
            dev = rnd.choice("abc"); lim = rnd.choice([0, 0, 3])
            res = []
            for i, (c, p) in enumerate(zip(S, pids)):
                st, j = c.get(f"/api/sync?p={p}&since={cursors[i].get(dev, '')}" + (f"&limit={lim}" if lim else ""))
                if isinstance(j, dict) and j.get("cursor"): cursors[i][dev] = j["cursor"]
                res.append(norm_pull(j))
            ok(f"step {step}: pulls agree", res[0] == res[1], json.dumps(dd(res[0], res[1]), ensure_ascii=False))
        if True:
            res = [norm_state(c.get(f"/api/state?p={p}")[1]) for c, p in zip(S, pids)]
            ok(f"step {step}: states agree", res[0] == res[1], json.dumps(dd(res[0], res[1]), ensure_ascii=False))
            full = [norm_pull(c.get(f"/api/sync?p={p}")[1]) for c, p in zip(S, pids)]
            ok(f"step {step}: full pulls agree", full[0] == full[1], json.dumps(dd(full[0], full[1]), ensure_ascii=False))
        if FAIL >= 5: break
    # the two servers can take over each other's sidecar: hashes must match, so nothing looks changed
    H.stop_all(); time.sleep(0.5)
    import shutil
    shutil.rmtree(appR / "data"); shutil.copytree(appP / "data", appR / "data")
    H.BIN = BIN; H.start_server(appR, envR, 8394)
    c = C(8394); p = pids[0]
    side = json.loads((appR / "data" / "sync" / f"{p}.json").read_text())
    st, j = c.get(f"/api/sync?p={p}&since={side['epoch']}:{side['seq']}")
    ok("Rust on the Python server's data folder: nothing looks changed (same hashes)", st == 200 and j.get("changes") == [] and not j.get("reset"), j)
    log = (appR / "qa_server.log").read_text()
    ok("no panics in the Rust server log", "panicked" not in log, log[-800:])
finally:
    H.stop_all()
print(f"\nseed {SEED}: {PASS} passed, {FAIL} failed"); sys.exit(1 if FAIL else 0)
