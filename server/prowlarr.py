"""Host-side Prowlarr search. Credentials stay in Nimbus's server config."""
import http.client
import json
import re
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
        url += "?" + urllib.parse.urlencode(params)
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
    magnet = row.get("magnetUrl") or row.get("downloadUrl") or ""
    if not isinstance(magnet, str) or not re.match(r"magnet:\?xt=urn:bt(?:ih|mh):[a-z0-9]+(?:&|$)", magnet, re.I):
        magnet = ""
    return {
        "title": title, "indexer": row.get("indexer") or "", "protocol": row.get("protocol"),
        "size": _count(row.get("size")), "seeders": _count(row.get("seeders")),
        "leechers": _count(row.get("leechers")), "date": row.get("publishDate"),
        "details": details if _web_url(details) else "", "magnet": magnet,
    }


def search(config, query, kind):
    if kind not in _categories or not query or len(query) > 240:
        raise ValueError("Enter a search title of up to 240 characters.")
    base, key = config.get("prowlarr_url"), config.get("prowlarr_api_key")
    if not base or not key:
        raise ValueError("Connect Prowlarr before searching.")
    # A basic title search works on indexers that do not implement movie/TV ID lookups.
    params = {"query": query, "type": "search", "categories": _categories[kind]}
    results = _get(base, key, "/search", params)
    # Some indexers miss exact TMDB titles with a subtitle separator or leading article.
    if results == []:
        simpler = " ".join(re.sub(r"[:–—]", " ", query).split())
        simpler = re.sub(r"^the\s+", "", simpler, flags=re.I)
        if simpler and simpler != query:
            results = _get(base, key, "/search", dict(params, query=simpler))
    if not isinstance(results, list):
        raise ProwlarrError("Prowlarr returned an unexpected search response.")
    rows = [_result(row) for row in results if isinstance(row, dict)]
    return {"results": [row for row in rows if row]}
