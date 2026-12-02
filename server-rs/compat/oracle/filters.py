"""Extra catalogue filters for Nimbus: sub-genres (TMDB keywords), UK age ratings, year ranges, runtime buckets,
original language / origin country and a minimum TMDB score.

Pure helpers only - server.py passes in its own TMDB fetcher, so this module never imports the server.
Python 3.9 compatible.
"""
import re
import threading
import time

# ---------------------------------------------------------------- sub-genres
# name -> TMDB keyword names to look up (exact, case-insensitive). "fallback" = genre ids used when no keyword
# could be resolved (offline first run, renamed keywords...). Keyword ids are resolved at runtime via
# /search/keyword and cached for 30 days, so nothing here depends on hard-coded ids.
SUBGENRES = [
    ("psychological-thriller", "Psychological Thriller", ["psychological thriller"], {"movie": [53], "tv": [9648]}),
    ("crime-thriller", "Crime Thriller", ["crime thriller"], {"movie": [80, 53], "tv": [80]}),
    ("heist", "Heist", ["heist"], None),
    ("spy", "Spy", ["spy", "espionage"], None),
    ("survival", "Survival", ["survival"], None),
    ("dystopian", "Dystopian", ["dystopia"], None),
    ("time-travel", "Time Travel", ["time travel"], None),
    ("superhero", "Superhero", ["superhero"], None),
    ("zombie", "Zombie", ["zombie"], None),
    ("slasher", "Slasher", ["slasher"], None),
    ("supernatural", "Supernatural", ["supernatural"], None),
    ("whodunit", "Mystery / Whodunit", ["whodunit", "murder mystery"], {"movie": [9648], "tv": [9648]}),
    ("courtroom", "Courtroom", ["courtroom", "legal drama"], None),
    ("coming-of-age", "Coming of Age", ["coming of age"], None),
    ("romcom", "Romantic Comedy", ["romantic comedy"], {"movie": [10749, 35], "tv": [35]}),
    ("dark-comedy", "Dark Comedy", ["dark comedy", "black comedy"], None),
    ("satire", "Satire", ["satire"], None),
    ("sports", "Sports", ["sports", "sport"], None),
    ("martial-arts", "Martial Arts", ["martial arts"], None),
    ("war", "War", ["war"], {"movie": [10752], "tv": [10768]}),
    ("true-story", "Based on a True Story", ["based on true story", "based on a true story"], None),
    ("space", "Space", ["space", "outer space"], None),
    ("cyberpunk", "Cyberpunk", ["cyberpunk"], None),
    ("post-apocalyptic", "Post-apocalyptic", ["post-apocalyptic future", "post-apocalyptic"], None),
    ("anime", "Anime", ["anime"], None),
    ("mockumentary", "Mockumentary", ["mockumentary"], None),
    ("musical", "Musical", ["musical"], {"movie": [10402], "tv": []}),
    ("isekai", "Isekai", ["isekai"], None),
    ("revenge", "Revenge", ["revenge"], None),
    ("serial-killer", "Serial Killer", ["serial killer"], None),
]
SUBGENRE_BY_KEY = {k: (k, n, terms, fb) for k, n, terms, fb in SUBGENRES}
SUBGENRE_BY_NAME = {n.lower(): k for k, n, _, _ in SUBGENRES}

_kw_cache = {}          # subgenre key -> (ids, resolved_at)
_kw_lock = threading.Lock()
KW_TTL = 30 * 86400


def subgenre_key(v):
    """Accepts a key ('psychological-thriller') or a display name ('Psychological Thriller')."""
    v = str(v or "").strip()
    if v in SUBGENRE_BY_KEY:
        return v
    return SUBGENRE_BY_NAME.get(v.lower())


def resolve_subgenre(key, fetch):
    """Keyword ids for one sub-genre. fetch(path, params) -> TMDB json (cached by the caller). [] if unresolved."""
    key = subgenre_key(key)
    if not key:
        return []
    with _kw_lock:
        hit = _kw_cache.get(key)
        if hit and time.time() - hit[1] < KW_TTL and hit[0]:
            return list(hit[0])
    _, _, terms, _ = SUBGENRE_BY_KEY[key]
    ids = []
    for term in terms:
        try:
            res = (fetch("/search/keyword", {"query": term}) or {}).get("results") or []
        except Exception:
            res = []
        for r in res:
            if str(r.get("name", "")).strip().lower() == term and r.get("id") and r["id"] not in ids:
                ids.append(int(r["id"]))
    with _kw_lock:
        _kw_cache[key] = (ids, time.time())
    return ids


def subgenre_list(fetch=None):
    """[{key, name, ids}] - ids resolved when a fetcher is given (cached), else from the in-memory cache."""
    out = []
    for k, n, _, _ in SUBGENRES:
        ids = resolve_subgenre(k, fetch) if fetch else list((_kw_cache.get(k) or ([], 0))[0])
        out.append({"key": k, "name": n, "ids": ids})
    return out


def subgenre_params(include, exclude, k, fetch):
    """TMDB discover params for included/excluded sub-genres on one kind ('movie'/'tv').
    One included sub-genre: its keyword ids OR-ed (pipe). Several: AND across sub-genres (comma) using each one's
    first id (TMDB can't group OR inside AND). Excluded: every id of every excluded sub-genre (without_keywords).
    Sub-genres with no resolvable keyword fall back to genre ids (returned as extra_genres to AND in).
    Returns (params, extra_genre_ids, impossible)."""
    params, extra = {}, []
    inc_ids = []
    for key in include:
        ids = resolve_subgenre(key, fetch)
        if ids:
            inc_ids.append(ids)
            continue
        fb = (SUBGENRE_BY_KEY.get(subgenre_key(key)) or (None, None, None, None))[3]
        if fb is None:
            continue                        # unresolved and no fallback: ignore rather than return nothing
        if not fb.get(k):
            return {}, [], True             # e.g. Musical for TV: nothing can match
        extra += [g for g in fb[k] if g not in extra]
    if len(inc_ids) == 1:
        params["with_keywords"] = "|".join(map(str, inc_ids[0]))
    elif inc_ids:
        params["with_keywords"] = ",".join(str(ids[0]) for ids in inc_ids)
    exc_ids = []
    for key in exclude:
        for i in resolve_subgenre(key, fetch):
            if i not in exc_ids:
                exc_ids.append(i)
    if exc_ids:
        params["without_keywords"] = ",".join(map(str, exc_ids))
    return params, extra, False


# ---------------------------------------------------------------- UK age ratings
CERTS = ["U", "PG", "12", "15", "18"]
# what each UI band matches in TMDB's GB certification list (12 also means 12A for cinema films)
CERT_DISCOVER = {"U": ["U"], "PG": ["PG"], "12": ["12A", "12"], "15": ["15"], "18": ["18", "R18"]}


def parse_certs(v):
    out = []
    for c in str(v or "").replace("|", ",").split(","):
        c = c.strip().upper()
        if c == "12A":
            c = "12"
        if c in CERTS and c not in out:
            out.append(c)
    return out


def cert_discover_params(certs):
    """Movies: discover by GB certification. (TV can't be filtered by TMDB; see cert_matches.)"""
    if not certs:
        return {}
    vals = []
    for c in certs:
        vals += [x for x in CERT_DISCOVER[c] if x not in vals]
    return {"certification_country": "GB", "certification": "|".join(vals)}


def cert_band(cert):
    c = str(cert or "").upper()
    if c in ("12A", "12"):
        return "12"
    if c == "R18":
        return "18"
    return c if c in CERTS else None


def cert_matches(age_rating, certs):
    """True / False when the title's normalised rating is known, None when unknown."""
    if not certs:
        return True
    if not age_rating or not isinstance(age_rating, dict) or not age_rating.get("cert"):
        return None
    return cert_band(age_rating["cert"]) in certs


# ---------------------------------------------------------------- years, runtime, language, score
def parse_years(qs):
    """(from_year, to_year) from ?from=1990&to=1999 and/or ?decade=1990s (decades: comma list -> span)."""
    lo = hi = None
    for v in str(qs.get("decade", "") or "").split(","):
        m = re.fullmatch(r"\s*(\d{4})s?\s*", v)
        if m:
            d = int(m.group(1)) // 10 * 10
            lo = d if lo is None else min(lo, d)
            hi = d + 9 if hi is None else max(hi, d + 9)
    for key, cur in (("from", "lo"), ("to", "hi")):
        v = str(qs.get(key, "") or "").strip()
        if re.fullmatch(r"\d{4}", v):
            if key == "from":
                lo = int(v) if lo is None else max(lo, int(v))
            else:
                hi = int(v) if hi is None else min(hi, int(v))
    if lo is not None and hi is not None and lo > hi:
        lo, hi = hi, lo
    return lo, hi


def year_params(lo, hi, k, today, release=None):
    """Date window for /discover. release: set of {"released","upcoming"} (None/empty = released only, the default)."""
    key = "primary_release_date" if k == "movie" else "first_air_date"
    release = set(release or ()) or {"released"}
    p = {}
    if lo is not None:
        p[key + ".gte"] = f"{lo:04d}-01-01"
    if hi is not None:
        p[key + ".lte"] = f"{hi:04d}-12-31"
    if release == {"released"}:
        p[key + ".lte"] = min(p.get(key + ".lte", today), today)       # released-only stays
    elif release == {"upcoming"}:
        tomorrow = time.strftime("%Y-%m-%d", time.localtime(time.time() + 86400))
        p[key + ".gte"] = max(p.get(key + ".gte", tomorrow), tomorrow)
    return p


# ---- status: released / upcoming (both kinds) and ongoing / ended (series only)
STATUSES = ("released", "upcoming", "ongoing", "ended")
TV_STATUS_IDS = {"ongoing": "0|1|2|5", "ended": "3|4"}   # TMDB discover/tv with_status: Returning, Planned, In Production, Pilot | Ended, Canceled
TV_ONGOING_NAMES = {"returning series", "planned", "in production", "pilot"}
TV_ENDED_NAMES = {"ended", "canceled", "cancelled"}


def parse_status(v):
    return [s for s in dict.fromkeys(x.strip().lower() for x in str(v or "").split(",")) if s in STATUSES]


def status_split(status):
    """-> (release set, series set). Series statuses only apply to shows; picking only series statuses hides films."""
    st = set(status or ())
    return st & {"released", "upcoming"}, st & {"ongoing", "ended"}


def status_kind_ok(status, k):
    rel, ser = status_split(status)
    return not (k == "movie" and ser and not rel)


def tv_status_param(status):
    _, ser = status_split(status)
    if not ser:
        return {}
    return {"with_status": "|".join(TV_STATUS_IDS[s] for s in ("ongoing", "ended") if s in ser)}


def tv_status_matches(name, status):
    """True/False, or None when the show's status isn't known (yet)."""
    _, ser = status_split(status)
    if not ser:
        return True
    n = str(name or "").strip().lower()
    if not n:
        return None
    return ("ongoing" in ser and n in TV_ONGOING_NAMES) or ("ended" in ser and n in TV_ENDED_NAMES)


# films: whole film; TV: episode length
RUNTIME_BUCKETS = {
    "movie": {"lt90": (None, 89), "90-120": (90, 120), "120-150": (120, 150), "gt150": (151, None)},
    "tv": {"lt30": (None, 29), "30-60": (30, 60), "gt60": (61, None)},
}


def runtime_range(v, k):
    """Union of the requested buckets for one kind -> (lo, hi) with None = open end, or None (no filter /
    no bucket applies to this kind)."""
    rngs = [RUNTIME_BUCKETS["movie" if k == "movie" else "tv"].get(b.strip()) for b in str(v or "").split(",")]
    rngs = [r for r in rngs if r]
    if not rngs:
        return None
    lo = None if any(r[0] is None for r in rngs) else min(r[0] for r in rngs)
    hi = None if any(r[1] is None for r in rngs) else max(r[1] for r in rngs)
    return (lo, hi)


def runtime_params(rng):
    if not rng:
        return {}
    p = {}
    if rng[0] is not None:
        p["with_runtime.gte"] = rng[0]
    if rng[1] is not None:
        p["with_runtime.lte"] = rng[1]
    return p


def runtime_matches(minutes, rng):
    if not rng:
        return True
    if not minutes:
        return None
    lo, hi = rng
    return (lo is None or minutes >= lo) and (hi is None or minutes <= hi)


LANGUAGES = [("en", "English"), ("ja", "Japanese"), ("ko", "Korean"), ("es", "Spanish"), ("fr", "French"),
             ("de", "German"), ("it", "Italian"), ("hi", "Hindi"), ("zh", "Chinese (Mandarin)"), ("cn", "Cantonese"),
             ("pt", "Portuguese"), ("ro", "Romanian"), ("ru", "Russian"), ("tr", "Turkish"), ("sv", "Swedish"),
             ("da", "Danish"), ("no", "Norwegian"), ("nl", "Dutch"), ("pl", "Polish"), ("th", "Thai"),
             ("ta", "Tamil"), ("te", "Telugu"), ("ar", "Arabic")]
COUNTRIES = [("GB", "United Kingdom"), ("US", "United States"), ("JP", "Japan"), ("KR", "South Korea"), ("FR", "France"),
             ("DE", "Germany"), ("ES", "Spain"), ("IT", "Italy"), ("IN", "India"), ("CN", "China"), ("HK", "Hong Kong"),
             ("CA", "Canada"), ("AU", "Australia"), ("IE", "Ireland"), ("SE", "Sweden"), ("DK", "Denmark"),
             ("NO", "Norway"), ("RO", "Romania"), ("BR", "Brazil"), ("MX", "Mexico"), ("TR", "Turkey")]
_LANG_SET = {c for c, _ in LANGUAGES}
_COUNTRY_SET = {c for c, _ in COUNTRIES}


def parse_codes(v, upper=False):
    out = []
    for c in str(v or "").replace("|", ",").split(","):
        c = c.strip()
        c = c.upper() if upper else c.lower()
        if re.fullmatch(r"[A-Za-z]{2}", c) and c not in out:
            out.append(c)
    return out


def lang_params(langs, countries):
    p = {}
    if langs:
        p["with_original_language"] = "|".join(langs)
    if countries:
        p["with_origin_country"] = "|".join(countries)
    return p


SCORE_VOTE_FLOOR = {"movie": 200, "tv": 100}


def parse_score(v):
    try:
        s = float(v)
    except (TypeError, ValueError):
        return None
    return s if 0 < s <= 10 else None


def score_params(score, k):
    if not score:
        return {}
    return {"vote_average.gte": score, "vote_count.gte": SCORE_VOTE_FLOOR["movie" if k == "movie" else "tv"]}


def merge_params(base, extra):
    """Merge discover params: vote_count.gte keeps the larger floor, date/runtime bounds keep the tighter one."""
    out = dict(base)
    for key, v in extra.items():
        if key not in out:
            out[key] = v
        elif key in ("vote_count.gte", "vote_average.gte", "with_runtime.gte") or key.endswith("date.gte"):
            out[key] = max(out[key], v)
        elif key == "with_runtime.lte" or key.endswith("date.lte"):
            out[key] = min(out[key], v)
        elif key == "with_genres":
            ids = [x for x in str(out[key]).split(",") if x]
            ids += [x for x in str(v).split(",") if x and x not in ids]
            out[key] = ",".join(ids)
        else:
            out[key] = v
    return out


def parse_extra(qs):
    """All the new filters from a query-string dict, normalised. Empty values mean 'no filter'."""
    lo, hi = parse_years(qs)
    return {
        "subgenres": [k for k in (subgenre_key(x) for x in str(qs.get("sub", "") or "").split(",")) if k],
        "subExclude": [k for k in (subgenre_key(x) for x in str(qs.get("subExclude", "") or "").split(",")) if k],
        "certs": parse_certs(qs.get("cert")),
        "yearFrom": lo, "yearTo": hi,
        "runtime": str(qs.get("runtime", "") or ""),
        "langs": parse_codes(qs.get("lang")),
        "countries": parse_codes(qs.get("country"), upper=True),
        "score": parse_score(qs.get("score")),
        "status": parse_status(qs.get("status")),
    }


def has_extra(f):
    return bool(f["subgenres"] or f["subExclude"] or f["certs"] or f["yearFrom"] is not None or f["yearTo"] is not None
                or f["runtime"] or f["langs"] or f["countries"] or f["score"] or f.get("status"))


def options():
    """Static option lists for the UI (sub-genre ids are filled in by the server)."""
    return {
        "certs": CERTS,
        "runtime": {"movie": [{"key": "lt90", "name": "Under 90 min"}, {"key": "90-120", "name": "90–120 min"},
                              {"key": "120-150", "name": "2–2½ hours"}, {"key": "gt150", "name": "Over 2½ hours"}],
                    "tv": [{"key": "lt30", "name": "Under 30 min episodes"}, {"key": "30-60", "name": "30–60 min episodes"},
                           {"key": "gt60", "name": "Over an hour per episode"}]},
        "decades": [f"{d}s" for d in range(1950, int(time.strftime("%Y")) // 10 * 10 + 1, 10)],
        "languages": [{"code": c, "name": n} for c, n in LANGUAGES],
        "countries": [{"code": c, "name": n} for c, n in COUNTRIES],
        "scores": [6, 7, 8],
        "statuses": [{"key": "released", "name": "Released"}, {"key": "upcoming", "name": "Coming soon"},
                     {"key": "ongoing", "name": "Ongoing series"}, {"key": "ended", "name": "Ended series"}],
    }
