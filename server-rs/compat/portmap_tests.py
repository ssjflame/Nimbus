"""Automatic port forwarding over HTTP, against fake routers on loopback: NAT-PMP, PCP, UPnP, refusal, CGNAT.
Runs against either server:
    python3 portmap_tests.py                                              # ../../server (Python)
    NIMBUS_SERVER_BIN=../target/release/nimbus-server python3 portmap_tests.py"""
import http.client, json, socket, sys, time
import harness as H, fakes
PORT, TPORT = 8951, 8952
ok = bad = 0
def check(name, cond, extra=""):
    global ok, bad
    if cond: ok += 1; print("  PASS", name)
    else: bad += 1; print("  FAIL", name, str(extra)[:700])
def req(method, path, body=None, port=PORT):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
    hd, data = {}, None
    if body is not None: data = json.dumps(body).encode(); hd["Content-Type"] = "application/json"
    elif method == "POST": data = b""
    c.request(method, path, body=data, headers=hd); r = c.getresponse(); raw = r.read(); c.close()
    try: return r.status, json.loads(raw)
    except Exception: return r.status, raw
def wait(fn, secs=25):
    end = time.time() + secs
    while time.time() < end:
        v = fn()
        if v: return v
        time.sleep(0.3)
    return fn()
def state_is(want):
    return wait(lambda: (lambda s: s if s["auto"].get("state") == want else None)(req("GET", "/api/remote/status")[1]))
dead = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); dead.bind(("127.0.0.1", 0)); DEAD = "127.0.0.1:%d" % dead.getsockname()[1]
def boot(name, gateway, ssdp):
    H.stop_all()
    app, env = H.make_app(name, 9951)
    H.start_server(app, env, PORT, extra_env={"NIMBUS_PORTMAP_GATEWAY": gateway, "NIMBUS_PORTMAP_SSDP": ssdp})
try:
    print("== NAT-PMP")
    gw = fakes.FakeGateway("natpmp")
    boot("pm1", "127.0.0.1:%d" % gw.port, DEAD)
    st, j = req("GET", "/api/ping")
    check("ping: 200 with only the server id", st == 200 and list(j.keys()) == ["id"] and len(j["id"]) >= 8, j)
    st, j = req("GET", "/api/remote/status")
    check("status has auto block, off", st == 200 and j["auto"] == {"state": "off"} and j["autoMap"] is True, j.get("auto"))
    st, j = req("POST", "/api/remote/settings", {"mode": "portforward", "port": TPORT})
    check("portforward saved", st == 200 and j["mode"] == "portforward", j)
    lan = j["lanIp"]
    if not lan:
        print("  SKIP: this machine has no private LAN address"); print("\n%d passed, %d failed" % (ok, bad)); H.stop_all(); sys.exit(1 if bad else 0)
    j = state_is("mapped")
    check("router configured automatically (NAT-PMP)", j and j["auto"]["state"] == "mapped" and j["auto"]["method"] == "NAT-PMP", j and j["auto"])
    check("router holds TCP mapping for the HTTPS port", gw.maps.get(TPORT, (0,))[0] == TPORT, gw.maps)
    check("public address learned from the router, no lookup", j["publicIp"] == "203.0.114.7" and j["publicHost"] == "", j)
    check("no internals in the auto block", not any(k.startswith("_") for k in j["auto"]) and "renewAt" not in j["auto"] and "lanIp" not in j["auto"], j["auto"])
    pub = [u for u in j["urls"] if u["kind"] == "public"]
    check("public URL offered without typing an address", pub and pub[0]["url"] == "https://203.0.114.7:%d" % TPORT, j["urls"])
    st, a = req("GET", "/api/auth/state")
    kinds = [u["kind"] for u in a["server"].get("urls", [])]
    check("auth state carries ordered candidates: lan before public", kinds and kinds == sorted(kinds, key=["lan", "public", "tailscale"].index) and "public" in kinds, a["server"].get("urls"))
    check("candidates are {kind,url,tls}", all(set(u) == {"kind", "url", "tls"} for u in a["server"]["urls"]))
    gw.ext_port = 45001
    st, j = req("POST", "/api/remote/automap", {})
    check("Try again re-asks the router; new outside port shows in URL + rule", st == 200 and j["auto"]["externalPort"] == 45001 and j["rule"]["externalPort"] == 45001 and any(u["url"].endswith(":45001") for u in j["urls"]), j["auto"])
    st, j = req("POST", "/api/remote/settings", {"autoMap": False})
    check("autoMap off: mapping removed from router", st == 200 and j["auto"] == {"state": "off"} and gw.maps == {}, (j["auto"], gw.maps))
    gw.ext_ip = "100.70.1.2"; gw.ext_port = None
    st, j = req("POST", "/api/remote/settings", {"autoMap": True})
    j = state_is("cgnat")
    check("CGNAT detected; no public URL offered; mapping withdrawn", j and j["auto"]["cgnat"] is True and not [u for u in j["urls"] if u["kind"] == "public"] and gw.maps == {}, j and j["auto"])
    gw.ext_ip = "192.168.100.2"
    st, j = req("POST", "/api/remote/automap", {})
    check("double NAT (router's outside address is private): same handling, cgnat flag false", st == 200 and j["auto"]["state"] == "cgnat" and j["auto"]["cgnat"] is False and gw.maps == {}, j["auto"])
    gw.ext_ip = "203.0.114.7"
    req("POST", "/api/remote/automap", {})
    check("mapped again", wait(lambda: gw.maps.get(TPORT)))
    st, j = req("POST", "/api/remote/settings", {"mode": "off"})
    check("leaving port-forward mode removes the router rule", st == 200 and gw.maps == {} and j["auto"] == {"state": "off"}, gw.maps)
    gw.close()

    print("== PCP")
    gw = fakes.FakeGateway("pcp", ext_ip="81.2.69.9")
    boot("pm2", "127.0.0.1:%d" % gw.port, DEAD)
    req("POST", "/api/remote/settings", {"mode": "portforward", "port": TPORT})
    j = state_is("mapped")
    check("falls through NAT-PMP to PCP", j and j["auto"]["method"] == "PCP" and j["auto"]["externalIp"] == "81.2.69.9" and TPORT in gw.maps, j and j["auto"])
    st, j = req("POST", "/api/remote/settings", {"mode": "off"})
    check("PCP mapping deleted (lifetime 0, same nonce)", gw.maps == {}, gw.maps)
    gw.close()

    print("== UPnP")
    igd = fakes.FakeIGD()
    boot("pm3", DEAD, "127.0.0.1:%d" % igd.ssdp_port)
    req("POST", "/api/remote/settings", {"mode": "portforward", "port": TPORT})
    j = state_is("mapped")
    check("falls through to UPnP; router named", j and j["auto"]["method"] == "UPnP" and j["auto"]["externalIp"] == "81.2.69.20" and j["auto"]["router"] == "FakeRouter 3000", j and j["auto"])
    m = igd.maps.get(TPORT)
    check("UPnP rule: this computer's address, same port, leased, described", m and m[0] == lan and m[1] == TPORT and m[2] == 3600 and m[3] == "Nimbus", igd.maps)
    st, j = req("POST", "/api/remote/settings", {"mode": "off"})
    check("UPnP rule deleted when turning off", igd.maps == {}, igd.maps)
    igd.close()

    print("== UPnP router that only does permanent rules")
    igd = fakes.FakeIGD(permanent_only=True)
    boot("pm4", DEAD, "127.0.0.1:%d" % igd.ssdp_port)
    req("POST", "/api/remote/settings", {"mode": "portforward", "port": TPORT})
    j = state_is("mapped")
    check("permanent-only router: mapped with lease 0", j and j["auto"]["method"] == "UPnP" and j["auto"]["lease"] == 0 and igd.maps.get(TPORT, (0, 0, 9))[2] == 0, j and j["auto"])
    req("POST", "/api/remote/settings", {"mode": "off"})
    igd.close()

    print("== routers that say no / nothing there")
    igd = fakes.FakeIGD(refuse=True)
    boot("pm5", DEAD, "127.0.0.1:%d" % igd.ssdp_port)
    req("POST", "/api/remote/settings", {"mode": "portforward", "port": TPORT})
    j = state_is("failed")
    check("refused: state failed, flagged as refused, no public URL", j and j["auto"]["refused"] is True and "718" in j["auto"]["detail"] and not [u for u in j["urls"] if u["kind"] == "public"], j and j["auto"])
    igd.close()
    boot("pm6", DEAD, DEAD)
    req("POST", "/api/remote/settings", {"mode": "portforward", "port": TPORT})
    j = state_is("failed")
    check("no router answers: state failed, not flagged as refused", j and j["auto"]["refused"] is False, j and j["auto"])
    st, j = req("POST", "/api/remote/settings", {"publicHost": "home.example.org"})
    check("a typed address still gives a public URL when the router can't be set up", st == 200 and any(u["url"] == "https://home.example.org:%d" % TPORT for u in j["urls"]), j["urls"])
finally:
    H.stop_all()
print("\n%d passed, %d failed" % (ok, bad))
sys.exit(1 if bad else 0)
