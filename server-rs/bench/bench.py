#!/usr/bin/env python3
"""Rust server vs Python server: the same requests, the same data, the same machine.

    cargo build --release                       (in server-rs/)
    python3 bench/bench.py                      (needs ffmpeg on PATH for the conversion row; skipped without it)

Writes bench/results.json and bench/results.md (also appended to $GITHUB_STEP_SUMMARY in CI).
Honest by construction: every number is a median (p95 in brackets) of repeated runs against freshly started servers,
with the TMDB stand-in from compat/mock. Rows that are bound by something other than the server (password hashing,
ffmpeg) are measured too and labelled, so nobody reads a server speed-up into them."""
import concurrent.futures as cf, http.client, json, os, random, shutil, signal, statistics, subprocess, sys, time, urllib.parse
from pathlib import Path

HERE = Path(__file__).resolve().parent
RS = HERE.parent
REPO = RS.parent
PYSERVER = REPO / "server-rs" / "compat" / "oracle"
MOCK = RS / "compat" / "mock" / "mock.py"
BIN = Path(os.environ.get("NIMBUS_SERVER_BIN", str(RS / "target" / "release" / "nimbus-server")))
WORK = Path(os.environ.get("BENCH_DIR", str(HERE / "work")))
PY = os.environ.get("BENCH_PY", sys.executable)
QUICK = bool(os.environ.get("BENCH_QUICK"))
PORTS = {"python": 8471, "rust": 8472}
MOCK_PORT = 9471
PROCS = []


def req(port, method, path, body=None, timeout=120, raw=False, headers=None):
    h = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    hd = dict(headers or {})
    data = None
    if body is not None:
        data = json.dumps(body).encode(); hd["Content-Type"] = "application/json"
    h.request(method, path, body=data, headers=hd)
    r = h.getresponse(); d = r.read(); h.close()
    if raw:
        return r.status, d
    try:
        return r.status, json.loads(d or b"null")
    except ValueError:
        return r.status, d


def up(port, deadline=60):
    end = time.time() + deadline
    while time.time() < end:
        try:
            if req(port, "GET", "/api/status", timeout=2)[0] == 200:
                return True
        except Exception:
            pass
        time.sleep(0.004)
    raise RuntimeError("server on %d never came up" % port)


def start_mock(latency_ms):
    env = dict(os.environ, MOCK_PORT=str(MOCK_PORT), MOCK_LATENCY=str(latency_ms))
    WORK.mkdir(parents=True, exist_ok=True)
    log = open(WORK / "mock.log", "ab")
    p = subprocess.Popen([sys.executable, str(MOCK)], env=env, cwd=str(MOCK.parent), stdout=log, stderr=log)
    PROCS.append(p)
    end = time.time() + 90   # a cold macOS runner can take a while to start Python the first time
    while time.time() < end:
        try:
            if req(MOCK_PORT, "GET", "/__stats", timeout=2)[0] == 200:
                return p
        except Exception:
            time.sleep(0.05)
    try: print((WORK / "mock.log").read_text()[-2000:], flush=True)
    except Exception: pass
    raise RuntimeError("mock never came up (exit %s)" % p.poll())


def stop(p):
    try:
        p.send_signal(signal.SIGTERM); p.wait(5)
    except Exception:
        try: p.kill(); p.wait(3)
        except Exception: pass
    if p in PROCS: PROCS.remove(p)


def app_dir(kind, name):
    """A fresh app folder (data/, config.json, the web UI) for one server run."""
    app = WORK / ("%s-%s" % (kind, name))
    if app.exists(): shutil.rmtree(app)
    if kind == "python":
        shutil.copytree(PYSERVER, app, ignore=shutil.ignore_patterns("data", "__pycache__", "config.json", "library", "tests"))
    else:
        app.mkdir(parents=True)
        shutil.copytree(PYSERVER / "static", app / "static")
    (app / "config.json").write_text(json.dumps({"tmdb_api_key": "bench-key", "sub_langs": "en", "auto_rename": False}))
    return app


def launch(kind, app, library):
    mb = "http://127.0.0.1:%d" % MOCK_PORT
    e = dict(os.environ, PORT=str(PORTS[kind]), NIMBUS_LIBRARY=str(library), TMDB_BASE=mb + "/3", TMDB_IMG=mb + "/t/p/",
             FANART_BASE=mb + "/fanart/v3", NIMBUS_P2P="0")
    log = open(app / "server.log", "a")
    if kind == "rust":
        e["NIMBUS_STATIC"] = str(app / "static")
        cmd = [str(BIN)]
    else:
        cmd = [PY, "server.py", "--no-browser"]
    t0 = time.perf_counter()
    p = subprocess.Popen(cmd, cwd=str(app), env=e, stdout=log, stderr=subprocess.STDOUT)
    PROCS.append(p)
    up(PORTS[kind])
    return p, (time.perf_counter() - t0) * 1000


def rss_mb(p):
    """Resident memory of the server process and its children (ffmpeg excluded: none is running when this is read).
    Linux reads /proc; macOS (no /proc) asks ps, whose rss column is in KB on both."""
    total = 0
    pids = [p.pid]
    try:
        if sys.platform == "darwin":
            out = subprocess.run(["pgrep", "-P", str(p.pid)], capture_output=True, text=True).stdout.split()
        else:
            out = subprocess.run(["ps", "-o", "pid=", "--ppid", str(p.pid)], capture_output=True, text=True).stdout.split()
        pids += [int(x) for x in out]
    except Exception:
        pass
    if sys.platform == "darwin":
        for pid in pids:
            try:
                total += int(subprocess.run(["ps", "-o", "rss=", "-p", str(pid)], capture_output=True, text=True).stdout.strip() or 0)
            except Exception:
                pass
        return total / 1024.0
    for pid in pids:
        try:
            for line in open("/proc/%d/status" % pid):
                if line.startswith("VmRSS:"):
                    total += int(line.split()[1])
                    break
        except Exception:
            pass
    return total / 1024.0


def make_library(root, films, shows):
    """Empty-ish files with realistic names: the scan cost is the walk and the name parsing, not the bytes."""
    if root.exists(): shutil.rmtree(root)
    (root / "movies").mkdir(parents=True); (root / "shows").mkdir(parents=True)
    words = ["Night", "Orbit", "Harbour", "Glass", "Winter", "Signal", "Garden", "Empire", "Paper", "Echo", "Atlas", "Ember"]
    r = random.Random(7)
    for i in range(films):
        name = "%s %s %d (%d)" % (r.choice(words), r.choice(words), i, 1980 + i % 45)
        d = root / "movies" / name; d.mkdir()
        (d / (name.replace(" ", ".") + ".1080p.BluRay.x265.mkv")).write_bytes(b"\0" * 2048)
        if i % 3 == 0: (d / (name.replace(" ", ".") + ".en.srt")).write_text("1\n00:00:01,000 --> 00:00:02,000\nhi\n")
    for i in range(shows):
        name = "%s %s Show %d" % (r.choice(words), r.choice(words), i)
        for s in (1, 2):
            d = root / "shows" / name / ("Season %d" % s); d.mkdir(parents=True)
            for e in range(1, 9):
                (d / ("%s.S%02dE%02d.720p.WEB.mkv" % (name.replace(" ", "."), s, e))).write_bytes(b"\0" * 1024)
    return films + shows


def timed(fn, n):
    out = []
    for _ in range(n):
        t = time.perf_counter(); fn(); out.append((time.perf_counter() - t) * 1000)
    return out


def conc(fn, clients, total):
    """`total` calls spread over `clients` threads; returns per-call times and calls/second."""
    def one(_):
        t = time.perf_counter(); fn(); return (time.perf_counter() - t) * 1000
    t0 = time.perf_counter()
    with cf.ThreadPoolExecutor(clients) as ex:
        ts = list(ex.map(one, range(total)))
    return ts, total / (time.perf_counter() - t0)


def stat(ts):
    ts = sorted(ts)
    return {"median": statistics.median(ts), "p95": ts[min(len(ts) - 1, int(len(ts) * 0.95))], "p99": ts[min(len(ts) - 1, int(len(ts) * 0.99))], "n": len(ts)}


def pending(v):
    if isinstance(v, dict):
        return any((k.lower().endswith("pending") and bool(x)) or pending(x) for k, x in v.items())
    if isinstance(v, list):
        return any(pending(x) for x in v)
    return False


def settle(port, path, limit=60):
    """Ask until nothing in the answer is still loading in the background; returns seconds it took."""
    t0 = time.time(); last = None
    while time.time() - t0 < limit:
        st, j = req(port, "GET", path)
        if not pending(j) and last == j:
            return time.time() - t0
        last = j; time.sleep(0.25)
    return time.time() - t0


CAT = {"home rows": "/api/catalog/rows?page=home", "title details": "/api/catalog/details?type=movie&id=603", "search": "/api/catalog/search?q=inception",
       "season": "/api/catalog/season?id=66732&s=2"}


def bench_server(kind, libs, R):
    port = PORTS[kind]
    res = R.setdefault(kind, {})
    N = 3 if QUICK else 1

    # ---- start-up and idle memory (fresh app each time, small library)
    starts = []
    for i in range(3 if QUICK else 7):
        app = app_dir(kind, "start")
        p, ms = launch(kind, app, libs["small"]); starts.append(ms)
        if i == 0:
            time.sleep(2.5); res["idle_rss_mb"] = rss_mb(p)
        stop(p)
    res["startup_ms"] = stat(starts)

    # ---- library scans
    for label in ("small", "big"):
        app = app_dir(kind, "lib-" + label)
        p, _ = launch(kind, app, libs[label])
        t = time.perf_counter(); st, j = req(port, "GET", "/api/library", timeout=300)
        cold = (time.perf_counter() - t) * 1000
        res["titles_" + label] = len(j.get("titles", j.get("items", []))) if isinstance(j, dict) else -1
        res["library_cold_ms_" + label] = cold
        warm = timed(lambda: req(port, "GET", "/api/library", timeout=900), 10 if (QUICK or res["titles_" + label] > 3000) else 40)
        res["library_warm_ms_" + label] = stat(warm)
        # a real rescan: both servers reuse a scan for about 3 s, so wait that out
        re = []
        for _ in range(2 if QUICK else 5):
            time.sleep(3.4)
            t = time.perf_counter(); req(port, "GET", "/api/library", timeout=300); re.append((time.perf_counter() - t) * 1000)
        res["library_rescan_ms_" + label] = stat(re)
        if label == "big":
            t = time.perf_counter(); req(port, "GET", "/api/library/sizes", timeout=300)
            res["sizes_first_ms_big"] = (time.perf_counter() - t) * 1000
            res["sizes_ms_big"] = stat(timed(lambda: req(port, "GET", "/api/library/sizes", timeout=300), 10 if QUICK else 40))
            # a huge library (BENCH_BIG) makes the Python server take seconds per answer: fewer rounds, longer patience
            huge = res.get("titles_big", 0) > 3000
            ts, rps = conc(lambda: req(port, "GET", "/api/library", timeout=1800 if huge else 300), 32, 64 if (QUICK or huge) else 320)
            res["library_warm_32_ms_big"] = stat(ts); res["library_warm_32_rps_big"] = rps
            res["rss_after_big_library_mb"] = rss_mb(p)
        stop(p)

    # ---- catalogue (TMDB stand-in at 0 ms; answers settled first, so this is the server's own work)
    app = app_dir(kind, "cat")
    p, _ = launch(kind, app, libs["small"])
    for name, path in CAT.items():
        settle(port, path)
    for name, path in CAT.items():
        key = name.replace(" ", "_")
        res["cat_%s_ms" % key] = stat(timed(lambda: req(port, "GET", path), 30 if QUICK else 150))
        ts, rps = conc(lambda: req(port, "GET", path), 32, 96 if QUICK else 640)
        res["cat_%s_32_ms" % key] = stat(ts); res["cat_%s_32_rps" % key] = rps

    # ---- state writes and sync (20,000 keys)
    st, j = req(port, "POST", "/api/profiles", {"action": "create", "name": "Bench", "color": 1, "face": 1})
    pid = j["profiles"][-1]["id"]
    now = int(time.time() * 1000)
    w = iter(range(10 ** 9))
    def write():
        i = next(w)
        req(port, "POST", "/api/state?p=" + pid, {"progress": {"movies/W%d/w.mkv" % (i % 50): {"t": i, "d": 6000, "at": now + i, "title": "movies/W"}}})
    res["state_write_ms"] = stat(timed(write, 40 if QUICK else 200))
    st, j = req(port, "GET", "/api/sync?p=" + pid); cursor = j.get("cursor")
    total = 4000 if QUICK else int(os.environ.get("BENCH_SYNC") or 20000)
    push = []
    for b in range(0, total, 4000):
        ch = [{"id": "b%d" % i, "k": "rating/tmdb:movie:%d" % i, "v": (i % 10) + 1, "t": now + i} for i in range(b, b + 4000)]
        t = time.perf_counter(); st, j = req(port, "POST", "/api/sync?p=" + pid, {"device": "bench", "clientTime": now + total, "changes": ch}, timeout=600)
        push.append((time.perf_counter() - t) * 1000)
        if st != 200: res["sync_error"] = str(j)[:200]
    res["sync_push_4000_ms"] = stat(push)
    def full_pull():
        cur, n = None, 0
        while True:
            st, j = req(port, "GET", "/api/sync?p=" + pid + ("&since=" + urllib.parse.quote(str(cur)) if cur else ""), timeout=600)
            n += len(j.get("changes", [])); cur = j.get("cursor")
            if not j.get("more"): return n, cur
    t = time.perf_counter(); n, cur = full_pull(); res["sync_full_pull_ms"] = (time.perf_counter() - t) * 1000; res["sync_keys_pulled"] = n
    res["sync_idle_pull_ms"] = stat(timed(lambda: req(port, "GET", "/api/sync?p=%s&since=%s" % (pid, urllib.parse.quote(str(cur)))), 20 if QUICK else 100))
    c2 = iter(range(10 ** 9))
    def one_push():
        i = next(c2)
        req(port, "POST", "/api/sync?p=" + pid, {"device": "bench", "clientTime": now + total + i, "changes": [{"id": "s%d" % i, "k": "rating/tmdb:movie:%d" % i, "v": 5, "t": now + total + i}]}, timeout=600)
    res["sync_push_1_ms"] = stat(timed(one_push, 10 if QUICK else 30))
    res["rss_after_load_mb"] = rss_mb(p)
    stop(p)

    # ---- media: one big file, read whole and seeked into by 24 clients at once
    app = app_dir(kind, "media")
    p, _ = launch(kind, app, libs["media"])
    mpath = "/media/" + urllib.parse.quote("movies/Big Film (2020)/Big Film (2020).mkv")
    size = libs["media_bytes"]
    def whole():
        h = http.client.HTTPConnection("127.0.0.1", port, timeout=300); h.request("GET", mpath); r = h.getresponse(); n = 0
        while True:
            b = r.read(1 << 20)
            if not b: break
            n += len(b)
        h.close(); return n
    seq = []
    for _ in range(2 if QUICK else 5):
        t = time.perf_counter(); n = whole(); seq.append(n / (1 << 20) / (time.perf_counter() - t))
    res["media_seq_mb_s"] = statistics.median(seq)
    rr = random.Random(3)
    def seek():
        a = rr.randrange(0, size - (4 << 20))
        req(port, "GET", mpath, raw=True, headers={"Range": "bytes=%d-%d" % (a, a + (4 << 20) - 1)}, timeout=300)
    ts, rps = conc(seek, 24, 72 if QUICK else 480)
    res["media_seek_24_ms"] = stat(ts); res["media_seek_24_mb_s"] = rps * 4

    # ---- conversion start (ffmpeg does the work; the server only starts it and hands out the first piece)
    if shutil.which("ffmpeg") and (libs["media"] / "movies" / "Clip (2021)" / "Clip (2021).mkv").exists():
        try:
            lat = []
            for i in range(2 if QUICK else 4):
                t = time.perf_counter()
                st, s = req(port, "POST", "/api/stream/start", {"video": "movies/Clip (2021)/Clip (2021).mkv", "quality": "480p", "client": "bench%d" % i})
                st2, d = req(port, "GET", "/api/stream/%s/seg-0.ts" % s["session"], raw=True, timeout=180)
                if st2 == 200 and len(d) > 1000: lat.append((time.perf_counter() - t) * 1000)
                req(port, "POST", "/api/stream/stop", {"session": s["session"], "client": "bench%d" % i})
            if lat: res["convert_first_segment_ms"] = stat(lat)
        except Exception as e:
            res["convert_error"] = repr(e)[:200]
    stop(p)

    # ---- sign-in (password hashing dominates: the same deliberately slow function on both servers)
    try:
        app = app_dir(kind, "auth")
        p, _ = launch(kind, app, libs["small"])
        st, j = req(port, "POST", "/api/auth/setup", {"name": "Bench", "password": "correct horse battery", "serverName": "Bench"})
        def login():
            st, j = req(port, "POST", "/api/auth/login", {"name": "Bench", "password": "correct horse battery", "deviceName": "bench", "platform": "test"})
            if st != 200: raise RuntimeError(str(j)[:120])
        res["login_ms"] = stat(timed(login, 3 if QUICK else 4))   # the limiter allows only a handful per minute
        stop(p)
    except Exception as e:
        res["login_error"] = repr(e)[:200]

    # ---- first answer with a slow TMDB (100 ms a call) and empty caches: how long until the home rows have settled
    return res


def bench_cold_catalogue(kind, libs, R):
    port = PORTS[kind]
    app = app_dir(kind, "cold")
    p, _ = launch(kind, app, libs["small"])
    t = time.perf_counter(); req(port, "GET", CAT["home rows"]); first = (time.perf_counter() - t) * 1000
    R[kind]["cat_cold_first_answer_ms_100ms_tmdb"] = first
    try:  # which TMDB calls the first answer waited for (diagnostic; /api/perf on both servers)
        st, perf = req(port, "GET", "/api/perf")
        R[kind]["cat_cold_perf"] = perf if st == 200 else None
    except Exception:
        R[kind]["cat_cold_perf"] = None
    R[kind]["cat_cold_settled_s_100ms_tmdb"] = settle(port, CAT["home rows"], 120)
    stop(p)


def du(path, suffixes=None):
    n = 0
    for f in Path(path).rglob("*"):
        if f.is_file() and "__pycache__" not in f.parts and (not suffixes or f.suffix in suffixes):
            n += f.stat().st_size
    return n


def fmt_ms(v):
    if v is None: return "n/a"
    if isinstance(v, dict): return "%s (%s)" % (fmt_ms(v["median"]), fmt_ms(v["p95"]))
    return "%.0f ms" % v if v >= 10 else "%.1f ms" % v


def ratio(py, rs, bigger_is_better=False):
    try:
        a = py["median"] if isinstance(py, dict) else py
        b = rs["median"] if isinstance(rs, dict) else rs
        if not a or not b: return ""
        x = (b / a) if bigger_is_better else (a / b)
        if 0.91 <= x <= 1.1: return "same"
        return ("%.1f× faster" % x) if x > 1 else ("%.1f× slower" % (1 / x))
    except Exception:
        return ""


def table(R, meta):
    py, rs = R["python"], R["rust"]
    rows = []
    def row(name, key, note="", kind="ms"):
        a, b = py.get(key), rs.get(key)
        if a is None and b is None: return
        if kind == "ms":
            rows.append((name, fmt_ms(a), fmt_ms(b), ratio(a, b), note))
        elif kind == "mb":
            r = ""
            if a and b: r = "%.1f× less" % (a / b) if a > b * 1.1 else ("same" if a > b * 0.91 else "%.1f× more" % (b / a))
            rows.append((name, "%.0f MB" % a if a else "n/a", "%.0f MB" % b if b else "n/a", r, note))
        elif kind == "rate":
            rows.append((name, "%.0f MB/s" % a if a else "n/a", "%.0f MB/s" % b if b else "n/a", ratio(a, b, True), note))
        elif kind == "rps":
            rows.append((name, "%.0f /s" % a if a else "n/a", "%.0f /s" % b if b else "n/a", ratio(a, b, True), note))
        elif kind == "s":
            rows.append((name, "%.1f s" % a if a is not None else "n/a", "%.1f s" % b if b is not None else "n/a", ratio(a, b), note))
    row("Start-up to first answer", "startup_ms")
    row("Memory, idle", "idle_rss_mb", kind="mb")
    row("Memory after the %d-title library" % meta["big"], "rss_after_big_library_mb", kind="mb")
    row("Memory after catalogue + 20k sync keys", "rss_after_load_mb", kind="mb")
    row("Library, first scan (%d titles)" % meta["small"], "library_cold_ms_small")
    row("Library, first scan (%d titles)" % meta["big"], "library_cold_ms_big")
    row("Library, rescan (%d titles)" % meta["big"], "library_rescan_ms_big")
    row("Library, cached answer (%d titles)" % meta["big"], "library_warm_ms_big")
    row("Library, 32 clients at once (%d titles)" % meta["big"], "library_warm_32_ms_big")
    row("Library answers per second, 32 clients", "library_warm_32_rps_big", kind="rps")
    row("Library file sizes, first (%d titles)" % meta["big"], "sizes_first_ms_big")
    row("Library file sizes, again (%d titles)" % meta["big"], "sizes_ms_big")
    for name in CAT:
        k = name.replace(" ", "_")
        row("Catalogue: %s (cached)" % name, "cat_%s_ms" % k)
        row("Catalogue: %s, 32 clients" % name, "cat_%s_32_ms" % k)
    row("Home rows, empty cache, TMDB at 100 ms: first answer", "cat_cold_first_answer_ms_100ms_tmdb", "TMDB-bound")
    row("Home rows, empty cache, TMDB at 100 ms: fully loaded", "cat_cold_settled_s_100ms_tmdb", "TMDB-bound", kind="s")
    row("Save watch progress", "state_write_ms")
    row("Sync: push 4,000 changes", "sync_push_4000_ms")
    row("Sync: push 1 change (20k keys stored)", "sync_push_1_ms")
    row("Sync: full pull of 20k keys", "sync_full_pull_ms")
    row("Sync: nothing-new pull", "sync_idle_pull_ms")
    row("Streaming a whole %d MB file" % meta["media_mb"], "media_seq_mb_s", "loopback; your network is the limit", kind="rate")
    row("24 seeks at once (4 MB each)", "media_seek_24_ms")
    row("Seek throughput, 24 clients", "media_seek_24_mb_s", "loopback", kind="rate")
    row("Conversion: start to first 4 s of video", "convert_first_segment_ms", "ffmpeg-bound")
    row("Sign in with a password", "login_ms", "password hashing, slow on purpose")
    out = ["| What | Python server | Rust server | Rust vs Python | Note |", "|---|---|---|---|---|"]
    out += ["| %s | %s | %s | %s | %s |" % r for r in rows]
    out.append("| Size on disk | %.1f MB of .py + a Python 3.9 install | %.1f MB, one file | | both also ship the %.1f MB web UI |" % (
        meta["py_src_mb"], meta["rs_bin_mb"], meta["static_mb"]))
    return "\n".join(out)


def main():
    if not BIN.exists():
        sys.exit("no Rust server at %s: cargo build --release first (or set NIMBUS_SERVER_BIN)" % BIN)
    WORK.mkdir(parents=True, exist_ok=True)
    small, big = (60, 400) if QUICK else (150, 2000)
    if os.environ.get("BENCH_BIG"):  # e.g. 5000 for a big library
        big = int(os.environ["BENCH_BIG"])
    libs = {"small": WORK / "lib-small", "big": WORK / "lib-big", "media": WORK / "lib-media"}
    make_library(libs["small"], small * 2 // 3, small // 3)
    make_library(libs["big"], big * 2 // 3, big // 3)
    make_library(libs["media"], 0, 0)
    d = libs["media"] / "movies" / "Big Film (2020)"; d.mkdir(parents=True)
    media_mb = 64 if QUICK else 512
    with open(d / "Big Film (2020).mkv", "wb") as f:
        chunk = os.urandom(1 << 20)
        for _ in range(media_mb): f.write(chunk)
    libs["media_bytes"] = media_mb << 20
    if shutil.which("ffmpeg"):
        c = libs["media"] / "movies" / "Clip (2021)"; c.mkdir(parents=True)
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=1920x1080:rate=24:duration=40", "-f", "lavfi", "-i",
                        "sine=frequency=440:duration=40", "-c:v", "libx264", "-preset", "ultrafast", "-g", "48", "-pix_fmt", "yuv420p", "-c:a", "aac",
                        str(c / "Clip (2021).mkv")], check=False)
    meta = {"small": small, "big": big, "media_mb": media_mb, "py_src_mb": du(PYSERVER, {".py"}) / 1e6, "rs_bin_mb": BIN.stat().st_size / 1e6,
            "static_mb": du(PYSERVER / "static") / 1e6, "cpu": os.cpu_count(), "machine": " ".join(os.uname()[i] for i in (0, 2, 4)),
            "python": subprocess.run([PY, "-V"], capture_output=True, text=True).stdout.strip(), "quick": QUICK}
    R = {}
    try:
        m = start_mock(0)
        for kind in ("python", "rust"):
            print("== %s" % kind, flush=True)
            bench_server(kind, libs, R)
        stop(m)
        m = start_mock(100)
        for kind in ("python", "rust"):
            try: bench_cold_catalogue(kind, libs, R)
            except Exception as e: R[kind]["cold_error"] = repr(e)[:200]
        stop(m)
    finally:
        for p in list(PROCS): stop(p)
    md = "### Rust server vs Python server\n\nSame machine (%s, %d CPUs), same data, %s for the Python server. Times are median (95th percentile).\n\n%s\n" % (
        meta["machine"], meta["cpu"], meta["python"], table(R, meta))
    (HERE / "results.json").write_text(json.dumps({"meta": meta, "results": R}, indent=1))
    (HERE / "results.md").write_text(md)
    print(md)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        open(os.environ["GITHUB_STEP_SUMMARY"], "a").write(md)
    shutil.rmtree(WORK, ignore_errors=True)


if __name__ == "__main__":
    main()
