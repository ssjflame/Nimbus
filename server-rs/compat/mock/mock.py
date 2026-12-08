import http.server, json, re, random, urllib.parse
from pathlib import Path
IMG = Path(__file__).parent / "img"
import os, threading
PORT = int(os.environ.get("MOCK_PORT", "9999"))
OFFLINE = {"on": bool(os.environ.get("MOCK_OFFLINE"))}
QA = {"latency": int(os.environ.get("MOCK_LATENCY", "0")), "fail": {}, "stats": {}}
QA_LOCK = threading.Lock()
DISCOVER_LOG = []
def _make_art():
    try:
        from PIL import Image, ImageDraw
    except Exception:
        return
    if not (IMG / "b0.jpg").exists():   # no sample pictures here (the compat copy): image requests answer 404
        return
    for k in range(6):
        f = IMG / f"l{k}.png"
        if not f.exists():
            im = Image.new("RGBA", (500, 180), (0, 0, 0, 0)); d = ImageDraw.Draw(im)
            d.rounded_rectangle((10, 30, 490, 150), 30, outline=(255, 200 - k * 25, 60, 255), width=10)
            d.text((60, 70), f"LOGO {k}", fill=(255, 255, 255, 255))
            im.save(f)
        f = IMG / f"t{k}.jpg"
        if not f.exists():
            im = Image.open(IMG / f"b{k}.jpg").convert("RGB"); d = ImageDraw.Draw(im)
            d.rectangle((0, im.height // 2 - 40, im.width, im.height // 2 + 40), fill=(200, 20, 20))
            d.text((40, im.height // 2 - 10), "TITLE TEXT", fill=(255, 255, 255))
            im.save(f)
    for k in range(4):   # brightness cases: dark (near-black) and light stills
        for nm, base in (("bd", 12), ("bl", 220)):
            f = IMG / f"{nm}{k}.jpg"
            if not f.exists():
                im = Image.new("RGB", (1280, 720), (base, base, base + (5 if base < 200 else -20))); d = ImageDraw.Draw(im)
                d.ellipse((400 + k * 40, 200, 880 + k * 40, 600), fill=(base + 20 if base < 200 else base - 60,) * 3)
                im.save(f)
_make_art()
KEYWORDS = ["suspenseful", "magic", "dark", "wizard", "based on novel or book", "intense", "boarding school"]
def images_for(kind, i):
    # every 5th title has no logo; every 7th has only a non-English logo
    logos = [] if i % 5 == 0 else [{"file_path": f"/l{i%6}.png", "iso_639_1": "ja" if i % 7 == 0 else "en", "vote_average": 5.3, "width": 500, "height": 180, "aspect_ratio": 2.78},
                                   {"file_path": f"/l{(i+1)%6}.png", "iso_639_1": "fr", "vote_average": 5.0, "width": 500, "height": 180, "aspect_ratio": 2.78}]
    bd = [{"file_path": f"/b{(i+3)%12}.jpg", "iso_639_1": None, "vote_average": 6.2, "width": 1920, "height": 800, "aspect_ratio": 2.4},   # letterboxed
          {"file_path": f"/b{(i+4)%12}.jpg", "iso_639_1": None, "vote_average": 6.0, "width": 1024, "height": 768, "aspect_ratio": 1.333},
          {"file_path": f"/b{i%12}.jpg", "iso_639_1": None, "vote_average": 5.5, "width": 1920, "height": 1080, "aspect_ratio": 1.778},
          {"file_path": f"/t{i%6}.jpg", "iso_639_1": "en", "vote_average": 5.4, "width": 1920, "height": 1080},
          # key art cases: a blurry (small) English one with more votes must lose to the sharp one above
          {"file_path": f"/ts{i%6}.jpg", "iso_639_1": "en", "vote_average": 6.9, "width": 960, "height": 540}]
    if i % 4 == 2:   # no English key art: clean backdrop + logo path
        bd = [b for b in bd if b["iso_639_1"] != "en"]
    if i % 3 == 1:   # brightness case: the top-voted 16:9 still is near-black, a lower-voted light one exists
        bd = [{"file_path": f"/bd{i%4}.jpg", "iso_639_1": None, "vote_average": 7.9, "width": 1920, "height": 1080, "aspect_ratio": 1.778},
              {"file_path": f"/bl{i%4}.jpg", "iso_639_1": None, "vote_average": 5.1, "width": 1920, "height": 1080, "aspect_ratio": 1.778}] + bd
    if i % 11 == 0: bd = bd[-1:]   # only text backdrops
    return {"id": i, "logos": logos, "backdrops": bd, "posters": [{"file_path": f"/p{(i+1)%12}.jpg", "iso_639_1": None, "vote_average": 6}, {"file_path": f"/p{i%12}.jpg", "iso_639_1": "en", "vote_average": 5}]}
def release_dates_for(i):
    # rating cases by id%5: 0 GB 12A, 1 US PG-13 only (+descriptors), 2 DE 16 + US R (DE wins), 3 none, 4 GB 15 (no descriptors) + US R with descriptors
    r = i % 5
    us = lambda c, d=(): {"iso_3166_1": "US", "release_dates": [{"certification": c, "descriptors": list(d), "type": 3}]}
    if r == 0: return {"results": [{"iso_3166_1": "GB", "release_dates": [{"certification": "", "type": 1}, {"certification": "12A", "descriptors": [], "type": 3}]}]}
    if r == 1: return {"results": [us("PG-13", ["Fantasy Violence", "Frightening Images"])]}
    if r == 2: return {"results": [{"iso_3166_1": "DE", "release_dates": [{"certification": "16", "type": 3}]}, us("R", ["Language"])]}   # EU beats US
    if r == 3: return {"results": []}
    return {"results": [{"iso_3166_1": "GB", "release_dates": [{"certification": "15", "descriptors": [], "type": 3}]}, us("R", ["Violence", "Language"])]}
def content_ratings_for(i):
    r = i % 5
    if r == 0: return {"results": [{"iso_3166_1": "GB", "rating": "12"}]}
    if r == 1: return {"results": [{"iso_3166_1": "US", "rating": "TV-14", "descriptors": ["Violence"]}]}
    if r == 2: return {"results": [{"iso_3166_1": "FR", "rating": "10"}]}
    if r == 3: return {"results": []}
    return {"results": [{"iso_3166_1": "US", "rating": "TV-MA"}]}
def videos_for(kind, i):
    r = i % 6
    yt = lambda t, key, lang="en", off=True, name=None: {"site": "YouTube", "type": t, "key": key, "official": off, "iso_639_1": lang, "name": name or t, "published_at": "2024-01-01T00:00:00.000Z"}
    if r == 0: return {"results": []}                                     # none
    if r == 1: return {"results": [yt("Teaser", f"teas{i}A"), yt("Teaser", f"teas{i}B", off=False)]}   # only teasers
    if r == 2: return {"results": [yt("Featurette", f"feat{i}"), yt("Clip", f"clip{i}"), yt("Trailer", f"trja{i}", "ja")]}
    if r == 3: return {"results": [{"site": "Vimeo", "type": "Trailer", "key": "123", "iso_639_1": "en"}]}   # non-YouTube only
    return {"results": [yt("Clip", f"clip{i}"), yt("Trailer", f"tr{i}U", off=False), yt("Trailer", f"tr{i}", name="Official Trailer"), yt("Behind the Scenes", f"bts{i}")]}
W1 = ["Midnight","Crimson","Silent","Broken","Golden","Hollow","Electric","Last","Velvet","Iron","Paper","Wild","Neon","Frozen","Burning","Lost"]
W2 = ["Empire","Harbor","Signal","Kingdom","Protocol","Garden","Frontier","Witness","Orbit","Tide","Machine","Heist","Summer","Code","River","Crown"]
MG = [{"id":28,"name":"Action"},{"id":35,"name":"Comedy"},{"id":878,"name":"Science Fiction"},{"id":53,"name":"Thriller"},{"id":16,"name":"Animation"},{"id":10749,"name":"Romance"},{"id":27,"name":"Horror"},{"id":99,"name":"Documentary"},{"id":18,"name":"Drama"},{"id":80,"name":"Crime"},{"id":10751,"name":"Family"}]
TG = [{"id":80,"name":"Crime"},{"id":35,"name":"Comedy"},{"id":10765,"name":"Sci-Fi & Fantasy"},{"id":18,"name":"Drama"},{"id":16,"name":"Animation"},{"id":99,"name":"Documentary"},{"id":10764,"name":"Reality"}]
def item(i, kind):
    r = random.Random(i * 7 + (1 if kind == "tv" else 0))
    name = f"{r.choice(W1)} {r.choice(W2)}"
    g = [x["id"] for x in r.sample(MG if kind=="movie" else TG, 2)]
    d = {"id": i, "overview": f"When a {r.choice(['detective','pilot','chef','hacker','teacher'])} uncovers a secret, everything they know about the {r.choice(W2).lower()} is turned upside down.",
         "poster_path": f"/p{i%12}.jpg", "backdrop_path": f"/b{(i*5)%12}.jpg", "vote_average": round(r.uniform(5.8, 8.9), 1), "genre_ids": g}
    if kind == "movie": d.update(title=name, release_date=f"{r.randint(1995,2027)}-0{r.randint(1,9)}-1{r.randint(0,9)}", media_type="movie")
    else: d.update(name=name, first_air_date=f"{r.randint(2005,2027)}-05-01", media_type="tv")
    return d

CAT_M = {603:("The Matrix","1999-03-31",9.1,24000),604:("The Matrix Reloaded","2003-05-15",7.0,10000),624860:("The Matrix Resurrections","2021-12-16",6.4,5000),
 27205:("Inception","2010-07-15",8.4,35000),129:("Spirited Away","2001-07-20",8.5,16000),693134:("Dune: Part Two","2024-02-27",8.2,6000),438631:("Dune","2021-09-15",7.8,12000),
 948:("Halloween","1978-10-24",7.5,5000),2082:("Halloween","2007-08-31",6.2,2500),424139:("Halloween","2018-10-18",6.4,4500),157336:("Interstellar","2014-11-05",8.4,34000),
 496243:("Parasite","2019-05-30",8.5,17000),475557:("Joker","2019-10-01",8.2,24000),14160:("Up","2009-05-28",7.9,19000),530915:("1917","2019-12-25",8.0,12000),
 324857:("Spider-Man: Into the Spider-Verse","2018-12-06",8.4,14000),31011:("Mr. Nobody","2009-09-11",7.8,5000),78:("Blade Runner","1982-06-25",7.9,13000),335984:("Blade Runner 2049","2017-10-04",7.5,13000),
 62:("2001: A Space Odyssey","1968-04-02",8.1,11000),680:("Pulp Fiction","1994-09-10",8.5,27000),155:("The Dark Knight","2008-07-16",8.5,32000),13:("Forrest Gump","1994-06-23",8.5,27000),
 550:("Fight Club","1999-10-15",8.4,29000),299534:("Avengers: Endgame","2019-04-24",8.2,25000),872585:("Oppenheimer","2023-07-19",8.1,8000),
 346698:("Barbie","2023-07-19",7.0,8000),569094:("Spider-Man: Across the Spider-Verse","2023-05-31",8.4,6000),8587:("The Lion King","1994-06-24",8.3,17000),420818:("The Lion King","2019-07-12",7.1,9000)}
CAT_T = {1396:("Breaking Bad","2008-01-20",8.9,13000,5),2316:("The Office","2005-03-24",8.6,4000,9),2996:("The Office","2001-07-09",8.0,900,2),66732:("Stranger Things","2016-07-15",8.6,17000,4),
 60059:("Better Call Saul","2015-02-08",8.7,4500,6),209867:("Frieren: Beyond Journey's End","2023-09-29",8.8,800,1),1399:("Game of Thrones","2011-04-17",8.4,22000,8),
 94997:("House of the Dragon","2022-08-21",8.4,4500,2),100088:("The Last of Us","2023-01-15",8.6,5000,2),456:("The Simpsons","1989-12-17",8.0,9000,35)}
EPN = {(1396,1):["Pilot","Cat's in the Bag...","...And the Bag's in the River"],(66732,2):["MADMAX","Trick or Treat, Freak","The Pollywog","Will the Wise"],
       (60059,1):["Uno","Mijo","Nacho"],(2316,1):["Pilot","Diversity Day"],(2996,1):["Downsize","Work Experience"],(209867,1):["The Journey's End","It Didn't Have to Be Magic...","Killing Magic"],
       (1396,2):["Seven Thirty-Seven","Grilled","Bit by a Dead Bee","Down","Breakage"]}
def _match(q, title):
    import re
    n = lambda x: re.sub(r"[^a-z0-9 ]", "", x.lower().replace("-", " ").replace(":", ""))
    qs, ts = n(q).split(), n(title)
    return qs and sum(w in ts.split() for w in qs) >= max(1, len(qs) - 1) and (n(q) in ts or all(w in ts.split() for w in qs if w not in ("the","a","part")))
def cat_movie(i):
    t, d, v, c = CAT_M[i]
    return {"id": i, "title": t, "original_title": t, "release_date": d, "vote_average": v, "vote_count": c, "overview": f"{t} – a film from {d[:4]}.",
            "poster_path": f"/p{i%12}.jpg", "backdrop_path": f"/b{i%12}.jpg", "genre_ids": [28], "media_type": "movie", "popularity": c/100}
def cat_tv(i):
    t, d, v, c, ns = CAT_T[i]
    return {"id": i, "name": t, "original_name": t, "first_air_date": d, "vote_average": v, "vote_count": c, "overview": f"{t} – a series from {d[:4]}.",
            "poster_path": f"/p{i%12}.jpg", "backdrop_path": f"/b{i%12}.jpg", "genre_ids": [18], "media_type": "tv", "popularity": c/100}
class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def j(self, o):
        b = json.dumps(o).encode(); self.send_response(200); self.send_header("Content-Type","application/json"); self.send_header("Content-Length",str(len(b))); self.end_headers(); self.wfile.write(b)
    def fanart(self, p, q):
        # mock of webservice.fanart.tv/v3 (FANART_BASE=http://127.0.0.1:9999/fanart/v3)
        # api_key = project key (required); client_key = personal key (optional extra). Keys containing "personal" are
        # personal keys: refused as api_key, accepted as client_key. client_key alone is refused (like fanart.tv).
        key = q.get("api_key", "") or self.headers.get("api-key", "")
        ck = q.get("client_key", "") or self.headers.get("client-key", "")
        if not key or "bad" in key or "personal" in key or "bad" in ck or (ck and "personal" not in ck):
            b = b'{"status":"error","error message":"Not authorized"}'; self.send_response(401); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b); return
        m = re.fullmatch(r"/fanart/v3/(movies|tv)/(\d+)", p)
        i = int(m.group(2)) if m else 0
        if not m or i % 4 == 0:   # every 4th title: fanart.tv has nothing
            b = b'{"status":"error","error message":"Not found"}'; self.send_response(404); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b); return
        mv = m.group(1) == "movies"
        th, lg = ("moviethumb", "hdmovielogo") if mv else ("tvthumb", "hdtvlogo")
        host = f"http://127.0.0.1:{PORT}/t/p/fan/"
        thumbs = [{"id": "1", "url": host + f"t{i%6}.jpg", "lang": "de", "likes": "9"},
                  {"id": "2", "url": host + f"t{(i+1)%6}.jpg", "lang": "en", "likes": "3"},
                  {"id": "3", "url": f"t{(i+2)%6}.jpg", "lang": "en", "likes": "1"}]   # bare file name, like the Nov 2025 responses
        if i % 3 == 0: thumbs = thumbs[:1]                                            # only a German thumb -> no thumb
        out = {"name": "Mock", ("tmdb_id" if mv else "thetvdb_id"): str(i), th: thumbs,
               lg: [{"id": "9", "url": host + f"l{i%6}.png", "lang": "en", "likes": "4"}]}
        return self.j(out)
    def close_connection_now(self):
        self.close_connection = True
        try: self.connection.shutdown(2)
        except Exception: pass
    def _qa_hooks(self, p, q):
        """QA helpers: /__latency?ms=, /__fail?mode=500|timeout|reset|badjson&n=&match=, /__stats[/reset]. True = handled."""
        if p == "/__latency":
            QA["latency"] = int(q.get("ms", 0)); self.j({"latency": QA["latency"]}); return True
        if p == "/__fail":
            QA["fail"] = {"mode": q.get("mode", ""), "n": int(q.get("n", 1000000)), "match": q.get("match", "")}; self.j(QA["fail"]); return True
        if p == "/__stats":
            with QA_LOCK: self.j(dict(QA["stats"])); return True
        if p == "/__discover":      # last discover queries (filter tests assert on the params Nimbus sent)
            with QA_LOCK: self.j({"queries": list(DISCOVER_LOG)[-50:]}); return True
        if p == "/__discover/reset":
            with QA_LOCK: DISCOVER_LOG.clear()
            self.j({"ok": True}); return True
        if p == "/__stats/reset":
            with QA_LOCK: QA["stats"].clear()
            self.j({"ok": True}); return True
        if p.startswith("/__"): return False
        with QA_LOCK:
            key = p.replace("/3/", "/", 1)
            QA["stats"][key] = QA["stats"].get(key, 0) + 1
        if QA["latency"] and not p.startswith("/t/p/"):
            import time as _t; _t.sleep(QA["latency"] / 1000.0)
        f = QA["fail"]
        if f.get("mode") and f.get("n", 0) > 0 and (not f.get("match") or f["match"] in self.path):
            f["n"] -= 1
            m = f["mode"]
            if m == "500":
                self.send_response(500); self.send_header("Content-Length", "2"); self.end_headers(); self.wfile.write(b"{}"); return True
            if m == "timeout":
                import time as _t; _t.sleep(30); self.close_connection_now(); return True
            if m == "reset":
                self.close_connection_now(); return True
            if m == "badjson":
                b = b'{"results": [ {"id": 1, '; self.send_response(200); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b); return True
        return False
    def do_GET(self):
        u = urllib.parse.urlparse(self.path); p = u.path; q = dict(urllib.parse.parse_qsl(u.query))
        if p in ("/__offline/on", "/__offline/off"):   # simulate losing TMDB
            OFFLINE["on"] = p.endswith("on"); return self.j({"offline": OFFLINE["on"]})
        if OFFLINE["on"] and not p.startswith("/__"): return self.close_connection_now()
        if self._qa_hooks(p, q): return
        if p.startswith("/fanart/"): return self.fanart(p, q)
        if p.startswith("/os/") or p.startswith("/subdl") or p.startswith("/os-file"):
            return self.subs_get(p, q)
        auth = q.get("api_key", "") + self.headers.get("Authorization", "")
        if not p.startswith("/t/p/") and ("bad" in auth or "Bearer Bearer" in auth or not auth):
            self.send_response(401); self.send_header("Content-Length","2"); self.end_headers(); self.wfile.write(b"{}"); return
        if p.startswith("/t/p/"):
            if OFFLINE["on"]: return self.close_connection_now()
            f = IMG / p.split("/")[-1]
            if not f.exists(): self.send_response(404); self.send_header("Content-Length","0"); self.end_headers(); return
            b = f.read_bytes(); self.send_response(200); self.send_header("Content-Type","image/png" if f.suffix == ".png" else "image/jpeg"); self.send_header("Content-Length",str(len(b))); self.end_headers(); self.wfile.write(b); return
        p = p.replace("/3", "", 1) if p.startswith("/3/") else p
        # "Dawnloop" (88001): TMDB files it as ONE 66-episode season; its "Seasons" episode group splits it 25/25/16
        if p.startswith("/search/tv") and "dawnloop" in q.get("query", "").lower():
            return self.j({"results": [{"id": 88001, "name": "Dawnloop", "original_name": "Dawnloop", "first_air_date": "2016-04-04", "vote_average": 8.2,
                                        "vote_count": 3000, "overview": "A loop.", "poster_path": "/p1.jpg", "backdrop_path": "/b1.jpg", "genre_ids": [16], "media_type": "tv", "popularity": 30}], "total_results": 1})
        if p == "/tv/88001":
            return self.j({"id": 88001, "name": "Dawnloop", "original_name": "Dawnloop", "first_air_date": "2016-04-04", "overview": "A loop.", "poster_path": "/p1.jpg",
                           "backdrop_path": "/b1.jpg", "vote_average": 8.2, "vote_count": 3000, "genres": [{"id": 16, "name": "Animation"}], "original_language": "ja",
                           "number_of_seasons": 1, "number_of_episodes": 66, "credits": {"cast": []}, "videos": {"results": []}, "recommendations": {"results": []},
                           "content_ratings": {"results": []}, "episode_run_time": [24],
                           "seasons": [{"season_number": 1, "name": "Season 1", "episode_count": 66, "air_date": "2016-04-04"}]})
        if p == "/tv/88001/season/1":
            return self.j({"season_number": 1, "episodes": [{"episode_number": k, "season_number": 1, "name": "Loop Ep %d" % k, "overview": "Loop.",
                                                              "air_date": "2016-04-04", "runtime": 24, "still_path": None} for k in range(1, 67)]})
        if p == "/tv/88001/episode_groups":
            return self.j({"id": 88001, "results": [{"id": "dl88001abs", "type": 2, "name": "Absolute", "group_count": 1, "episode_count": 66},
                                                    {"id": "dl88001seasons", "type": 6, "name": "Seasons", "group_count": 3, "episode_count": 66}]})
        if p == "/tv/episode_group/dl88001seasons":
            sizes, out, n = [25, 25, 16], [], 1
            for gi, sz in enumerate(sizes):
                out.append({"name": "Season %d" % (gi + 1), "order": gi + 1, "episodes": [{"episode_number": n + k, "season_number": 1, "name": "Loop Ep %d" % (n + k),
                            "overview": "Loop.", "air_date": "2016-04-04", "runtime": 24, "order": k} for k in range(sz)]})
                n += sz
            return self.j({"id": "dl88001seasons", "name": "Seasons", "type": 6, "groups": out})
        if p.startswith("/tv/88001/season/"):   # real TMDB: 404 for the seasons it doesn't file
            b = b'{"success":false,"status_code":34}'; self.send_response(404); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b); return
        if p.startswith("/tv/88001/"):
            return self.j({"results": [], "id": 88001})
        seed = sum(map(ord, p + q.get("with_genres","") + q.get("without_genres","") + q.get("with_companies","") + q.get("with_keywords",""))) + int(q.get("page", 1)) * 61
        if os.environ.get("MOCK_SORT_SEED"):   # endless_test: each sort order is its own list (real TMDB orders differ)
            seed += sum(map(ord, q.get("sort_by", "") + q.get("vote_count.gte", ""))) * 7 + int(q.get("page", 1)) * 389
        if p == "/genre/movie/list": return self.j({"genres": MG})
        if p == "/genre/tv/list": return self.j({"genres": TG})
        if p in ("/search/company", "/search/collection", "/search/keyword"):
            name = q.get("query", "")
            nid = sum(map(ord, name)) % 9000 + 100
            return self.j({"results": [{"id": nid + 1, "name": name + " Pictures"}, {"id": nid, "name": name}], "total_pages": 1})
        m = re.fullmatch(r"/collection/(\d+)", p)
        if m:
            cid = int(m.group(1))
            return self.j({"id": cid, "parts": [dict(item(5000 + cid % 50 * 10 + k, "movie"), popularity=100 - k) for k in range(7)]})
        m = re.fullmatch(r"/tv/(\d+)/season/(\d+)", p)
        if m and (int(m.group(1)), int(m.group(2))) in EPN:
            names = EPN[(int(m.group(1)), int(m.group(2)))]
            return self.j({"episodes":[{"episode_number":k+1,"name":nm,"overview":"An episode.","still_path":f"/b{k%12}.jpg","runtime":45} for k,nm in enumerate(names)]})
        if p.startswith("/search/movie") or p.startswith("/search/tv"):
            q = q.get("query",""); yr = q and dict(urllib.parse.parse_qsl(u.query)).get("year") or dict(urllib.parse.parse_qsl(u.query)).get("first_air_date_year")
            src, mk = (CAT_M, cat_movie) if "movie" in p else (CAT_T, cat_tv)
            res = [mk(i) for i in src if _match(q, src[i][0]) and (not yr or src[i][1][:4] == str(yr))]
            res.sort(key=lambda r: -r["vote_count"])
            return self.j({"results": res, "total_results": len(res)})
        m2 = re.fullmatch(r"/tv/(\d+)/external_ids", p)
        if m2: i = int(m2.group(1)); return self.j({"id": i, "tvdb_id": None if i % 9 == 0 else 70000 + i, "imdb_id": f"tt{i:07d}"})
        m2 = re.fullmatch(r"/(movie|tv)/(\d+)/keywords", p)
        if m2:
            i = int(m2.group(2)); kws = [{"id": 100 + n, "name": w} for n, w in enumerate(KEYWORDS[i % 3:])] if i % 4 else []
            return self.j({"id": i, "keywords" if m2.group(1) == "movie" else "results": kws})
        m2 = re.fullmatch(r"/(movie|tv)/(\d+)/images", p)
        if m2: return self.j(images_for(m2.group(1), int(m2.group(2))))
        m2 = re.fullmatch(r"/(movie|tv)/(\d+)/videos", p)
        if m2: return self.j(videos_for(m2.group(1), int(m2.group(2))))
        m2 = re.fullmatch(r"/tv/(\d+)/season/(\d+)/videos", p)
        if m2:   # shows with no series videos get a season trailer on the latest season
            i, sn = int(m2.group(1)), int(m2.group(2))
            return self.j({"results": [{"site": "YouTube", "type": "Trailer", "key": f"s{sn}tr{i}", "official": True, "iso_639_1": "en"}] if i % 6 == 0 and sn >= 2 else []})
        mm = re.fullmatch(r"/(movie|tv)/(\d+)", p)
        if mm and ((mm.group(1)=="movie" and int(mm.group(2)) in CAT_M) or (mm.group(1)=="tv" and int(mm.group(2)) in CAT_T)):
            i = int(mm.group(2)); d = cat_movie(i) if mm.group(1)=="movie" else cat_tv(i)
            d["genres"] = [{"id":18,"name":"Drama"}]; d["credits"] = {"cast":[{"name":"Someone Famous"}]}
            if mm.group(1)=="tv": d["seasons"] = [{"season_number":n,"name":f"Season {n}","episode_count":10} for n in range(1, CAT_T[i][4]+1)]
            else: d["runtime"] = 120
            d["videos"] = {"results": [{"site":"YouTube","type":"Trailer","key":"dQw4w9WgXcQ","official":True,"iso_639_1":"en"}]}
            if "images" in q.get("append_to_response", ""): d["images"] = images_for(mm.group(1), i)
            return self.j(d)
        if m: return self.j({"episodes":[{"episode_number":e,"name":f"Chapter {e}","overview":"Things escalate quickly.","still_path":f"/b{e%12}.jpg","runtime":44+e} for e in range(1,9)]})
        m = re.fullmatch(r"/(movie|tv)/(\d+)", p)
        if m:
            kind, i = m.group(1), int(m.group(2)); d = item(i, kind)
            d["genres"] = [x for x in (MG if kind=="movie" else TG) if x["id"] in d["genre_ids"]]
            d.update(credits={"cast":[{"id":7001+k,"name":n,"character":c,"profile_path":(f"/p{k}.jpg" if k % 2 == 0 else None)} for k,(n,c) in enumerate([("Ada Vance","Mara"),("Rui Okafor","Dez"),("Mira Holt","Agent Kell"),("Theo Lang","Himself")])],
                              "crew":[{"id":7100,"name":"Sam Reyes","job":"Director","department":"Directing","profile_path":None},{"id":7101,"name":"Jo Park","job":"Screenplay","department":"Writing","profile_path":"/p9.jpg"}]},
                     created_by=([{"id":7200,"name":"Lee Wren","profile_path":None}] if kind == "tv" else []),
                     videos=videos_for(kind, i) if i % 6 else {"results": []}, images=images_for(kind, i),
                     recommendations={"results":[item(i+k, kind) for k in range(1,10)]}, runtime=118 if kind=="movie" else None, episode_run_time=[45],
                     tagline="Nothing stays buried.", release_dates=release_dates_for(i), content_ratings=content_ratings_for(i), number_of_seasons=3, number_of_episodes=24, production_companies=[{"id": 420, "name": "Mock Studio"}],
                     keywords={("keywords" if kind == "movie" else "results"): [{"id": 100 + n, "name": w} for n, w in enumerate(KEYWORDS[i % 3:])] if i % 4 else []},
                     original_language="en", spoken_languages=[{"english_name": "English", "iso_639_1": "en", "name": "English"}], seasons=[{"season_number":s,"name":f"Season {s}","episode_count":8} for s in range(1,4)])
            if kind == "tv":   # show status (for the "Ongoing / Ended" filter): odd ids still running
                d["status"] = "Returning Series" if i % 2 else "Ended"
            return self.j(d)
        m = re.fullmatch(r"/person/(\d+)", p)
        if m:
            pid = int(m.group(1))
            if pid == 404404:
                self.send_response(404); self.send_header("Content-Length","2"); self.end_headers(); self.wfile.write(b"{}"); return
            cast_ = []
            for k in range(14):
                kind = "movie" if k % 3 else "tv"
                it = item(pid % 500 + k * 7 + 3, kind); it["media_type"] = kind
                it["character"] = ["Mara", "Herself", "Agent Kell", "Voice of Goomi"][k % 4]
                if kind == "tv": it["episode_count"] = 1 if k % 4 == 1 else 12
                if k == 13: it["backdrop_path"] = None; it["poster_path"] = None
                cast_.append(it)
            crew_ = []
            for k in range(3):
                it = item(pid % 500 + k * 7 + 3, "movie" if k % 3 else "tv"); it["media_type"] = "movie" if k % 3 else "tv"
                it["job"] = "Director" if k else "Writer"; it["department"] = "Directing" if k else "Writing"
                crew_.append(it)
            fut = item(pid % 500 + 200, "movie"); fut["media_type"] = "movie"; fut["release_date"] = "2031-01-01"; fut["character"] = "TBA"
            cast_.append(fut)
            has_photo = pid % 2 == 0
            return self.j({"id": pid, "name": f"Person {pid}", "known_for_department": "Acting" if pid % 3 else "Directing",
                           "birthday": "1969-10-19", "deathday": None, "place_of_birth": "Conifer, Colorado, USA",
                           "biography": "A mock biography. " * 8, "also_known_as": ["P. Mock"], "profile_path": "/p1.jpg" if has_photo else None,
                           "imdb_id": f"nm{pid:07d}", "images": {"profiles": [{"file_path": "/p1.jpg"}] if has_photo else []},
                           "external_ids": {"imdb_id": f"nm{pid:07d}", "instagram_id": None, "twitter_id": "mock", "wikidata_id": None},
                           "combined_credits": {"cast": cast_, "crew": crew_}})
        if p == "/search/multi" or p.startswith("/search/"):
            return self.j({"results":[item(900+k, "movie" if k%2 else "tv") for k in range(8)]})
        kind = "tv" if "/tv" in p else "movie" if "/movie" in p else None
        if p.startswith("/discover/"):
            with QA_LOCK: DISCOVER_LOG.append(dict(q, _path=p))
        if int(q.get("page", 1)) > 4:
            return self.j({"results": [], "page": int(q.get("page", 1)), "total_pages": 4})
        res = [item(seed % 3000 + k * 3 + 1, kind or ("movie" if k % 2 else "tv")) for k in range(20)]
        import datetime
        gte = next((v for k, v in q.items() if k.endswith(".gte") and "date" in k), None)
        recent = gte and gte <= datetime.date.today().isoformat()
        if recent:   # a past window (e.g. "New on Nimbus": last 60 days): spread release dates inside it
            span = max(1, (datetime.date.today() - datetime.date.fromisoformat(gte)).days)
            for k, it in enumerate(res):
                dd = (datetime.date.fromisoformat(gte) + datetime.timedelta(days=(k * 7) % span)).isoformat()
                it["release_date" if "release_date" in it else "first_air_date"] = dd
        future = not recent and (p == "/movie/upcoming" or gte is not None)
        if future:   # upcoming / future premieres: dated from tomorrow onwards (a few already-out ones mixed in like TMDB)
            import datetime
            for k, it in enumerate(res):
                dd = (datetime.date.today() + datetime.timedelta(days=(k * 9 + 1) if k % 5 else -3)).isoformat()
                it["release_date" if "release_date" in it else "first_air_date"] = dd
                if k == 2 and "title" in it:
                    it.update(id=1003575, title="Avengers: Doomsday")
        lte = next((v for k, v in q.items() if k.endswith(".lte") and "date" in k), None)
        if lte:
            res = [it for it in res if (it.get("release_date") or it.get("first_air_date") or "") <= lte]
        if q.get("vote_average.gte"):    # min score filter
            res = [dict(it, vote_average=max(it.get("vote_average") or 0, float(q["vote_average.gte"]))) for it in res]
        if q.get("with_original_language"):
            res = [dict(it, original_language=q["with_original_language"].split("|")[0]) for it in res]
        return self.j({"results": res, "page": int(q.get("page", 1)), "total_pages": 4})
def _srt(lang):
    return f"1\n00:00:01,000 --> 00:00:04,000\nHello in {lang}!\n\n2\n00:00:05,000 --> 00:00:09,000\nSecond line.\n"
def subs_get(self, p, q):
    if p == "/os/api/v1/infos/formats":
        if "bad" in self.headers.get("Api-Key", ""):
            self.send_response(401); self.send_header("Content-Length","2"); self.end_headers(); self.wfile.write(b"{}"); return
        return self.j({"data": {"output_formats": ["srt"]}})
    if p == "/os/api/v1/subtitles":
        langs = q.get("languages", "en").split(",")
        data = []
        for i, l in enumerate(langs * 2):
            data.append({"attributes": {"language": l, "release": f"Some.Release.{i}.1080p.WEB", "download_count": 1000 - i * 100,
                         "hearing_impaired": i == 1, "from_trusted": i == 0, "ai_translated": False, "files": [{"file_id": 100 + i, "file_name": f"rel{i}.srt"}]}})
        if q.get("moviehash") and data:
            data[-1]["attributes"]["moviehash_match"] = True
            data[-1]["attributes"]["release"] = "Exact.Hash.Match"
        data.append({"attributes": {"language": langs[0], "release": "Quota.Test", "download_count": 1, "files": [{"file_id": 999}]}})
        return self.j({"data": data, "q": q})
    if p.startswith("/os-file/"):
        b = _srt("OS").encode(); self.send_response(200); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b); return
    if p == "/subdl/api/v1/subtitles":
        return self.j({"status": True, "subtitles": [{"release_name": "SubDL.Release.WEB", "lang": "english", "language": "EN", "url": "/subtitle/abc.zip", "hi": False}]})
    if p.startswith("/subdl-dl/"):
        import io, zipfile
        buf = io.BytesIO(); z = zipfile.ZipFile(buf, "w"); z.writestr("Show.S01E02.srt", _srt("SubDL ep2")); z.writestr("Show.S01E01.srt", _srt("SubDL ep1")); z.close()
        b = buf.getvalue(); self.send_response(200); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b); return
    self.send_response(404); self.send_header("Content-Length","0"); self.end_headers()
def subs_post(self):
    n = int(self.headers.get("Content-Length") or 0); body = json.loads(self.rfile.read(n) or b"{}"); p = self.path
    if self._qa_hooks(urllib.parse.urlparse(p).path, {}): return
    if p == "/os/api/v1/login":
        if body.get("password") == "wrong":
            self.send_response(401); self.send_header("Content-Length","2"); self.end_headers(); self.wfile.write(b"{}"); return
        return self.j({"token": "tok123", "base_url": "api.opensubtitles.com"})
    if p == "/os/api/v1/download":
        if body.get("file_id") == 999:
            b = json.dumps({"requests": 6, "remaining": -1, "message": "quota", "reset_time": "in 5 hours"}).encode()
            self.send_response(406); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b); return
        return self.j({"link": f"http://127.0.0.1:{PORT}/os-file/{body.get('file_id')}.srt", "remaining": 4})
    self.send_response(404); self.send_header("Content-Length","0"); self.end_headers()
H.subs_get = subs_get
H.do_POST = subs_post
class _Srv(http.server.ThreadingHTTPServer):
    # a real TMDB never refuses a burst of new connections; Python's default 5-deep listen queue made the stand-in drop
    # SYNs (a 1 s retransmit each) whenever a server opened more than a handful at once, which measured the mock
    request_queue_size = 128
    daemon_threads = True
_Srv(("127.0.0.1", PORT), H).serve_forever()
