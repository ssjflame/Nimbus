#!/usr/bin/env python3
"""Memory only: the two RSS rows of bench.py, quickly, for one or both servers.

    NIMBUS_SERVER_BIN=target/release/nimbus-server python3 bench/mem.py [rust|python|both]

Same data and requests as bench.py (2,000-title library hit by 32 clients; catalogue + 20,000 sync keys)."""
import sys, time, urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bench as B  # noqa: E402

B.WORK = Path(__import__("os").environ.get("BENCH_DIR", str(B.HERE / "work-mem")))
B.PORTS = {"python": 8571, "rust": 8572}
B.MOCK_PORT = 9571


def run(kind, libs, out):
    port = B.PORTS[kind]
    app = B.app_dir(kind, "mem-lib")
    p, _ = B.launch(kind, app, libs["big"])
    B.req(port, "GET", "/api/library", timeout=300)
    B.conc(lambda: B.req(port, "GET", "/api/library", timeout=300), 32, 320)
    out["lib_now"] = B.rss_mb(p)
    time.sleep(1.0)
    out["lib_1s"] = B.rss_mb(p)
    B.stop(p)

    app = B.app_dir(kind, "mem-sync")
    p, _ = B.launch(kind, app, libs["small"])
    for path in B.CAT.values():
        B.settle(port, path)
    st, j = B.req(port, "POST", "/api/profiles", {"action": "create", "name": "Bench", "color": 1, "face": 1})
    pid = j["profiles"][-1]["id"]
    now = int(time.time() * 1000)
    total = int(__import__("os").environ.get("BENCH_SYNC") or 20000)
    for b in range(0, total, 4000):
        ch = [{"id": "b%d" % i, "k": "rating/tmdb:movie:%d" % i, "v": (i % 10) + 1, "t": now + i} for i in range(b, b + 4000)]
        B.req(port, "POST", "/api/sync?p=" + pid, {"device": "bench", "clientTime": now + total, "changes": ch}, timeout=600)
    cur = None
    while True:
        st, j = B.req(port, "GET", "/api/sync?p=" + pid + ("&since=" + urllib.parse.quote(str(cur)) if cur else ""), timeout=600)
        cur = j.get("cursor")
        if not j.get("more"):
            break
    out["sync_now"] = B.rss_mb(p)
    time.sleep(1.0)
    out["sync_1s"] = B.rss_mb(p)
    B.stop(p)


def main():
    which = sys.argv[1] if len(sys.argv) > 1 else "rust"
    kinds = ["rust", "python"] if which == "both" else [which]
    B.WORK.mkdir(parents=True, exist_ok=True)
    B.start_mock(0)
    libs = {"small": B.WORK / "lib-small", "big": B.WORK / "lib-big"}
    B.make_library(libs["small"], 100, 50)
    B.make_library(libs["big"], 1333, 666)
    try:
        for k in kinds:
            r = {}
            run(k, libs, r)
            print("%-6s library: %6.0f MB (%6.0f MB 1 s later)   catalogue+20k sync: %6.0f MB (%6.0f MB 1 s later)"
                  % (k, r["lib_now"], r["lib_1s"], r["sync_now"], r["sync_1s"]), flush=True)
    finally:
        for p in list(B.PROCS):
            B.stop(p)


if __name__ == "__main__":
    main()
