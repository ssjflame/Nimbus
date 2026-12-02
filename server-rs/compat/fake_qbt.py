"""A fake qBittorrent Web UI: sign-in, the torrent list and torrents/add (magnets as urls=, .torrent files as multipart).
GET /added = what was added: {"urls": [...], "files": [byte counts], "category": [...]}."""
import http.server, json, sys, urllib.parse, re
PORT = int(sys.argv[1]); ADDED = {"urls": [], "files": [], "category": [], "calls": 0}
TORRENTS = [{"name": "Fool.Night.S03E03.2160p.WEB-DL.H265-GRP", "state": "downloading"}]
class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def out(self, body, ctype="text/plain", extra=None):
        b = body.encode() if isinstance(body, str) else body
        self.send_response(200); self.send_header("Content-Type", ctype); self.send_header("Content-Length", str(len(b)))
        for k, v in (extra or {}).items(): self.send_header(k, v)
        self.end_headers(); self.wfile.write(b)
    def do_GET(self):
        p = urllib.parse.urlparse(self.path).path
        if p == "/added": return self.out(json.dumps(ADDED), "application/json")
        if p == "/api/v2/torrents/info": return self.out(json.dumps(TORRENTS), "application/json")
        if p == "/api/v2/app/preferences": return self.out(json.dumps({"current_network_interface": ""}), "application/json")
        self.send_response(404); self.end_headers()
    def do_POST(self):
        p = urllib.parse.urlparse(self.path).path
        n = int(self.headers.get("Content-Length") or 0); body = self.rfile.read(n)
        if p == "/api/v2/auth/login": return self.out("Ok.", extra={"Set-Cookie": "SID=abc; HttpOnly"})
        if p == "/api/v2/torrents/add":
            ADDED["calls"] += 1
            ct = self.headers.get("Content-Type", "")
            if ct.startswith("application/x-www-form-urlencoded"):
                f = urllib.parse.parse_qs(body.decode())
                ADDED["urls"] += f.get("urls", [""])[0].split("\n")
                ADDED["category"] += f.get("category", [])
            elif ct.startswith("multipart/form-data"):
                boundary = ct.split("boundary=")[1].encode()
                for part in body.split(b"--" + boundary):
                    if b'name="torrents"' in part:
                        data = part.split(b"\r\n\r\n", 1)[1].rsplit(b"\r\n", 1)[0]
                        ADDED["files"].append(len(data) if data.startswith(b"d") else -1)
                    elif b'name="category"' in part:
                        ADDED["category"].append(part.split(b"\r\n\r\n", 1)[1].rsplit(b"\r\n", 1)[0].decode())
            return self.out("Ok.")
        self.send_response(404); self.end_headers()
http.server.ThreadingHTTPServer(("127.0.0.1", PORT), H).serve_forever()
