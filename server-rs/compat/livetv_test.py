"""Live TV (Rust only; livetv.rs) against a real test stream.

A 60-second MPEG-TS (interlaced MPEG-2 + MP2, like broadcast TV) and an H.264 one are served over HTTP from this
machine; an M3U lists both; an XMLTV guide has a programme on now and one next. Checks: adding the list (and a bad
one), channels with now / next from the guide, watching both channels (fragmented MP4: converted for the MPEG-2 one,
passed through for the H.264 one), recording into the library, every-episode rules, owner-only changes.

    NIMBUS_SERVER_BIN=../target/release/nimbus-server python3 livetv_test.py
"""
import http.client, http.server, json, os, shutil, socketserver, subprocess, sys, threading, time, urllib.parse
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import harness as H

if not H.BIN:
    print("Live TV is Rust only: set NIMBUS_SERVER_BIN to the Rust server"); sys.exit(2)
if not shutil.which("ffmpeg"):
    print("needs ffmpeg"); sys.exit(2)
MP, SP, TP = 9983, 8983, 9984
PASS = FAIL = 0
def ok(name, cond, extra=""):
    global PASS, FAIL
    if cond: PASS += 1; print("  ok  ", name)
    else: FAIL += 1; print("  FAIL", name, extra)

def req(method, path, body=None, token=None, read=None, timeout=60):
    h = http.client.HTTPConnection("127.0.0.1", SP, timeout=timeout)
    hd = {}
    data = None
    if method == "POST":
        data = json.dumps(body or {}).encode(); hd["Content-Type"] = "application/json"
    if token: hd["Authorization"] = "Bearer " + token
    h.request(method, path, body=data, headers=hd)
    r = h.getresponse(); st = r.status; hdrs = {k.lower(): v for k, v in r.getheaders()}
    b = r.read(read) if read else r.read()
    h.close()
    return st, b, hdrs

def js(method, path, body=None, token=None):
    st, b, _ = req(method, path, body, token)
    try: return st, json.loads(b or b"null")
    except Exception: return st, {"_raw": b[:200]}

def xt(t):
    return time.strftime("%Y%m%d%H%M%S +0000", time.gmtime(t))

def main():
    work = (H.ENV / "livetv-src").resolve()   # absolute (the server runs elsewhere); not "livetv": make_app clears that one
    if work.exists(): shutil.rmtree(work)
    (work / "www").mkdir(parents=True)
    lib = work / "library"; lib.mkdir()
    ff = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y"]
    subprocess.run(ff + ["-f", "lavfi", "-i", "testsrc2=size=720x576:rate=25", "-f", "lavfi", "-i", "sine=frequency=300", "-t", "60",
                         "-vf", "tinterlace=mode=interleave_top,fieldorder=tff", "-flags", "+ildct+ilme", "-c:v", "mpeg2video", "-b:v", "4M",
                         "-c:a", "mp2", "-f", "mpegts", str(work / "www" / "bcast.ts")], check=True)
    subprocess.run(ff + ["-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=25", "-f", "lavfi", "-i", "sine=frequency=500", "-t", "60",
                         "-c:v", "libx264", "-preset", "ultrafast", "-g", "50", "-pix_fmt", "yuv420p", "-c:a", "aac", "-f", "mpegts",
                         str(work / "www" / "web.ts")], check=True)
    www = str(work / "www")
    class Q(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *a, **k): super().__init__(*a, directory=www, **k)
        def log_message(self, *a): pass
    srv = socketserver.ThreadingTCPServer(("127.0.0.1", TP), Q); srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    m3u = work / "channels.m3u"
    m3u.write_text("#EXTM3U\n"
                   f'#EXTINF:-1 tvg-id="one.test" group-title="Test",Test One\nhttp://127.0.0.1:{TP}/bcast.ts\n'
                   f'#EXTINF:-1 tvg-id="two.test" group-title="Test",Test Two\nhttp://127.0.0.1:{TP}/web.ts\n')
    t = time.time()
    guide = work / "guide.xml"
    guide.write_text(f'''<?xml version="1.0"?><tv>
<channel id="one.test"><display-name>Test One</display-name></channel>
<programme start="{xt(t - 600)}" stop="{xt(t + 1200)}" channel="one.test"><title>Morning News</title><desc>The news &amp; weather.</desc></programme>
<programme start="{xt(t + 1200)}" stop="{xt(t + 3000)}" channel="one.test"><title>Quiz Show</title><sub-title>Episode 4</sub-title></programme>
<programme start="{xt(t + 90000)}" stop="{xt(t + 91800)}" channel="one.test"><title>Quiz Show</title><sub-title>Episode 5</sub-title></programme>
</tv>''')

    H.start_mock(MP)
    app, env = H.make_app("livetv", MP, extra_cfg={"auto_rename": False})
    H.start_server(app, env, SP, library=lib)
    try:
        st, j = js("GET", "/api/live")
        ok("before anything is added: no channels, and this computer may set it up", st == 200 and j.get("channels") == [] and j.get("canManage") is True, (st, j))
        st, j = js("POST", "/api/live/sources", {"action": "add", "kind": "m3u", "url": str(work / "nope.m3u")})
        ok("a list that isn't there is refused with a reason", st == 400 and "Couldn't read it" in j.get("error", ""), (st, j))
        st, j = js("POST", "/api/live/sources", {"action": "add", "kind": "m3u", "url": str(m3u), "name": "Test list"})
        ok("an M3U file is added", st == 200 and j.get("channels") == 2, (st, j))
        st, j = js("POST", "/api/live/sources", {"action": "add", "kind": "m3u", "url": str(m3u)})
        ok("…once", st == 409, st)
        st, j = js("POST", "/api/live/guide", {"url": str(guide)})
        ok("a guide address is saved", st == 200, (st, j))
        for _ in range(40):
            st, j = js("GET", "/api/live")
            if j.get("guide", {}).get("loaded"): break
            time.sleep(0.5)
        chans = {c["name"]: c for c in j.get("channels", [])}
        one = chans.get("Test One", {})
        ok("two channels, in their group", set(chans) == {"Test One", "Test Two"} and one.get("group") == "Test", list(chans))
        ok("what's on now from the guide", (one.get("now") or {}).get("title") == "Morning News", one)
        ok("…and next", (one.get("next") or {}).get("title") == "Quiz Show" and one["next"].get("sub") == "Episode 4", one.get("next"))
        ok("a channel the guide doesn't know has neither", chans.get("Test Two", {}).get("now") is None)
        st, g = js("GET", "/api/live/guide?hours=12")
        progs = next((c["programmes"] for c in g.get("channels", []) if c["id"] == one.get("id")), [])
        ok("the guide lists the next 12 hours", [p["title"] for p in progs] == ["Morning News", "Quiz Show"] and progs[0]["desc"] == "The news & weather.", progs)

        for name, copy in (("Test One", "0"), ("Test Two", "1")):
            t0 = time.time()
            st, b, hd = req("GET", "/api/live/watch?ch=" + urllib.parse.quote(chans[name]["id"]), read=400000, timeout=40)
            ok(f"{name}: plays as fragmented MP4 ({'passed through' if copy == '1' else 'converted'}) in {time.time() - t0:.1f} s",
               st == 200 and b[4:8] == b"ftyp" and b"moof" in b and hd.get("x-live-copy") == copy, (st, b[:16], hd.get("x-live-copy")))
            ok(f"{name}: tells the player the codecs", "avc1" in hd.get("x-live-mime", ""), hd.get("x-live-mime"))
        time.sleep(1)
        out = subprocess.run(["pgrep", "-f", f"127.0.0.1:{TP}/"], capture_output=True, text=True).stdout.split()
        ok("closing the player ends ffmpeg (the tuner is free again)", not out, out)
        two = chans["Test Two"]
        ok("channels from a list have a picture address", (two.get("still") or "").startswith("/api/live/still?ch="), two.get("still"))
        t0 = time.time(); st, b, hd = req("GET", two["still"])
        ok("…the first ask never waits for ffmpeg (grabbed in the background)", st == 404 and time.time() - t0 < 3, (st, time.time() - t0))
        for _ in range(120):
            time.sleep(0.5); st, b, hd = req("GET", two["still"])
            if st == 200: break
        ok("…then answers a JPEG from the channel", st == 200 and b[:3] == b"\xff\xd8\xff", (st, b[:8]))
        st, b, hd = req("GET", two["still"])
        ok("…kept for a while (the second ask is the same picture)", st == 200 and b[:3] == b"\xff\xd8\xff")
        st, j = js("GET", "/api/live/watch?ch=nope")
        ok("an unknown channel: 404", st == 404, st)

        # recording what's on now, for a short while
        now = time.time()
        st, j = js("POST", "/api/live/record", {"ch": one["id"], "start": now, "stop": now + 8, "title": "Morning News"})
        ok("a recording is scheduled", st == 200 and any(r["title"] == "Morning News" for r in j.get("recordings", [])), (st, j))
        rec = None
        for _ in range(40):
            st, j = js("GET", "/api/live/recordings")
            rec = next((r for r in j.get("recordings", []) if r["title"] == "Morning News"), None)
            if rec and rec["status"] == "recording": break
            time.sleep(1)
        ok("…starts by itself", rec and rec["status"] == "recording", rec)
        time.sleep(6)
        if rec:
            st, j = js("POST", "/api/live/record/cancel", {"id": rec["id"]})
            rec = next((r for r in j.get("recordings", []) if r["id"] == rec["id"]), {})
            ok("stopping it keeps what was recorded", rec.get("status") == "done", rec)
            f = rec.get("file", "")
            ok("…in the library under Live TV Recordings/<title>/", "Live TV Recordings" in f and os.path.exists(f) and os.path.getsize(f) > 100000,
               (f, os.path.exists(f) and os.path.getsize(f)))

        st, j = js("POST", "/api/live/record", {"ch": one["id"], "title": "Quiz Show", "series": True})
        ok("an every-episode rule is saved", st == 200 and any(r["title"] == "Quiz Show" for r in j.get("rules", [])), (st, j))
        found = []
        for _ in range(40):
            st, j = js("GET", "/api/live/recordings")
            found = [r for r in j.get("recordings", []) if r["title"] == "Quiz Show"]
            if len(found) >= 2: break
            time.sleep(1)
        ok("…and both upcoming episodes get scheduled from the guide", sorted(r.get("sub") for r in found) == ["Episode 4", "Episode 5"], found)

        # a signed-in member can watch but can't change anything
        st, _ = js("POST", "/api/auth/setup", {"name": "Owner", "password": "correct horse", "serverName": "QA"})
        st, j = js("POST", "/api/users", {"name": "Mia", "role": "member"})
        st, j = js("POST", "/api/auth/invite/accept", {"code": j["invite"]["code"], "name": "Mia", "password": "password mia", "deviceName": "mia", "platform": "web"})
        tok = j.get("token")
        st, j = js("GET", "/api/live", token=tok)
        ok("a member sees the channels", st == 200 and len(j.get("channels", [])) == 2 and j.get("canManage") is False, (st, j.get("canManage")))
        st, j = js("POST", "/api/live/sources", {"action": "remove", "id": "x"}, token=tok)
        ok("…but can't change the channel lists", st == 403, st)
        st, j = js("POST", "/api/live/record", {"ch": one["id"], "title": "Quiz Show", "series": True}, token=tok)
        ok("…or record", st == 403, st)
    finally:
        H.stop_all(); srv.shutdown()
    print("\nlivetv: %d passed, %d failed" % (PASS, FAIL))
    sys.exit(1 if FAIL else 0)

main()
