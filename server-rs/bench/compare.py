#!/usr/bin/env python3
"""Rust server vs the Python server it replaces: one machine, same data, same requests, alternating order.

    python3 server-rs/bench/compare.py api        server-side numbers at several library sizes
    python3 server-rs/bench/compare.py e2e        what the app feels like: a real headless Chromium against each server
    python3 server-rs/bench/compare.py report A.json B.json ...   -> one markdown report from the JSON of earlier runs

Servers compared (each started fresh for every round, never two at once):
    python   the Python server from CMP_PY_DIR (CI: a checkout of the last Python-default release) with ITS web UI
    pymain   the Python server of this checkout (same web UI as Rust; shows what is the server and what is the UI)
    rust     NIMBUS_SERVER_BIN (default server-rs/target/release/nimbus-server) with this checkout's web UI

env:  CMP_PY_DIR      baseline Python server/ folder (default: this checkout's server/)
      CMP_PY_LABEL    its name in tables (default "Python")
      CMP_CONFIGS     comma list of python,pymain,rust (default: python,rust and pymain when CMP_PY_DIR is another folder)
      CMP_SIZES       library sizes (default 500,2000,10000)
      CMP_ROUNDS      rounds per size (default 5; order alternates each round so drift cancels)
      CMP_TMDB_MS     latency of the TMDB stand-in for the e2e part (default 50)
      CMP_OUT         folder for results (default server-rs/bench/compare-out)
      CMP_TAG         name of this run in the JSON (e.g. linux-api)
      BENCH_PY        python used to RUN the Python server (default: the one running this script)
Needs psutil; the e2e part needs playwright + chromium; ffmpeg adds the play / convert rows.
Every number is honest by construction: medians and 95th percentiles over repeated rounds, rows where Rust is slower are
printed like the others, and a measurement that failed is "n/a", never a guess."""
import asyncio, concurrent.futures as cf, http.client, json, os, platform, random, shutil, statistics, subprocess, sys, threading, time, urllib.parse
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import bench as B   # noqa: E402  (mock, synthetic library, request helper)

try:
    import psutil
except ImportError:   # pragma: no cover
    psutil = None

REPO = B.REPO
MAIN_PY = REPO / "server"
PY_DIR = Path(os.environ.get("CMP_PY_DIR") or MAIN_PY).resolve()
PY_LABEL = os.environ.get("CMP_PY_LABEL", "Python")
OUT = Path(os.environ.get("CMP_OUT", str(HERE / "compare-out")))
WORK = Path(os.environ.get("BENCH_DIR", str(HERE / "work-compare")))
SIZES = [int(x) for x in os.environ.get("CMP_SIZES", "500,2000,10000").split(",") if x.strip()]
ROUNDS = int(os.environ.get("CMP_ROUNDS", "5"))
TMDB_MS = int(os.environ.get("CMP_TMDB_MS", "50"))
TAG = os.environ.get("CMP_TAG", "%s-run" % platform.system().lower())
PORTS = {"python": 8481, "pymain": 8482, "rust": 8483}
B.MOCK_PORT = 9481
B.WORK = WORK
LABELS = {"python": PY_LABEL, "pymain": "Python (main)", "rust": "Rust"}


def configs():
    want = [c for c in os.environ.get("CMP_CONFIGS", "").split(",") if c.strip()]
    if not want:
        want = ["python"] + (["pymain"] if PY_DIR != MAIN_PY.resolve() else []) + ["rust"]
    if "rust" in want and not B.BIN.exists():
        print("!! no Rust server at %s: leaving it out" % B.BIN, flush=True)
        want.remove("rust")
    return want


# ---------------------------------------------------------------- servers

def app_dir(cfg, name):
    app = WORK / ("%s-%s" % (cfg, name))
    if app.exists(): shutil.rmtree(app)
    if cfg == "rust":
        app.mkdir(parents=True)
        shutil.copytree(MAIN_PY / "static", app / "static")
    else:
        src = PY_DIR if cfg == "python" else MAIN_PY
        shutil.copytree(src, app, ignore=shutil.ignore_patterns("data", "__pycache__", "config.json", "library", "tests"))
    (app / "config.json").write_text(json.dumps({"tmdb_api_key": "bench-key", "sub_langs": "en", "auto_rename": False}))
    return app


def launch(cfg, app, library):
    mb = "http://127.0.0.1:%d" % B.MOCK_PORT
    e = dict(os.environ, PORT=str(PORTS[cfg]), NIMBUS_LIBRARY=str(library), TMDB_BASE=mb + "/3", TMDB_IMG=mb + "/t/p/",
             FANART_BASE=mb + "/fanart/v3", NIMBUS_P2P="0")
    log = open(app / "server.log", "a")
    if cfg == "rust":
        e["NIMBUS_STATIC"] = str(app / "static")
        cmd = [str(B.BIN)]
    else:
        cmd = [B.PY, "server.py", "--no-browser"]
    t0 = time.perf_counter()
    p = subprocess.Popen(cmd, cwd=str(app), env=e, stdout=log, stderr=subprocess.STDOUT)
    B.PROCS.append(p)
    B.up(PORTS[cfg], 120)
    return p, (time.perf_counter() - t0) * 1000


def _procs(p, kids):
    if not psutil: return []
    try:
        me = psutil.Process(p.pid)
        return [me] + (me.children(recursive=True) if kids else [])
    except Exception:
        return []


def rss_mb(p):
    """Resident memory of the server and its helpers (portable: Linux and macOS)."""
    n = 0
    for q in _procs(p, True):
        try: n += q.memory_info().rss
        except Exception: pass
    return n / 1048576.0 if n else None


def cpu_s(p, kids=False):
    """CPU seconds the server has used so far (user + system); kids=True adds ffmpeg and other helpers still alive."""
    n = 0.0
    for q in _procs(p, kids):
        try:
            c = q.cpu_times(); n += c.user + c.system
        except Exception: pass
    return n


class Sampler(threading.Thread):
    """Peak memory while something runs."""
    def __init__(self, p):
        super().__init__(daemon=True); self.p = p; self.peak = 0.0; self.on = True
    def run(self):
        while self.on:
            v = rss_mb(self.p)
            if v and v > self.peak: self.peak = v
            time.sleep(0.2)
    def stop(self):
        self.on = False; return self.peak or None


def req(cfg, method, path, body=None, timeout=300, raw=False, headers=None):
    return B.req(PORTS[cfg], method, path, body, timeout, raw, headers)


def budget(fn, n, seconds, least=3):
    """Up to n timed calls, stopping early once `seconds` have gone (but never before `least` calls)."""
    out = []; t0 = time.perf_counter()
    for i in range(n):
        t = time.perf_counter(); fn(); out.append((time.perf_counter() - t) * 1000)
        if i + 1 >= least and time.perf_counter() - t0 > seconds: break
    return out


def conc_budget(fn, clients, seconds):
    """`clients` threads calling fn for about `seconds`; per-call ms and calls a second."""
    stop_at = time.perf_counter() + seconds
    def worker(_):
        ts = []
        while True:
            t = time.perf_counter(); fn(); ts.append((time.perf_counter() - t) * 1000)
            if time.perf_counter() >= stop_at: return ts
    t0 = time.perf_counter()
    with cf.ThreadPoolExecutor(clients) as ex:
        ts = [x for part in ex.map(worker, range(clients)) for x in part]
    return ts, len(ts) / (time.perf_counter() - t0)


def settle(cfg, path, limit):
    """Seconds until an answer has stopped changing (nothing loading in the background); `limit` when it never did."""
    t0 = time.time(); last = None
    while time.time() - t0 < limit:
        st, j = req(cfg, "GET", path)
        if not B.pending(j) and last == j: return time.time() - t0
        last = j; time.sleep(0.25)
    return float(limit)


def settle_lib(cfg, limit):
    """Wait until the library answer lists the same number of titles twice in a row (the scan is done).
    Comparing whole answers, as settle() does, never settles on the Rust server (its answer carries a changing field),
    which in the first full run cost every Rust round the whole limit and its "evening" row ~120 extra library answers."""
    t0 = time.time(); last = -1
    while time.time() - t0 < limit:
        st, j = req(cfg, "GET", "/api/library", timeout=900)
        n = len(titles_of(j))
        if n and n == last: return time.time() - t0
        last = n; time.sleep(0.25)
    return float(limit)


def titles_of(j):
    if isinstance(j, dict):
        return j.get("titles") or j.get("items") or []
    return j or []


def start_mock(latency_ms):
    """The TMDB stand-in (compat/mock). Its output is kept, and shown if it does not come up (macOS runners can be slow)."""
    WORK.mkdir(parents=True, exist_ok=True)
    log = open(WORK / "mock.log", "ab")
    env = dict(os.environ, MOCK_PORT=str(B.MOCK_PORT), MOCK_LATENCY=str(latency_ms))
    t0 = time.time()
    p = subprocess.Popen([sys.executable, str(B.MOCK)], env=env, cwd=str(B.MOCK.parent), stdout=log, stderr=subprocess.STDOUT)
    B.PROCS.append(p)
    while time.time() - t0 < 120:
        try:
            if B.req(B.MOCK_PORT, "GET", "/__stats", timeout=3)[0] == 200:
                print("   TMDB stand-in up after %.1f s" % (time.time() - t0), flush=True)
                return p
        except Exception:
            pass
        if p.poll() is not None: break
        time.sleep(0.1)
    try: print("mock log:\n" + (WORK / "mock.log").read_text(errors="replace")[-3000:], flush=True)
    except Exception: pass
    raise RuntimeError("the TMDB stand-in never came up (exit code %s)" % p.poll())


def mock_latency(ms):
    try: B.req(B.MOCK_PORT, "GET", "/__latency?ms=%d" % ms, timeout=5)
    except Exception: pass


class Res:
    """samples[cfg][key] -> list of numbers (every round appends)."""
    def __init__(self): self.d = {}
    def add(self, cfg, key, v):
        if v is None: return
        self.d.setdefault(cfg, {}).setdefault(key, []).extend(v if isinstance(v, list) else [v])
    def note(self, cfg, key, v):
        self.d.setdefault(cfg, {})[key] = v


def guard(R, cfg, what, fn):
    try:
        return fn()
    except Exception as e:   # a failed row is reported as n/a, the rest of the run still counts
        R.d.setdefault(cfg, {}).setdefault("errors", []).append("%s: %r" % (what, e))
        print("   !! %s %s: %r" % (cfg, what, e), flush=True)
        return None


# ---------------------------------------------------------------- libraries

def make_lib(n, media=True):
    root = WORK / ("lib-%d" % n)
    if (root / ".done").exists(): return root
    B.make_library(root, n * 2 // 3, n // 3)
    if media:
        d = root / "movies" / "Big Film (2020)"; d.mkdir(parents=True)
        with open(d / "Big Film (2020).mkv", "wb") as f:
            chunk = os.urandom(1 << 20)
            for _ in range(128): f.write(chunk)
        make_clips(root)
    (root / ".done").write_text("1")
    return root


CLIPS = {"direct": ("Direct Play Film (2011)", ".mp4"), "remux": ("Remux Me Film (2013)", ".mkv"), "convert": ("Convert Me Film (2012)", ".mkv")}


def make_clips(root):
    """Three real 60 s 1080p films: H.264 MP4 (plays as it is), H.264 MKV (repackaged), 10-bit HEVC MKV (converted)."""
    if not shutil.which("ffmpeg"): return
    cache = WORK / "clips"; cache.mkdir(parents=True, exist_ok=True)
    src = ["-f", "lavfi", "-i", "testsrc2=size=1920x1080:rate=24:duration=60", "-f", "lavfi", "-i", "sine=f=440:duration=60"]
    enc = {"direct": ["-c:v", "libx264", "-preset", "ultrafast", "-g", "48", "-pix_fmt", "yuv420p", "-c:a", "aac", "-movflags", "+faststart"],
           "remux": ["-c:v", "libx264", "-preset", "ultrafast", "-g", "48", "-pix_fmt", "yuv420p", "-c:a", "aac"],
           "convert": ["-c:v", "libx265", "-preset", "ultrafast", "-x265-params", "log-level=error", "-pix_fmt", "yuv420p10le", "-c:a", "aac"]}
    for k, (name, ext) in CLIPS.items():
        c = cache / (k + ext)
        if not c.exists():
            subprocess.run(["ffmpeg", "-v", "error", "-y", *src, *enc[k], str(c)], check=False)
        if c.exists() and c.stat().st_size > 10000:
            d = root / "movies" / name; d.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(c, d / (name + ext))


def clip_rel(k):
    name, ext = CLIPS[k]
    return "movies/%s/%s%s" % (name, name, ext)


# ---------------------------------------------------------------- the server-side part

def api_size_round(cfg, lib, size, R, rnd):
    """Everything that depends on how big the library is."""
    K = lambda k: "%s@%d" % (k, size)
    app = app_dir(cfg, "size")
    p, ms = launch(cfg, app, lib)
    try:
        R.add(cfg, K("startup_ms"), ms)
        sm = Sampler(p); sm.start()
        t = time.perf_counter(); st, j = req(cfg, "GET", "/api/library", timeout=900)
        R.add(cfg, K("scan_first_ms"), (time.perf_counter() - t) * 1000)
        n0 = len(titles_of(j)); R.note(cfg, K("titles"), n0)
        settle_lib(cfg, 60)
        R.add(cfg, K("rss_after_library_mb"), rss_mb(p))
        R.add(cfg, K("library_cached_ms"), budget(lambda: req(cfg, "GET", "/api/library", timeout=900), 20, 12))
        def wire():   # what a browser on this computer downloads for the library (it always offers gzip)
            st, d = req(cfg, "GET", "/api/library", raw=True, headers={"Accept-Encoding": "gzip"}, timeout=900)
            R.add(cfg, K("library_wire_kb"), len(d) / 1024.0)
        guard(R, cfg, "wire size", wire)
        # a film added on disk: how long until the library answer shows it (both servers reuse a scan for a few seconds)
        def new_title():
            time.sleep(3.6)
            st, jj = req(cfg, "GET", "/api/library", timeout=900); before = len(titles_of(jj))
            time.sleep(3.6)
            d = lib / "movies" / ("Zz New Arrival %d %s (2024)" % (rnd, cfg)); d.mkdir(parents=True, exist_ok=True)
            f = d / (d.name.replace(" ", ".") + ".1080p.mkv"); f.write_bytes(b"\0" * 2048)
            t0 = time.perf_counter(); seen = None; first = None
            try:
                while time.perf_counter() - t0 < 30:
                    t1 = time.perf_counter(); st, jj = req(cfg, "GET", "/api/library", timeout=900)
                    if first is None: first = (time.perf_counter() - t1) * 1000
                    if len(titles_of(jj)) > before:
                        seen = (time.perf_counter() - t0) * 1000; break
                    time.sleep(0.05)
            finally:
                shutil.rmtree(d, ignore_errors=True)
            R.add(cfg, K("rescan_call_ms"), first); R.add(cfg, K("new_title_visible_ms"), seen if seen is not None else 30000.0)
        guard(R, cfg, "rescan", new_title)
        # catalogue with this library behind it
        def cat():
            for path in B.CAT.values(): settle(cfg, path, 12)   # rows keep filling in art for minutes on a cold cache: measured while that goes on
            R.add(cfg, K("home_rows_ms"), budget(lambda: req(cfg, "GET", B.CAT["home rows"]), 30, 8))
            R.add(cfg, K("details_ms"), budget(lambda: req(cfg, "GET", B.CAT["title details"]), 30, 6))
        guard(R, cfg, "catalogue", cat)
        def typing():
            word = "interstellar"
            for i in range(1, len(word) + 1):
                t1 = time.perf_counter(); req(cfg, "GET", "/api/catalog/search?q=" + word[:i])
                R.add(cfg, K("search_keystroke_ms"), (time.perf_counter() - t1) * 1000)
        guard(R, cfg, "search", typing)
        def paging():
            st, rows = req(cfg, "GET", B.CAT["home rows"])
            rows = rows.get("rows") if isinstance(rows, dict) else rows
            key = next((r.get("key") for r in rows or [] if r.get("key") and len(r.get("items") or []) >= 10), None) or (rows or [{}])[0].get("key")
            if not key: raise RuntimeError("no row key")
            for label in ("grid_10_pages_first_ms", "grid_10_pages_again_ms"):
                t1 = time.perf_counter()
                for pg in range(1, 11):
                    st, _ = req(cfg, "GET", "/api/catalog/row?key=%s&page=%d" % (urllib.parse.quote(key), pg), timeout=60)
                    if st != 200: raise RuntimeError("page %d -> %s" % (pg, st))
                R.add(cfg, K(label), (time.perf_counter() - t1) * 1000)
        guard(R, cfg, "paging", paging)
        # viewers: each call is one of the things a person browsing and watching makes the server do
        mpath = "/media/" + urllib.parse.quote("movies/Big Film (2020)/Big Film (2020).mkv")
        rr = random.Random(rnd)
        ops = [lambda: req(cfg, "GET", "/api/library", timeout=900), lambda: req(cfg, "GET", B.CAT["home rows"]),
               lambda: req(cfg, "GET", B.CAT["title details"]),
               lambda: req(cfg, "GET", mpath, raw=True, headers={"Range": "bytes=%d-%d" % ((lambda a: (a, a + (1 << 20) - 1))(rr.randrange(0, 120 << 20)))})]
        cnt = iter(range(10 ** 9))
        lock = threading.Lock()
        def one():
            with lock: i = next(cnt)
            ops[i % len(ops)]()
        def viewers():
            for c in (1, 8, 32):
                c0 = cpu_s(p); t1 = time.perf_counter()
                ts, rps = conc_budget(one, c, 8)
                R.add(cfg, K("viewers%d_ms" % c), ts); R.add(cfg, K("viewers%d_rps" % c), rps)
                R.add(cfg, K("viewers%d_cpu_pct" % c), 100 * (cpu_s(p) - c0) / (time.perf_counter() - t1))
        guard(R, cfg, "viewers", viewers)
        R.add(cfg, K("rss_peak_mb"), sm.stop())
        R.add(cfg, K("rss_after_load_mb"), rss_mb(p))
        def idle():
            time.sleep(5); c0 = cpu_s(p); t1 = time.perf_counter(); time.sleep(10)
            R.add(cfg, K("idle_cpu_pct"), 100 * (cpu_s(p) - c0) / (time.perf_counter() - t1))
        guard(R, cfg, "idle", idle)
    finally:
        B.stop(p)


def api_fixed_round(cfg, lib, R, rnd):
    """Things that do not depend on the library size (run on the smallest library)."""
    # ---- start-up with nothing to scan, idle memory
    app = app_dir(cfg, "fixed")
    p, ms = launch(cfg, app, lib)
    try:
        time.sleep(2.0); R.add(cfg, "idle_rss_mb", rss_mb(p))
        c0 = cpu_s(p); t1 = time.perf_counter(); time.sleep(8)      # nobody has asked for anything yet: truly idle
        R.add(cfg, "idle_fresh_cpu_pct", 100 * (cpu_s(p) - c0) / (time.perf_counter() - t1))
        st, j = req(cfg, "GET", "/api/library", timeout=600); settle_lib(cfg, 30)
        # ---- sync
        def sync():
            st, j = req(cfg, "POST", "/api/profiles", {"action": "create", "name": "Bench", "color": 1, "face": 1})
            pid = j["profiles"][-1]["id"]
            now = int(time.time() * 1000)
            w = iter(range(10 ** 9))
            def write():
                i = next(w)
                req(cfg, "POST", "/api/state?p=" + pid, {"progress": {"movies/W%d/w.mkv" % (i % 50): {"t": i, "d": 6000, "at": now + i, "title": "movies/W"}}})
            R.add(cfg, "state_write_ms", budget(write, 60, 6))
            total = 20000
            for b in range(0, total, 4000):
                ch = [{"id": "b%d" % i, "k": "rating/tmdb:movie:%d" % i, "v": (i % 10) + 1, "t": now + i} for i in range(b, b + 4000)]
                t = time.perf_counter(); st, jj = req(cfg, "POST", "/api/sync?p=" + pid, {"device": "bench", "clientTime": now + total, "changes": ch}, timeout=600)
                if st != 200: raise RuntimeError("sync push %s" % st)
                R.add(cfg, "sync_push_4000_ms", (time.perf_counter() - t) * 1000)
            def full_pull():
                cur, n = None, 0
                while True:
                    st, jj = req(cfg, "GET", "/api/sync?p=" + pid + ("&since=" + urllib.parse.quote(str(cur)) if cur else ""), timeout=600)
                    n += len(jj.get("changes", [])); cur = jj.get("cursor")
                    if not jj.get("more"): return n, cur
            t = time.perf_counter(); n, cur = full_pull(); R.add(cfg, "sync_full_pull_20k_ms", (time.perf_counter() - t) * 1000)
            R.add(cfg, "sync_idle_pull_ms", budget(lambda: req(cfg, "GET", "/api/sync?p=%s&since=%s" % (pid, urllib.parse.quote(str(cur)))), 60, 5))
            c2 = iter(range(10 ** 9))
            def one_push():
                i = next(c2)
                req(cfg, "POST", "/api/sync?p=" + pid, {"device": "bench", "clientTime": now + total + i,
                                                        "changes": [{"id": "s%d" % i, "k": "rating/tmdb:movie:%d" % i, "v": 5, "t": now + total + i}]}, timeout=600)
            R.add(cfg, "sync_push_1_ms", budget(one_push, 20, 8))
            R.add(cfg, "rss_after_20k_sync_mb", rss_mb(p))
        guard(R, cfg, "sync", sync)
        # ---- media: whole file, one seek at a time, 24 seeks at once
        mpath = "/media/" + urllib.parse.quote("movies/Big Film (2020)/Big Film (2020).mkv")
        size = 128 << 20
        def media():
            def whole():
                h = http.client.HTTPConnection("127.0.0.1", PORTS[cfg], timeout=300); h.request("GET", mpath); r = h.getresponse(); n = 0
                while True:
                    b = r.read(1 << 20)
                    if not b: break
                    n += len(b)
                h.close(); return n
            for _ in range(3):
                t = time.perf_counter(); n = whole(); R.add(cfg, "media_whole_mb_s", n / (1 << 20) / (time.perf_counter() - t))
            rr = random.Random(3 + rnd)
            def seek1():
                a = rr.randrange(0, size - (1 << 20))
                st, d = req(cfg, "GET", mpath, raw=True, headers={"Range": "bytes=%d-%d" % (a, a + 65535)})
                if st != 206 or len(d) != 65536: raise RuntimeError("range -> %s %d" % (st, len(d)))
            R.add(cfg, "seek_direct_ms", budget(seek1, 60, 5))
            def seek4():
                a = rr.randrange(0, size - (4 << 20))
                req(cfg, "GET", mpath, raw=True, headers={"Range": "bytes=%d-%d" % (a, a + (4 << 20) - 1)})
            ts, rps = conc_budget(seek4, 24, 6)
            R.add(cfg, "seek_24_at_once_ms", ts); R.add(cfg, "seek_24_mb_s", rps * 4)
        guard(R, cfg, "media", media)
        # ---- pressing Play, seen from the server: the plan, then the first bytes / the first converted piece
        if shutil.which("ffmpeg") and (lib / clip_rel("direct")).exists():
            def play():
                caps = urllib.parse.quote(json.dumps({"h264": True}))
                for k in ("direct", "remux", "convert"):
                    v = urllib.parse.quote(clip_rel(k))
                    st, plan = req(cfg, "GET", "/api/play?v=%s&caps=%s" % (v, caps))      # first call probes the file
                    if st != 200: raise RuntimeError("play %s -> %s" % (k, st))
                    R.note(cfg, "play_mode_" + k, plan.get("mode"))
                    R.add(cfg, "play_plan_%s_ms" % k, budget(lambda: req(cfg, "GET", "/api/play?v=%s&caps=%s" % (v, caps)), 15, 3))
                st, d = req(cfg, "GET", "/media/" + urllib.parse.quote(clip_rel("direct")), raw=True, headers={"Range": "bytes=0-262143"})
                def conv(start, key):
                    for i in range(2):
                        cl = "cmp%d%d%s" % (rnd, i, key)
                        t = time.perf_counter()
                        body = {"video": clip_rel("convert"), "quality": "480p", "client": cl}
                        if start: body["start"] = start
                        st, s = req(cfg, "POST", "/api/stream/start", body)
                        if st != 200 or not isinstance(s, dict) or not s.get("session"): raise RuntimeError("stream/start -> %s %s" % (st, str(s)[:80]))
                        ok = False
                        for seg in ("seg-0.ts", "seg-00000.ts"):
                            st2, d2 = req(cfg, "GET", "/api/stream/%s/%s" % (s["session"], seg), raw=True, timeout=180)
                            if st2 == 200 and len(d2) > 1000: ok = True; break
                        if ok: R.add(cfg, key, (time.perf_counter() - t) * 1000)
                        req(cfg, "POST", "/api/stream/stop", {"session": s["session"], "client": cl})
                conv(0, "convert_first_piece_ms")
                conv(30, "convert_seek_first_piece_ms")
            guard(R, cfg, "play", play)
    finally:
        B.stop(p)
    # ---- sign-in (password hashing: slow on purpose, the same function on both)
    def login():
        app = app_dir(cfg, "auth")
        p2, _ = launch(cfg, app, lib)
        try:
            req(cfg, "POST", "/api/auth/setup", {"name": "Bench", "password": "correct horse battery", "serverName": "Bench"})
            def one():
                st, j = req(cfg, "POST", "/api/auth/login", {"name": "Bench", "password": "correct horse battery", "deviceName": "bench", "platform": "test"})
                if st != 200: raise RuntimeError(str(j)[:120])
            R.add(cfg, "login_ms", B.timed(one, 3))
        finally:
            B.stop(p2)
    guard(R, cfg, "login", login)
    # ---- the very first Home on empty caches with a TMDB that takes 100 ms a call
    def cold():
        mock_latency(100)
        app = app_dir(cfg, "cold")
        p3, _ = launch(cfg, app, lib)
        try:
            t = time.perf_counter(); req(cfg, "GET", B.CAT["home rows"]); R.add(cfg, "home_cold_first_answer_ms", (time.perf_counter() - t) * 1000)
        finally:
            B.stop(p3); mock_latency(0)
    guard(R, cfg, "cold home", cold)
    # ---- a fixed evening: CPU seconds the server burns for it (a stand-in for energy)
    def session():
        app = app_dir(cfg, "session")
        p4, _ = launch(cfg, app, lib)
        try:
            t0 = time.perf_counter()
            req(cfg, "GET", "/api/library", timeout=600); settle_lib(cfg, 30)
            for i in range(6): req(cfg, "GET", B.CAT["home rows"]); time.sleep(0.5)
            for i in range(20): req(cfg, "GET", "/api/catalog/details?type=movie&id=%d" % (600 + i))
            for i in range(1, 10): req(cfg, "GET", "/api/catalog/search?q=" + "inception"[:i])
            for i in range(10): req(cfg, "GET", "/api/library", timeout=600); req(cfg, "GET", B.CAT["home rows"])
            st, j = req(cfg, "POST", "/api/profiles", {"action": "create", "name": "Bench", "color": 1, "face": 1})
            pid = j["profiles"][-1]["id"]; now = int(time.time() * 1000)
            mpath = "/media/" + urllib.parse.quote("movies/Big Film (2020)/Big Film (2020).mkv")
            for i in range(32):   # watch 128 MB in 4 MB pieces, saving the position as a player does
                req(cfg, "GET", mpath, raw=True, headers={"Range": "bytes=%d-%d" % (i << 22, ((i + 1) << 22) - 1)})
                req(cfg, "POST", "/api/state?p=" + pid, {"progress": {"movies/Big Film (2020)/Big Film (2020).mkv": {"t": i * 10, "d": 6000, "at": now + i, "title": "movies/Big Film (2020)"}}})
                req(cfg, "GET", "/api/sync?p=" + pid)
            active = time.perf_counter() - t0
            R.add(cfg, "session_active_s", active)
            R.add(cfg, "session_cpu_s", cpu_s(p4))
            c0 = cpu_s(p4); time.sleep(20)
            R.add(cfg, "session_idle20_cpu_s", cpu_s(p4) - c0)
        finally:
            B.stop(p4)
    guard(R, cfg, "session", session)


def order(cfgs, rnd):
    return cfgs if rnd % 2 == 0 else list(reversed(cfgs))


def run_api():
    cfgs = configs(); R = Res()
    libs = {n: make_lib(n) for n in SIZES}
    start_mock(0)
    try:
        for rnd in range(ROUNDS):
            for cfg in order(cfgs, rnd):
                print("== round %d  %s  fixed" % (rnd + 1, cfg), flush=True)
                guard(R, cfg, "fixed round", lambda: api_fixed_round(cfg, libs[SIZES[0]], R, rnd))
            for n in SIZES:
                for cfg in order(cfgs, rnd):
                    # the same-UI Python server only at the middle size: it answers "is it the server or the UI", not "how does it scale"
                    if cfg == "pymain" and n != SIZES[min(1, len(SIZES) - 1)]: continue
                    print("== round %d  %s  %d titles" % (rnd + 1, cfg, n), flush=True)
                    guard(R, cfg, "size round %d" % n, lambda: api_size_round(cfg, libs[n], n, R, rnd))
            save(R, "api", partial=True)
    finally:
        for p in list(B.PROCS): B.stop(p)
    return save(R, "api")


# ---------------------------------------------------------------- what the app feels like (headless Chromium)

HOME_WAIT_S = 30   # how long a Home may take before the row is reported as n/a (the first full run used e2e.py's ~8 s)


async def home_load(E, pg, base, st, reload=False):
    """e2e.home_load with a longer patience: seconds to the first real row card and the first card picture."""
    t0 = time.perf_counter(); marks = {}
    if reload: await pg.reload()
    else: await pg.goto(base + "/#/")
    while time.perf_counter() - t0 < HOME_WAIT_S:
        s = await pg.evaluate(E.PROBE)
        now = time.perf_counter() - t0
        if s["row"] and "row" not in marks: marks["row"] = now
        if s["img"] and "img" not in marks: marks["img"] = now
        if len(marks) == 2: break
        await pg.wait_for_timeout(20)
    await pg.wait_for_timeout(800)
    return {"row": marks.get("row"), "img": marks.get("img"), "n": st["n"], "kb": st["bytes"] / 1024}


async def browser_round(cfg, port, ids, R, size):
    import e2e as E
    from playwright.async_api import async_playwright
    K = lambda k: "%s@%d" % (k, size)
    pid = E.profile(port)
    base = "http://127.0.0.1:%d" % port
    async with async_playwright() as pw:
        b = await pw.chromium.launch(args=["--autoplay-policy=no-user-gesture-required"])
        ctx = await b.new_context(viewport={"width": 1440, "height": 900})
        await ctx.add_init_script(E.INIT % pid)
        pg = await ctx.new_page()
        st = await E.watch_net(ctx, pg)
        async def home(label, reload=False):
            st["n"] = 0; st["bytes"] = 0
            v = await home_load(E, pg, base, st, reload=reload)
            for k in ("row", "img"):
                R.add(cfg, K("home_%s_%s_ms" % (label, k)), None if v[k] is None else v[k] * 1000)
            R.add(cfg, K("home_%s_requests" % label), v["n"]); R.add(cfg, K("home_%s_kb" % label), v["kb"])
        await home("cold")                       # first ever visit: empty browser, server that has only scanned
        await pg.goto("about:blank"); await home("warm")   # open the app again
        await home("reload", reload=True)        # press reload
        await pg.wait_for_timeout(300)
        try:
            t = await E.tap(pg, "[...document.querySelectorAll('.track .card:not(.sk)')].find(e=>{const r=e.getBoundingClientRect();return r.width&&r.top>=0&&r.top<innerHeight-60&&r.left>=0&&r.left<innerWidth-60}).click()",
                            "document.querySelector('#modalWrap.open .md-title')")
            R.add(cfg, K("title_open_ms"), None if t is None else t * 1000)
            await pg.keyboard.press("Escape"); await pg.wait_for_timeout(400)
            t = await E.tap(pg, "(document.querySelector('.links a[data-route=movies]')||{click(){location.hash='#/movies'}}).click()",
                            "location.hash.startsWith('#/movies') && document.querySelector('#app .card:not(.sk)')")
            R.add(cfg, K("movies_page_ms"), None if t is None else t * 1000)
        except Exception as e:
            R.d.setdefault(cfg, {}).setdefault("errors", []).append("taps: %r" % e)
        for k, tid in ids.items():               # Play -> the picture is moving; then a seek to 0:30 -> moving again
            if not tid: continue
            try:
                await pg.goto(base + "/#/"); await pg.wait_for_timeout(400)
                await pg.evaluate("id=>{location.hash='#/watch/'+encodeURIComponent(id)}", tid)
                t = await E.video_moving(pg, 90)
                R.add(cfg, K("play_%s_ms" % k), None if t is None else t * 1000)
                if t is not None:
                    s = await pg.evaluate("""()=>new Promise(res=>{const v=[...document.querySelectorAll('video')].find(v=>!v.paused);if(!v)return res(null);
                        const t0=performance.now();v.currentTime=30;const tick=()=>{if(v.currentTime>30.15&&!v.paused&&v.readyState>=3)return res(performance.now()-t0);
                        if(performance.now()-t0>60000)return res(null);setTimeout(tick,20)};tick()})""")
                    R.add(cfg, K("seek_%s_ms" % k), s)
            except Exception as e:
                R.d.setdefault(cfg, {}).setdefault("errors", []).append("play %s: %r" % (k, e))
        await ctx.close(); await b.close()


def run_e2e():
    import e2e as E
    cfgs = configs(); R = Res()
    libs = {n: make_lib(n, media=False) for n in SIZES}
    for lib in libs.values(): make_clips(lib)
    start_mock(TMDB_MS)
    try:
        for rnd in range(ROUNDS):
            for n in SIZES:
                for cfg in order(cfgs, rnd):
                    if cfg == "pymain" and n != SIZES[min(1, len(SIZES) - 1)]: continue
                    print("== round %d  %s  %d titles" % (rnd + 1, cfg, n), flush=True)
                    def one():
                        app = app_dir(cfg, "e2e")
                        p, _ = launch(cfg, app, libs[n])
                        try:
                            B.req(PORTS[cfg], "GET", "/api/library", timeout=900); settle_lib(cfg, 120)
                            ids = {}
                            for k, (name, _) in CLIPS.items():
                                try: ids[k] = E.title_id(PORTS[cfg], name[:-7])
                                except Exception: ids[k] = None
                            asyncio.run(browser_round(cfg, PORTS[cfg], ids, R, n))
                        finally:
                            B.stop(p)
                    guard(R, cfg, "e2e round %d" % n, one)
            save(R, "e2e", partial=True)
    finally:
        for p in list(B.PROCS): B.stop(p)
    return save(R, "e2e")


# ---------------------------------------------------------------- results

def stat(v):
    v = sorted(x for x in v if x is not None)
    if not v: return None
    return {"p50": statistics.median(v), "p95": v[min(len(v) - 1, int(len(v) * 0.95))], "n": len(v)}


def du(path, suffixes=None):
    n = 0
    for f in Path(path).rglob("*"):
        if f.is_file() and "__pycache__" not in f.parts and (not suffixes or f.suffix in suffixes): n += f.stat().st_size
    return n


def meta(part):
    def out(*cmd):
        try: return subprocess.run(list(cmd), capture_output=True, text=True, timeout=20).stdout.strip()
        except Exception: return ""
    m = {"tag": TAG, "part": part, "os": platform.system(), "machine": platform.platform(), "arch": platform.machine(), "cpus": os.cpu_count(),
         "ram_gb": round(psutil.virtual_memory().total / 2 ** 30, 1) if psutil else None, "rounds": ROUNDS, "sizes": SIZES, "tmdb_ms": TMDB_MS,
         "server_python": out(B.PY, "-V"), "py_label": PY_LABEL, "sha": os.environ.get("GITHUB_SHA") or out("git", "-C", str(REPO), "rev-parse", "HEAD"),
         "py_ref": os.environ.get("CMP_PY_REF", ""), "ffmpeg": bool(shutil.which("ffmpeg")), "when": time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime()),
         "py_src_mb": du(PY_DIR, {".py"}) / 1e6, "static_mb": du(MAIN_PY / "static") / 1e6,
         "rust_bin_mb": B.BIN.stat().st_size / 1e6 if B.BIN.exists() else None}
    try:   # Python's http.server looks its own name up when it starts; on some machines that lookup is slow and lands in Python's start-up
        import socket
        t = time.perf_counter(); socket.getfqdn("127.0.0.1"); m["getfqdn_ms"] = (time.perf_counter() - t) * 1000
    except Exception: pass
    try:   # the Python a server needs when nothing is bundled: the size of that install
        base = out(B.PY, "-c", "import sys;print(sys.base_prefix)")
        if base and Path(base).exists() and base not in ("/usr", "/"): m["python_install_mb"] = du(base) / 1e6
    except Exception: pass
    return m


def save(R, part, partial=False):
    OUT.mkdir(parents=True, exist_ok=True)
    res = {}
    for cfg, d in R.d.items():
        res[cfg] = {k: (stat(v) if isinstance(v, list) and k != "errors" else v) for k, v in d.items()}
    doc = {"meta": meta(part), "results": res}
    (OUT / ("%s%s.json" % (TAG, ".partial" if partial else ""))).write_text(json.dumps(doc))
    if partial: return doc
    md = "## %s (%s, %d CPUs)\n\n%s\n" % (TAG, doc["meta"]["machine"], doc["meta"]["cpus"] or 0, tables(doc))
    (OUT / (TAG + ".md")).write_text(md)
    print(md, flush=True)
    s = json.dumps(doc, separators=(",", ":"))
    print("===CMP-JSON-BEGIN %s===" % TAG)
    for i in range(0, len(s), 2000): print("CMPJ:" + s[i:i + 2000])
    print("===CMP-JSON-END===", flush=True)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        open(os.environ["GITHUB_STEP_SUMMARY"], "a").write(md)
    shutil.rmtree(WORK, ignore_errors=True)
    return doc


# rows: (name, key, unit, lower_is_better, note)
SIZE_ROWS = [
    ("Start-up to first answer", "startup_ms", "ms", True, ""),
    ("First library scan", "scan_first_ms", "ms", True, ""),
    ("Library answer (cached)", "library_cached_ms", "ms", True, ""),
    ("Library answer: size sent to a browser on this computer", "library_wire_kb", "KB", True, "Python gzips it; Rust only compresses for other devices"),
    ("Library answer after a few idle seconds", "rescan_call_ms", "ms", True, ""),
    ("New film on disk → visible in the library", "new_title_visible_ms", "ms", True, "polled every 50 ms; stops counting at 30 s"),
    ("Home rows (cached)", "home_rows_ms", "ms", True, ""),
    ("Title details (cached)", "details_ms", "ms", True, ""),
    ("Search as you type, per keystroke", "search_keystroke_ms", "ms", True, "new query each key"),
    ("Grid: 10 pages, first time", "grid_10_pages_first_ms", "ms", True, ""),
    ("Grid: 10 pages, again", "grid_10_pages_again_ms", "ms", True, ""),
    ("1 viewer: time per request", "viewers1_ms", "ms", True, "library / rows / details / 1 MB of video in turn"),
    ("8 viewers: time per request", "viewers8_ms", "ms", True, ""),
    ("32 viewers: time per request", "viewers32_ms", "ms", True, ""),
    ("32 viewers: requests a second", "viewers32_rps", "/s", False, ""),
    ("32 viewers: CPU used", "viewers32_cpu_pct", "%cpu", True, "100% = one core"),
    ("CPU in the 10 s after the load stops", "idle_cpu_pct", "%cpu", True, "background work (art, tags) still running"),
    ("Memory after the scan", "rss_after_library_mb", "MB", True, ""),
    ("Memory, peak under 32 viewers", "rss_peak_mb", "MB", True, ""),
    ("Memory after the load", "rss_after_load_mb", "MB", True, ""),
]
FIXED_ROWS = [
    ("Memory, idle after start", "idle_rss_mb", "MB", True, ""),
    ("CPU while idle (just started, nobody connected)", "idle_fresh_cpu_pct", "%cpu", True, "100% = one core"),
    ("Memory with 20,000 sync keys", "rss_after_20k_sync_mb", "MB", True, ""),
    ("Very first Home, empty caches, TMDB at 100 ms: first answer", "home_cold_first_answer_ms", "ms", True, "TMDB-bound"),
    ("Save watch progress", "state_write_ms", "ms", True, ""),
    ("Sync: push 4,000 changes", "sync_push_4000_ms", "ms", True, ""),
    ("Sync: push 1 change", "sync_push_1_ms", "ms", True, "20k keys stored"),
    ("Sync: pull all 20,000 keys", "sync_full_pull_20k_ms", "ms", True, ""),
    ("Sync: nothing-new pull", "sync_idle_pull_ms", "ms", True, ""),
    ("Play plan, plays as it is (H.264 MP4)", "play_plan_direct_ms", "ms", True, ""),
    ("Play plan, repackaged (H.264 MKV)", "play_plan_remux_ms", "ms", True, ""),
    ("Play plan, converted (10-bit HEVC)", "play_plan_convert_ms", "ms", True, ""),
    ("Convert: start → first piece of video", "convert_first_piece_ms", "ms", True, "ffmpeg-bound"),
    ("Convert: seek to 0:30 → first piece", "convert_seek_first_piece_ms", "ms", True, "ffmpeg-bound"),
    ("Seek in a file (64 KB at a random place)", "seek_direct_ms", "ms", True, ""),
    ("24 seeks at once (4 MB each)", "seek_24_at_once_ms", "ms", True, ""),
    ("Seek throughput, 24 clients", "seek_24_mb_s", "MB/s", False, "loopback"),
    ("Streaming a whole 128 MB file", "media_whole_mb_s", "MB/s", False, "loopback; your network is the limit"),
    ("Sign in with a password", "login_ms", "ms", True, "password hashing, slow on purpose"),
    ("A fixed evening: CPU seconds", "session_cpu_s", "cpu-s", True, "scan, browse, search, watch 128 MB"),
    ("…then 20 s idle: CPU seconds", "session_idle20_cpu_s", "cpu-s", True, ""),
]
E2E_ROWS = [
    ("First ever open → first row on screen", "home_cold_row_ms", "ms", True, ""),
    ("First ever open → first poster", "home_cold_img_ms", "ms", True, ""),
    ("First ever open: data downloaded", "home_cold_kb", "KB", True, "counted until 0.8 s after the first poster: a slow server has not sent everything by then; Rust does not compress for a browser on the same computer"),
    ("First ever open: requests", "home_cold_requests", "n", True, ""),
    ("Open again → first row", "home_warm_row_ms", "ms", True, ""),
    ("Open again → first poster", "home_warm_img_ms", "ms", True, ""),
    ("Open again: data downloaded", "home_warm_kb", "KB", True, "as above"),
    ("Reload → first row", "home_reload_row_ms", "ms", True, ""),
    ("Reload → first poster", "home_reload_img_ms", "ms", True, ""),
    ("Reload: data downloaded", "home_reload_kb", "KB", True, "as above"),
    ("Click a card → title window", "title_open_ms", "ms", True, ""),
    ("Movies link → first card", "movies_page_ms", "ms", True, ""),
    ("Play → picture moving, plays as it is", "play_direct_ms", "ms", True, ""),
    ("Play → picture moving, repackaged", "play_remux_ms", "ms", True, ""),
    ("Play → picture moving, converted", "play_convert_ms", "ms", True, "ffmpeg-bound"),
    ("Seek to 0:30, plays as it is", "seek_direct_ms", "ms", True, ""),
    ("Seek to 0:30, repackaged", "seek_remux_ms", "ms", True, ""),
    ("Seek to 0:30, converted", "seek_convert_ms", "ms", True, "ffmpeg-bound"),
]


def fmt(s, unit):
    if s is None: return "n/a"
    def one(v):
        if unit == "ms": return ("%.0f ms" % v) if v >= 10 else ("%.1f ms" % v) if v >= 1 else ("%.2f ms" % v)
        if unit == "s": return "%.1f s" % v
        if unit == "cpu-s": return "%.2f" % v
        if unit == "MB": return "%.0f MB" % v
        if unit == "KB": return "%.0f KB" % v
        if unit == "%cpu": return "%.1f%%" % v
        if unit == "n": return "%.0f" % v
        return "%.0f %s" % (v, unit)
    if not isinstance(s, dict): return one(s)
    if unit in ("MB", "KB", "n", "cpu-s", "s") or s["n"] < 3: return one(s["p50"])
    return "%s (%s)" % (one(s["p50"]), one(s["p95"]))


def verdict(a, b, lower):
    """Rust against a baseline, in words."""
    try:
        x, y = a["p50"], b["p50"]
        if x is None or y is None: return ""
        if x <= 0 or y <= 0: return "same" if abs(x - y) < 1e-9 else ""
        r = (x / y) if lower else (y / x)
        if 0.91 <= r <= 1.1: return "same"
        word = ("faster", "slower") if lower else ("more", "less")
        return "%.1f× %s" % ((r, word[0]) if r > 1 else (1 / r, word[1]))
    except Exception:
        return ""


def one_table(doc, rows, size=None):
    res = doc["results"]; cfgs = [c for c in ("python", "pymain", "rust") if c in res]
    if size is not None: cfgs = [c for c in cfgs if any(k.endswith("@%d" % size) for k in res[c])]
    lab = dict(LABELS, python=doc["meta"].get("py_label") or "Python")
    head = "| What | " + " | ".join(lab[c] for c in cfgs) + " | Rust vs %s | Note |" % lab["python"]
    out = [head, "|---|" + "---|" * (len(cfgs) + 2)]
    for name, key, unit, lower, note in rows:
        k = key if size is None else "%s@%d" % (key, size)
        vals = [res[c].get(k) for c in cfgs]
        if all(v is None for v in vals): continue
        v = verdict(res.get("python", {}).get(k), res.get("rust", {}).get(k), lower) if "rust" in res and "python" in res else ""
        if unit in ("MB", "KB", "%cpu", "cpu-s") and v: v = v.replace("faster", "less").replace("slower", "more")
        out.append("| %s | %s | %s | %s |" % (name, " | ".join(fmt(x, unit) for x in vals), v, note))
    return "\n".join(out)


def tables(doc):
    m = doc["meta"]; parts = []
    if m["part"] == "api":
        parts.append("**Does not depend on the library size** (%d-title library)\n\n%s" % (m["sizes"][0], one_table(doc, FIXED_ROWS)))
        for n in m["sizes"]:
            parts.append("**%s titles**\n\n%s" % ("{:,}".format(n), one_table(doc, SIZE_ROWS, n)))
    else:
        for n in m["sizes"]:
            parts.append("**Browser, %s titles** (TMDB stand-in at %d ms a call)\n\n%s" % ("{:,}".format(n), m["tmdb_ms"], one_table(doc, E2E_ROWS, n)))
    errs = {c: d.get("errors") for c, d in doc["results"].items() if d.get("errors")}
    if errs:
        parts.append("Rows that failed (shown as n/a or missing above):\n\n" + "\n".join("- %s: %s" % (c, "; ".join(sorted(set(e))[:8])) for c, e in errs.items()))
    return "\n\n".join(parts) + "\n\nTimes are the median, with the 95th percentile in brackets, over %d rounds (order alternated each round)." % m["rounds"]


def report(files):
    docs = [json.loads(Path(f).read_text()) for f in files]
    out = []
    for d in sorted(docs, key=lambda d: (d["meta"]["os"] != "Darwin", d["meta"]["part"] != "e2e")):
        m = d["meta"]
        osname = {"Darwin": "macOS (Apple Silicon)" if m.get("arch") == "arm64" else "macOS", "Linux": "Linux"}.get(m["os"], m["os"])
        out.append("### %s — %s\n\n%s, %s CPUs, %s GB RAM · %s runs the Python server · measured %s at `%s`%s\n\n%s\n" % (
            osname, "what the app feels like (headless Chromium)" if m["part"] == "e2e" else "the server by itself", m["machine"], m["cpus"], m.get("ram_gb"),
            m.get("server_python") or "Python", m["when"], (m.get("sha") or "")[:7], (" (Python server from `%s`)" % m["py_ref"]) if m.get("py_ref") else "", tables(d)))
    print("\n".join(out))


def main():
    part = sys.argv[1] if len(sys.argv) > 1 else "api"
    if part == "report": return report(sys.argv[2:])
    if not psutil: sys.exit("pip install psutil first")
    WORK.mkdir(parents=True, exist_ok=True)
    (run_e2e if part == "e2e" else run_api)()


if __name__ == "__main__":
    main()
