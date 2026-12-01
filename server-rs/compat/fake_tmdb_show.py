import http.server, json, sys, re, datetime, urllib.parse
PORT=int(sys.argv[1]); today=datetime.date.today()
def d(days): return (today+datetime.timedelta(days=days)).isoformat()
SHOW={"id":900,"name":"Fool Night","original_name":"Fool Night","first_air_date":"2024-01-05","status":"Returning Series","in_production":True,
 "original_language":"en","genres":[{"id":18,"name":"Drama"}],"number_of_seasons":3,"overview":"x","poster_path":None,"backdrop_path":None,
 "seasons":[{"season_number":1,"air_date":"2024-01-05","episode_count":4},{"season_number":2,"air_date":d(-60),"episode_count":5},{"season_number":3,"air_date":d(-20),"episode_count":6}],
 "next_episode_to_air":{"season_number":3,"episode_number":4,"air_date":d(7),"name":"Four"},"credits":{"cast":[],"crew":[]},"content_ratings":{"results":[]}}
SEASONS={1:[(i,"2024-01-%02d"%(i+4)) for i in range(1,5)], 2:[(i,d(-60+7*i)) for i in range(1,6)], 3:[(1,d(-20)),(2,d(-13)),(3,d(-6)),(4,d(7)),(5,d(14)),(6,d(21))]}
HITS={"n":0}
class H(http.server.BaseHTTPRequestHandler):
    def log_message(self,*a): pass
    def j(self,o):
        b=json.dumps(o).encode(); self.send_response(200); self.send_header("Content-Type","application/json"); self.send_header("Content-Length",str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_GET(self):
        p=urllib.parse.urlparse(self.path).path
        if p.startswith("/3"): p=p[2:]
        HITS["n"]+=1
        if p=="/hits": return self.j(HITS)
        if p in ("/search/tv","/search/multi"): return self.j({"results":[dict(SHOW,media_type="tv",popularity=10,vote_count=100)],"total_results":1})
        if p.startswith("/search/"): return self.j({"results":[],"total_results":0})
        if p=="/tv/900": return self.j(SHOW)
        m=re.fullmatch(r"/tv/900/season/(\d+)",p)
        if m:
            n=int(m.group(1)); return self.j({"season_number":n,"episodes":[{"episode_number":e,"air_date":a,"name":f"Ep {n}x{e}","overview":"","still_path":None} for e,a in SEASONS.get(n,[])]})
        if p.startswith("/genre/"): return self.j({"genres":[{"id":18,"name":"Drama"}]})
        if p=="/configuration": return self.j({"images":{}})
        return self.j({"results":[]})
http.server.ThreadingHTTPServer(("127.0.0.1",PORT),H).serve_forever()
