"""Host-side Prowlarr search. Credentials stay in Nimbus's server config."""
import http.client
import json
import os
import re
import secrets
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request


class ProwlarrError(Exception):
    pass


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


# Connect directly to the configured service and never forward the key through a redirect or proxy.
_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
_categories = {"movie": 2000, "show": 5000}


def _web_url(value):
    if not isinstance(value, str) or not value or re.search(r"\s|[\x00-\x1f\x7f\\]", value):
        return None
    try:
        url = urllib.parse.urlsplit(value)
        if url.scheme in ("http", "https") and url.hostname and not (url.username is not None or url.password is not None):
            _ = url.port
            return url
    except ValueError:
        pass
    return None


def connection(body, current):
    base = body.get("url")
    key = body.get("key", "")
    if not isinstance(base, str) or not isinstance(key, str):
        raise ValueError("Enter a Prowlarr URL and API key.")
    url = _web_url(base.strip())
    if not url or url.query or url.fragment:
        raise ValueError("Enter the Prowlarr HTTP or HTTPS base URL, without an API path or query.")
    base = url.geturl().rstrip("/")
    key = key.strip()
    if not key and base == current.get("prowlarr_url"):
        key = current.get("prowlarr_api_key", "")
    if not re.fullmatch(r"[!-~]{1,256}", key):
        raise ValueError("Enter the API key from Prowlarr → Settings → General.")
    status = _get(base, key, "/system/status")
    if not isinstance(status, dict) or str(status.get("appName", "")).casefold() != "prowlarr":
        raise ProwlarrError("This URL did not return a Prowlarr status response.")
    return base, key


def _get(base, key, path, params=None):
    url = base + "/api/v1" + path
    if params:
        url += "?" + urllib.parse.urlencode(params, doseq=True)
    request = urllib.request.Request(url, headers={"X-Api-Key": key, "Accept": "application/json"})
    try:
        with _opener.open(request, timeout=35 if params else 8) as response:
            max_bytes = 8 * 1024 * 1024
            data = response.read(max_bytes + 1)
        if len(data) > max_bytes:
            raise ProwlarrError("Prowlarr returned too much data. Try a more specific search.")
        return json.loads(data)
    except urllib.error.HTTPError as err:
        if err.code in (401, 403):
            raise ProwlarrError("Prowlarr refused the API key. Check Settings → General.") from None
        if 300 <= err.code < 400:
            raise ProwlarrError("Prowlarr redirected the request. Use its final base URL in connection settings.") from None
        if err.code == 429:
            raise ProwlarrError("Prowlarr is rate limiting requests. Try again shortly.") from None
        raise ProwlarrError(f"Prowlarr returned HTTP {err.code}. Check the URL and indexer settings.") from None
    except (ValueError, UnicodeError):
        raise ProwlarrError("Prowlarr did not return valid JSON. Check its base URL.") from None
    except (OSError, urllib.error.URLError, http.client.HTTPException):
        raise ProwlarrError("Could not reach Prowlarr or the request timed out. Check that it is running.") from None


def _count(value):
    return value if type(value) is int and value >= 0 else None


def _result(row):
    title = row.get("title")
    if not isinstance(title, str) or not title.strip():
        return None
    details = row.get("infoUrl")
    if not _web_url(details):
        details = row.get("commentUrl")
    magnet = _magnet(row, title)
    return {
        "title": title, "indexer": row.get("indexer") or "", "protocol": row.get("protocol"),
        "size": _count(row.get("size")), "seeders": _count(row.get("seeders")),
        "leechers": _count(row.get("leechers")), "date": row.get("publishDate"),
        "details": details if _web_url(details) else "", "magnet": magnet,
        "_dl": row.get("downloadUrl") if not magnet and row.get("protocol") in ("torrent", None) else None,
    }


_MAGNET = re.compile(r"magnet:\?xt=urn:bt(?:ih|mh):[a-z0-9]+(?:&|$)", re.I)


def _magnet(row, title):
    """Magnet link for a result: magnetUrl, else a magnet in guid/downloadUrl (public trackers such as
    The Pirate Bay put it there), else one built from infoHash."""
    for k in ("magnetUrl", "guid", "downloadUrl"):
        v = row.get(k)
        if isinstance(v, str) and _MAGNET.match(v.strip()):
            return v.strip()
    h = row.get("infoHash")
    if isinstance(h, str) and (re.fullmatch(r"[0-9a-fA-F]{40}", h.strip()) or re.fullmatch(r"[A-Za-z2-7]{32}", h.strip())):
        return "magnet:?xt=urn:btih:" + h.strip().lower() + "&dn=" + urllib.parse.quote(title.strip()[:200])
    return ""


# Short-lived map from an opaque result id to the .torrent link Prowlarr gave us in a search.
# The page only ever sends the id back, so the server never fetches a URL chosen by the client.
_GRABS = {}
_GRABS_LOCK = threading.Lock()
_GRAB_TTL = 6 * 3600
_TORRENT_MAX = 5 * 1024 * 1024


def _same_service(url, base):
    u, b = _web_url(url), _web_url(base)
    return bool(u and b and u.scheme == b.scheme and u.hostname == b.hostname and u.port == b.port)


def _rebase(url, base):
    """The URL to fetch for a result's downloadUrl, or None. Links on the configured service are used
    as they are. Prowlarr's download proxy (<urlBase>/<indexerId>/download?...) is often spelled with
    another host (localhost / 127.0.0.1 / the machine's name or IP): it's always sent to the configured
    base, so a result can never make Nimbus contact any other host."""
    if _same_service(url, base):
        return url
    u, b = _web_url(url), _web_url(base)
    if not u or not b:
        return None
    prefix = b.path.rstrip("/")
    if not re.fullmatch(re.escape(prefix) + r"/[0-9]{1,9}/download", u.path or ""):
        return None
    return urllib.parse.urlunsplit((b.scheme, b.netloc, u.path, u.query, ""))


def _attach(rows, base):
    now = time.time()
    with _GRABS_LOCK:
        for k in [k for k, v in _GRABS.items() if v[1] < now]:
            del _GRABS[k]
        for row in rows:
            dl = row.pop("_dl", None)
            row["grab"] = ""
            dl = _rebase(dl, base) if isinstance(dl, str) else None
            if not dl and isinstance(row.get("magnet"), str) and _MAGNET.match(row["magnet"]):
                dl = row["magnet"]   # a magnet result gets an id too, so a device can ask a server to open it
            if dl:
                gid = secrets.token_urlsafe(12)
                _GRABS[gid] = (dl, now + _GRAB_TTL)
                row["grab"] = gid
    return rows


def peek(gid):
    """The download address a live grab id stands for (None when unknown / expired). Server-side use only."""
    with _GRABS_LOCK:
        entry = _GRABS.get(gid) if isinstance(gid, str) else None
    return entry[0] if entry and entry[1] >= time.time() else None


def regrab(url):
    """A fresh grab id for a download address kept from an earlier search (a title request's attached release)."""
    gid = secrets.token_urlsafe(12)
    with _GRABS_LOCK:
        _GRABS[gid] = (url, time.time() + 600)
    return gid


def _open_file(path):
    if sys.platform == "darwin":
        cmd = ["open", path]
    elif os.name == "nt":
        os.startfile(path)  # noqa: S606 - local host only
        return
    else:
        cmd = ["xdg-open", path]
    try:
        subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        raise ProwlarrError("Couldn't open your torrent app. Set one as the default for .torrent files.") from None


def grab(config, gid, folder, opener=None):
    """Download the .torrent for a search result via Prowlarr and hand it to the default torrent app.
    Returns {"magnet": ...} when Prowlarr resolves the release to a magnet link instead."""
    base, key = _credentials(config)
    with _GRABS_LOCK:
        entry = _GRABS.get(gid) if isinstance(gid, str) else None
    if not entry or entry[1] < time.time():
        raise ValueError("That result has expired. Search again.")
    url = entry[0]
    if url.startswith("magnet:"):
        return {"magnet": url}
    if not _same_service(url, base):
        raise ValueError("That result no longer matches your Prowlarr connection. Search again.")
    request = urllib.request.Request(url, headers={"X-Api-Key": key, "Accept": "application/x-bittorrent"})
    try:
        with _opener.open(request, timeout=30) as response:
            data = response.read(_TORRENT_MAX + 1)
    except urllib.error.HTTPError as err:
        loc = err.headers.get("Location", "") if err.headers else ""
        if 300 <= err.code < 400 and _MAGNET.match(loc):
            return {"magnet": loc}
        if 300 <= err.code < 400:
            raise ProwlarrError("The indexer redirected the download somewhere Nimbus won't follow.") from None
        raise ProwlarrError(f"Prowlarr couldn't fetch the torrent (HTTP {err.code}).") from None
    except (OSError, urllib.error.URLError, http.client.HTTPException):
        raise ProwlarrError("Could not reach Prowlarr or the download timed out.") from None
    if len(data) > _TORRENT_MAX:
        raise ProwlarrError("That torrent file is unexpectedly large.")
    if not data.startswith(b"d") or b"4:info" not in data:
        raise ProwlarrError("Prowlarr didn't return a valid .torrent file.")
    os.makedirs(folder, exist_ok=True)
    for name in os.listdir(folder):   # keep the folder tidy: drop files older than a day
        p = os.path.join(folder, name)
        try:
            if name.endswith(".torrent") and os.path.getmtime(p) < time.time() - 86400:
                os.remove(p)
        except OSError:
            pass
    path = os.path.join(folder, gid + ".torrent")
    with open(path, "wb") as f:
        f.write(data)
    (opener or _open_file)(path)
    return {"opened": True}


def _credentials(config):
    base, key = config.get("prowlarr_url"), config.get("prowlarr_api_key")
    if not base or not key:
        raise ValueError("Connect Prowlarr before searching.")
    return base, key


def indexers(config):
    response = _get(*_credentials(config), "/indexer")
    if not isinstance(response, list):
        raise ProwlarrError("Prowlarr returned an unexpected indexer list.")
    available = [{"id": row["id"], "name": row["name"]} for row in response
                 if isinstance(row, dict) and row.get("enable") and type(row.get("id")) is int
                 and isinstance(row.get("name"), str)]
    return {"indexers": sorted(available, key=lambda row: row["name"].casefold()),
            "selected": config.get("prowlarr_indexer_ids") or []}


def indexer_selection(config, ids):
    if not isinstance(ids, list) or len(ids) > 200 or any(type(value) is not int or value <= 0 for value in ids):
        raise ValueError("Select valid Prowlarr indexers.")
    available = {row["id"] for row in indexers(config)["indexers"]}
    selected = set(ids)
    if not selected <= available:
        raise ValueError("An indexer is no longer enabled in Prowlarr. Reload Settings and try again.")
    return sorted(selected)


def _search_releases(base, key, query, category=None, indexer_ids=()):
    params = {"query": query, "type": "search"}
    if category is not None:
        params["categories"] = category
    if indexer_ids:
        params["indexerIds"] = indexer_ids
    response = _get(base, key, "/search", params)
    if not isinstance(response, list):
        raise ProwlarrError("Prowlarr returned an unexpected search response.")
    return [row for row in response if isinstance(row, dict)]


def _has_category(row, category):
    # Prowlarr can supply both standard Torznab IDs and indexer-specific IDs.
    return any(isinstance(item, dict) and type(item.get("id")) is int
               and category <= item["id"] < category + 1000 for item in row.get("categories") or [])


def _search_variants(query):
    import unicodedata
    decomposed = unicodedata.normalize("NFD", query)
    folded = []
    latin = False
    for char in decomposed:
        if unicodedata.category(char).startswith("M"):
            if not latin:
                folded.append(char)
            continue
        latin = char.isascii() and char.isalpha()
        folded.append(char)
    plain = " ".join("".join(
        char if char.isalnum() else " " for char in unicodedata.normalize("NFC", "".join(folded))
        if char not in "'’‘`ʼ"
    ).split())
    shorter = re.sub(r"^the\s+", "", plain, flags=re.I)
    return [term for term in dict.fromkeys((query.strip(), plain, shorter)) if term]


def search(config, query, kind, year="", indexer=None):
    if kind not in _categories or not query or len(query) > 240:
        raise ValueError("Enter a search title of up to 240 characters.")
    base, key = _credentials(config)
    indexer_ids = [indexer] if indexer is not None else config.get("prowlarr_indexer_ids") or []
    category = _categories[kind]
    # Some indexers miss exact TMDB titles with a subtitle separator or leading article.
    variants = _search_variants(query)
    simpler = variants[-1] if variants else query

    terms = []
    if kind == "movie" and re.fullmatch(r"(?:18|19|20|21)\d{2}", year) and not re.search(rf"\b{year}\b", query):
        dated = f"{simpler} {year}"
        if len(dated) <= 240:
            terms.append(dated)
    terms.extend(variants)

    for term in dict.fromkeys(terms):
        rows = [_result(row) for row in _search_releases(base, key, term, category, indexer_ids)]
        if results := [row for row in rows if row]:
            return {"query": term, "results": _attach(results, base)}

    # Indexers can handle a category-restricted query differently. Retry without sending the
    # category, then keep the requested video type using Prowlarr's returned metadata.
    rows = [_result(row) for row in _search_releases(base, key, simpler, indexer_ids=indexer_ids) if _has_category(row, category)]
    return {"query": simpler, "results": _attach([row for row in rows if row], base)}


# ---------------------------------------------------------------- episode + complete finders
# Several targeted searches per request, so: at most 2 in flight to Prowlarr, and identical
# searches are answered from a 30-minute cache instead of hitting the indexers again.
_SEARCH_SLOTS = threading.BoundedSemaphore(2)
_SEARCH_CACHE = {}
_SEARCH_CACHE_LOCK = threading.Lock()
_SEARCH_TTL = 30 * 60
STATS = {"searches": 0, "cached": 0}


def _cached_search(base, key, term, indexer_ids):
    ck = (base, term.casefold(), tuple(indexer_ids or ()))
    now = time.time()
    with _SEARCH_CACHE_LOCK:
        hit = _SEARCH_CACHE.get(ck)
        if hit and now - hit[0] < _SEARCH_TTL:
            STATS["cached"] += 1
            return hit[1]
    with _SEARCH_SLOTS:
        rows = _search_releases(base, key, term, _categories["show"], indexer_ids)
        STATS["searches"] += 1
    with _SEARCH_CACHE_LOCK:
        if len(_SEARCH_CACHE) > 500:
            for k in sorted(_SEARCH_CACHE, key=lambda k: _SEARCH_CACHE[k][0])[:250]:
                del _SEARCH_CACHE[k]
        _SEARCH_CACHE[ck] = (now, rows)
    return rows


def _gather(config, terms, keep):
    """Run several searches (cached, throttled), keep() each parsed release, de-duplicate."""
    import episodes as E
    base, key = _credentials(config)
    indexer_ids = config.get("prowlarr_indexer_ids") or []
    seen, out, errors, ran = set(), [], [], []
    for term in dict.fromkeys(t for t in terms if t and len(t) <= 240):
        try:
            rows = _cached_search(base, key, term, indexer_ids)
        except ProwlarrError as e:
            errors.append(str(e))
            continue
        ran.append(term)
        for raw in rows:
            row = _result(raw)
            if not row:
                continue
            ident = (row["title"].casefold(), row["indexer"])
            if ident in seen:
                row.pop("_dl", None)
                continue
            info = E.parse(row["title"])
            extra = keep(row, info)
            if extra is None:
                continue
            seen.add(ident)
            row.update(extra)
            out.append(row)
    if not ran and errors:
        raise ProwlarrError(errors[0])
    _attach(out, base)
    out.sort(key=E.rank_key, reverse=True)
    return out, ran


def _names(titles):
    return list(dict.fromkeys(term for title in titles if isinstance(title, str) for term in _search_variants(title)))


def episode_search(config, titles, season, episode, absolute=None, anime=False, packs=False):
    """Targeted searches for one episode (or packs covering it); only releases that really are that
    episode of that show survive."""
    import episodes as E
    names = _names(titles)
    if not names or type(season) is not int or type(episode) is not int:
        raise ValueError("Missing show title or episode.")
    lead = names[0]
    if packs:
        terms = [f"{lead} S{season:02d}", f"{lead} Season {season}", f"{lead} complete"]
    else:
        terms = [f"{lead} S{season:02d}E{episode:02d}", f"{lead} {season}x{episode:02d}"]
        if anime and absolute:
            terms += [f"{n} {absolute:02d}" for n in names[:2]]
        if len(names) > 1:
            terms.append(f"{names[1]} S{season:02d}E{episode:02d}")

    def keep(row, info):
        if not E.title_matches(info["prefix"], names):
            return None
        hit = E.episode_match(info, season, episode, absolute if anime else None)
        if hit is None or (packs and hit != "pack") or (not packs and hit != "episode"):
            return None
        if row.get("size") is not None and row["size"] < 40 * 1024 * 1024:
            return None
        return {"match": hit}

    rows, ran = _gather(config, terms, keep)
    return {"season": season, "episode": episode, "packs": packs, "queries": ran, "results": rows}


def complete_search(config, titles, total_seasons, year=None, season=None):
    """Find complete-series / per-season packs, grouped by what each release covers."""
    import episodes as E
    names = _names(titles)
    if not names:
        raise ValueError("Missing show title.")
    lead, n = names[0], max(int(total_seasons or 0), 0)
    if season:
        terms = [f"{lead} S{int(season):02d}", f"{lead} Season {int(season)}"]
    else:
        terms = [f"{lead} complete"]
        if n > 1:
            terms += [f"{lead} S01-S{n:02d}", f"{lead} Season 1-{n}"]
        if year:
            terms.append(f"{lead} {year}")
        terms += [f"{lead} S{s:02d}" for s in range(1, min(n, 8) + 1)]

    def keep(row, info):
        if not E.title_matches(info["prefix"], names):
            return None
        cov = E.coverage(info, n)
        if not cov or (season and cov[0] not in (f"s{int(season)}", "all") and not cov[0].startswith("r")):
            return None
        if row.get("size") is not None and row["size"] < 100 * 1024 * 1024:
            return None
        return {"group": cov[0], "groupLabel": cov[1], "full": cov[2], "chip": cov[3]}

    rows, ran = _gather(config, terms, keep)
    groups = {}
    for row in rows:
        g = groups.setdefault(row["group"], {"key": row["group"], "label": row["groupLabel"], "full": row["full"], "results": []})
        g["results"].append(row)

    def order(g):
        k = g["key"]
        if k == "all":
            return (0, 0)
        if k.startswith("r"):
            return (1, int(k[1:].split("-")[0]))
        if k.startswith("s"):
            return (2, int(k[1:]))
        return (3, 0)
    return {"seasons": n, "queries": ran, "groups": sorted(groups.values(), key=order),
            "moreSeasons": n > 8 and not season}
