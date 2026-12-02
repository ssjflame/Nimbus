"""Nimbus and Tailscale: Nimbus only ever looks. A fake `tailscale` (and `open` / `xdg-open`) on PATH records every
time it is started. Rules checked on either server:
  - remote access not set to Tailscale: the command is never run at all, however many pages ask
  - set to Tailscale: only the read-only `status --json`, as a command-line tool (TAILSCALE_BE_CLI=1, so the Mac
    app's own binary can never come up as the app and send the browser to its sign-in page), at most once a minute
  - nothing ever opens an app or a browser because of it
    python3 ts_guard_test.py                                              # ../../server (Python)
    NIMBUS_SERVER_BIN=../target/release/nimbus-server python3 ts_guard_test.py"""
import http.client, json, os, stat, sys, tempfile
import harness as H
PORT = int(os.environ.get("TSG_PORT", "8941"))
ok = bad = 0
def check(name, cond, extra=""):
    global ok, bad
    if cond: ok += 1; print("  PASS", name)
    else: bad += 1; print("  FAIL", name, str(extra)[:600])
def req(method, path, body=None):
    c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=15)
    hd, data_ = {}, None
    if body is not None: data_ = json.dumps(body).encode(); hd["Content-Type"] = "application/json"
    elif method == "POST": data_ = b""
    c.request(method, path, body=data_, headers=hd)
    r = c.getresponse(); raw = r.read(); c.close()
    try: return r.status, json.loads(raw)
    except Exception: return r.status, raw
fake = tempfile.mkdtemp(prefix="nimbus-tsfake-")
calls, opens = os.path.join(fake, "ts_calls"), os.path.join(fake, "open_calls")
def script(name, body):
    p = os.path.join(fake, name)
    with open(p, "w") as f: f.write("#!/bin/sh\n" + body)
    os.chmod(p, os.stat(p).st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
script("tailscale", 'echo "${TAILSCALE_BE_CLI:-unset}|$*" >> "%s"\n'
       'if [ "$1 $2" = "status --json" ]; then echo \'{"BackendState":"Running","Self":{"TailscaleIPs":["100.64.0.7","fd7a:115c:a1e0::7"],'
       '"DNSName":"mac.tail1234.ts.net.","Online":true}}\'; fi\nexit 0\n' % calls)
for n in ("open", "xdg-open"):
    script(n, 'echo "%s $*" >> "%s"\nexit 0\n' % (n, opens))
def lines(p):
    try: return [l for l in open(p).read().splitlines() if l.strip()]
    except OSError: return []
PAGES = ["/api/remote/status", "/api/auth/state", "/api/status", "/api/presence", "/api/selfcheck", "/api/p2p/status", "/api/vpn/status", "/api/remote/status"]
try:
    app, env = H.make_app("tsguard", 9941)
    H.start_server(app, env, PORT, extra_env={"PATH": fake + os.pathsep + os.environ.get("PATH", "")})
    for _ in range(3):
        for p in PAGES: req("GET", p)
    st, j = req("GET", "/api/remote/status")
    check("off: status answers and sees Tailscale is installed", st == 200 and j["mode"] == "off" and j["tailscale"]["installed"] is True, j)
    check("off: the tailscale command was never run", lines(calls) == [], lines(calls))
    st, j = req("POST", "/api/remote/settings", {"mode": "tailscale"})
    check("tailscale mode on", st == 200 and j["mode"] == "tailscale", (st, j))
    for _ in range(4):
        for p in PAGES: req("GET", p)
    st, j = req("GET", "/api/remote/status")
    got = lines(calls)
    check("tailscale mode: MagicDNS name and address read", j["tailscale"]["name"] == "mac.tail1234.ts.net" and j["tailscale"]["ip"] == "100.64.0.7", j.get("tailscale"))
    check("tailscale mode: only the read-only status, as a command-line tool", got and all(l == "1|status --json" for l in got), got)
    check("tailscale mode: asked at most once a minute (%d runs for %d requests)" % (len(got), 4 * len(PAGES) + 2), 1 <= len(got) <= 2, got)
    st, j = req("POST", "/api/remote/settings", {"mode": "off"})
    n = len(lines(calls))
    for _ in range(3):
        for p in PAGES: req("GET", p)
    check("back to off: not run again", len(lines(calls)) == n, lines(calls))
    check("nothing opened an app or a browser", lines(opens) == [], lines(opens))
finally:
    H.stop_all()
print("%d passed, %d failed" % (ok, bad))
sys.exit(1 if bad else 0)
