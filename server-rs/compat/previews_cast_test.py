"""Progress-bar previews and casting (Rust only).

Previews: a real 3-minute video gets queued on first ask, made in the background, then answers with sheets; a sheet is a
JPEG of 10x10 pictures 320x180; a tile is raw BGRA 320x180 with transparent rounded corners and a solid middle.
Casting: /api/cast/start hands out a ticket on the home-network address (or says how to turn that on); /cast/<ticket>/
serves the TV only from the home network, with CORS for the Chromecast; a made-up ticket gets nothing; stop ends it.

    NIMBUS_SERVER_BIN=../target/release/nimbus-server python3 previews_cast_test.py
"""
import http.client, json, os, shutil, subprocess, sys, time, urllib.parse
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import harness as H

if not H.BIN:
    print("previews and casting are Rust only: set NIMBUS_SERVER_BIN to the Rust server"); sys.exit(2)
if not shutil.which("ffmpeg"):
    print("needs ffmpeg"); sys.exit(2)
MP, SP = 9981, 8981
PASS = FAIL = 0
def ok(name, cond, extra=""):
    global PASS, FAIL
    if cond: PASS += 1; print("  ok  ", name)
    else: FAIL += 1; print("  FAIL", name, extra)

def req(method, path, body=None, headers=None):
    h = http.client.HTTPConnection("127.0.0.1", SP, timeout=60)
    hd = dict(headers or {})
    data = None
    if method == "POST":
        data = json.dumps(body or {}).encode(); hd["Content-Type"] = "application/json"
    h.request(method, path, body=data, headers=hd)
    r = h.getresponse(); b = r.read(); st = r.status; hdrs = {k.lower(): v for k, v in r.getheaders()}
    h.close()
    return st, b, hdrs

def js(method, path, body=None):
    st, b, _ = req(method, path, body)
    try: return st, json.loads(b or b"null")
    except Exception: return st, {"_raw": b[:200]}

def main():
    lib = H.ENV / "library-previews"
    if lib.exists(): shutil.rmtree(lib)
    film_dir = lib / "movies" / "Preview Film (2020)"
    film_dir.mkdir(parents=True)
    film = film_dir / "Preview Film (2020).mp4"
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=24",
                    "-f", "lavfi", "-i", "sine=frequency=440", "-t", "185", "-c:v", "libx264", "-preset", "ultrafast", "-g", "48",
                    "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", "-y", str(film)], check=True)
    H.start_mock(MP)
    app, env = H.make_app("previews", MP, extra_cfg={"auto_rename": False})
    os.environ["QA_LAN"] = "1"      # listen on the home-network address too, as the Mac app does (casting needs it)
    H.start_server(app, env, SP, library=lib)
    try:
        st, j = js("GET", "/api/library")
        vids = [t.get("videoPath") for t in (j.get("titles") or j.get("library") or []) if t.get("videoPath")] if isinstance(j, dict) else []
        rel = vids[0] if vids else "movies/Preview Film (2020)/Preview Film (2020).mp4"
        q = "v=" + urllib.parse.quote(rel)

        # ---- previews
        st, j = js("GET", "/api/previews?" + q)
        ok("first ask: queued, not ready yet (or already made)", st == 200 and (j.get("pending") or j.get("ready")), (st, j))
        t0 = time.time()
        while not j.get("ready") and time.time() - t0 < 120:
            time.sleep(1.5); st, j = js("GET", "/api/previews?" + q)
        ok("made in the background within 2 minutes", j.get("ready") is True, j)
        if j.get("ready"):
            print("    made in %.1f s: %s" % (time.time() - t0, {k: j[k] for k in ("interval", "count", "cols", "rows", "w", "h")}))
            ok("one picture every 10 s for 185 s", j["count"] == 19 and j["interval"] == 10, j)
            ok("sheets are urls on this server", len(j["sheets"]) == 1 and j["sheets"][0].startswith("/api/previews/sheet?"), j["sheets"])
            st, b, hd = req("GET", j["sheets"][0])
            ok("a sheet is a JPEG", st == 200 and b[:3] == b"\xff\xd8\xff", (st, b[:8]))
            st, b, hd = req("GET", "/api/previews/tile?" + q + "&i=5")
            ok("a tile is 320x180 BGRA", st == 200 and len(b) == 320 * 180 * 4, (st, len(b)))
            if len(b) == 320 * 180 * 4:
                ok("…with rounded corners (transparent)", b[3] == 0 and b[(320 * 180 - 1) * 4 + 3] == 0)
                mid = ((90 * 320) + 160) * 4
                ok("…and a solid middle", b[mid + 3] == 255)
            st, b, _ = req("GET", "/api/previews/sheet?" + q + "&n=7")
            ok("a sheet that doesn't exist: 404", st == 404, st)
        st, j = js("GET", "/api/previews?v=" + urllib.parse.quote("movies/nope.mkv"))
        ok("an unknown video isn't made", st == 200 and not j.get("ready") and not j.get("pending"), j)

        # ---- casting
        st, j = js("POST", "/api/cast/start?" + q)
        if st == 409:
            ok("no home-network listener: says how to turn it on", "home network" in (j.get("error") or ""), j)
        else:
            ok("cast start answers a ticket and a home-network address", st == 200 and j.get("ticket") and "/cast/" in j.get("url", ""), (st, j))
            ok("an H.264/AAC MP4 is cast as the file itself", j.get("contentType") == "video/mp4" and j.get("url", "").endswith("/media.mp4"), j)
            path = "/cast/" + j["url"].split("/cast/", 1)[1]
            st, b, hd = req("GET", path, headers={"Range": "bytes=0-99"})
            ok("the TV gets the file (from this machine)", st in (200, 206) and len(b) >= 100, (st, len(b)))
            ok("…with CORS for the Chromecast player", hd.get("access-control-allow-origin") == "*", hd)
            st, _, _ = req("GET", "/cast/" + "0" * 32 + "/media.mp4")
            ok("a made-up ticket gets nothing", st == 404, st)
            js("POST", "/api/cast/stop", {"ticket": j["ticket"]})
            st, _, _ = req("GET", path)
            ok("after stop the address is gone", st == 404, st)
    finally:
        H.stop_all()
    print("\npreviews/cast: %d passed, %d failed" % (PASS, FAIL))
    sys.exit(1 if FAIL else 0)

main()
