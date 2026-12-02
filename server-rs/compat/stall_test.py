"""A TMDB that misbehaves must never hang the catalogue: 200 row pages are asked for, 16 at a time, while the fake
TMDB stalls past the timeout, answers 500, or hangs up without a word on most pages. Every request must come back
(with titles or an error) inside a bound, and once TMDB is healthy again fresh pages must answer quickly: a leaked
"call in progress" slot or a waiter nobody wakes would show up exactly there. Run against each server on its own.

    NIMBUS_SERVER_BIN=../target/release/nimbus-server python3 stall_test.py
    STALL_PY_ONLY=1 python3 stall_test.py"""
import json, os, random, shutil, socket, subprocess, sys, threading, time, urllib.request, urllib.error, urllib.parse
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
Q = Path(__file__).resolve().parent
W = Q / "env" / "stall"
SRV = Path(os.environ.get("NIMBUS_SERVER_DIR", str(Q.parent.parent / "server")))
BIN = os.environ.get("NIMBUS_SERVER_BIN", "")
PY = os.environ.get("QA_PY", sys.executable)
PY_ONLY = bool(os.environ.get("STALL_PY_ONLY"))
if not BIN and not PY_ONLY:
    print("set NIMBUS_SERVER_BIN to the Rust server"); sys.exit(2)
BOUND, AFTER = 60.0, 10.0      # s: any request during the storm; a fresh page once TMDB is healthy
HEALTHY = threading.Event()
def port():
    k = socket.socket(); k.bind(("127.0.0.1", 0)); p = k.getsockname()[1]; k.close(); return p

class Tmdb(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    def log_message(self, *a): pass
    def send(self, obj, code=200):
        b = json.dumps(obj).encode()
        self.send_response(code); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_GET(self):
        u = urllib.parse.urlparse(self.path); q = dict(urllib.parse.parse_qsl(u.query)); p = u.path[2:] if u.path.startswith("/3") else u.path
        if "/genre/" in p:
            return self.send({"genres": [{"id": 28, "name": "Action"}, {"id": 35, "name": "Comedy"}, {"id": 18, "name": "Drama"}]})
        listing = p.startswith("/discover/") or p in ("/movie/popular", "/tv/top_rated", "/movie/top_rated", "/tv/popular") or p.startswith("/trending/")
        if not listing:      # details, ratings, artwork lookups for single titles: nothing to say
            return self.send({"status_code": 34, "status_message": "not found"}, 404)
        page = int(q.get("page", 1) or 1)
        how = 0 if HEALTHY.is_set() else page % 5
        if how == 1:
            time.sleep(12)                       # longer than either server waits
        elif how == 2:
            return self.send({"status_code": 11, "status_message": "internal error"}, 500)
        elif how == 3:
            self.close_connection = True         # hang up without an answer
            try: self.connection.shutdown(socket.SHUT_RDWR)
            except OSError: pass
            return
        tv = "/tv" in p
        res = [{"id": page * 100 + i, ("name" if tv else "title"): "T %d-%d" % (page, i), ("first_air_date" if tv else "release_date"): "2020-01-01",
                "poster_path": "/p.jpg", "backdrop_path": "/b.jpg", "overview": "x", "vote_average": 7.1, "vote_count": 900, "genre_ids": [28], "popularity": 9.0,
                "media_type": "tv" if tv else "movie", "original_language": "en"} for i in range(20)]
        try: self.send({"page": page, "results": res, "total_pages": 500, "total_results": 10000})
        except OSError: pass

def run(name):
    d = W / name
    (d / "library" / "movies").mkdir(parents=True); (d / "library" / "shows").mkdir(parents=True); (d / "data").mkdir(parents=True)
    (d / "config.json").write_text(json.dumps({"tmdb_api_key": "qa-key"}))
    tp = port(); fake = ThreadingHTTPServer(("127.0.0.1", tp), Tmdb); fake.daemon_threads = True
    threading.Thread(target=fake.serve_forever, daemon=True).start()
    HEALTHY.clear()
    p = port(); mb = "http://127.0.0.1:%d" % tp
    env = dict(os.environ, PORT=str(p), NIMBUS_LIBRARY=str(d / "library"), NIMBUS_DATA_DIR=str(d / "data"), NIMBUS_CONFIG=str(d / "config.json"),
               NIMBUS_STATIC=str(SRV / "static"), NIMBUS_P2P="0", NIMBUS_NO_WARM="1", TZ="UTC", TMDB_BASE=mb + "/3", TMDB_IMG=mb + "/t/p/", FANART_BASE=mb + "/fanart/v3")
    cmd = [str(Path(BIN).resolve())] if name == "rs" else [PY, str(SRV / "server.py"), "--no-browser"]
    proc = subprocess.Popen(cmd, cwd=str(d), env=env, stdout=open(d / "server.log", "w"), stderr=subprocess.STDOUT)
    ok = bad = 0
    def check(label, cond, extra=""):
        nonlocal ok, bad
        if cond: ok += 1; print("  PASS", name, label)
        else: bad += 1; print("  FAIL", name, label, extra)
    def get(path, timeout):
        t0 = time.time()
        try:
            with urllib.request.urlopen("http://127.0.0.1:%d%s" % (p, path), timeout=timeout) as r:
                return r.status, json.loads(r.read() or b"null"), time.time() - t0
        except urllib.error.HTTPError as e:
            e.read(); return e.code, None, time.time() - t0
        except Exception as e:
            return -1, repr(e)[:80], time.time() - t0
    try:
        for _ in range(150):
            if get("/api/status", 2)[0] == 200: break
            time.sleep(0.2)
        rnd = random.Random(7)
        keys = ["genre-movie-28", "genre-movie-35", "genre-tv-18", "popular-movie", "top-tv"]
        paths = ["/api/catalog/row?key=%s&page=%d" % (rnd.choice(keys), rnd.randint(1, 40)) for _ in range(200)]
        t0 = time.time()
        with ThreadPoolExecutor(16) as ex:
            got = list(ex.map(lambda q_: get(q_, BOUND + 15), paths))
        took = time.time() - t0
        late = [(q_, round(g[2], 1), g[0]) for q_, g in zip(paths, got) if g[0] == -1 or g[2] > BOUND]
        n200 = sum(1 for g in got if g[0] == 200)
        check("200 row pages against a stalling TMDB: every one answered inside %d s (%d with titles, slowest %.1f s, %.0f s in all)" % (BOUND, n200, max(g[2] for g in got), took), not late, late[:6])
        check("the healthy pages did load", n200 >= 40, n200)
        HEALTHY.set(); time.sleep(1.0)
        fresh = [get("/api/catalog/row?key=popular-movie&page=%d" % n, AFTER + 20) for n in range(100, 110)]
        slow = [(n + 100, g[0], round(g[2], 1)) for n, g in enumerate(fresh) if g[0] != 200 or g[2] > AFTER or not (g[1] or {}).get("results")]
        check("TMDB healthy again: ten fresh pages in a row, each inside %d s (slowest %.2f s)" % (AFTER, max(g[2] for g in fresh)), not slow, slow)
        with ThreadPoolExecutor(8) as ex:
            burst = list(ex.map(lambda n: get("/api/catalog/row?key=genre-tv-18&page=%d" % n, AFTER + 20), range(200, 216)))
        check("...and sixteen more, eight at a time", all(g[0] == 200 and g[2] <= AFTER for g in burst), [(g[0], round(g[2], 1)) for g in burst if g[0] != 200 or g[2] > AFTER][:6])
        if name == "rs":
            st, j, _ = get("/api/diag/inflight", 5)
            old = [r for r in (j or {}).get("requests", []) if r.get("ms", 0) > 30000] if st == 200 else None
            check("nothing is left running (GET /api/diag/inflight)", st == 200 and not old, (st, old))
        log = (d / "server.log").read_text(errors="replace")
        check("no crash in the server log", "panicked" not in log and "Traceback" not in log, log[-500:])
    finally:
        proc.terminate(); fake.shutdown()
    return ok, bad

if W.exists(): shutil.rmtree(W)
tot_ok = tot_bad = 0
for name in (("py",) if PY_ONLY else ("py", "rs")):
    a, b = run(name); tot_ok += a; tot_bad += b
print("%d passed, %d failed" % (tot_ok, tot_bad)); sys.exit(1 if tot_bad else 0)
