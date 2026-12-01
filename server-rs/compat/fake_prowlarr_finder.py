import http.server, json, sys, urllib.parse
PORT=int(sys.argv[1]); KEY="testkey"; LOG=[]
def R(title, size=900_000_000, seeds=20, magnet=True):
    return {"title":title,"indexer":"Idx","protocol":"torrent","size":size,"seeders":seeds,"leechers":1,
            "magnetUrl":"magnet:?xt=urn:btih:"+(str(abs(hash(title)))*4)[:40] if magnet else None,"categories":[{"id":5000}]}
ALL=[R("Fool.Night.S03E03.1080p.WEB.H264-GRP"),R("Fool.Night.S03E03.2160p.WEB.H265-GRP",seeds=5),R("Fool.Night.S03E02.720p.WEB-GRP"),
     R("Fool.Night.S03E04.1080p.WEB-GRP"),R("Fool.Night.Returns.S03E03.1080p-OTHER"),R("Fool.Night.S03E03.SAMPLE",size=5_000_000),
     R("Fool.Night.S03.1080p.WEB-PACK",size=6_000_000_000),R("Fool.Night.S01-S03.COMPLETE.1080p.BluRay.x265",size=30_000_000_000,seeds=40),
     R("Fool.Night.S01-S02.1080p.BluRay",size=20_000_000_000),R("Fool.Night.S02.1080p.BluRay.x264",size=10_000_000_000,seeds=12),
     R("Fool.Night.Complete.Series.720p",size=15_000_000_000,seeds=3),R("Fool.Night.S01E01.1080p",seeds=99),R("Fool.Night.S02E04.1080p.WEB")]
class H(http.server.BaseHTTPRequestHandler):
    def log_message(self,*a): pass
    def j(self,o,c=200):
        b=json.dumps(o).encode(); self.send_response(c); self.send_header("Content-Type","application/json"); self.send_header("Content-Length",str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_GET(self):
        u=urllib.parse.urlparse(self.path); q=urllib.parse.parse_qs(u.query)
        if u.path=="/log": return self.j(LOG)
        if self.headers.get("X-Api-Key")!=KEY: return self.j({},401)
        if u.path=="/api/v1/system/status": return self.j({"appName":"Prowlarr"})
        if u.path=="/api/v1/indexer": return self.j([{"id":1,"name":"Idx","enable":True}])
        if u.path=="/api/v1/search":
            term=q.get("query",[""])[0]; LOG.append(term)
            words=[w for w in term.lower().replace("-"," ").split() if w not in ("season",)]
            # crude indexer: everything containing the show name; indexers return loosely matching junk too
            return self.j([dict(r) for r in ALL if "fool" in r["title"].lower()])
        return self.j({},404)
http.server.ThreadingHTTPServer(("127.0.0.1",PORT),H).serve_forever()
