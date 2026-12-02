"""/api/catalog/details for TV shows against a fake TMDB on loopback (shapes taken from Sherlock 19885 and South Park
2190: empty episode_run_time, null next/last episode, specials season, null profile paths, sparse credits, ...).
Regression: both answered HTTP 500. Run with python3.9. Ports: QA_PORT (default 8371) + QA_PORT+1 for the fake TMDB."""
import http.client, http.server, json, os, shutil, subprocess, sys, tempfile, threading, time
SRV = os.environ.get("NIMBUS_SERVER_DIR", os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
# NIMBUS_SERVER_BIN=<rust binary> runs the same checks against the Rust port (server-rs/compat/suites/catalog_tv.sh)
PY = os.environ.get("QA_PY", sys.executable)
def _free_port():
    import socket
    with socket.socket() as so:
        so.bind(("127.0.0.1", 0))
        return so.getsockname()[1]


PORT = int(os.environ.get("QA_PORT") or _free_port()); TPORT = int(os.environ.get("QA_TPORT") or _free_port())   # fixed ports collided with other tests
ok = bad = 0


def check(name, cond, extra=""):
    global ok, bad
    ok, bad = ok + bool(cond), bad + (not cond)
    print(("  PASS " if cond else "  FAIL ") + name, "" if cond else str(extra)[:600], flush=True)


def ep(n, s=1, still=None):
    return {"id": 1000 + n, "name": "Episode %d" % n, "overview": "", "vote_average": 0, "vote_count": 0, "air_date": None,
            "episode_number": n, "episode_type": "standard", "production_code": "", "runtime": None, "season_number": s,
            "show_id": 0, "still_path": still}


SHERLOCK = {
    "adult": False, "backdrop_path": "/sherlock_bd.jpg", "poster_path": "/sherlock.jpg", "id": 19885, "name": "Sherlock",
    "original_name": "Sherlock", "original_language": "en", "overview": "A modern update.", "popularity": 80.1,
    "first_air_date": "2010-07-25", "last_air_date": "2017-01-15", "in_production": False, "status": "Ended",
    "tagline": "", "type": "Scripted", "vote_average": 8.5, "vote_count": 5000, "homepage": "",
    "created_by": [{"id": 1, "credit_id": "c1", "name": "Mark Gatiss", "original_name": "Mark Gatiss", "gender": 2, "profile_path": None},
                   {"id": 2, "credit_id": "c2", "name": "Steven Moffat", "original_name": "Steven Moffat", "gender": 2, "profile_path": "/sm.jpg"}],
    "episode_run_time": [], "genres": [{"id": 80, "name": "Crime"}, {"id": 18, "name": "Drama"}, {"id": 9648, "name": "Mystery"}],
    "languages": ["en"], "origin_country": ["GB"], "number_of_episodes": 13, "number_of_seasons": 4,
    "last_episode_to_air": ep(3, 4), "next_episode_to_air": None,
    "networks": [{"id": 4, "logo_path": None, "name": "BBC One", "origin_country": "GB"}],
    "production_companies": [{"id": 1, "logo_path": None, "name": "Hartswood Films", "origin_country": "GB"}],
    "production_countries": [{"iso_3166_1": "GB", "name": "United Kingdom"}],
    "spoken_languages": [{"english_name": "English", "iso_639_1": "en", "name": "English"}],
    "seasons": [{"air_date": "2010-07-25", "episode_count": 9, "id": 1, "name": "Specials", "overview": "", "poster_path": None,
                 "season_number": 0, "vote_average": 0},
                {"air_date": "2010-07-25", "episode_count": 3, "id": 2, "name": "Series 1", "overview": "", "poster_path": "/s1.jpg",
                 "season_number": 1, "vote_average": 8.1},
                {"air_date": None, "episode_count": 0, "id": 3, "name": "Series 5", "overview": "", "poster_path": None,
                 "season_number": 5, "vote_average": 0}],
    "credits": {"cast": [{"adult": False, "gender": 2, "id": 71580, "known_for_department": "Acting", "name": "Benedict Cumberbatch",
                          "original_name": "Benedict Cumberbatch", "popularity": 50, "profile_path": None, "character": None,
                          "credit_id": "x", "order": 0},
                         {"id": 1, "name": "Martin Freeman", "character": "Dr. John Watson", "profile_path": "/mf.jpg", "order": 1}],
                "crew": [{"id": 9, "name": "Paul McGuigan", "job": "Director", "department": "Directing", "profile_path": None}]},
    "videos": {"results": []},
    "recommendations": {"page": 1, "results": [{"id": 1399, "name": "Game of Thrones", "media_type": "tv", "poster_path": None,
                                                "backdrop_path": None, "genre_ids": [], "first_air_date": "", "vote_average": 0,
                                                "original_language": "en", "overview": ""}], "total_pages": 1, "total_results": 1},
    "content_ratings": {"results": [{"descriptors": [], "iso_3166_1": "GB", "rating": "12"},
                                    {"descriptors": [], "iso_3166_1": "US", "rating": "TV-14"},
                                    {"descriptors": [], "iso_3166_1": "DE", "rating": ""}]},
    "images": {"backdrops": [], "logos": [], "posters": []},
    "keywords": {"results": [{"id": 1, "name": "sherlock holmes"}, {"id": 2, "name": "detective"}]},
}
SOUTH_PARK = dict(SHERLOCK, id=2190, name="South Park", original_name="South Park", status="Returning Series", in_production=True,
                  genres=[{"id": 16, "name": "Animation"}, {"id": 35, "name": "Comedy"}], number_of_seasons=27, number_of_episodes=330,
                  episode_run_time=[], next_episode_to_air=ep(1, 28), last_episode_to_air=None,
                  created_by=[{"id": 3, "credit_id": "c3", "name": "Trey Parker", "gender": 2, "profile_path": None}],
                  credits={"cast": [{"id": 4, "name": "Trey Parker", "character": "Stan Marsh / Eric Cartman (voice)", "profile_path": None}],
                           "crew": []},
                  content_ratings={"results": [{"descriptors": ["Strong language"], "iso_3166_1": "US", "rating": "TV-MA"}]},
                  images={"backdrops": [{"file_path": "/sp_bd.jpg", "iso_639_1": None, "aspect_ratio": 1.778, "height": 1080,
                                         "width": 1920, "vote_average": 5.3, "vote_count": 3}],
                          "logos": [{"file_path": "/sp_logo.png", "iso_639_1": "en", "aspect_ratio": 3.2, "height": 400, "width": 1280,
                                     "vote_average": 5.2, "vote_count": 2}], "posters": []},
                  keywords={"results": []}, videos={"results": [{"iso_639_1": "en", "iso_3166_1": "US", "name": "Trailer", "key": "abc123",
                                                                  "site": "YouTube", "size": 1080, "type": "Trailer", "official": True,
                                                                  "published_at": "2023-01-01T00:00:00.000Z", "id": "v1"}]},
                  seasons=[{"air_date": None, "episode_count": 0, "id": 9, "name": "Specials", "season_number": 0},
                           {"air_date": "1997-08-13", "episode_count": 13, "id": 10, "name": "Season 1", "season_number": 1, "poster_path": None}])
# the same show with every optional piece TMDB sometimes sends as null instead of leaving it out
NULLS = dict(SHERLOCK, id=777, name="Nulls", created_by=None, episode_run_time=None, credits=None, images=None, videos=None,
             keywords=None, content_ratings=None, recommendations=None, seasons=None, spoken_languages=None, genres=None,
             networks=None, tagline=None, original_language=None, first_air_date=None, origin_country=None)
SHOWS = {19885: SHERLOCK, 2190: SOUTH_PARK, 777: NULLS}
hits = []


class FakeTMDB(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        p = self.path.split("?")[0]
        hits.append(p)
        body, code = {"status_code": 34, "status_message": "The resource you requested could not be found."}, 404
        parts = p.strip("/").split("/")   # 3/tv/19885[/...]
        if len(parts) == 3 and parts[1] == "tv" and parts[2].isdigit() and int(parts[2]) in SHOWS:
            body, code = SHOWS[int(parts[2])], 200
        elif len(parts) >= 4 and parts[1] == "tv" and parts[3] in ("images", "keywords", "videos"):
            body, code = {"id": int(parts[2]), "results": [], "backdrops": [], "logos": [], "posters": []}, 200
        elif len(parts) >= 3 and parts[1] in ("configuration", "genre"):
            body, code = {"genres": []}, 200
        b = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)


tmdb = http.server.ThreadingHTTPServer(("127.0.0.1", TPORT), FakeTMDB)
threading.Thread(target=tmdb.serve_forever, daemon=True).start()
tmp = tempfile.mkdtemp(prefix="qa-cattv-")
data, lib = tmp + "/data", tmp + "/lib"
os.makedirs(data); os.makedirs(lib + "/movies")
json.dump({"tmdb_api_key": "0123456789abcdef0123456789abcdef", "library": lib}, open(data + "/config.json", "w"))
log = open(tmp + "/server.log", "w")
env = dict(os.environ, PORT=str(PORT), NIMBUS_DATA_DIR=data, NIMBUS_CONFIG=data + "/config.json", NIMBUS_LIBRARY=lib,
           NIMBUS_STATIC=os.path.join(SRV, "static"), NIMBUS_P2P="0", TMDB_BASE="http://127.0.0.1:%d/3" % TPORT,
           TMDB_IMG="http://127.0.0.1:9/", FANART_BASE="http://127.0.0.1:9/fanart/v3",
           NIMBUS_PORTMAP_GATEWAY="127.0.0.1:9", NIMBUS_PORTMAP_SSDP="127.0.0.1:9")
if os.environ.get("NIMBUS_SERVER_BIN"):   # the Rust port, same suite
    proc = subprocess.Popen([os.environ["NIMBUS_SERVER_BIN"]], env=env, stdout=log, stderr=subprocess.STDOUT)
else:
    proc = subprocess.Popen([PY, "server.py", "--no-browser"], cwd=SRV, env=env, stdout=log, stderr=subprocess.STDOUT)


def get(path):
    c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=30)
    c.request("GET", path)
    r = c.getresponse()
    b = r.read()
    c.close()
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
            time.sleep(0.2)
    for tid, name in ((19885, "Sherlock"), (2190, "South Park"), (777, "Nulls")):
        for typ in ("show", "tv"):
            s, j = get("/api/catalog/details?type=%s&id=%d" % (typ, tid))
            check("%s via type=%s: 200" % (name, typ), s == 200, (s, j))
            if s != 200:
                continue
            check("%s via type=%s: it's the show" % (name, typ), j.get("title") == name and j.get("type") == "show", {k: j.get(k) for k in ("title", "type", "id")})
            check("%s via type=%s: lists are lists" % (name, typ), all(isinstance(j.get(k), list) for k in
                  ("cast", "crew", "directors", "creators", "trailers", "keywords", "recommendations", "spokenLanguages", "tmdbSeasons")),
                  {k: type(j.get(k)).__name__ for k in ("cast", "crew", "directors", "creators", "trailers", "tmdbSeasons")})
    s, j = get("/api/catalog/details?type=show&id=19885")
    if s == 200:
        check("Sherlock: no runtime (episode_run_time is empty) is null, not an error", j.get("runtime") is None, j.get("runtime"))
        check("Sherlock: creators listed, cast without a character kept", [c["name"] for c in j["creators"]] == ["Mark Gatiss", "Steven Moffat"]
              and j["cast"][0]["name"] == "Benedict Cumberbatch" and j["cast"][0]["character"] == "", (j["creators"], j["cast"][:1]))
        check("Sherlock: specials and empty future seasons", [x["season"] for x in j["tmdbSeasons"]] == [1, 5], j["tmdbSeasons"])
    s, j = get("/api/catalog/details?type=show&id=424242")
    check("unknown show is a clean 404, not a 500", s == 404, (s, j))
    s, j = get("/api/catalog/details?type=nonsense&id=19885")
    check("unknown type is a 400 or treated as a film, never a 500", s in (200, 400, 404), (s, j))
    check("no tracebacks in the server log", "Traceback" not in open(tmp + "/server.log").read() and "panicked" not in open(tmp + "/server.log").read(),
          open(tmp + "/server.log").read()[-1500:])
finally:
    proc.terminate()
    try:
        proc.wait(10)
    except Exception:
        proc.kill()
    tmdb.shutdown()
    log.close()
    if bad and os.environ.get("QA_KEEP"):
        print("kept", tmp)
    else:
        shutil.rmtree(tmp, ignore_errors=True)
print("\n%d passed, %d failed" % (ok, bad))
sys.exit(1 if bad else 0)
