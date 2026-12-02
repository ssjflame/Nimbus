"""Awkward real-world library names and files, against the Python server (or the Rust port with NIMBUS_SERVER_BIN).

Regressions found by the bug hunt of 2 Dec:
  - Plex / Jellyfin folder names ("Dune (2021) {tmdb-438631}", "[imdbid-tt..]", "{edition-..}") showed the tags in the title
  - release-name folders/files with words after the year ("Old.Movie.1999.DVDRip") lost the year and kept the junk
  - double-episode files ("S01E16-E17") only counted as E16, so E17 showed as missing
  - a season pack used as the show folder ("Breaking.Bad.S02.1080p.BluRay.x264-ROVERS") was the show's title
  - "S01E05.PROPER.720p" got the episode title "PROPER"
  - a subtitle whose name is in the other Unicode form than the video's (macOS: decomposed vs composed) wasn't found
  - Windows-1252 .srt files came out with U+FFFD instead of accents
  - no thumbnail for a .ts file, or for a file whose subtitle track runs past the end of the video (needs ffmpeg)
  - a film split into parts (CD1/CD2, Part1/Part2) showed only part 1 (or every part as its own film)
  - a converted stream of a file whose subtitle track outlasts the video ran to the subtitle's end (34 s for 4 s)
Run with python3.9. Port: QA_PORT (default 8391)."""
import http.client, json, os, shutil, subprocess, sys, tempfile, time, unicodedata, urllib.parse
SRV = os.environ.get("NIMBUS_SERVER_DIR", os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PY = os.environ.get("QA_PY", sys.executable)
def _free_port():
    import socket
    with socket.socket() as so:
        so.bind(("127.0.0.1", 0))
        return so.getsockname()[1]


PORT = int(os.environ.get("QA_PORT") or _free_port())
FFMPEG = shutil.which("ffmpeg")
ok = bad = 0


def check(name, cond, extra=""):
    global ok, bad
    ok, bad = ok + bool(cond), bad + (not cond)
    print(("  PASS " if cond else "  FAIL ") + name, "" if cond else str(extra)[:600], flush=True)


tmp = tempfile.mkdtemp(prefix="qa-awk-")
data, lib = tmp + "/data", tmp + "/lib"
os.makedirs(data)


def put(relpath, content=b"\0" * 2048):
    p = os.path.join(lib, relpath)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "wb") as f:
        f.write(content)
    return p


def video(relpath, extra_in=(), extra_out=(), fmt=None):
    """A real 4 s clip when ffmpeg is here (scan tests only need the name, so a stub file otherwise)."""
    p = os.path.join(lib, relpath)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    if not FFMPEG:
        return put(relpath)
    cmd = [FFMPEG, "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=24:d=4",
           "-f", "lavfi", "-i", "sine=d=4", *extra_in, "-map", "0:v", "-map", "1:a", *extra_out,
           "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", *(["-f", fmt] if fmt else []), p]
    subprocess.run(cmd, check=True, capture_output=True)
    return p


video("movies/Don't Look Up [2021] {tmdb-646380}/Don't Look Up (2021) [1080p].mkv")
video("movies/Heat (1995) [imdbid-tt0113277]/Heat (1995).mkv")
video("movies/Dune (2021) {edition-Extended}/Dune (2021).mkv")
video("movies/Old.Movie.1999.DVDRip.mkv")
video("movies/Blade Runner 2049 (2017)/Blade Runner 2049 (2017).mkv")
video("movies/Some Movie (2015).ts", fmt="mpegts")
put("movies/Some Movie (2015).en.srt", b"1\r\n00:00:01,000 --> 00:00:02,000\r\nCaf\xe9 cr\xe8me \x96 na\xefve\r\n")
srt = os.path.join(tmp, "long.srt")
with open(srt, "w") as f:   # a subtitle track that runs 30 s past the end of the 4 s video
    f.write("1\n00:00:01,000 --> 00:00:02,000\nHi\n\n2\n00:00:33,000 --> 00:00:34,000\nBye\n")
video("movies/Long Subs (2018).mkv", extra_in=("-i", srt), extra_out=("-map", "2:s", "-c:s", "srt"))
video("shows/Friends/Season 1/Friends - S01E16-E17 - The One With Two Parts.mkv")
video("shows/Friends/Season 1/Friends.S01E18.mkv")
video("shows/Friends/Season 1/Friends.S01E19E20.mkv")
video("shows/Friends/Season 1/Friends.S01E21.720p.mkv")          # "720" is a resolution, not an episode range
video("shows/Friends/Season 1/Friends.S01E22.PROPER.720p.mkv")
NFD, NFC = (lambda x: unicodedata.normalize("NFD", x)), (lambda x: unicodedata.normalize("NFC", x))
video(NFD("movies/Pokémon (1999)/Pokémon (1999).mkv"))                    # decomposed, like a Mac file name
put(NFD("movies/Pokémon (1999)/") + NFC("Pokémon (1999).en.srt"), b"1\n00:00:01,000 --> 00:00:02,000\nPika\n")
video("shows/Breaking.Bad.S02.1080p.BluRay.x264-ROVERS/Breaking.Bad.S02E01.1080p.BluRay.x264-ROVERS.mkv")
video("movies/The Abyss (1989)/The Abyss (1989) CD1.mkv")          # a film in parts, in its folder
video("movies/The Abyss (1989)/The Abyss (1989) CD2.mkv")
video("movies/Heist Film (2001) - Part1.mkv")                       # loose parts next to each other
video("movies/Heist Film (2001) - Part2.mkv")
video("movies/Heist Film (2001) - Part3.mkv")
video("movies/Apollo 13 (1995).mkv")                                # a number in the title is not a part

json.dump({"library": lib}, open(data + "/config.json", "w"))
log = open(tmp + "/server.log", "w")
env = dict(os.environ, PORT=str(PORT), NIMBUS_DATA_DIR=data, NIMBUS_CONFIG=data + "/config.json", NIMBUS_LIBRARY=lib,
           NIMBUS_STATIC=os.path.join(SRV, "static"), NIMBUS_P2P="0", TMDB_BASE="http://127.0.0.1:9/3",
           TMDB_IMG="http://127.0.0.1:9/", FANART_BASE="http://127.0.0.1:9/fanart/v3",
           NIMBUS_PORTMAP_GATEWAY="127.0.0.1:9", NIMBUS_PORTMAP_SSDP="127.0.0.1:9")
if os.environ.get("NIMBUS_SERVER_BIN"):   # the Rust port, same suite
    proc = subprocess.Popen([os.environ["NIMBUS_SERVER_BIN"]], env=env, stdout=log, stderr=subprocess.STDOUT)
else:
    proc = subprocess.Popen([PY, "server.py", "--no-browser"], cwd=SRV, env=env, stdout=log, stderr=subprocess.STDOUT)


def get(path, raw=False):
    c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=120)
    c.request("GET", path)
    r = c.getresponse()
    b = r.read()
    c.close()
    if raw:
        return r.status, b
    try:
        return r.status, json.loads(b or b"null")
    except ValueError:
        return r.status, b[:200]


try:
    for _ in range(150):
        try:
            if get("/api/status")[0] == 200:
                break
        except OSError:
            pass
        time.sleep(0.2)
    st, j = get("/api/library")
    check("library answers", st == 200 and isinstance(j, dict), j)
    titles = {t["id"]: t for t in (j or {}).get("titles", [])}

    def title(tid):
        t = titles.get(tid) or {}
        return t.get("title"), t.get("year")

    check("Plex {tmdb-…} tag is not part of the title", title("movies/Don't Look Up [2021] {tmdb-646380}") == ("Don't Look Up", 2021),
          title("movies/Don't Look Up [2021] {tmdb-646380}"))
    check("[imdbid-…] tag is not part of the title", title("movies/Heat (1995) [imdbid-tt0113277]") == ("Heat", 1995),
          title("movies/Heat (1995) [imdbid-tt0113277]"))
    check("{edition-…} tag is not part of the title", title("movies/Dune (2021) {edition-Extended}") == ("Dune", 2021),
          title("movies/Dune (2021) {edition-Extended}"))
    check("release name keeps its year, drops the junk", title("movies/Old.Movie.1999.DVDRip.mkv") == ("Old Movie", 1999),
          title("movies/Old.Movie.1999.DVDRip.mkv"))
    check("a year inside the title still works", title("movies/Blade Runner 2049 (2017)") == ("Blade Runner 2049", 2017),
          title("movies/Blade Runner 2049 (2017)"))

    eps = {e["key"]: e for e in (titles.get("shows/Friends") or {}).get("episodes", [])}
    check("double episode S01E16-E17 ends at 17", (eps.get("S01E16") or {}).get("episodeEnd") == 17, eps.get("S01E16"))
    check("double episode S01E19E20 ends at 20", (eps.get("S01E19") or {}).get("episodeEnd") == 20, eps.get("S01E19"))
    check("single episodes carry no episodeEnd", "episodeEnd" not in (eps.get("S01E18") or {}) and
          "episodeEnd" not in (eps.get("S01E21") or {}), [eps.get("S01E18"), eps.get("S01E21")])

    check("PROPER is not an episode title", (eps.get("S01E22") or {}).get("title") == "Episode 22", eps.get("S01E22"))
    bb = titles.get("shows/Breaking.Bad.S02.1080p.BluRay.x264-ROVERS") or {}
    check("season-pack folder: show title is just the name", bb.get("title") == "Breaking Bad", bb.get("title"))
    check("season-pack folder: episodes are season 2", [e["key"] for e in bb.get("episodes", [])] == ["S02E01"], bb.get("episodes"))

    poke = titles.get(NFD("movies/Pokémon (1999)")) or {}
    check("subtitle in the other Unicode form is found", [x.get("lang") for x in poke.get("subtitles") or []] == ["en"], poke.get("subtitles"))
    if poke.get("subtitles"):
        st, b = get(poke["subtitles"][0]["url"], raw=True)
        check("…and it loads", st == 200 and b"Pika" in b, (st, b[:80]))

    ts = titles.get("movies/Some Movie (2015).ts") or {}
    subs = ts.get("subtitles") or []
    check("loose .srt next to the .ts is listed", len(subs) == 1, subs)
    if subs:
        st, b = get(subs[0]["url"], raw=True)
        text = b.decode("utf-8", "replace")
        check("Windows-1252 .srt is decoded (accents, en dash)", st == 200 and "Café crème – naïve" in text and "�" not in text, text)
        check("subtitle is WebVTT with plain newlines", text.startswith("WEBVTT") and "\r" not in text, repr(text[:80]))

    ab = titles.get("movies/The Abyss (1989)") or {}
    check("film in parts (folder): one title, part 1 plays first", ab.get("videoPath") == "movies/The Abyss (1989)/The Abyss (1989) CD1.mkv",
          ab.get("videoPath"))
    check("film in parts (folder): both parts listed in order",
          [(x.get("part"), x.get("videoPath")) for x in ab.get("parts") or []] ==
          [(1, "movies/The Abyss (1989)/The Abyss (1989) CD1.mkv"), (2, "movies/The Abyss (1989)/The Abyss (1989) CD2.mkv")], ab.get("parts"))
    hf = titles.get("movies/Heist Film (2001) - Part1.mkv") or {}
    check("film in parts (loose): one title named without the part", (hf.get("title"), hf.get("year")) == ("Heist Film", 2001),
          (hf.get("title"), hf.get("year")))
    check("film in parts (loose): three parts", [x.get("part") for x in hf.get("parts") or []] == [1, 2, 3], hf.get("parts"))
    check("film in parts (loose): later parts aren't films of their own",
          not any(k in titles for k in ("movies/Heist Film (2001) - Part2.mkv", "movies/Heist Film (2001) - Part3.mkv")),
          [k for k in titles if "Heist" in k])
    check("a one-file film has no parts", "parts" not in (titles.get("movies/Apollo 13 (1995).mkv") or {"parts": 1}),
          titles.get("movies/Apollo 13 (1995).mkv"))
    if hf.get("parts") and FFMPEG:
        st, b = get("/api/thumb?v=" + urllib.parse.quote(hf["parts"][1]["videoPath"]) + "&w=320", raw=True)
        check("a later part has its own picture", st == 200 and b[:2] == b"\xff\xd8", (st, b[:80]))

    if FFMPEG:
        c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=120)
        c.request("POST", "/api/stream/start", json.dumps({"video": "movies/Long Subs (2018).mkv", "quality": "480p"}),
                  {"Content-Type": "application/json"})
        r = c.getresponse()
        try:
            sj = json.loads(r.read() or b"null")
        except ValueError:
            sj = None
        c.close()
        dur = (sj or {}).get("duration") or 0
        check("converted stream lasts as long as the video, not the longer subtitle track", r.status == 200 and 3 <= dur <= 5.5,
              (r.status, sj))
        if r.status == 200 and (sj or {}).get("session"):
            c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=30)
            c.request("POST", "/api/stream/stop", json.dumps({"session": sj["session"]}), {"Content-Type": "application/json"})
            c.getresponse().read()
            c.close()
        for vid in ("movies/Some Movie (2015).ts", "movies/Long Subs (2018).mkv"):
            st, b = get("/api/thumb?v=" + urllib.parse.quote(vid) + "&w=320", raw=True)
            check("thumbnail for " + vid.split("/")[-1], st == 200 and b[:2] == b"\xff\xd8", (st, b[:80]))
    else:
        print("  (no ffmpeg: thumbnail checks skipped)")
finally:
    proc.terminate()
    try:
        proc.wait(10)
    except Exception:
        proc.kill()
    shutil.rmtree(tmp, ignore_errors=True)
print("%d passed, %d failed" % (ok, bad))
sys.exit(1 if bad else 0)
