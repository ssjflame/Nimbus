"""Differential test: the TMDB catalogue endpoints of the Rust server must match the Python server.

    NIMBUS_SERVER_BIN=../target/release/nimbus-server python3 cat_diff.py

One fake TMDB (mock/mock.py), two servers with their own empty data folders. Every request is sent to both.
Ratings and tags arrive in the background after a title is first listed, so each request is repeated until both
servers say nothing is pending, then the settled answers are compared key by key.
Not compared: the pending counters. Artwork is compared once both servers have finished looking it up."""
import json, os, shutil, signal, subprocess, sys, time, urllib.error, urllib.parse, urllib.request
from pathlib import Path

Q = Path(__file__).resolve().parent
ENV = Q / "env" / "catdiff"
SERVER_DIR = Path(os.environ.get("NIMBUS_SERVER_DIR", str(Q.parent.parent / "server")))
BIN = os.environ.get("NIMBUS_SERVER_BIN", "")
PY = os.environ.get("QA_PY", sys.executable)
BASE = int(os.environ.get("CATDIFF_PORT", "8831"))
PORT_PY, PORT_RS, PORT_MOCK = BASE, BASE + 1, BASE + 2
PROCS = []
ART_KEYS = {"artPending", "ratingPending"}   # counters of background work, never compared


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
    (fx / "config.json").write_text(json.dumps({"tmdb_api_key": "qa-key"}))
    mb = f"http://127.0.0.1:{PORT_MOCK}"
    env = dict(os.environ, PORT=str(port), NIMBUS_DATA_DIR=str(fx / "data"), NIMBUS_CONFIG=str(fx / "config.json"),
               NIMBUS_LIBRARY=str(fx / "library"), NIMBUS_STATIC=str(SERVER_DIR / "static"), NIMBUS_P2P="0", TZ="UTC",
               TMDB_BASE=mb + "/3", TMDB_IMG=mb + "/t/p/", FANART_BASE=mb + "/fanart/v3")
    log = open(fx / "server.log", "w")
    PROCS.append(subprocess.Popen(cmd, cwd=str(cwd), env=env, stdout=log, stderr=subprocess.STDOUT))
    wait(f"http://127.0.0.1:{port}/api/status")


def get(port, path):
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=180) as r:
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
                 "cardTier", "cardPinned", "tagsPending"}
SKIP = set(ART_KEYS)


def strip(v):
    if isinstance(v, dict):
        return {k: strip(x) for k, x in v.items() if k not in SKIP}
    if isinstance(v, list):
        return [strip(x) for x in v]
    return v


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
    return ((j.get("ratingPending") or 0) + (j.get("artPending") or 0) + len(j.get("pending") or [])) if isinstance(j, dict) else 0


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
    start([PY, "server.py", "--no-browser"], SERVER_DIR, "py", PORT_PY)
    if BIN == "python":      # harness self-check: the Python server against itself
        start([PY, "server.py", "--no-browser"], SERVER_DIR, "rs", PORT_RS)
    else:
        start([str(Path(BIN).resolve())], Q, "rs", PORT_RS)
    time.sleep(1.5)   # the Python server's first "is TMDB reachable" check
    passed = failed = 0
    for path in CASES:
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
        SKIP.clear()
        SKIP.update(ART_KEYS | (HERO_SNAPSHOT if "/hero" in path else set()))
        (rs_st, rs), (py_st, py) = settled(path)
        out = []
        if rs_st != py_st:
            out.append(f"status: rust {rs_st} / python {py_st}")
        diff("", strip(rs), strip(py), out)
        size = len(json.dumps(py)) if py is not None else 0
        if out:
            failed += 1
            print(f"  FAIL {path}  ({len(out)} differences)")
            for line in out[:14]:
                print("       " + line[:400])
        else:
            passed += 1
            print(f"  PASS {path}  (status {py_st}, {size} bytes equal)")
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
