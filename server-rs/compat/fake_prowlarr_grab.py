import http.server, json, os, sys
PORT=int(sys.argv[1]); KEY="testkey"
TOR=b"d8:announce30:http://tracker.example/announce4:infod6:lengthi1e4:name1:a12:piece lengthi16384e6:pieces20:"+b"x"*20+b"ee"
def res(host):
    b=f"http://{host}"
    return [
     {"title":"Movie.2025.1080p.WEB-DL.H264-AAA","indexer":"Idx","protocol":"torrent","size":2000000000,"seeders":50,"leechers":2,
      "downloadUrl":b+"/1/download?link=ok","infoUrl":"https://example.org/1","categories":[{"id":2000}]},
     {"title":"Movie.2025.2160p.REMUX-BBB","indexer":"Idx","protocol":"torrent","size":50000000000,"seeders":10,
      "magnetUrl":"magnet:?xt=urn:btih:"+"a"*40,"categories":[{"id":2000}]},
     {"title":"Movie.2025.720p-BIG","indexer":"Idx","protocol":"torrent","downloadUrl":b+"/1/download?link=big","categories":[{"id":2000}]},
     {"title":"Movie.2025.720p-MAG","indexer":"Idx","protocol":"torrent","downloadUrl":b+"/1/download?link=mag","categories":[{"id":2000}]},
     {"title":"Movie.2025.720p-BAD","indexer":"Idx","protocol":"torrent","downloadUrl":b+"/1/download?link=bad","categories":[{"id":2000}]},
     {"title":"Movie.2025.720p-FOREIGN","indexer":"Idx","protocol":"torrent","downloadUrl":"http://evil.example/x.torrent","categories":[{"id":2000}]},
     {"title":"Movie.2025.720p-USENET","indexer":"Idx","protocol":"usenet","downloadUrl":b+"/1/download?link=ok","categories":[{"id":2000}]},
    ]
class H(http.server.BaseHTTPRequestHandler):
    def log_message(self,*a): pass
    def _j(self,o,code=200):
        d=json.dumps(o).encode(); self.send_response(code); self.send_header("Content-Type","application/json"); self.send_header("Content-Length",str(len(d))); self.end_headers(); self.wfile.write(d)
    def do_GET(self):
        if self.headers.get("X-Api-Key")!=KEY: return self._j({"error":"unauth"},401)
        p=self.path
        if p.startswith("/api/v1/system/status"): return self._j({"appName":"Prowlarr","version":"1"})
        if p.startswith("/api/v1/indexer"): return self._j([{"id":1,"name":"Idx","enable":True}])
        if p.startswith("/api/v1/search"): return self._j(res(self.headers.get("Host")))
        if p.startswith("/1/download"):
            link=p.split("link=")[-1]
            if link=="ok":
                self.send_response(200); self.send_header("Content-Type","application/x-bittorrent"); self.send_header("Content-Length",str(len(TOR))); self.end_headers(); self.wfile.write(TOR); return
            if link=="big":
                body=b"d4:info"+b"x"*(6*1024*1024); self.send_response(200); self.send_header("Content-Length",str(len(body))); self.end_headers(); self.wfile.write(body); return
            if link=="mag":
                self.send_response(301); self.send_header("Location","magnet:?xt=urn:btih:"+"b"*40+"&dn=x"); self.send_header("Content-Length","0"); self.end_headers(); return
            body=b"<html>nope</html>"; self.send_response(200); self.send_header("Content-Length",str(len(body))); self.end_headers(); self.wfile.write(body); return
        self._j({"error":"404"},404)
http.server.ThreadingHTTPServer(("127.0.0.1",PORT),H).serve_forever()
