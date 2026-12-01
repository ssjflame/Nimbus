"""portmap + TOTP unit tests (in-process, fake routers on loopback). Run with python3.9."""
import os, sys, time, socket
SRV = os.environ.get("NIMBUS_SERVER_DIR", os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, SRV); sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import portmap, fakes
ok = bad = 0
def check(name, cond, extra=""):
    global ok, bad
    if cond: ok += 1; print("  PASS", name)
    else: bad += 1; print("  FAIL", name, extra)
portmap.ALLOW_LOOPBACK = True; portmap.SSDP_WAIT = 0.6
dead = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); dead.bind(("127.0.0.1", 0)); DEAD = ("127.0.0.1", dead.getsockname()[1])  # bound, never answers
LAN = "192.168.1.50"
def reset(gw=None, ssdp=None):
    portmap.release(); portmap._state.clear(); portmap._state["state"] = "off"; portmap._next_try[0] = 0
    portmap.GATEWAY_OVERRIDE = gw or DEAD; portmap.SSDP_OVERRIDE = ssdp or DEAD

print("== kind_of")
for ip, want in [("8.8.8.8", "public"), ("100.64.0.1", "cgnat"), ("100.127.255.254", "cgnat"), ("192.168.0.1", "private"), ("10.1.2.3", "private"),
                 ("172.16.0.1", "private"), ("0.0.0.0", "none"), ("", "none"), ("junk", "none"), ("169.254.1.1", "private"), ("127.0.0.1", "private"), ("100.128.0.1", "public")]:
    check("kind_of %r -> %s" % (ip, want), portmap.kind_of(ip) == want, portmap.kind_of(ip))

print("== NAT-PMP")
g = fakes.FakeGateway("natpmp"); reset(("127.0.0.1", g.port))
st = portmap.tick(True, 8443, LAN)
check("mapped via NAT-PMP", st.get("state") == "mapped" and st.get("method") == "NAT-PMP", st)
check("external ip + port reported", st.get("externalIp") == "203.0.114.7" and st.get("externalPort") == 8443, st)
check("router holds the mapping", g.maps.get(8443) == (8443, 3600), g.maps)
check("external() gives public endpoint", portmap.external() == ("203.0.114.7", 8443))
check("no internals leak in state()", not any(k.startswith("_") for k in st) and "renewAt" not in st)
n = len(g.log); portmap.tick(True, 8443, LAN)
check("nothing sent before renewal is due", len(g.log) == n)
portmap._state["renewAt"] = 0; portmap.tick(True, 8443, LAN)
check("renewal re-sends the mapping", len(g.log) > n and portmap.state()["state"] == "mapped")
portmap.tick(False)
check("turning off deletes the mapping on the router", g.maps == {} and portmap.state()["state"] == "off", g.maps)
check("external() None when off", portmap.external() is None)
g.ext_port = 40123; portmap.tick(True, 8443, LAN)
check("router picked another outside port -> reported", portmap.state()["externalPort"] == 40123, portmap.state())
portmap.tick(True, 9443, LAN)
check("port change: old mapping removed, new made", 8443 not in g.maps and 9443 in g.maps, g.maps)
portmap.release(); check("release() clears router + state", g.maps == {} and portmap.state() == {"state": "off"})
g.close()

print("== NAT-PMP: CGNAT / double NAT")
for ip, flag in (("100.72.3.4", True), ("192.168.100.2", False)):
    g = fakes.FakeGateway("natpmp", ext_ip=ip); reset(("127.0.0.1", g.port))
    st = portmap.tick(True, 8443, LAN)
    check("outside address %s -> state cgnat (cgnat=%s)" % (ip, flag), st.get("state") == "cgnat" and st.get("cgnat") is flag and st.get("externalIp") == ip, st)
    check("useless mapping is taken back off the router", g.maps == {}, g.maps)
    check("external() None behind CGNAT", portmap.external() is None)
    n = len(g.log); portmap.tick(True, 8443, LAN); check("no hammering while CGNAT", len(g.log) == n)
    g.close()

print("== PCP")
g = fakes.FakeGateway("pcp", ext_ip="81.2.69.9"); reset(("127.0.0.1", g.port))
st = portmap.tick(True, 8443, LAN)
check("falls through NAT-PMP to PCP", st.get("state") == "mapped" and st.get("method") == "PCP" and st.get("externalIp") == "81.2.69.9", st)
check("pcp mapping on router", 8443 in g.maps)
portmap.release(); check("pcp delete (lifetime 0, same nonce)", g.maps == {}, g.maps); g.close()

print("== UPnP")
igd = fakes.FakeIGD(); reset(ssdp=("127.0.0.1", igd.ssdp_port))
st = portmap.tick(True, 8443, LAN)
check("mapped via UPnP after NAT-PMP/PCP silence", st.get("state") == "mapped" and st.get("method") == "UPnP", st)
check("UPnP external ip + router name", st.get("externalIp") == "81.2.69.20" and st.get("router") == "FakeRouter 3000", st)
check("IGD holds mapping to our LAN ip, TCP, leased, described", igd.maps.get(8443) == (LAN, 8443, 3600, "Nimbus"), igd.maps)
calls = len(igd.calls); portmap._state["renewAt"] = 0; portmap.tick(True, 8443, LAN)
check("renewal reuses the known router (AddPortMapping again)", [c[0] for c in igd.calls[calls:]][:1] == ["AddPortMapping"], igd.calls[calls:])
portmap.release(); check("DeletePortMapping on release", igd.maps == {} and igd.calls[-1][0] == "DeletePortMapping"); igd.close()
igd = fakes.FakeIGD(permanent_only=True, service="urn:schemas-upnp-org:service:WANPPPConnection:1"); reset(ssdp=("127.0.0.1", igd.ssdp_port))
st = portmap.tick(True, 8443, LAN)
check("725 permanent-only router: retried with lease 0 (PPP service)", st.get("state") == "mapped" and st.get("lease") == 0 and igd.maps[8443][2] == 0, st)
portmap.release(); igd.close()
igd = fakes.FakeIGD(refuse=True); reset(ssdp=("127.0.0.1", igd.ssdp_port))
st = portmap.tick(True, 8443, LAN)
check("router refuses -> failed + refused flag", st.get("state") == "failed" and st.get("refused") is True, st)
n = len(igd.calls); portmap.tick(True, 8443, LAN); check("failed: backs off (no retry storm)", len(igd.calls) == n)
portmap.tick(True, 8443, LAN, force=True); check("force=True retries now", len(igd.calls) > n)
igd.close()
igd = fakes.FakeIGD(ext_ip="10.0.0.2"); reset(ssdp=("127.0.0.1", igd.ssdp_port))
st = portmap.tick(True, 8443, LAN)
check("UPnP double NAT detected", st.get("state") == "cgnat" and st.get("cgnat") is False and igd.maps == {}, st); igd.close()

print("== nothing answers / hostile input")
reset(); t = time.time(); st = portmap.tick(True, 8443, LAN)
check("no router: failed, not refused, in < 8 s", st.get("state") == "failed" and not st.get("refused") and time.time() - t < 8, (st, time.time() - t))
check("non-local description URL rejected", not portmap._local_ok("8.8.8.8") and not portmap._local_ok("example.org"))
try: portmap._xml(b"<!DOCTYPE x [<!ENTITY a 'b'>]><x>&a;</x>"); check("DOCTYPE rejected", False)
except portmap.MapError: check("DOCTYPE rejected", True)
try: portmap._http("http://8.8.8.8/x"); check("_http refuses public hosts", False)
except portmap.MapError: check("_http refuses public hosts", True)
check("tick(False) with nothing mapped is a no-op", portmap.tick(False) == {"state": "off"})

print("== TOTP (RFC 6238 appendix B, SHA-1) + RFC 4226 HOTP")
import security, base64
K = b"12345678901234567890"
for t, want in [(59, "94287082"), (1111111109, "07081804"), (1111111111, "14050471"), (1234567890, "89005924"), (2000000000, "69279037"), (20000000000, "65353130")]:
    check("TOTP T=%d -> %s" % (t, want), security.totp(K, t, digits=8) == want, security.totp(K, t, digits=8))
for c, want in enumerate(["755224", "287082", "359152", "969429", "338314", "254676", "287922", "162583", "399871", "520489"]):
    check("HOTP count %d" % c, security.hotp(K, c) == want)
sec = base64.b32encode(K).decode()
now = 1700000000
code = security.totp(K, now)
check("match current step", security._match_step(sec, code, now=now) == now // 30)
check("match previous step (drift)", security._match_step(sec, security.totp(K, now - 30), now=now) == now // 30 - 1)
check("two steps old rejected", security._match_step(sec, security.totp(K, now - 60), now=now) is None)
check("replay of a used step rejected", security._match_step(sec, code, now=now, after=now // 30) is None)
check("garbage rejected", security._match_step(sec, "12ab", now=now) is None and security._match_step("!!", "123456", now=now) is None)
check("code with spaces accepted", security._match_step(sec, code[:3] + " " + code[3:], now=now) == now // 30)
s2 = security.new_secret(); check("new secret is 32 base32 chars", len(s2) == 32 and len(security._key(s2)) == 20)
uri = security.otpauth_uri(s2, "Albert B"); check("otpauth uri", uri.startswith("otpauth://totp/Nimbus%3AAlbert%20B?") and "secret=" + s2 in uri and "issuer=Nimbus" in uri, uri)
plain, hashes = security._new_recovery()
check("10 distinct recovery codes, hashed", len(set(plain)) == 10 and len(hashes) == 10 and all(len(h) == 64 for h in hashes) and plain[0] not in "".join(hashes))
check("recovery hash ignores case/dashes", security._recovery_hash(plain[0].upper().replace("-", " ")) == hashes[0])
print("\n%d passed, %d failed" % (ok, bad)); sys.exit(1 if bad else 0)
