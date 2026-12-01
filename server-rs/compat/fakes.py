"""Fake routers on loopback: a NAT-PMP/PCP gateway (UDP) and a UPnP IGD (SSDP responder + HTTP description/SOAP)."""
import http.server, socket, struct, threading, re

class FakeGateway:
    """mode: natpmp | pcp | refuse | silent.  ext_ip is what the 'router' reports as its outside address."""
    def __init__(self, mode="natpmp", ext_ip="203.0.114.7", ext_port=None, lease=None):
        self.mode, self.ext_ip, self.ext_port, self.lease = mode, ext_ip, ext_port, lease
        self.maps, self.log = {}, []
        self.s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); self.s.bind(("127.0.0.1", 0))
        self.port = self.s.getsockname()[1]; self.alive = True
        threading.Thread(target=self.run, daemon=True).start()
    def run(self):
        while self.alive:
            try: d, src = self.s.recvfrom(1100)
            except OSError: return
            self.log.append(d)
            if self.mode == "silent": continue
            if d[0] == 0 and self.mode in ("natpmp", "refuse"):
                if d[1] == 0:
                    self.s.sendto(struct.pack("!BBHI", 0, 128, 0, 1) + socket.inet_aton(self.ext_ip), src)
                elif d[1] == 2:
                    _v, _o, _r, internal, ext, life = struct.unpack("!BBHHHI", d[:12])
                    if self.mode == "refuse":
                        self.s.sendto(struct.pack("!BBHIHHI", 0, 130, 2, 1, internal, 0, 0), src); continue
                    if life == 0: self.maps.pop(internal, None); ext = 0
                    else:
                        ext = self.ext_port or ext; life = self.lease or life; self.maps[internal] = (ext, life)
                    self.s.sendto(struct.pack("!BBHIHHI", 0, 130, 0, 1, internal, ext, life), src)
            elif d[0] == 0 and self.mode == "pcp":
                self.s.sendto(struct.pack("!BBHI", 0, d[1] | 128, 1, 1), src)      # NAT-PMP: unsupported version
            elif d[0] == 2 and self.mode == "pcp":
                life = struct.unpack("!I", d[4:8])[0]; nonce = d[24:36]
                internal, ext = struct.unpack("!HH", d[40:44])
                if life == 0: self.maps.pop(internal, None)
                else: ext = self.ext_port or ext; self.maps[internal] = (ext, life)
                ip16 = b"\x00" * 10 + b"\xff\xff" + socket.inet_aton(self.ext_ip)
                self.s.sendto(struct.pack("!BBBBII", 2, 0x81, 0, 0, life, 1) + b"\x00" * 12 + nonce +
                              struct.pack("!B3xHH", 6, internal, ext) + ip16, src)
    def close(self):
        self.alive = False; self.s.close()

DESC = """<?xml version="1.0"?><root xmlns="urn:schemas-upnp-org:device-1-0"><device>
<deviceType>urn:schemas-upnp-org:device:InternetGatewayDevice:1</deviceType><friendlyName>FakeRouter 3000</friendlyName>
<deviceList><device><deviceType>urn:schemas-upnp-org:device:WANDevice:1</deviceType><deviceList><device>
<deviceType>urn:schemas-upnp-org:device:WANConnectionDevice:1</deviceType><serviceList><service>
<serviceType>%s</serviceType><controlURL>/ctl/IPConn</controlURL></service></serviceList>
</device></deviceList></device></deviceList></device></root>"""

class FakeIGD:
    """ext_ip: outside address; permanent_only: answers 725 to leased mappings; refuse: 718 to everything."""
    def __init__(self, ext_ip="81.2.69.20", permanent_only=False, refuse=False, service="urn:schemas-upnp-org:service:WANIPConnection:1"):
        self.ext_ip, self.permanent_only, self.refuse, self.service = ext_ip, permanent_only, refuse, service
        self.maps, self.calls = {}, []
        igd = self
        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a): pass
            def _send(self, code, body):
                b = body.encode(); self.send_response(code); self.send_header("Content-Type", "text/xml"); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
            def do_GET(self):
                self._send(200, DESC % igd.service) if self.path == "/desc.xml" else self._send(404, "")
            def do_POST(self):
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()
                action = (self.headers.get("SOAPAction") or "").strip('"').split("#")[-1]
                arg = lambda n: (re.search("<%s>(.*?)</%s>" % (n, n), body) or [None, ""])[1]
                igd.calls.append((action, body))
                def err(code): self._send(500, "<s:Envelope xmlns:s='http://schemas.xmlsoap.org/soap/envelope/'><s:Body><s:Fault><detail><UPnPError xmlns='urn:schemas-upnp-org:control-1-0'><errorCode>%d</errorCode></UPnPError></detail></s:Fault></s:Body></s:Envelope>" % code)
                ok = lambda inner="": self._send(200, "<s:Envelope xmlns:s='http://schemas.xmlsoap.org/soap/envelope/'><s:Body><u:%sResponse xmlns:u='%s'>%s</u:%sResponse></s:Body></s:Envelope>" % (action, igd.service, inner, action))
                if self.path != "/ctl/IPConn": return self._send(404, "")
                if action == "AddPortMapping":
                    if igd.refuse: return err(718)
                    if igd.permanent_only and arg("NewLeaseDuration") != "0": return err(725)
                    igd.maps[int(arg("NewExternalPort"))] = (arg("NewInternalClient"), int(arg("NewInternalPort")), int(arg("NewLeaseDuration")), arg("NewPortMappingDescription"))
                    return ok()
                if action == "DeletePortMapping":
                    igd.maps.pop(int(arg("NewExternalPort")), None); return ok()
                if action == "GetExternalIPAddress":
                    return ok("<NewExternalIPAddress>%s</NewExternalIPAddress>" % igd.ext_ip)
                err(401)
        self.http = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H); self.http_port = self.http.server_address[1]
        threading.Thread(target=self.http.serve_forever, daemon=True).start()
        self.s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); self.s.bind(("127.0.0.1", 0)); self.ssdp_port = self.s.getsockname()[1]
        self.alive = True; self.location = "http://127.0.0.1:%d/desc.xml" % self.http_port
        threading.Thread(target=self.ssdp, daemon=True).start()
    def ssdp(self):
        while self.alive:
            try: d, src = self.s.recvfrom(2048)
            except OSError: return
            if b"M-SEARCH" in d and b"InternetGatewayDevice:1" in d:
                self.s.sendto(("HTTP/1.1 200 OK\r\nCACHE-CONTROL: max-age=120\r\nST: urn:schemas-upnp-org:device:InternetGatewayDevice:1\r\nLOCATION: %s\r\n\r\n" % self.location).encode(), src)
    def close(self):
        self.alive = False; self.s.close(); self.http.shutdown(); self.http.server_close()
