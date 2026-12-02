#!/usr/bin/env python3
"""Stand-in for nimbus-p2p-gateway in tests: same arguments and status file, but instead of iroh it listens on a local
TCP port (written to DATA/fakegw.json) and pipes each connection to the server's gateway listener with the preface."""
import json, os, socket, sys, threading, time
a = sys.argv[1:]
exit_on_eof = "--exit-on-stdin-eof" in a
a = [x for x in a if x != "--exit-on-stdin-eof"]
if exit_on_eof:   # like the real helper: quit when the server's pipe to our stdin closes
    def _eof():
        while sys.stdin.buffer.read(64):
            pass
        os._exit(0)
    threading.Thread(target=_eof, daemon=True).start()
opt = {}
relays = []
for i in range(0, len(a) - 1, 2):
    if a[i] == "--relay": relays.append(a[i + 1])
    else: opt[a[i]] = a[i + 1]
data, port, status, parent = opt["--data"], int(opt["--port"]), opt["--status"], int(opt.get("--parent", "0"))
NODE = "f" * 52
clients = []
ls = socket.socket(); ls.bind(("127.0.0.1", 0)); ls.listen(16)
with open(os.path.join(data, "fakegw.json"), "w") as f:
    json.dump({"listen": ls.getsockname()[1], "port": port, "relays": relays, "pid": os.getpid()}, f)
def pipe(src, dst):
    try:
        while True:
            b = src.recv(65536)
            if not b: break
            dst.sendall(b)
    except OSError: pass
    try: dst.shutdown(socket.SHUT_WR)
    except OSError: pass
def serve(c):
    s = socket.create_connection(("127.0.0.1", port))
    s.sendall(b"NIMBUS-P2P dev1\r\n")
    clients.append({"id": "dev1", "since": int(time.time()), "path": "relay", "rttMs": 40})
    t = threading.Thread(target=pipe, args=(s, c), daemon=True); t.start()
    pipe(c, s); t.join(); c.close(); s.close()
def accept():
    while True:
        c, _ = ls.accept()
        threading.Thread(target=serve, args=(c,), daemon=True).start()
threading.Thread(target=accept, daemon=True).start()
while True:
    body = {"id": NODE, "relays": relays or ["https://relay.example/"], "alpn": "nimbus/http/1", "pid": os.getpid(),
            "t": int(time.time()), "error": "", "clients": clients[-1:]}
    with open(status + ".tmp", "w") as f: json.dump(body, f)
    os.replace(status + ".tmp", status)
    if parent and os.getppid() != parent:
        os._exit(0)
    time.sleep(1)
