"""Differential test: the TMDB catalogue endpoints of the Rust server must match the Python server.

    NIMBUS_SERVER_BIN=../target/release/nimbus-server python3 cat_diff.py

One fake TMDB (mock/mock.py), two servers with their own empty data folders. Every request is sent to both.
Ratings and tags arrive in the background after a title is first listed, so each request is repeated until both
servers say nothing is pending, then the settled answers are compared key by key.
Not compared: the pending counters. Artwork is compared once both servers have finished looking it up."""
import json, os, shutil, signal, subprocess, sys, time, urllib.error, urllib.parse, urllib.request
from pathlib import Path
import re
import oracle   # the 'py' side: the Python server, or its recorded answers (NIMBUS_ORACLE)

Q = Path(__file__).resolve().parent
ENV = Q / "env" / "catdiff"
SERVER_DIR = Path(os.environ.get("NIMBUS_SERVER_DIR", str(Q.parent.parent / "server")))
BIN = os.environ.get("NIMBUS_SERVER_BIN", "")
PY = os.environ.get("QA_PY", sys.executable)
BASE = int(os.environ.get("CATDIFF_PORT", "8831"))
PORT_PY, PORT_RS, PORT_MOCK = BASE, BASE + 1, BASE + 2
PROCS = []
ART_KEYS = {"artPending", "ratingPending", "ref", "more"}   # counters of background work, never compared; "more": Rust-only flag that View more keeps going past a row's own pages


def wait(url, t=40):
    end = time.time() + t
    while time.time() < end:
        try:
            urllib.request.urlopen(url, timeout=2).read()
            return
        except Exception:
            time.sleep(0.25)
    raise SystemExit("never came up: " + url)


def start(cmd, cwd, name, port):
    fx = ENV / name
    (fx / "data").mkdir(parents=True)
    (fx / "library" / "movies").mkdir(parents=True)
    (fx / "library" / "shows").mkdir(parents=True)
    for folder, info in LIBRARY.items():      # a small library, every title linked to a (fake) TMDB id
        d = fx / "library" / folder
        d.mkdir(parents=True)
        (d / "info.json").write_text(json.dumps(info))
        if folder.startswith("shows/"):
            (d / "Season 1").mkdir()
            for e in (1, 2):
                (d / "Season 1" / f"S01E0{e}.mkv").write_bytes(b"x" * 2048)
        else:
            (d / (d.name + ".mkv")).write_bytes(b"x" * 2048)
    (fx / "config.json").write_text(json.dumps({"tmdb_api_key": "qa-key"}))
    mb = f"http://127.0.0.1:{PORT_MOCK}"
    env = dict(os.environ, PORT=str(port), NIMBUS_DATA_DIR=str(fx / "data"), NIMBUS_CONFIG=str(fx / "config.json"),
               NIMBUS_LIBRARY=str(fx / "library"), NIMBUS_STATIC=str(SERVER_DIR / "static"), NIMBUS_P2P="0", TZ="UTC",
               TMDB_BASE=mb + "/3", TMDB_IMG=mb + "/t/p/", FANART_BASE=mb + "/fanart/v3",
               NIMBUS_NO_WARM="1")
    log = open(fx / "server.log", "w")
    PROCS.append(subprocess.Popen(cmd, cwd=str(cwd), env=env, stdout=log, stderr=subprocess.STDOUT))
    wait(f"http://127.0.0.1:{port}/api/status")


LIBRARY = {
    "movies/The Matrix (1999)": {"title": "The Matrix", "year": 1999, "tmdb_id": 603, "genres": ["Action", "Science Fiction"], "runtime": 136, "maturity": "15"},
    "movies/Inception (2010)": {"title": "Inception", "year": 2010, "tmdb_id": 27205, "genres": ["Action", "Thriller"], "runtime": 148, "maturity": "12A"},
    "movies/Parasite (2019)": {"title": "Parasite", "year": 2019, "tmdb_id": 496243, "genres": ["Comedy", "Thriller", "Drama"], "runtime": 132},
    "movies/Up (2009)": {"title": "Up", "year": 2009, "tmdb_id": 14160, "genres": ["Animation", "Family", "Comedy"], "runtime": 96, "maturity": "U"},
    "movies/Halloween (1978)": {"title": "Halloween", "year": 1978, "tmdb_id": 948, "genres": ["Horror"], "runtime": 91, "maturity": "18"},
    "movies/Interstellar (2014)": {"title": "Interstellar", "year": 2014, "tmdb_id": 157336, "genres": ["Science Fiction", "Drama"], "runtime": 169},
    "shows/Breaking Bad": {"title": "Breaking Bad", "year": 2008, "tmdb_id": 1396, "genres": ["Drama", "Crime"], "maturity": "18"},
    "shows/Game of Thrones": {"title": "Game of Thrones", "year": 2011, "tmdb_id": 1399, "genres": ["Sci-Fi & Fantasy", "Drama"]},
    "shows/The Simpsons": {"title": "The Simpsons", "year": 1989, "tmdb_id": 456, "genres": ["Animation", "Comedy"]},
}
LIBIDS = {}              # "{MATRIX}" etc. in a path -> that library title's id
PIDS = {}                # server port -> the test profile's id there ("{P}" in a path)


def get(port, path, body=None):
    path = path.replace("{P}", PIDS.get(port, ""))
    for name, lid in LIBIDS.items():
        path = path.replace("{" + name + "}", urllib.parse.quote(lid, safe=""))
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}")
    if body is not None:
        req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=180) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        body = e.read()
        try:
            return e.code, json.loads(body or b"null")
        except ValueError:
            return e.code, body[:200].decode("utf-8", "replace")


# a hero list is built once and kept for 30 minutes: its items carry whatever card art happened to be cached at
# that moment, so those fields are a matter of timing on either server
HERO_SNAPSHOT = {"artCached", "backdropClean", "cardImage", "cardImageHd", "cardImageKind", "cardLogo", "cardNeedsTitle",
                 "cardTier", "cardPinned", "tagsPending", "tags", "ageRating", "descriptors", "runtime", "seasonsCount",
                 "episodesCount"}
SKIP = set(ART_KEYS)


DATED = re.compile(r"rows\?page=|key=(upcoming|new-|trending)|status=upcoming|/api/recs")


def strip(v):
    if isinstance(v, dict):
        return {k: strip(x) for k, x in v.items() if k not in SKIP}
    if isinstance(v, list):
        return [strip(x) for x in v]
    return v


def settle(a, b):
    """Fields that only say how far a background job had got when the answer was built, compared as equal:
    a title's tags while either side still fetches them (tagsPending), and the order and exact second of the
    "recent" activity lines (wall-clock seconds; several ratings land within the same second)."""
    if isinstance(a, dict) and isinstance(b, dict):
        if a.get("tagsPending") or b.get("tagsPending"):
            a = {k: v for k, v in a.items() if k not in ("tags", "tagsPending")}
            b = {k: v for k, v in b.items() if k not in ("tags", "tagsPending")}
        out_a, out_b = dict(a), dict(b)
        for k in set(a) & set(b):
            out_a[k], out_b[k] = settle(a[k], b[k])
        for key in ("recent",):
            ra, rb = out_a.get(key), out_b.get(key)
            if isinstance(ra, list) and isinstance(rb, list) and all(isinstance(x, dict) and "at" in x for x in ra + rb):
                # wall-clock seconds: a recording (compat/goldens) carries the time it was made
                if True:
                    norm = lambda l: sorted(({k: v for k, v in x.items() if k != "at"} for x in l), key=lambda x: json.dumps(x, sort_keys=True))
                    out_a[key], out_b[key] = norm(ra), norm(rb)
        return out_a, out_b
    if isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
        pairs = [settle(x, y) for x, y in zip(a, b)]
        return [x for x, _ in pairs], [y for _, y in pairs]
    return a, b


def diff(path, a, b, out):
    if len(out) > 60:
        return
    if isinstance(a, dict) and isinstance(b, dict):
        for k in sorted(set(a) | set(b)):
            if k in a and k in b:
                diff(f"{path}.{k}", a[k], b[k], out)
            else:
                out.append(f"{path}.{k}: rust {str(a.get(k, '<missing>'))[:80]!r} / python {str(b.get(k, '<missing>'))[:80]!r}")
    elif isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            ids = lambda l: [x.get("id", x.get("key", "?")) if isinstance(x, dict) else x for x in l][:12]
            out.append(f"{path}: rust has {len(a)} items {ids(a)}, python {len(b)} {ids(b)}")
        else:
            for i, (x, y) in enumerate(zip(a, b)):
                diff(f"{path}[{i}]", x, y, out)
    elif isinstance(a, bool) or isinstance(b, bool):
        if a is not b:
            out.append(f"{path}: rust {a!r} / python {b!r}")
    elif isinstance(a, (int, float)) and isinstance(b, (int, float)):
        if abs(a - b) > 1e-9:
            out.append(f"{path}: rust {a!r} / python {b!r}")
    elif a != b:
        out.append(f"{path}: rust {str(a)[:120]!r} / python {str(b)[:120]!r}")


def pending(j):
    if not isinstance(j, dict):
        return 0
    p = j.get("pending") if "ids" not in j else 0     # the library filter's "pending" is part of its answer
    return (j.get("ratingPending") or 0) + (j.get("artPending") or 0) + (len(p) if isinstance(p, list) else 1 if p else 0)


def raw(port, path, headers=None):
    """(status, content type, etag, cache-control, body) of a non-JSON answer."""
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, r.headers.get("Content-Type"), r.headers.get("ETag"), r.headers.get("Cache-Control"), r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.headers.get("Content-Type") if e.code != 304 else None, e.headers.get("ETag"), e.headers.get("Cache-Control") if e.code == 304 else None, e.read()


def image_checks():
    """/img: the picture proxy answers with the same bytes, type and caching headers on both servers."""
    out = []
    u = urllib.parse.quote(f"http://127.0.0.1:{PORT_MOCK}/t/p/w342/zz.png", safe="")
    gone = urllib.parse.quote(f"http://127.0.0.1:{PORT_MOCK}/t/p/w342/missing.jpg", safe="")
    for name, path, hdr in (("picture", f"/img?u={u}", None), ("picture again (from disk)", f"/img?u={u}", None),
                            ("not on TMDB", f"/img?u={gone}", None), ("other host", "/img?u=http%3A%2F%2Fexample.com%2Fa.jpg", None),
                            ("no url", "/img", None), ("not a url", "/img?u=file%3A%2F%2F%2Fetc%2Fpasswd", None)):
        a, b = raw(PORT_RS, path, hdr), raw(PORT_PY, path, hdr)
        if a != b:
            out.append(f"{name}: rust {str(a)[:160]} / python {str(b)[:160]}")
        elif name == "picture":
            if a[0] != 200 or a[1] != "image/png" or not a[2]:
                out.append(f"{name}: unexpected answer {str(a)[:160]}")
            for port in (PORT_RS, PORT_PY):
                again = raw(port, path, {"If-None-Match": a[2]})
                if again[0] != 304 or again[2] != a[2]:
                    out.append(f"If-None-Match on {port}: {str(again)[:160]}")
    return out



def settled(path):
    """Ask both servers until neither has ratings/tags still loading for this answer (they fill in the background)."""
    last = None
    for attempt in range(40):
        rs, py = get(PORT_RS, path), get(PORT_PY, path)
        busy = pending(rs[1]) or pending(py[1])
        if not busy:
            # the counters are global: make sure nothing else is still loading either
            busy = pending(get(PORT_RS, "/api/catalog/search?q=zzz")[1]) or pending(get(PORT_PY, "/api/catalog/search?q=zzz")[1])
        if not busy and last is not None and last == (strip(rs[1]), strip(py[1])):
            return rs, py
        last = (strip(rs[1]), strip(py[1]))
        time.sleep(0.5 if attempt < 10 else 1.5)
    return rs, py


CASES = [
    "/api/catalog/rows?page=home",
    "/api/catalog/rows?page=movies",
    "/api/catalog/rows?page=shows",
    "/api/catalog/rows?page=nope",
    "/api/catalog/row?key=popular-movie&page=2",
    "/api/catalog/row?key=top10-tv&page=1",
    "/api/catalog/row?key=upcoming&page=1",
    "/api/catalog/row?key=new-all&page=1",
    "/api/catalog/row?key=new-tv&page=2",
    "/api/catalog/row?key=genre-tv-18&page=3",
    "/api/catalog/row?key=hidden-gems",
    "/api/catalog/row?key=anime&page=9",
    "/api/catalog/row?key=nope&page=1",
    "/api/catalog/search?q=inception",
    "/api/catalog/search?q=star%20wars",
    "/api/catalog/season?id=1399&s=1",
    "/api/catalog/season?id=x",
    "/api/catalog/season",
    "/api/catalog/row?key=anime&page=x",
    "/api/catalog/person?id=17419",
    "/api/catalog/person?id=31",
    "/api/catalog/person?id=404404",
    "/api/catalog/person?id=abc",
    "/api/catalog/details?type=movie&id=603",
    "/api/catalog/details?type=show&id=1399",
    "/api/catalog/details?type=movie&id=5",
    "/api/catalog/details?type=movie&id=12",
    "/api/catalog/details?type=show&id=404404",
    "/api/catalog/details?id=77",
    "/api/catalog/details?type=movie&id=abc",
    "/api/catalog/details?type=movie",
    "/api/art?ids=movie:603,tv:1399,show:1399,x:1,movie:11,movie:16&lib=zzz",
    "/api/art?ids=movie:21,show:22,movie:23&early=1",
    "/api/art?ids=",
    "/api/catalog/art?ids=movie:603,show:9",
    "WARM-HERO",
    "/api/catalog/hero?page=home",
    "/api/catalog/hero?page=movies",
    "/api/catalog/hero?page=shows",
    "/api/catalog/rows?page=home",
    "/api/catalog/search?q=inception",
    "/api/genres",
    "/api/franchises",
    "/api/franchises/search?q=star",
    "/api/franchises/search?q=a",
    "/api/catalog/filter?type=movie&genres=Action&exclude=Horror&sort=popular&page=1",
    "/api/catalog/filter?type=all&genres=Comedy,Drama&sort=rated&page=2",
    "/api/catalog/filter?type=show&genres=Anime&exclude=Kids",
    "/api/catalog/filter?type=all&genres=Horror&sort=az",
    "/api/catalog/filter?type=all&exclude=Anime&sort=new&from=1990&to=1999",
    "/api/catalog/filter?type=all&decade=1980s,2000s&runtime=lt90,30-60&lang=ko,ja&country=kr&score=7",
    "/api/catalog/filter?type=all&sub=heist,Spy&subExclude=zombie",
    "/api/catalog/filter?type=all&sub=musical",
    "/api/catalog/filter?type=all&cert=12,15",
    "/api/catalog/filter?type=all&status=upcoming",
    "/api/catalog/filter?type=all&status=released,upcoming",
    "/api/catalog/filter?type=all&status=ongoing",
    "/api/catalog/filter?type=all&status=ended,released&genres=Drama",
    "/api/catalog/filter?type=all&franchise=marvel&page=1",
    "/api/catalog/filter?type=all&franchise=star-wars&genres=Action",
    "/api/catalog/filter?type=movie&franchise=collection:10&sort=new",
    "/api/catalog/filter?type=all&franchise=matrix&cert=15&from=2000",
    "/api/catalog/filter?type=all&franchise=nope",
    "/api/catalog/filter?page=x",
    "/api/catalog/filter?page=900",
    "/api/catalog/franchise-match?key=marvel&ids=movie:603,show:1399,movie:12,bad",
    "/api/catalog/franchise-match?key=matrix&ids=movie:5001,movie:5002,show:5001",
    "/api/ratings?ids=movie:603,tv:1399,show:1399,movie:5,bad:1,movie:x",
    "/api/ratings?ids=",
    # Available / Available + Recommended rows
    "/api/catalog/available-rows?page=home",
    "/api/catalog/available-rows?page=movies&exclude=movie:603,tmdb:show:1399,x",
    "/api/catalog/available-rows?page=shows&own=3&perTitle=1",
    "/api/catalog/available-rows?page=home&recommend=0",
    "/api/catalog/available-rows?page=home&perTitle=0&own=2",
    "/api/catalog/available-rows?page=movies&recommend=0",
    # artwork for the library's own titles
    "/api/art?ids=movie:603&lib={MATRIX}&lib={BAD}&lib=nope",
    "/api/art?lib={UP}&lib={SIMPSONS}&early=1",
    # the host's artwork picker
    "/api/art/candidates?key=movie:603",
    "/api/art/candidates?key=show:1399",
    "/api/art/candidates?key=tv:22",
    "/api/art/candidates?key=movie:abc",
    "/api/art/candidates",
    ("/api/art/pin", {"key": "movie:603", "url": f"http://127.0.0.1:{PORT_MOCK}/t/p/w780/b3.jpg", "urlHd": f"http://127.0.0.1:{PORT_MOCK}/t/p/w1280/b3.jpg",
                      "kind": "clean", "logo": f"http://127.0.0.1:{PORT_MOCK}/t/p/w500/l1.png"}),
    ("/api/art/pin", {"key": "show:1399", "url": f"http://127.0.0.1:{PORT_MOCK}/t/p/w780/t2.jpg", "urlHd": "javascript:alert(1)", "kind": "text", "logo": "x"}),
    ("/api/art/pin", {"key": "movie:603", "url": "http://example.com/a.jpg"}),
    ("/api/art/pin", {"key": "nope", "url": "x"}),
    "/api/art/candidates?key=movie:603",
    "/api/art?ids=movie:603,show:1399&lib={MATRIX}",
    "/api/catalog/details?type=movie&id=603",
    ("/api/art/pin", {"key": "show:1399", "reset": True}),
    ("/api/art/pin", {"key": "movie:603", "reset": 1}),
    "/api/art?ids=movie:603,show:1399",
    # the library's own filter bar
    "/api/library/filter",
    "/api/library/filter?genres=Action",
    "/api/library/filter?type=movie&genres=Comedy,Drama&from=2000&to=2015",
    "/api/library/filter?type=show&genres=Drama&exclude=Crime",
    "/api/library/filter?exclude=Horror,Animation&decade=1990s,2010s",
    "/api/library/filter?cert=15,U",
    "/api/library/filter?runtime=gt150,120-150",
    "/api/library/filter?runtime=30-60&type=show",
    "/api/library/filter?lang=en&score=8.3",
    "/api/library/filter?country=US,KR&lang=en,ko",
    "/api/library/filter?status=ended",
    "/api/library/filter?status=ongoing,released",
    "/api/library/filter?status=upcoming",
    "/api/library/filter?sub=heist&subExclude=zombie",
    "/api/library/filter?sub=wizards,nope",
    # recommendations: a profile with no signals, then ratings, settings and feedback
    "/api/recs?p={P}",
    "/api/recs?p=nobody",
    "/api/recs",
    ("/api/recs/rate?p={P}", {"id": "tmdb:movie:603", "rating": 9}),
    ("/api/recs/rate?p={P}", {"id": "tmdb:show:1399", "rating": 10}),
    ("/api/recs/rate?p={P}", {"id": "tmdb:movie:27205", "rating": "8"}),
    ("/api/recs/rate?p={P}", {"id": "tmdb:movie:948", "rating": 2}),
    ("/api/recs/rate?p={P}", {"id": "tmdb:movie:13", "rating": 6}),
    ("/api/recs/rate?p={P}", {"id": "tmdb:movie:13", "rating": None}),
    ("/api/recs/rate?p={P}", {"id": "tmdb:movie:13", "rating": 11}),
    ("/api/recs/rate?p={P}", {"rating": 5}),
    ("/api/recs/rate?p=nobody", {"id": "tmdb:movie:13", "rating": 5}),
    "/api/recs?p={P}&row=for-you&count=12",
    "/api/recs?p={P}&row=popular",
    "/api/recs?p={P}&row=trending&count=40",
    "/api/recs?p={P}&row=genre-movie-35&count=10",
    "/api/recs?p={P}&row=hidden-gems&exclude=tmdb:movie:1,tmdb:movie:2",
    "/api/recs?p={P}&row=top-tv&count=8",
    "/api/recs?p={P}&row=new-all",
    "/api/recs?p={P}&row=nope",
    "/api/recs?p={P}&count=x",
    "/api/recs/profile?p={P}",
    "/api/recs/profile?p=nobody",
    "/api/catalog/available-rows?page=home&p={P}",
    ("/api/recs/settings?p={P}", {"wildcardShare": 0.3, "ownRowsPerTitle": "all", "ownTitlesPerRow": 99, "excludeGenres": ["Horror", "Comedy"],
                                  "maturityMax": "15", "freshness": 2, "includeAnime": 0, "listPrioWeight": "1.23456", "listOtherWeight": -1}),
    "/api/recs?p={P}&row=for-you&count=12",
    "/api/recs?p={P}&row=genre-movie-35&count=10",
    "/api/catalog/available-rows?page=home&p={P}",
    ("/api/recs/settings?p={P}", {"ownRowsPerTitle": 7, "ownTitlesPerRow": "", "maturityMax": "X", "wildcardShare": "x"}),
    ("/api/recs/settings?p={P}", {"ownRowsPerTitle": 7, "ownTitlesPerRow": "", "maturityMax": "X"}),
    ("/api/recs/feedback?p={P}", {"id": "tmdb:movie:5", "action": "not_interested"}),
    ("/api/recs/feedback?p={P}", {"id": "tmdb:movie:6", "action": "seen"}),
    ("/api/recs/feedback?p={P}", {"id": "tmdb:movie:6", "action": "undo"}),
    ("/api/recs/feedback?p={P}", {"id": "tmdb:movie:6", "action": "like"}),
    ("/api/recs/settings?p={P}", {"reset": True}),
    "/api/recs?p={P}&row=popular&count=5",
    "/api/recs/profile?p={P}",
    "IMAGES",
]


def main():
    if not BIN:
        raise SystemExit("set NIMBUS_SERVER_BIN to the Rust server binary")
    if ENV.exists():
        shutil.rmtree(ENV)
    ENV.mkdir(parents=True)
    mock_env = dict(os.environ, MOCK_PORT=str(PORT_MOCK), MOCK_LATENCY="0", TZ="UTC")
    PROCS.append(subprocess.Popen([sys.executable, str(Q / "mock" / "mock.py")], env=mock_env, cwd=str(Q / "mock"),
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
    wait(f"http://127.0.0.1:{PORT_MOCK}/__stats")
    (Q / "mock" / "img").mkdir(exist_ok=True)       # one picture for the /img checks
    (Q / "mock" / "img" / "zz.png").write_bytes(b"\x89PNG\r\n\x1a\n" + bytes(range(256)) * 8)
    start(oracle.py_cmd(SERVER_DIR / "server.py", PY), SERVER_DIR, "py", PORT_PY)
    if BIN == "python":      # harness self-check: the Python server against itself
        start([PY, "server.py", "--no-browser"], SERVER_DIR, "rs", PORT_RS)
    else:
        start([str(Path(BIN).resolve())], Q, "rs", PORT_RS)
    time.sleep(1.5)   # the Python server's first "is TMDB reachable" check
    for port in (PORT_PY, PORT_RS):
        made = get(port, "/api/profiles", {"action": "create", "name": "Tester"})[1]
        PIDS[port] = [p_["id"] for p_ in made.get("profiles", []) if p_.get("name") == "Tester"][0]
    for t_ in get(PORT_PY, "/api/library")[1].get("titles", []):
        LIBIDS[t_["title"].split()[-1].upper()] = t_["id"]      # {MATRIX}, {BAD}, {UP} ...
    for attempt in range(60):     # opening the library fetches its titles' ratings and card art in the background
        libs = [get(port, "/api/library")[1] for port in (PORT_PY, PORT_RS)]
        if not any(pending(x) for x in libs) and attempt:
            break
        time.sleep(1)
    settled("/api/art?ids=" + ",".join(("show:" if k.startswith("shows/") else "movie:") + str(v["tmdb_id"]) for k, v in LIBRARY.items()))
    passed = failed = 0
    for path in CASES:
        if path == "IMAGES":
            out = image_checks()
            passed, failed = passed + (not out), failed + bool(out)
            print("  FAIL /img" if out else "  PASS /img  (picture, repeat, If-None-Match, 404, other hosts refused)")
            for line in out:
                print("       " + line[:400])
            continue
        if isinstance(path, tuple):       # a POST: sent once to each server
            path, body = path
            (rs_st, rs), (py_st, py) = get(PORT_RS, path, body), get(PORT_PY, path, body)
            out = [f"status: rust {rs_st} / python {py_st}"] if rs_st != py_st else []
            SKIP.clear()
            SKIP.update({"error"} if rs_st == py_st == 400 and "settings" in path else set())   # Python's own wording for a bad number
            diff("", *settle(strip(rs), strip(py)), out)
            label = f"POST {path} {json.dumps(body)[:70]}"
            if out:
                failed += 1
                print(f"  FAIL {label}  ({len(out)} differences)")
                for line in out[:14]:
                    print("       " + line[:400])
            else:
                passed += 1
                print(f"  PASS {label}  (status {py_st})")
            continue
        if path == "WARM-HERO":
            # the hero list is built from the details of this week's trending titles and the Python server gives a
            # cold build only 4 seconds: have every candidate's details cached on both servers first
            import concurrent.futures
            want = []
            for key in ("trending-all", "trending-movie", "trending-tv"):
                for pg in (1, 2):
                    for x in (get(PORT_PY, f"/api/catalog/row?key={key}&page={pg}")[1] or {}).get("results", []):
                        want.append(f"/api/catalog/details?type={x['type']}&id={x['tmdbId']}")
            want = list(dict.fromkeys(want))
            with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
                list(ex.map(lambda p_: (get(PORT_PY, p_), get(PORT_RS, p_)), want))
            print(f"  (warmed the details of {len(want)} trending titles on both servers)")
            continue
        if oracle.MODE == "replay" and DATED.search(path):
            # recorded answers carry the day they were recorded on: rows built from "the last 60 days" / "upcoming"
            # (and recommendations drawn from them) shift every day, so only the live pass compares them
            print(f"  SKIP {path}  (date-relative; compared in the live pass)")
            continue
        SKIP.clear()
        SKIP.update(ART_KEYS | (HERO_SNAPSHOT if "/hero" in path else set()) | ({"refreshedAt", "building"} if "/recs/profile" in path else set()))
        (rs_st, rs), (py_st, py) = settled(path)
        out = []
        if "/api/catalog/row?" in path and isinstance(py, dict) and isinstance(rs, dict) and not py.get("results") and rs.get("more"):
            # past a row's own pages Python stops; the Rust core keeps going with related sources (deliberate, endless_test)
            py = dict(py, results=rs.get("results"), total_pages=rs.get("total_pages"))
        if rs_st != py_st:
            out.append(f"status: rust {rs_st} / python {py_st}")
        diff("", *settle(strip(rs), strip(py)), out)
        size = len(json.dumps(py)) if py is not None else 0
        if out:
            failed += 1
            print(f"  FAIL {path}  ({len(out)} differences)")
            for line in out[:14]:
                print("       " + line[:400])
            for line in [x for x in out if x.split(":")[0].endswith(".id") or " items " in x][:8]:
                print("       ids: " + line[:400])
        else:
            passed += 1
            print(f"  PASS {path}  (status {py_st}, {size} bytes equal)")
    # "View more" walks a row page after page (the phone app does exactly this): ten pages in a row on each server,
    # then eight different pages at once, every answer inside a time limit. A page that hangs (a shared TMDB call that
    # never finishes, background work holding every TMDB slot) fails here instead of on someone's phone.
    def walk(port, paths, limit):
        out = []
        for p_ in paths:
            t0 = time.time(); st, j = get(port, p_); dt = time.time() - t0
            out.append((p_, st, [x.get("id") for x in (j or {}).get("results", [])] if isinstance(j, dict) else None, (j or {}).get("total_pages") if isinstance(j, dict) else None, dt))
        return out
    for key in ("genre-movie-28", "popular-movie", "genre-tv-18", "trending-movie"):
        paths = [f"/api/catalog/row?key={key}&page={n}" for n in range(1, 11)]
        py, rs = walk(PORT_PY, paths, 10), walk(PORT_RS, paths, 10)
        # past the row's own pages Python returns nothing; the Rust core keeps going (endless View more, endless_test)
        past = lambda a, b: a[1] == b[1] == 200 and not a[2] and b[2]
        bad = [f"{a[0]}: rust {b[1]} {b[2]} total {b[3]} / python {a[1]} {a[2]} total {a[3]}" for a, b in zip(py, rs)
               if not past(a, b) and (a[1:3] != b[1:3] or (a[3] != b[3] and not (b[2] and b[3] and a[3] and b[3] >= a[3])))]
        slow = [f"{b[0]}: rust took {b[4]:.1f}s" for b in rs if b[4] > 10] + [f"{a[0]}: python took {a[4]:.1f}s" for a in py if a[4] > 10]
        if bad or slow:
            failed += 1
            print(f"  FAIL ten pages of {key} in a row")
            for line in (bad + slow)[:10]:
                print("       " + line[:300])
        else:
            passed += 1
            print(f"  PASS ten pages of {key} in a row  (slowest: rust {max(b[4] for b in rs):.2f}s, python {max(a[4] for a in py):.2f}s)")
    from concurrent.futures import ThreadPoolExecutor
    burst = [f"/api/catalog/row?key={k}&page={n}" for k in ("genre-movie-35", "genre-tv-10765", "top-movie", "popular-tv") for n in (1, 2)]
    for name, port in (("python", PORT_PY), ("rust", PORT_RS)):
        t0 = time.time()
        with ThreadPoolExecutor(8) as ex:
            got = list(ex.map(lambda p_: get(port, p_)[0], burst))
        dt = time.time() - t0
        if any(st != 200 for st in got) or dt > 20:
            failed += 1
            print(f"  FAIL eight row pages at once on {name}: statuses {got}, {dt:.1f}s")
        else:
            passed += 1
            print(f"  PASS eight row pages at once on {name}  ({dt:.2f}s)")
    print(f"\n{passed} passed, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    code = 1
    try:
        code = main()
    finally:
        for p in PROCS:
            try:
                p.send_signal(signal.SIGTERM)
                p.wait(5)
            except Exception:
                try:
                    p.kill()
                except Exception:
                    pass
    sys.exit(code)
