"""A fake Prowlarr for "Complete this series": releases of show 900 ("Fool Night", see fake_tmdb_show.py) in several
qualities, packs and single episodes, plus junk an indexer returns too. GET /log = the search terms it was asked."""
import http.server, json, sys, urllib.parse
PORT = int(sys.argv[1]); KEY = "testkey"; LOG = []
TOR = b"d8:announce30:http://tracker.example/announce4:infod6:lengthi1e4:name1:a12:piece lengthi16384e6:pieces20:" + b"x" * 20 + b"ee"
def R(title, size=1_500_000_000, seeds=20, dl=False):
    r = {"title": title, "indexer": "Idx", "protocol": "torrent", "size": size, "seeders": seeds, "leechers": 1, "categories": [{"id": 5000}]}
    if dl:
        r["downloadUrl"] = "http://127.0.0.1:%d/1/download?link=%s" % (PORT, urllib.parse.quote(title))
    else:
        r["magnetUrl"] = "magnet:?xt=urn:btih:" + ("%040x" % (abs(hash(title)) % (16 ** 40)))
    return r
ALL = [
    R("Fool.Night.S02.2160p.WEB-DL.DDP5.1.HDR.H265-GRP", size=20_000_000_000, seeds=30),
    R("Fool.Night.S02.1080p.BluRay.x264-GRP", size=10_000_000_000, seeds=60),
    R("Fool.Night.S01E03.2160p.WEB-DL.H265-GRP", size=4_000_000_000, seeds=12),
    R("Fool.Night.S01E04.1080p.WEB-DL.H264-GRP", size=2_000_000_000, seeds=9, dl=True),   # only in 1080p, a .torrent
    R("Fool.Night.S03E02.2160p.WEB-DL.H265-GRP", size=4_000_000_000, seeds=15),
    R("Fool.Night.S03E03.2160p.WEB-DL.H265-GRP", size=4_000_000_000, seeds=15),           # already in qBittorrent
    R("Fool.Night.S03E02.720p.HDTV.x264-OLD", size=500_000_000, seeds=80),
    R("Fool.Night.Returns.S02E01.2160p.WEB-DL-OTHER", seeds=99),                          # another show
    R("Fool.Night.S01E03.2160p.SAMPLE", size=5_000_000, seeds=99),                        # too small
]
# Scenario "b" (GET /scenario?name=b): season 2 exists only as a 720p pack, but every season-2 episode exists as a
# 4K and a 1080p single - found only by single-episode searches (a season search returns the pack only).
import re as _re
B = [
    R("Fool.Night.S02.720p.WEB-DL.x264-PACK", size=6_000_000_000, seeds=500),
    R("Fool.Night.S01E03.2160p.WEB-DL.H265-GRP", size=4_000_000_000, seeds=12),
    R("Fool.Night.S01E04.1080p.WEB-DL.H264-GRP", size=2_000_000_000, seeds=9),
    R("Fool.Night.S03E02.2160p.WEB-DL.H265-GRP", size=4_000_000_000, seeds=15),
    R("Fool.Night.S03E02.720p.HDTV.x264-OLD", size=500_000_000, seeds=80),
    R("Fool.Night.S03E03.2160p.WEB-DL.H265-GRP", size=4_000_000_000, seeds=15),
] + [R("Fool.Night.S02E%02d.2160p.WEB-DL.H265-UHD" % e, size=4_000_000_000, seeds=7) for e in range(1, 6)] \
  + [R("Fool.Night.S02E%02d.1080p.WEB-DL.H264-FHD" % e, size=2_000_000_000, seeds=40) for e in range(1, 6)]
STATE = {"name": sys.argv[2] if len(sys.argv) > 2 else "a"}
def results(query):
    if STATE["name"] == "titles":
        if query == "Queens Gambit":
            return [R("The.Queens.Gambit.S01.1080p.WEB-DL", size=4_000_000_000)]
        if query.startswith("Fool Nights Story "):
            return [R("Fool.Nights.Story.S02.1080p.WEB-DL", size=4_000_000_000)]
        return []
    if STATE["name"] != "b":
        return [dict(r) for r in ALL]
    m = _re.search(r"S(\d\d)E(\d\d)", query)
    single = lambda t: _re.search(r"S02E\d\d", t)
    if m:
        tag = "S%sE%s" % m.groups()
        return [dict(r) for r in B if tag in r["title"]]
    return [dict(r) for r in B if not single(r["title"])]
class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def j(self, o, c=200):
        b = json.dumps(o).encode(); self.send_response(c); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_GET(self):
        u = urllib.parse.urlparse(self.path); q = urllib.parse.parse_qs(u.query)
        if u.path == "/log": return self.j(LOG)
        if u.path == "/scenario": STATE["name"] = q.get("name", ["a"])[0]; LOG.clear(); return self.j(STATE)
        if u.path.startswith("/1/download"):
            self.send_response(200); self.send_header("Content-Type", "application/x-bittorrent"); self.send_header("Content-Length", str(len(TOR))); self.end_headers(); self.wfile.write(TOR); return
        if self.headers.get("X-Api-Key") != KEY: return self.j({}, 401)
        if u.path == "/api/v1/system/status": return self.j({"appName": "Prowlarr"})
        if u.path == "/api/v1/indexer": return self.j([{"id": 1, "name": "Idx", "enable": True}])
        if u.path == "/api/v1/search":
            LOG.append(q.get("query", [""])[0])
            return self.j(results(q.get("query", [""])[0]))
        return self.j({}, 404)
http.server.ThreadingHTTPServer(("127.0.0.1", PORT), H).serve_forever()
