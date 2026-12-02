"""A refused or unknown POST must not poison a kept-alive connection: when the server answers without reading the
request body, those bytes would be parsed as the next request (the browser then sees a 501 for an innocent call).
Same contract on both servers:
    python3 keepalive_test.py                                                    # the Python server
    NIMBUS_SERVER_BIN=../target/release/nimbus-server python3 keepalive_test.py   # the Rust port"""
import http.client, json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import harness as H
MP, SP = 9981, 8981
PASS = FAIL = 0
def ok(name, cond, extra=""):
    global PASS, FAIL
    if cond: PASS += 1; print("  PASS", name)
    else: FAIL += 1; print("  FAIL", name, str(extra)[:300])
def after(method, path, body):
    """Send `method path` with a body, then GET /api/status on the same connection (a new one only if the server
    said it was closing). Returns (first status, second status)."""
    c = http.client.HTTPConnection("127.0.0.1", SP, timeout=30)
    c.request(method, path, body=body, headers={"Content-Type": "application/json"})
    r = c.getresponse(); r.read(); first = r.status
    closing = (r.getheader("Connection") or "").lower() == "close" or r.will_close
    try:
        if closing:
            c.close(); c = http.client.HTTPConnection("127.0.0.1", SP, timeout=30)
        c.request("GET", "/api/status"); r2 = c.getresponse(); b = r2.read(); second = r2.status
        good = second == 200 and isinstance(json.loads(b), dict)
    except Exception as e:
        return first, "error: %r" % e
    finally:
        c.close()
    return first, 200 if good else second
def main():
    H.start_mock(MP)
    app, env = H.make_app("keepalive", MP)
    H.start_server(app, env, SP, extra_env={"NIMBUS_NO_WARM": "1"})
    big = json.dumps({"profile": "p1", "pad": "x" * 3000}).encode()
    try:
        for method, path in (("POST", "/api/no-such-endpoint"), ("POST", "/api/limits/open"), ("POST", "/api/parental/enter"),
                             ("POST", "/api/handoff/nope"), ("POST", "/api/link/nope"), ("POST", "/api/requests/nope/cancel"),
                             ("POST", "/api/stream/nope"), ("POST", "/api/p2p/nope"), ("POST", "/api/encode/nope"),
                             ("DELETE", "/api/no-such-endpoint"), ("PUT", "/api/no-such-endpoint")):
            for label, body in (("small body", b'{"profile":"p1"}'), ("3 KB body", big)):
                first, second = after(method, path, body)
                ok("%s %s (%s) -> %s, the next request on the connection is answered" % (method, path, label, first), second == 200, second)
    finally:
        H.stop_all()
    print("\n%d passed, %d failed" % (PASS, FAIL))
    sys.exit(1 if FAIL else 0)
if __name__ == "__main__":
    main()
