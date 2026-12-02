"""Nimbus ratings-driven taste profile + recommendations (per profile).

Signals (strongest first): 1-10 ratings (<=4 are negative), titles in the library, list membership, finished
watches. Each seed title is described by TMDB metadata (genres, keywords, cast, directors/creators, language,
decade) and folded into a weighted feature vector. Candidates come from TMDB recommendations/similar of the
strongest seeds, discover queries for the top keywords / people, the requested row's own source, and an
acclaimed "wild card" pool outside the profile. Everything here is best-effort: any TMDB failure just means
fewer candidates.

server.py wires this up with init(deps); see API_NOTES.md "Ratings + recommendations".
"""
import hashlib
import os
import json
import re
import math
import threading
import time
from pathlib import Path

D = {}                    # deps from server.py
_lock = threading.Lock()
_build = {}               # pid -> {"running": bool, "at": ts}
_profiles = {}            # pid -> computed taste profile (memory)
_served = {}              # pid -> {title id: [(row, ts)]}  (cross-row "max 2 rows" bookkeeping)

DEFAULTS = {"wildcardShare": 0.15, "ownTitlesPerRow": "all", "ownRowsPerTitle": 2, "freshness": 0.3, "excludeGenres": [],
            "includeAnime": True, "maturityMax": None, "listPrioWeight": 0.85, "listOtherWeight": 0.15}


def prio_lists_on(state):
    """The opt-in "Priority lists" feature (profile prefs.priorityLists). Off: every list counts the same as before."""
    return bool(((state or {}).get("prefs") or {}).get("priorityLists"))


CERT_ORDER = ["U", "PG", "12", "12A", "15", "18", "R18"]
LANG_NAMES = {"en": "English", "ja": "Japanese", "ko": "Korean", "fr": "French", "es": "Spanish", "de": "German",
              "it": "Italian", "zh": "Chinese", "cn": "Cantonese", "hi": "Hindi", "sv": "Swedish", "da": "Danish",
              "no": "Norwegian", "pt": "Portuguese", "ru": "Russian", "tr": "Turkish", "th": "Thai", "pl": "Polish",
              "nl": "Dutch", "fi": "Finnish", "ta": "Tamil", "te": "Telugu", "id": "Indonesian", "ar": "Arabic"}
LANG_ADJ = {"ja": "Japanese", "ko": "Korean", "fr": "French", "es": "Spanish", "de": "German", "it": "Italian",
            "zh": "Chinese", "hi": "Indian", "sv": "Swedish", "da": "Danish", "en": "", "pt": "Portuguese",
            "tr": "Turkish", "th": "Thai", "pl": "Polish", "no": "Norwegian"}
ROTATE = 0.25             # share of a row's picks that change per refresh
CACHE_TTL = 24 * 3600


def init(deps):
    D.update(deps)
    (Path(D["data_dir"]) / "recs").mkdir(parents=True, exist_ok=True)


# ------------------------------------------------------------------ storage (data/recs/<pid>.json)
def _file(pid):
    return Path(D["data_dir"]) / "recs" / f"{pid}.json"


def _load(pid):
    try:
        return json.loads(_file(pid).read_text())
    except Exception:
        return {}


def _save(pid, st):
    f = _file(pid)
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_name(f.name + ".%s.tmp" % "%d-%d" % (os.getpid(), threading.get_ident()))
    tmp.write_text(json.dumps(st))
    tmp.replace(f)


def forget(pid):
    """Profile deleted: drop its taste profile, feedback and cached rows."""
    with _lock:
        _profiles.pop(pid, None)
        _served.pop(pid, None)
        if D.get("data_dir") and re.fullmatch(r"[A-Za-z0-9_-]{1,64}", str(pid or "")):
            try:
                _file(pid).unlink()
            except OSError:
                pass


def settings(pid):
    s = dict(DEFAULTS)
    s.update((_load(pid).get("settings") or {}))
    return s


def set_settings(pid, body):
    with _lock:
        st = _load(pid)
        if body.get("reset"):
            st = {}
            _profiles.pop(pid, None)
            _served.pop(pid, None)
        cur = dict(DEFAULTS, **(st.get("settings") or {}))
        if "wildcardShare" in body:
            cur["wildcardShare"] = max(0.0, min(0.5, float(body["wildcardShare"])))
        if "ownTitlesPerRow" in body:
            v = body["ownTitlesPerRow"]
            cur["ownTitlesPerRow"] = "all" if v in ("all", None, "") else max(0, min(40, int(v)))
        if "ownRowsPerTitle" in body:      # "Allowed rows per movie/show": 1..10 or "all" (unlimited)
            v = body["ownRowsPerTitle"]
            if v in ("all", "unlimited", None, "", 0, "0"):
                cur["ownRowsPerTitle"] = "all"
            else:
                cur["ownRowsPerTitle"] = max(1, min(10, int(v)))
        if "listPrioWeight" in body:       # Priority list items: ~ an 8/10 rating by default (0.85)
            cur["listPrioWeight"] = round(max(0.0, min(1.5, float(body["listPrioWeight"]))), 3)
        if "listOtherWeight" in body:      # non-priority items in a priority list
            cur["listOtherWeight"] = round(max(0.0, min(1.0, float(body["listOtherWeight"]))), 3)
        if "freshness" in body:
            cur["freshness"] = max(0.0, min(1.0, float(body["freshness"])))
        if "excludeGenres" in body:
            cur["excludeGenres"] = [str(g)[:40] for g in (body.get("excludeGenres") or [])][:30]
        if "includeAnime" in body:
            cur["includeAnime"] = bool(body["includeAnime"])
        if "maturityMax" in body:
            m = body["maturityMax"]
            cur["maturityMax"] = m if m in CERT_ORDER else None
        st["settings"] = cur
        st.pop("rows", None)           # settings change -> rows recompute (still rotated from scratch)
        _save(pid, st)
    return cur


def feedback(pid, body):
    tid = str(body.get("id") or "")[:200]
    act = body.get("action")
    if not tid or act not in ("not_interested", "seen", "undo"):
        raise ValueError("Bad feedback")
    with _lock:
        st = _load(pid)
        fb = st.setdefault("feedback", {})
        if act == "undo":
            fb.pop(tid, None)
        else:
            fb[tid] = act
        for r in (st.get("rows") or {}).values():    # drop it from cached rows straight away
            r["ids"] = [i for i in r.get("ids", []) if i != tid]
        _save(pid, st)
    return {"ok": True}


# ------------------------------------------------------------------ title metadata
def _key_of(t):
    """('movie'|'tv', tmdb id) for a catalog id 'tmdb:movie:1' / 'tmdb:show:2' or a library title dict."""
    if isinstance(t, str) and t.startswith("tmdb:"):
        try:
            _, k, i = t.split(":")
            return ("tv" if k in ("show", "tv") else "movie", int(i))
        except ValueError:
            return None
    if isinstance(t, dict) and t.get("tmdbId"):
        try:
            return ("tv" if t.get("type") in ("show", "tv") else "movie", int(t["tmdbId"]))
        except (TypeError, ValueError):
            return None
    return None


def _details(kind, tid):
    try:
        return D["tmdb_cached"](f"/{kind}/{int(tid)}", {"append_to_response": "keywords,credits"}, ttl=14 * 86400) or {}
    except Exception:
        return {}


def _features(d, kind):
    """Weighted feature dict for one title (name-keyed so it can be shown back to the user)."""
    f = {}
    for g in d.get("genres") or []:
        f[("genre", g["name"])] = 1.0
    kws = (d.get("keywords") or {}).get("keywords") or (d.get("keywords") or {}).get("results") or []
    for k in kws[:12]:
        f[("keyword", k["name"], k["id"])] = 0.6
    cr = d.get("credits") or {}
    for c in (cr.get("cast") or [])[:5]:
        if c.get("id") and c.get("name"):        # an entry without an id can't be searched by person - skip it
            f[("person", c["name"], c["id"])] = 0.5
    for c in cr.get("crew") or []:
        if c.get("job") == "Director" and c.get("id") and c.get("name"):
            f[("person", c["name"], c["id"])] = 0.8
    for c in d.get("created_by") or []:
        f[("person", c["name"], c["id"])] = 0.8
    lang = d.get("original_language")
    if lang:
        f[("language", lang)] = 0.7
    date = d.get("release_date") or d.get("first_air_date") or ""
    if date[:4].isdigit():
        f[("decade", int(date[:3] + "0"))] = 0.4
    f[("kind", kind)] = 0.3
    return f


def _seeds(pid, state):
    """[(title id, kind, tmdb id, weight, label)] from ratings, library, lists, finished watches."""
    lib = D["scan_library"]().get("titles", [])
    lib_by_id = {t["id"]: t for t in lib}
    out = {}

    def add(tid, w, label):
        k = _key_of(lib_by_id.get(tid) or tid)
        if not k:
            return
        key = f"{k[0]}:{k[1]}"
        cur = out.get(key)
        if cur is None or abs(w) > abs(cur[3]) or (label.startswith("rated") and not cur[4].startswith("rated")):
            out[key] = (tid, k[0], k[1], w if cur is None or label.startswith("rated") else max(w, cur[3]), label)
        elif w > 0 and cur[3] > 0:
            out[key] = (cur[0], cur[1], cur[2], min(1.5, cur[3] + w * 0.25), cur[4])

    for tid, r in (state.get("ratings") or {}).items():
        w = (r - 5.5) / 4.5 * 1.5                  # 10 -> 1.5, 8 -> 0.83, 6 -> 0.17, 4 -> -0.5, 1 -> -1.5
        add(tid, w, f"rated:{r}")
    for t in lib:
        add(t["id"], 0.6, "library")
    s = settings(pid) if pid else dict(DEFAULTS)
    w_prio = float(s.get("listPrioWeight", DEFAULTS["listPrioWeight"]))
    w_other = float(s.get("listOtherWeight", DEFAULTS["listOtherWeight"]))
    prio_on = prio_lists_on(state)
    for lst in state.get("lists") or []:
        if lst.get("noRecs"):                       # "Exclude from recommendations"
            continue
        name = lst.get("title") or "My List"
        for it in lst.get("items") or []:
            if prio_on and lst.get("prioList"):     # priority list: Priority titles strong, the rest weak
                if it.get("prio"):
                    if w_prio > 0:
                        add(it.get("key"), w_prio, "listprio:" + name)
                elif w_other > 0:
                    add(it.get("key"), w_other, "list:" + name)
            else:
                add(it.get("key"), 0.5, "list:" + name)
    for path, e in (state.get("progress") or {}).items():
        if isinstance(e, dict) and e.get("done") and e.get("title"):
            add(e["title"], 0.45, "watched")
    return list(out.values()), lib


def _signal_version(state, lib, pid=None):
    h = hashlib.sha1()
    h.update(json.dumps(state.get("ratings") or {}, sort_keys=True).encode())
    h.update(json.dumps(sorted(t["id"] for t in lib)).encode())
    h.update(json.dumps([[bool(l.get("prioList")), bool(l.get("noRecs"))] + [[i.get("key"), bool(i.get("prio"))] for i in (l.get("items") or [])]
                         for l in (state.get("lists") or [])]).encode())
    h.update(str(prio_lists_on(state)).encode())
    if pid:
        s = settings(pid)
        h.update(json.dumps([s.get("listPrioWeight"), s.get("listOtherWeight")]).encode())
    h.update(str(sum(1 for e in (state.get("progress") or {}).values() if isinstance(e, dict) and e.get("done"))).encode())
    return h.hexdigest()[:16]


def build_profile(pid, state=None, wait=True):
    """Taste vector + seed list. Cached in memory per signal version; first build fetches seed details."""
    state = state or D["get_state"](pid)
    seeds, lib = _seeds(pid, state)
    ver = _signal_version(state, lib, pid)
    cur = _profiles.get(pid)
    if cur and cur["version"] == ver:
        return cur
    if not wait:
        with _lock:
            b = _build.setdefault(pid, {"running": False})
            if b["running"]:
                return cur
            b["running"] = True
        threading.Thread(target=lambda: _safe_build(pid, state), daemon=True).start()
        return cur
    return _compute(pid, state, seeds, lib, ver)


def _safe_build(pid, state):
    try:
        seeds, lib = _seeds(pid, state)
        _compute(pid, state, seeds, lib, _signal_version(state, lib, pid))
    except Exception as e:
        print("  ! recs profile build failed:", e)
    finally:
        _build.get(pid, {})["running"] = False


def _compute(pid, state, seeds, lib, ver):
    import concurrent.futures
    top = sorted(seeds, key=lambda s: -abs(s[3]))[:80]
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as ex:
        dets = list(ex.map(lambda s: _details(s[1], s[2]), top))
    vec, titles = {}, {}
    for s, d in zip(top, dets):
        if not d:
            continue
        titles[f"{s[1]}:{s[2]}"] = d.get("title") or d.get("name") or ""
        for feat, fw in _features(d, s[1]).items():
            vec[feat] = vec.get(feat, 0.0) + fw * s[3]
    # normalise per feature family to -1..1 so one huge family doesn't swamp the others
    fam = {}
    for feat, v in vec.items():
        fam.setdefault(feat[0], []).append(abs(v))
    norm = {k: max(x) or 1.0 for k, x in fam.items()}
    vec = {f: v / norm[f[0]] for f, v in vec.items()}
    prof = {"version": ver, "at": time.time(), "vec": vec, "seeds": top, "titles": titles,
            "lib": {f"{'tv' if t.get('type') in ('show', 'tv') else 'movie'}:{t['tmdbId']}" for t in lib if t.get("tmdbId")},
            "libIds": {t["id"] for t in lib}}
    _profiles[pid] = prof
    return prof


# ------------------------------------------------------------------ candidates + scoring
def _row_spec(row):
    """(title, source path, params, kind) for a row key; 'popular' and 'for-you' are synthetic."""
    if row == "popular":
        return ("Popular", None, {}, None)
    if row == "trending":
        return ("Trending", None, {}, None)
    if row == "for-you":
        return ("Picked for you", None, {}, None)
    reg = D["row_registry"]()
    if row not in reg:
        raise ValueError("Unknown row")
    t, path, params, kind, _n = reg[row]
    return (t, path or None, params, {"movie": "movie", "tv": "tv"}.get(kind))


def _theme_ok(c, spec):
    """Does a raw TMDB result fit the row's theme (genres / language / kind / quality bounds)?"""
    _t, path, params, kind = spec
    if kind and c["_kind"] != kind:
        return False
    gids = set(c.get("genre_ids") or [g.get("id") for g in c.get("genres") or []])

    def ids(v):
        return {int(x) for x in str(v).replace("|", ",").split(",") if x.strip().isdigit()}
    wg = params.get("with_genres")
    if wg:
        want = ids(wg)
        if "|" in str(wg) or "," not in str(wg):
            if not gids & want:
                return False
        elif not want <= gids:
            return False
    if params.get("without_genres") and gids & ids(params["without_genres"]):
        return False
    if params.get("with_original_language") and c.get("original_language") != params["with_original_language"]:
        return False
    va, vc = c.get("vote_average") or 0, c.get("vote_count") or 0
    if params.get("vote_average.gte") and va < float(params["vote_average.gte"]) - 0.3:
        return False
    if params.get("vote_count.gte") and vc < int(params["vote_count.gte"]) * 0.5:
        return False
    if params.get("vote_count.lte") and vc > int(params["vote_count.lte"]) * 2:
        return False
    return True


def _fetch(path, params, kind, tag, reason):
    try:
        d = D["tmdb_cached"](path, params) or {}
    except Exception:
        return []
    out = []
    for r in d.get("results") or []:
        k = kind or r.get("media_type")
        if k not in ("movie", "tv"):
            continue
        r = dict(r, _kind=k, _src=tag, _reason=reason)
        out.append(r)
    return out


def _candidates(prof, spec, st):
    import concurrent.futures
    jobs = []
    pos = [s for s in prof["seeds"] if s[3] > 0.3]
    pos.sort(key=lambda s: -s[3])
    for s in pos[:10]:
        name = prof["titles"].get(f"{s[1]}:{s[2]}") or "a favourite"
        lab = s[4]
        why = (f"Because you rated {name} {lab.split(':')[1]}" if lab.startswith("rated")
               else f"Because you added {name}" if lab == "library"
               else f"Because {name} is a priority on your list" if lab.startswith("listprio")
               else f"Because {name} is on your list" if lab.startswith("list")
               else f"Because you watched {name}")
        jobs.append((f"/{s[1]}/{s[2]}/recommendations", {}, s[1], f"seed:{s[1]}:{s[2]}", why))
        jobs.append((f"/{s[1]}/{s[2]}/similar", {}, s[1], f"seed:{s[1]}:{s[2]}", why))
    vec = prof["vec"]
    kws = sorted([(f, v) for f, v in vec.items() if f[0] == "keyword" and v > 0.25], key=lambda x: -x[1])[:4]
    for f, _v in kws:
        for k in ("movie", "tv"):
            jobs.append((f"/discover/{k}", {"with_keywords": f[2], "sort_by": "vote_average.desc", "vote_count.gte": 150},
                         k, f"kw:{f[2]}", f"Fans of {f[1].title()}"))
    ppl = sorted([(f, v) for f, v in vec.items() if f[0] == "person" and v > 0.35], key=lambda x: -x[1])[:3]
    for f, _v in ppl:
        jobs.append(("/discover/movie", {"with_people": f[2], "sort_by": "popularity.desc", "vote_count.gte": 50},
                     "movie", f"person:{f[2]}", f"More with {f[1]}"))
    _t, path, params, kind = spec
    if path:
        for page in (1, 2, 3):
            jobs.append((path, dict(params, page=page), kind, "row", None))
    elif _t == "Popular":
        for page in (1, 2):
            jobs.append(("/movie/popular", {"page": page}, "movie", "row", None))
            jobs.append(("/tv/popular", {"page": page}, "tv", "row", None))
    elif _t == "Trending":
        for page in (1, 2, 3):
            jobs.append(("/trending/movie/week", {"page": page}, "movie", "row", None))
            jobs.append(("/trending/tv/week", {"page": page}, "tv", "row", None))
    # wild card pool: acclaimed titles, judged "outside the profile" at scoring time
    for k in ("movie", "tv"):
        jobs.append((f"/{k}/top_rated", {"page": 1 + int(time.time() // 86400) % 5}, k, "wild", None))
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
        res = list(ex.map(lambda j: _fetch(*j), jobs))
    by = {}
    for lst in res:
        for c in lst:
            key = f"{c['_kind']}:{c['id']}"
            if key in by:
                by[key]["_srcs"].append((c["_src"], c["_reason"]))
            else:
                c["_srcs"] = [(c["_src"], c["_reason"])]
                by[key] = c
    return by


def _quality(c):
    v, n = c.get("vote_average") or 0, c.get("vote_count") or 0
    m = 300
    q = (v * n + 6.6 * m) / (n + m)
    return max(0.0, min(1.0, (q - 5.5) / 3.0))


def _cfeats(c, gm):
    f = {}
    for g in c.get("genre_ids") or []:
        if g in gm:
            f[("genre", gm[g])] = 1.0
    if c.get("original_language"):
        f[("language", c["original_language"])] = 0.7
    date = c.get("release_date") or c.get("first_air_date") or ""
    if date[:4].isdigit():
        f[("decade", int(date[:3] + "0"))] = 0.4
    f[("kind", c["_kind"])] = 0.3
    return f


def _sim(prof, c, gm):
    fs = _cfeats(c, gm)
    tot = sum(fs.values()) or 1.0
    s = sum(prof["vec"].get(f, 0.0) * w for f, w in fs.items()) / tot
    seed_w = {f"seed:{x[1]}:{x[2]}": x[3] for x in prof["seeds"]}
    boost = 0.0
    for src, _r in c["_srcs"]:
        if src.startswith("seed:"):
            boost += 0.35 * seed_w.get(src, 0)     # negative seeds pull down titles "similar to" things he disliked
        elif src.startswith("kw:") or src.startswith("person:"):
            boost += 0.25
    return s + boost


def _reason(prof, c, gm, wild):
    if wild:
        lang = LANG_ADJ.get(c.get("original_language") or "", "")
        g = next((gm[g] for g in c.get("genre_ids") or [] if g in gm), "")
        kind = "series" if c["_kind"] == "tv" else "film"
        return ("Wild card: acclaimed " + " ".join(x for x in (lang, g.lower() if g else kind) if x)).strip()
    seeds = [(s, r) for s, r in c["_srcs"] if r and s.startswith("seed:")]
    if seeds:
        w = {f"seed:{x[1]}:{x[2]}": x[3] for x in prof["seeds"]}
        seeds.sort(key=lambda x: -w.get(x[0], 0))
        return seeds[0][1]
    other = [r for s, r in c["_srcs"] if r]
    if other:
        return other[0]
    best = max(((f, prof["vec"].get(f, 0)) for f in _cfeats(c, gm) if f[0] == "genre"), key=lambda x: x[1], default=None)
    if best and best[1] > 0.2:
        return f"Fans of {best[0][1]}"
    return "Popular with viewers like you" if (c.get("vote_count") or 0) > 1000 else "Picked for you"


def _diverse(cands, n, gm, lam=0.75):
    """Greedy MMR: high score, but don't stack near-identical picks (same genres + same seed) next to each other."""
    chosen, rest = [], list(cands)
    gs = {id(c): set(c.get("genre_ids") or []) for c in cands}
    while rest and len(chosen) < n:
        best, bv = None, -1e9
        for c in rest[:120]:
            sim = 0.0
            for x in chosen[-8:]:
                a, b = gs[id(c)], gs[id(x)]
                j = len(a & b) / (len(a | b) or 1)
                same_seed = bool({s for s, _ in c["_srcs"] if s.startswith("seed:")} & {s for s, _ in x["_srcs"] if s.startswith("seed:")})
                sim = max(sim, j * 0.7 + (0.3 if same_seed else 0))
            v = lam * c["_score"] - (1 - lam) * sim
            if v > bv:
                best, bv = c, v
        chosen.append(best)
        rest.remove(best)
    return chosen


def _age_ok(item, cap):
    if not cap:
        return True
    a = item.get("ageRating")
    cert = (a or {}).get("cert") if isinstance(a, dict) else a
    if not cert:
        return True
    try:
        return CERT_ORDER.index(str(cert)) <= CERT_ORDER.index(cap)
    except ValueError:
        return True


def recommend(pid, row, count=20, exclude=()):
    spec = _row_spec(row)
    state = D["get_state"](pid)
    prof = build_profile(pid, state, wait=False)
    pending = prof is None
    if prof is None:                       # first ever call: build synchronously but bounded (seed details cached after)
        prof = build_profile(pid, state, wait=True)
    s = settings(pid)
    st = _load(pid)
    fb = st.get("feedback") or {}
    gm = D["genre_map"]()
    excl_genres = {g.lower() for g in s.get("excludeGenres") or []}
    in_lists = {i.get("key") for l in state.get("lists") or [] for i in (l.get("items") or [])}
    list_keys = {k for k in (_key_of(x) for x in in_lists) if k}
    list_keys = {f"{k[0]}:{k[1]}" for k in list_keys}
    rated = state.get("ratings") or {}
    rated_keys = {f"{k[0]}:{k[1]}": v for k, v in ((_key_of(t), v) for t, v in rated.items()) if k}
    exclude = set(exclude or ())
    now = time.time()
    served = _served.setdefault(pid, {})
    for k in list(served):
        served[k] = [(r, t) for r, t in served[k] if now - t < 900]
        if not served[k]:
            served.pop(k)

    def blocked(key, item_id):
        if key in prof["lib"] or key in list_keys or key in rated_keys:
            return True
        if item_id in fb or item_id in exclude or item_id in in_lists:
            return True
        other_rows = {r for r, _t in served.get(item_id, []) if r != row}
        return len(other_rows) >= 2

    cands = _candidates(prof, spec, st)
    fresh = s.get("freshness", 0.3)
    this_year = time.localtime().tm_year
    scored = []
    top_genres = {f[1] for f, v in prof["vec"].items() if f[0] == "genre" and v > 0.35}
    top_langs = {f[1] for f, v in prof["vec"].items() if f[0] == "language" and v > 0.35}
    for key, c in cands.items():
        from_row = any(src == "row" for src, _ in c["_srcs"])
        if not from_row and (spec[0] in ("Popular", "Trending") or not _theme_ok(c, spec)):
            continue        # "Popular" only takes what's actually popular; themed rows need the theme
        if not s.get("includeAnime", True) and c.get("original_language") == "ja" and 16 in (c.get("genre_ids") or []):
            continue
        if excl_genres and {gm.get(g, "").lower() for g in c.get("genre_ids") or []} & excl_genres:
            continue
        date = c.get("release_date") or c.get("first_air_date") or ""
        yr = int(date[:4]) if date[:4].isdigit() else 2000
        f = max(0.0, 1 - (this_year - yr) / 25.0)
        sim = _sim(prof, c, gm)
        c["_score"] = 0.55 * math.tanh(sim) + 0.30 * _quality(c) + 0.15 * fresh * f + (0.05 if from_row and spec[1] else 0)
        outside = (not ({gm.get(g) for g in c.get("genre_ids") or []} & top_genres)
                   or c.get("original_language") not in top_langs)
        acclaimed = _quality(c) > 0.6 if c.get("vote_count") else (c.get("vote_average") or 0) >= 7.0
        c["_wildish"] = outside and acclaimed and any(src == "wild" for src, _ in c["_srcs"]) and len(c["_srcs"]) == 1
        scored.append(c)
    scored.sort(key=lambda c: -c["_score"])

    def to_item(c, wild):
        n = D["norm_list"]([c], c["_kind"], 1)
        if not n:
            return None
        it = n[0]
        if not _age_ok(it, s.get("maturityMax")):
            return None
        it["recommended"] = True
        it["reason"] = _reason(prof, c, gm, wild)
        it["score"] = round(c["_score"], 3)
        return it

    n_wild = int(round(count * s.get("wildcardShare", 0.15)))
    main_pool = [c for c in scored if not c["_wildish"]]
    wild_pool = [c for c in scored if c["_wildish"]]
    picks = _diverse(main_pool, count * 3, gm)
    wilds = sorted(wild_pool, key=lambda c: -_quality(c))

    # stability: keep ~75% of last time's picks (still valid) when signals changed / cache expired
    rows = st.setdefault("rows", {})
    prev = rows.get(row) or {}
    byid = {}
    order = []
    for c in picks:
        it = to_item(c, False)
        if it and not blocked(f"{c['_kind']}:{c['id']}", it["id"]):
            byid[it["id"]] = it
            order.append(it["id"])
    wild_items = []
    for c in wilds:
        if len(wild_items) >= n_wild:
            break
        it = to_item(c, True)
        if it and it["id"] not in byid and not blocked(f"{c['_kind']}:{c['id']}", it["id"]):
            wild_items.append(it)
            byid[it["id"]] = it
    fresh_cache = prev and prev.get("version") == prof["version"] and now - prev.get("at", 0) < CACHE_TTL
    keep_ids = [i for i in prev.get("ids", []) if i in byid]
    if fresh_cache and keep_ids:
        final_ids = keep_ids[:count]
    else:
        keep = keep_ids[: int(count * (1 - ROTATE))]
        final_ids = list(keep)
    for it in wild_items:
        if len(final_ids) >= count:
            break
        if it["id"] not in final_ids and sum(1 for i in final_ids if byid[i]["reason"].startswith("Wild card")) < n_wild:
            # spread wild cards through the row rather than bunching at the end
            pos = min(len(final_ids), 2 + 4 * sum(1 for i in final_ids if byid[i]["reason"].startswith("Wild card")))
            final_ids.insert(pos, it["id"])
    for i in order:
        if len(final_ids) >= count:
            break
        if i not in final_ids:
            final_ids.append(i)
    final_ids = final_ids[:count]
    with _lock:
        st2 = _load(pid)
        st2.setdefault("rows", {})[row] = {"ids": final_ids, "version": prof["version"], "at": now if not fresh_cache else prev.get("at", now)}
        if "settings" not in st2 and st.get("settings"):
            st2["settings"] = st["settings"]
        _save(pid, st2)
    for i in final_ids:
        served.setdefault(i, []).append((row, now))
    items = [byid[i] for i in final_ids]
    return {"row": row, "title": spec[0], "items": items, "ownTitlesPerRow": s.get("ownTitlesPerRow", "all"),
            "ownRowsPerTitle": s.get("ownRowsPerTitle", 2), "pending": pending}


def profile_summary(pid):
    state = D["get_state"](pid)
    prof = build_profile(pid, state, wait=False) or build_profile(pid, state, wait=True)
    seeds, lib = _seeds(pid, state)
    vec = prof["vec"]

    def top(fam, label, n=8):
        xs = [(f, v) for f, v in vec.items() if f[0] == fam]
        xs.sort(key=lambda x: -abs(x[1]))
        out = []
        for f, v in xs[:n]:
            name = label(f)
            if name:
                out.append({"name": name, "weight": round(v, 2)})
        return out
    lists = state.get("lists") or []
    recent = []
    rat = state.get("ratings") or {}
    at = state.get("ratedAt") or {}
    lib_by_id = {t["id"]: t for t in lib}
    for tid, r in sorted(rat.items(), key=lambda x: -(at.get(x[0]) or 0))[:6]:
        k = _key_of(lib_by_id.get(tid) or tid)
        nm = (lib_by_id.get(tid) or {}).get("title") or (prof["titles"].get(f"{k[0]}:{k[1]}") if k else None) or "a title"
        recent.append({"text": f"You rated {nm} {r}", "at": at.get(tid)})
    samples = []
    try:
        samples = recommend(pid, "for-you", 6).get("items", [])
    except Exception:
        pass
    return {
        "signals": {"ratings": len(rat), "library": len(lib),
                    "lists": sum(len(l.get("items") or []) for l in lists if not l.get("noRecs")),
                    "listPriority": sum(1 for l in lists if l.get("prioList") and not l.get("noRecs") and prio_lists_on(state)
                                        for i in (l.get("items") or []) if i.get("prio")),
                    "watched": sum(1 for e in (state.get("progress") or {}).values() if isinstance(e, dict) and e.get("done"))},
        "top": {"genres": top("genre", lambda f: f[1]),
                "keywords": top("keyword", lambda f: f[1].title()),
                "people": top("person", lambda f: f[1], 6),
                "decades": top("decade", lambda f: f"{f[1]}s", 5),
                "languages": top("language", lambda f: LANG_NAMES.get(f[1], f[1]), 5)},
        "recent": recent,
        "samples": samples,
        "settings": settings(pid),
        "refreshedAt": prof.get("at"),
        "building": bool(_build.get(pid, {}).get("running")),
    }


def rate(pid, body):
    """POST /api/recs/rate: store a 1-10 rating (or clear) and keep the old likes in step (>=8 = liked)."""
    tid = str(body.get("id") or "")[:500]
    if not tid:
        raise ValueError("Missing id")
    r = body.get("rating")
    if r is not None:
        r = int(r)
        if not 1 <= r <= 10:
            raise ValueError("Rating must be 1-10")
    state = D["get_state"](pid)
    likes = dict(state.get("likes") or {})
    if r is not None and r >= 8:
        likes[tid] = True
    else:
        likes.pop(tid, None)
    D["patch_state"](pid, {"ratings": {tid: r}, "likes": likes})
    _profiles.pop(pid, None)        # taste changes straight away; rows rotate on next request
    st = D["get_state"](pid)
    return {"ok": True, "ratings": st["ratings"], "likes": st["likes"]}
