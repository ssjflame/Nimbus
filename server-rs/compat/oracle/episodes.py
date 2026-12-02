"""Missing-episode detection and release-name coverage parsing for shows (pure logic, no I/O).

server.py feeds TMDB data and library episodes in; prowlarr.py feeds release rows in."""
import datetime
import re

NEW_DAYS = 14


def norm(text):
    """Comparable form of a title: lower-case alphanumerics, '&' -> 'and', leading 'the' dropped."""
    t = (text or "").lower().replace("&", " and ")
    t = re.sub(r"['’`]", "", t)
    t = re.sub(r"[^a-z0-9]+", " ", t).strip()
    t = re.sub(r"^the ", "", t)
    return t.replace(" ", "")


def _date(value):
    try:
        return datetime.date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------- missing episodes
def missing(show, seasons, local_eps, today=None, all_aired=False):
    """show: TMDB /tv/{id} payload. seasons: {season_number: TMDB /tv/{id}/season/{n} payload}.
    local_eps: iterable of (season, episode) on disk. Returns the summary the page shows.

    Counted as missing: gaps inside seasons you have, and everything aired after your newest
    episode (including newer seasons). Whole earlier seasons you never had are listed separately
    so a show you started at season 10 doesn't shout "300 missing".
    all_aired=True (a show you don't have at all): every aired episode is listed."""
    today = today or datetime.date.today()
    have = {(int(s), int(e)) for s, e in local_eps}
    have_seasons = {s for s, _ in have}
    newest = max(have) if have else None
    # Absolute (anime-style) numbers from the per-season episode counts in the show payload,
    # so seasons we didn't fetch still count.
    offsets, running = {}, 0
    for s in sorted((x for x in show.get("seasons") or [] if isinstance(x, dict)), key=lambda x: x.get("season_number") or 0):
        sn = s.get("season_number")
        if type(sn) is int and sn > 0:
            offsets[sn] = running
            running += s.get("episode_count") or len((seasons.get(sn) or {}).get("episodes") or [])
    aired, absolute = [], {}
    for sn in sorted(seasons):
        if sn == 0 and 0 not in have_seasons:
            continue
        for ep in sorted((seasons[sn] or {}).get("episodes") or [], key=lambda e: e.get("episode_number") or 0):
            en = ep.get("episode_number")
            if type(en) is not int:
                continue
            if sn > 0 and sn in offsets:
                absolute[(sn, en)] = offsets[sn] + en
            d = _date(ep.get("air_date"))
            if d and d <= today:
                aired.append((sn, en, ep, d))
    out, earlier = [], set()
    for sn, en, ep, d in aired:
        if (sn, en) in have:
            continue
        after_newest = newest is not None and (sn, en) > newest
        in_owned = sn in have_seasons
        if not (after_newest or in_owned or all_aired):
            earlier.add(sn)
            continue
        out.append({"season": sn, "episode": en, "title": ep.get("name") or "", "airDate": d.isoformat(),
                    "absolute": absolute.get((sn, en)),
                    "new": bool(after_newest or (today - d).days <= NEW_DAYS)})
    out.sort(key=lambda m: (m["season"], m["episode"]), reverse=True)
    for s in show.get("seasons") or []:   # aired seasons we skipped fetching, before your newest
        sn = s.get("season_number") if isinstance(s, dict) else None
        d = _date(s.get("air_date")) if isinstance(s, dict) else None
        if type(sn) is int and sn > 0 and sn not in seasons and sn not in have_seasons and d and d <= today \
                and newest is not None and sn < newest[0]:
            earlier.add(sn)
    nxt = show.get("next_episode_to_air") or {}
    status = show.get("status") or ""
    langs = set([show.get("original_language") or ""]) | set(show.get("languages") or [])
    genres = {g.get("id") for g in show.get("genres") or [] if isinstance(g, dict)}
    real_seasons = [s.get("season_number") for s in show.get("seasons") or []
                    if isinstance(s, dict) and (s.get("season_number") or 0) > 0 and _date(s.get("air_date")) and _date(s.get("air_date")) <= today]
    return {
        "status": status,
        "ongoing": bool(show.get("in_production")) or status in ("Returning Series", "In Production"),
        "anime": "ja" in langs and 16 in genres,
        "missing": out,
        "newCount": sum(1 for m in out if m["new"]),
        "missingCount": len(out),
        "earlierSeasons": sorted(earlier),
        "seasonsAired": len(real_seasons) or show.get("number_of_seasons") or 0,
        "next": {"season": nxt.get("season_number"), "episode": nxt.get("episode_number"),
                 "airDate": nxt.get("air_date"), "title": nxt.get("name") or ""} if nxt.get("episode_number") else None,
    }


def span_label(items):
    """'S02E05–E07' / 'S02E05, S03E01' style label for a banner (items newest first)."""
    if not items:
        return ""
    eps = sorted((m["season"], m["episode"]) for m in items)
    (s0, e0), (s1, e1) = eps[0], eps[-1]
    if len(eps) == 1:
        return f"S{s0:02d}E{e0:02d}"
    if s0 == s1:
        return f"S{s0:02d}E{e0:02d}–E{e1:02d}"
    return f"S{s0:02d}E{e0:02d}–S{s1:02d}E{e1:02d}"


# ---------------------------------------------------------------- release-name parsing
_SEP = r"[ ._\-\[\]()]"
_RES = re.compile(r"\b(2160p|4k|1080[pi]|720p|576p|480p)\b", re.I)


def parse(name):
    """What a release name covers. Returns dict(prefix, seasons(list) or None, episodes(list) or None,
    complete(bool), absolute(list) or None, kind in {'episode','season','range','complete','batch','unknown'})."""
    raw = name or ""
    t = re.sub(r"[._]+", " ", raw)
    t = re.sub(r"\s+", " ", t).strip()
    info = {"seasons": None, "episodes": None, "absolute": None, "complete": False, "kind": "unknown", "prefix": t}
    complete = bool(re.search(r"\b(?:complete|full[ -]series|all[ -]seasons|integrale|the[ -]whole[ -]series)\b", t, re.I))
    info["complete"] = complete

    def cut(m):
        info["prefix"] = t[:m.start()].rstrip(" -[(")

    # S01E01, S01E01-E03, S01E01E02, S01E01-03
    m = re.search(r"\bS(\d{1,2})[ ._-]?E(\d{1,4})(?:(?:[ ._-]?-?[ ._-]?E|-)(\d{1,4}))*", t, re.I)
    if m:
        s = int(m.group(1))
        nums = [int(x) for x in re.findall(r"(?:E|-)(\d{1,4})", m.group(0)[m.group(0).upper().index("E"):], re.I)]
        lo, hi = min(nums), max(nums)
        if hi - lo > 60:
            hi = lo
        cut(m)
        info.update(seasons=[s], episodes=list(range(lo, hi + 1)), kind="episode")
        return info
    # 2x05
    m = re.search(r"\b(\d{1,2})x(\d{2,3})\b", t, re.I)
    if m:
        cut(m)
        info.update(seasons=[int(m.group(1))], episodes=[int(m.group(2))], kind="episode")
        return info
    # Season ranges: S01-S05, S01-05, S01 - S05, Season 1-5, Seasons 1 to 5, S1-S5, Season 1 & 2
    m = (re.search(r"\bS(\d{1,2})\s?(?:-|~|to)\s?S?(\d{1,2})\b(?!\s?E\d)", t, re.I)
         or re.search(r"\bSeasons?\s?(\d{1,2})\s?(?:-|~|to|&|and)\s?(?:Season\s?)?(\d{1,2})\b", t, re.I))
    if m:
        a, b = int(m.group(1)), int(m.group(2))
        if 0 < a <= b <= 60:
            cut(m)
            info.update(seasons=list(range(a, b + 1)), kind="range")
            return info
    # Single season pack: S01, S01 COMPLETE, Season 1, Season 01
    m = re.search(r"\bS(\d{1,2})\b(?!\s?E\d)", t, re.I) or re.search(r"\bSeason\s?(\d{1,2})\b", t, re.I)
    if m:
        s = int(m.group(1))
        if 0 <= s <= 60:
            cut(m)
            info.update(seasons=[s], kind="season")
            return info
    # Anime batch: [Group] Title (01-24) / Title 01-24 / Title 01~12 [Batch]
    m = re.search(r"(?:^|\s|\()(\d{1,4})\s?(?:-|~)\s?(\d{1,4})(?:\)|\s|$)", t)
    if m and not re.fullmatch(r"(?:19|20)\d{2}", m.group(1)):
        a, b = int(m.group(1)), int(m.group(2))
        if 0 < a < b <= 2000 and b - a < 500:
            cut(m)
            info.update(absolute=list(range(a, b + 1)), kind="batch")
            return info
    # Anime single: [Group] Title - 17 (1080p) / Title - 017v2
    m = re.search(r"\s-\s(\d{1,4})(?:v\d)?(?=\s|$|\[|\()", t)
    if m and not _RES.match(m.group(1) + "p"):
        cut(m)
        info.update(absolute=[int(m.group(1))], kind="episode")
        return info
    if complete:
        m = re.search(r"\b(?:the\s)?(?:complete|full[ -]series|all[ -]seasons|integrale)\b", t, re.I)
        cut(m)
        info["kind"] = "complete"
    return info


def _strip_prefix(prefix):
    p = re.sub(r"^\s*(?:\[[^\]]*\]|\([^)]*\))\s*", "", prefix)           # [Group] / (Group)
    p = re.sub(r"\s*(?:\[[^\]]*\]|\([^)]*\))\s*$", "", p)               # trailing (2019)/[tags]
    return p


def title_matches(prefix, titles, year=None):
    """True when the text before the season/episode marker is the show's title (allowing a year,
    a country tag like US/UK, or 'The')."""
    p = norm(_strip_prefix(prefix))
    if not p:
        return False
    for title in titles:
        n = norm(title)
        if not n:
            continue
        if p == n:
            return True
        if p.startswith(n):
            rest = p[len(n):]
            if re.fullmatch(r"(?:(?:19|20)\d{2}|us|uk|au|nz|ca)+", rest):
                return True
    return False


def episode_match(info, season, episode, absolute=None):
    """Does a parsed release contain exactly this episode (or a pack covering it)? Returns
    'episode', 'pack' or None."""
    if info["kind"] == "episode":
        if info["seasons"] == [season] and info["episodes"] and episode in info["episodes"]:
            return "episode"
        if info["absolute"] and absolute and info["seasons"] is None and absolute in info["absolute"]:
            return "episode"
        return None
    if info["kind"] in ("season", "range") and info["seasons"] and season in info["seasons"]:
        return "pack"
    if info["kind"] == "batch" and absolute and absolute in (info["absolute"] or []):
        return "pack"
    return None


def coverage(info, total_seasons):
    """Group key + label for the Complete finder. Returns (key, label, full, chip) or None."""
    seasons = info["seasons"]
    if info["kind"] == "complete" or (info["kind"] == "batch" and info["complete"]):
        return ("all", "Complete series", True, f"S01–S{max(total_seasons, 1):02d} · complete" if total_seasons else "Complete")
    if info["kind"] == "range" and seasons:
        a, b = seasons[0], seasons[-1]
        full = a <= 1 and total_seasons and b >= total_seasons
        if full:
            return ("all", "Complete series", True, f"S{a:02d}–S{b:02d} · complete")
        return (f"r{a}-{b}", f"Seasons {a}–{b}", False, f"S{a:02d}–S{b:02d} · partial")
    if info["kind"] == "season" and seasons:
        s = seasons[0]
        if total_seasons == 1 and s == 1:
            return ("all", "Complete series", True, "S01 · complete")
        return (f"s{s}", f"Season {s}", True, f"S{s:02d}" + (" · complete" if info["complete"] else ""))
    if info["kind"] == "batch":
        a, b = info["absolute"][0], info["absolute"][-1]
        return (f"b{a}-{b}", f"Episodes {a}–{b}", False, f"Ep {a}–{b} · batch")
    return None


def quality_score(name):
    m = _RES.search(name or "")
    r = (m.group(1).lower() if m else "")
    return {"2160p": 3, "4k": 3, "1080p": 4, "1080i": 3, "720p": 2}.get(r, 1)


def rank_key(row):
    """Higher is better: live swarm first, then quality, then seeders."""
    seeds = row.get("seeders") or 0
    return (1 if seeds > 0 else 0, quality_score(row.get("title")), seeds)


def needed_seasons(show, local_eps, today=None):
    """Season numbers worth fetching episode lists for: the ones you have, plus every aired season
    from your newest one onwards (that's where new episodes appear)."""
    today = today or datetime.date.today()
    have = {int(s) for s, _ in local_eps}
    newest = max(have) if have else 0
    out = set(x for x in have if x > 0 or x == 0)
    for s in show.get("seasons") or []:
        sn = s.get("season_number") if isinstance(s, dict) else None
        d = _date(s.get("air_date")) if isinstance(s, dict) else None
        if type(sn) is int and sn > 0 and sn >= newest and d and d <= today:
            out.add(sn)
    return sorted(out)
