import json, os, glob, urllib.request
B = "http://127.0.0.1:8080"
D = "/Users/albertbarbu/Library/Application Support/Nimbus"
def get(p):
    try:
        with urllib.request.urlopen(B + p, timeout=60) as r: return json.loads(r.read() or b"null")
    except Exception as e: return {"_err": str(e)}
def short(v, n=1500): s = json.dumps(v)[:n]; print(s)
print("== status"); short(get("/api/status"), 400)
print("== seasonlayout"); short(get("/api/seasonlayout?id=65942"), 3000)
d = get("/api/catalog/details?type=tv&id=65942")
print("== details keys tmdbSeasons/seasonsCount/err"); short({k: d.get(k) for k in ("tmdbSeasons","seasonsCount","episodesCount","error","_err","id")}, 2000)
for s in range(1, 6):
    j = get(f"/api/catalog/season?id=65942&s={s}")
    eps = j.get("episodes") if isinstance(j, dict) else None
    print(f"== season {s}:", (len(eps) if isinstance(eps, list) else None), short.__name__ and json.dumps({k: j.get(k) for k in ("error","_err","name","season")} if isinstance(j, dict) else j)[:300])
lib = get("/api/library")
ts = lib.get("titles", lib if isinstance(lib, list) else []) if isinstance(lib, (dict, list)) else []
for t in (ts if isinstance(ts, list) else []):
    if str(t.get("tmdbId")) == "65942" or "re zero" in (t.get("title") or "").lower() or "re:zero" in (t.get("title") or "").lower():
        eps = t.get("episodes") or []
        print("== library title", t.get("id"), t.get("title"), "seasons", t.get("seasons"), "eps", len(eps), "first", [(e.get("season"), e.get("episode")) for e in eps[:3]], "last", [(e.get("season"), e.get("episode")) for e in eps[-3:]], "tmdbId", t.get("tmdbId"))
for f in ("season_layouts.json", "season_counts.json"):
    p = os.path.join(D, f); print("==", f, open(p).read()[:1500] if os.path.exists(p) else "MISSING")
print("== tmdb_cache entries for 65942")
n = 0
for p in glob.glob(os.path.join(D, "tmdb_cache", "*.json")):
    try: raw = open(p).read()
    except Exception: continue
    if "65942" not in raw and '"groups"' not in raw: continue
    try: v = json.loads(raw)
    except Exception: continue
    body = v.get("data", v) if isinstance(v, dict) else v
    if not isinstance(body, dict): continue
    if body.get("id") == 65942 and "seasons" in body:
        print(os.path.basename(p), "SHOW seasons", [(s.get("season_number"), s.get("episode_count")) for s in body["seasons"]], "layout", body.get("nimbusLayout"), "keys", list(v.keys())[:6] if isinstance(v, dict) else None)
    elif body.get("id") == 65942 and "results" in body:
        print(os.path.basename(p), "GROUPS", [(g.get("id"), g.get("name"), g.get("type"), g.get("group_count"), g.get("episode_count")) for g in body["results"]])
    elif "groups" in body and isinstance(body["groups"], list) and "65942" in raw:
        print(os.path.basename(p), "GROUP DETAIL", body.get("id"), body.get("name"), [(g.get("name"), g.get("order"), len(g.get("episodes") or [])) for g in body["groups"]][:10])
    n += 1
    if n > 25: break
