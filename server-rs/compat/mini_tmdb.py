"""A tiny stand-in for TMDB for the feature tests: /3/movie/<id> and /3/tv/<id> (details + season lists).
Run: MOCK_PORT=9xxx python3 mini_tmdb.py"""
import http.server, json, os, re, urllib.parse
PORT = int(os.environ.get("MOCK_PORT", "9999"))
class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        path = urllib.parse.urlparse(self.path).path
        out, code = None, 200
        m = re.fullmatch(r"/3/(movie|tv)/(\d+)", path)
        if path == "/__stats":
            out = {"ok": True}
        elif m:
            n = int(m.group(2))
            if m.group(1) == "movie":
                out = {"id": n, "title": "Film %d" % n, "release_date": "2020-01-01", "poster_path": "/p%d.jpg" % n, "adult": False}
            else:
                out = {"id": n, "name": "Show %d" % n, "first_air_date": "2019-05-05", "poster_path": "/s%d.jpg" % n,
                       "number_of_seasons": 3, "seasons": [{"season_number": i, "episode_count": 8, "air_date": "20%d-01-01" % (18 + i)} for i in (1, 2, 3)]}
        else:
            out, code = {"status_message": "not found"}, 404
        b = json.dumps(out).encode()
        self.send_response(code); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
http.server.ThreadingHTTPServer(("127.0.0.1", PORT), H).serve_forever()
