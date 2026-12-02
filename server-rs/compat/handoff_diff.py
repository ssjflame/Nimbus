"""Differential test for profile hand-off and roaming profiles (handoff.py / src/handoff.rs): the 6-digit code flow
(request, status, pending, approve, deny, wrong guesses), the device views, and profile export / import - including a
bundle exported by one server and imported by the other. Both servers get the same requests; ids, codes, uuids and
times that are random by design are replaced by placeholders before comparing.

    NIMBUS_SERVER_BIN=../target/release/nimbus-server python3 handoff_diff.py"""
import json, os, re, shutil, socket, subprocess, sys, time, urllib.request, urllib.error
import oracle   # the 'py' side: the Python server, or its recorded answers (NIMBUS_ORACLE)
from pathlib import Path
Q = Path(__file__).resolve().parent
W = Q / "env" / "handoffdiff"
SRV = Path(os.environ.get("NIMBUS_SERVER_DIR", str(Q.parent.parent / "server")))
BIN = os.environ.get("NIMBUS_SERVER_BIN", "")
PY = os.environ.get("QA_PY", sys.executable)
if not BIN:
    print("set NIMBUS_SERVER_BIN to the Rust server"); sys.exit(2)
PW = "correct horse"


def port():
    k = socket.socket(); k.bind(("127.0.0.1", 0)); p = k.getsockname()[1]; k.close(); return p


if W.exists():
    shutil.rmtree(W)
servers = {}
for name in ("py", "rs"):
    d = W / name; lib = d / "library"
    (lib / "movies").mkdir(parents=True)
    (d / "data").mkdir(parents=True)
    (d / "config.json").write_text(json.dumps({"auto_rename": False}))
    p = port()
    env = dict(os.environ, PORT=str(p), NIMBUS_LIBRARY=str(lib), NIMBUS_DATA_DIR=str(d / "data"), NIMBUS_CONFIG=str(d / "config.json"),
               TMDB_BASE="http://127.0.0.1:1/3", NIMBUS_P2P="0")
    cmd = [str(Path(BIN).resolve())] if name == "rs" else (oracle.py_cmd(SRV / "server.py", PY) if name == "py" else [PY, str(SRV / "server.py"), "--no-browser"])
    servers[name] = {"proc": subprocess.Popen(cmd, cwd=str(d), env=env, stdout=open(d / "server.log", "w"), stderr=subprocess.STDOUT),
                     "port": p, "dir": d, "names": {}}


def call(name, method, path, body=None, token=None, remote=False):
    data = json.dumps(body).encode() if body is not None else (b"" if method != "GET" else None)
    h = {}
    if body is not None:
        h["Content-Type"] = "application/json"
    if token:
        h["Authorization"] = "Bearer " + token
    if remote:
        h["Host"] = "192.168.1.50:%d" % servers[name]["port"]
        h["X-Nimbus-Caps"] = "pins"
    req = urllib.request.Request("http://127.0.0.1:%d%s" % (servers[name]["port"], path), data=data, headers=h, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"null")
        except Exception:
            return e.code, None


def name_it(srv, value, label):
    """Remember a random value (device id, uuid, code...) so it compares as the same placeholder on both servers."""
    if value:
        servers[srv]["names"][str(value)] = "<%s>" % label


TIMES = {"expires", "exported", "created", "lastSeen", "t", "at", "addedAt"}


def norm(srv, v, key=None):
    names = servers[srv]["names"]
    if isinstance(v, dict):
        return {k: norm(srv, x, k) for k, x in v.items() if k not in ("sig",)}
    if isinstance(v, list):
        return [norm(srv, x) for x in v]
    if key in TIMES and isinstance(v, (int, float)) and not isinstance(v, bool):
        return "<time>"
    if isinstance(v, str):
        if v in names:
            return names[v]
        for real, ph in names.items():
            if len(real) >= 6 and real in v:
                v = v.replace(real, ph)
        return v
    return v


ok = bad = 0


def check(label, a, b):
    global ok, bad
    if a == b:
        ok += 1; print("  PASS", label)
    else:
        bad += 1; print("  FAIL", label)
        print("     python:", json.dumps(a, sort_keys=True, ensure_ascii=False)[:1200])
        print("     rust:  ", json.dumps(b, sort_keys=True, ensure_ascii=False)[:1200])


def both(label, method, path, body=None, tok=None, remote=False, path_rs=None, body_rs=None):
    """tok: key into each server's tokens dict. Returns the raw answers."""
    a = call("py", method, path, body, token=servers["py"]["tok"].get(tok) if tok else None, remote=remote)
    b = call("rs", method, path_rs or path, body if body_rs is None else body_rs, token=servers["rs"]["tok"].get(tok) if tok else None, remote=remote)
    check(label, norm("py", list(a)), norm("rs", list(b)))
    return a, b


def status_only(label, method, path, body=None):
    a, b = call("py", method, path, body), call("rs", method, path, body)
    check(label, a[0], b[0])


def each(fn):
    return {n: fn(n) for n in servers}


try:
    for n in servers:
        for _ in range(150):
            try:
                if call(n, "GET", "/api/status")[0] == 200:
                    break
            except Exception:
                pass
            time.sleep(0.2)
        servers[n]["tok"] = {}
    both("before accounts: hand-off needs an account", "GET", "/api/handoff/me")
    status_only("create profile Jordan", "POST", "/api/profiles", {"action": "create", "name": "Jordan", "color": 1, "face": 2})
    status_only("create profile Kids", "POST", "/api/profiles", {"action": "create", "name": "Kids", "color": 3, "face": 1, "kids": True})
    status_only("owner account", "POST", "/api/auth/setup", {"name": "Jordan", "password": PW, "serverName": "Home"})
    profiles = each(lambda n: call(n, "GET", "/api/profiles")[1])
    P = {}
    for n in servers:
        for p in (profiles[n] or {}).get("profiles", []):
            name_it(n, p.get("uuid"), "uuid-" + p.get("name", "?"))
            name_it(n, p.get("id"), "pid-" + p.get("name", "?"))
            P.setdefault(n, []).append(p.get("id"))
    P0 = {n: P[n][0] for n in servers}

    def each_call(label, method, path_fn, body_fn=None, tok=None, remote=False):
        a = each(lambda n: call(n, method, path_fn(n), body_fn(n) if body_fn else None, token=servers[n]["tok"].get(tok) if tok else None, remote=remote))
        check(label, norm("py", list(a["py"])), norm("rs", list(a["rs"])))
        return a

    def pair(n, dev):
        s, j = call(n, "POST", "/api/pair/start")
        code = j["code"].replace(" ", "")
        s, j = call(n, "POST", "/api/pair/claim", {"code": code, "deviceName": dev, "platform": "android"}, remote=True)
        assert s == 200, (n, s, j)
        servers[n]["tok"][dev] = j["token"]
        servers[n].setdefault("dev", {})[dev] = j["device"]["id"]
        name_it(n, j["device"]["id"], "dev-" + dev)
    for dev in ("Phone", "TV"):
        for n in servers:
            pair(n, dev)
    for n in servers:
        for dv in (call(n, "GET", "/api/handoff/devices")[1] or {}).get("devices", []):
            name_it(n, dv.get("id"), "dev-" + str(dv.get("name")))
            name_it(n, dv.get("userId"), "user")
    both("phone: me (new devices start with no profiles)", "GET", "/api/handoff/me", tok="Phone", remote=True)
    both("this computer: me", "GET", "/api/handoff/me")
    both("devices view", "GET", "/api/handoff/devices")
    both("settings: bad value", "POST", "/api/handoff/settings", {"newDevices": "some"})
    both("phone may not see every device", "GET", "/api/handoff/devices", tok="Phone", remote=True)
    both("this computer can't ask for a profile", "POST", "/api/handoff/request", {})

    # ---- the code flow: the TV asks, the phone (once it has the profile) approves
    def start(n, dev, body=None):
        s, j = call(n, "POST", "/api/handoff/request", body or {}, token=servers[n]["tok"][dev], remote=True)
        if s == 200:
            name_it(n, j["id"], "req")
            name_it(n, j["code"], "code")
            name_it(n, j["code"].replace(" ", ""), "code6")
            name_it(n, "…" + j["code"].replace(" ", "")[-2:], "hint")
        return s, j
    r = each(lambda n: start(n, "TV"))
    check("TV asks: 6-digit code", [r["py"][0], norm("py", r["py"][1]), bool(re.fullmatch(r"\d{3} \d{3}", str(r["py"][1].get("code"))))],
          [r["rs"][0], norm("rs", r["rs"][1]), bool(re.fullmatch(r"\d{3} \d{3}", str((r["rs"][1] or {}).get("code"))))])
    rid = {n: r[n][1].get("id", "") for n in servers}
    code = {n: r[n][1].get("code", "").replace(" ", "") for n in servers}
    st = each(lambda n: call(n, "GET", "/api/handoff/request?id=" + rid[n], token=servers[n]["tok"]["TV"], remote=True))
    check("TV: status pending", norm("py", list(st["py"])), norm("rs", list(st["rs"])))
    st = each(lambda n: call(n, "GET", "/api/handoff/request?id=" + rid[n], token=servers[n]["tok"]["Phone"], remote=True))
    check("phone can't read the TV's request", norm("py", list(st["py"])), norm("rs", list(st["rs"])))
    both("pending: this computer sees it", "GET", "/api/handoff/pending")
    both("pending: the TV doesn't list its own", "GET", "/api/handoff/pending", tok="TV", remote=True)
    each_call("approve: short code", "POST", lambda n: "/api/handoff/approve", lambda n: {"code": "12345", "profile": P0[n]})
    both("approve: nothing", "POST", "/api/handoff/approve", {})
    a = each(lambda n: call(n, "POST", "/api/handoff/approve", {"code": code[n]}))
    check("approve: no profile chosen", norm("py", list(a["py"])), norm("rs", list(a["rs"])))
    a = each(lambda n: call(n, "POST", "/api/handoff/approve", {"code": code[n], "profile": P0[n]}, token=servers[n]["tok"]["Phone"], remote=True))
    check("approve: a device without the profile can't", norm("py", list(a["py"])), norm("rs", list(a["rs"])))
    a = each(lambda n: call(n, "POST", "/api/handoff/devices/" + servers[n]["dev"]["Phone"], {"mode": "listed", "profiles": [P0[n]]}))
    check("owner gives the phone Jordan", norm("py", list(a["py"])), norm("rs", list(a["rs"])))
    both("phone: me (has Jordan)", "GET", "/api/handoff/me", tok="Phone", remote=True)
    both("pending: the phone sees the TV's request", "GET", "/api/handoff/pending", tok="Phone", remote=True)
    a = each(lambda n: call(n, "POST", "/api/handoff/approve", {"code": code[n][:3] + " " + code[n][3:], "profile": P0[n]}, token=servers[n]["tok"]["Phone"], remote=True))
    check("approve: the phone hands Jordan over", norm("py", list(a["py"])), norm("rs", list(a["rs"])))
    st = each(lambda n: call(n, "GET", "/api/handoff/request?id=" + rid[n], token=servers[n]["tok"]["TV"], remote=True))
    check("TV: status approved, with the profile", norm("py", list(st["py"])), norm("rs", list(st["rs"])))
    both("TV: me (has Jordan now)", "GET", "/api/handoff/me", tok="TV", remote=True)
    a = each(lambda n: call(n, "POST", "/api/handoff/approve", {"code": code[n], "profile": P0[n]}))
    check("approve: a used code is dead", norm("py", list(a["py"])), norm("rs", list(a["rs"])))
    both("devices view after hand-off", "GET", "/api/handoff/devices")

    # ---- deny
    r = each(lambda n: start(n, "TV", {"profile": P[n][1]}))
    check("TV asks for Kids", norm("py", list(r["py"])), norm("rs", list(r["rs"])))
    rid = {n: r[n][1].get("id", "") for n in servers}
    both("pending: the wanted profile is shown to this computer", "GET", "/api/handoff/pending")
    a = each(lambda n: call(n, "POST", "/api/handoff/deny", {"id": rid[n]}, token=servers[n]["tok"]["Phone"], remote=True))
    check("deny from the phone (same account)", norm("py", list(a["py"])), norm("rs", list(a["rs"])))
    st = each(lambda n: call(n, "GET", "/api/handoff/request?id=" + rid[n], token=servers[n]["tok"]["TV"], remote=True))
    check("TV: status denied", norm("py", list(st["py"])), norm("rs", list(st["rs"])))
    both("deny: unknown request", "POST", "/api/handoff/deny", {"id": "hnope"})
    both("ask for a profile that isn't here", "POST", "/api/handoff/request", {"profile": "p999"}, tok="TV", remote=True)

    # ---- wrong guesses kill a live code
    r = each(lambda n: start(n, "Phone"))
    rid = {n: r[n][1].get("id", "") for n in servers}
    for i in range(5):
        a = each(lambda n: call(n, "POST", "/api/handoff/approve", {"code": "000000" if code[n] != "000000" else "111111", "profile": P0[n]}))
        check("wrong code %d" % (i + 1), norm("py", list(a["py"])), norm("rs", list(a["rs"])))
    st = each(lambda n: call(n, "GET", "/api/handoff/request?id=" + rid[n], token=servers[n]["tok"]["Phone"], remote=True))
    check("phone: 5 wrong codes expire the request", norm("py", list(st["py"])), norm("rs", list(st["rs"])))

    # ---- roaming: export / find / import (including the other server's bundle)
    ex = each(lambda n: call(n, "GET", "/api/profiles/export?p=" + P0[n]))
    for n in servers:
        if ex[n][0] == 200:
            name_it(n, (ex[n][1]["bundle"].get("source") or {}).get("id"), "server")
    check("export Jordan", norm("py", list(ex["py"])), norm("rs", list(ex["rs"])))
    both("export: unknown profile", "GET", "/api/profiles/export?p=p999")
    each_call("export from the TV (it has Jordan)", "GET", lambda n: "/api/profiles/export?p=" + P0[n], tok="TV", remote=True)
    u = {n: (ex[n][1].get("bundle") or {}).get("uuid", "") if ex[n][0] == 200 else "" for n in servers}
    f = each(lambda n: call(n, "GET", "/api/profiles/find?uuid=" + u[n]))
    check("find: known here", norm("py", list(f["py"])), norm("rs", list(f["rs"])))
    both("find: bad uuid", "GET", "/api/profiles/find?uuid=xyz")
    both("find: unknown uuid", "GET", "/api/profiles/find?uuid=" + "ab" * 16)
    I = "/api/profiles/import"
    both("import: not a bundle", "POST", I, {"bundle": {"kind": "other"}})
    both("import: newer version", "POST", I, {"bundle": {"kind": "nimbus-profile", "v": 2}})
    both("import: damaged id", "POST", I, {"bundle": {"kind": "nimbus-profile", "v": 1, "uuid": "x"}})
    both("import: no name", "POST", I, {"bundle": {"kind": "nimbus-profile", "v": 1, "uuid": "cd" * 16, "name": "  "}})
    both("import: not JSON object", "POST", I, [1, 2])
    tampered = {n: dict(ex[n][1]["bundle"], name="Changed") for n in servers if ex[n][0] == 200}
    if len(tampered) == 2:
        a = each(lambda n: call(n, "POST", I, {"bundle": tampered[n]}))
        check("import: a changed bundle from this server is refused", norm("py", list(a["py"])), norm("rs", list(a["rs"])))
    a = each(lambda n: call(n, "POST", I, {"bundle": ex[n][1]["bundle"]}))
    check("import: own bundle merges into the same profile", norm("py", list(a["py"])), norm("rs", list(a["rs"])))
    # the cross-server case: Python's bundle into Rust and Rust's into Python (servers never talk; the client carries it)
    other = {"py": "rs", "rs": "py"}
    for n in servers:
        b = ex[other[n]][1]["bundle"]
        name_it(n, b["uuid"], "uuid-foreign")
        name_it(n, (b.get("source") or {}).get("id"), "server-foreign")
    fresh = {}
    for n in servers:
        b = dict(ex[other[n]][1]["bundle"], uuid=("ef" * 16), name="Guest", portable=[
            {"k": "list/l1", "v": {"name": "Weekend"}, "t": 1000}, {"k": "rating/movie:603", "v": 9, "t": 1200},
            {"k": "progress/x", "v": 1, "t": 5}, {"k": "pref/theme", "v": "dark", "t": True}])
        b.pop("avatar", None)
        fresh[n] = b
    a = each(lambda n: call(n, "POST", I, {"bundle": fresh[n]}))
    for n in servers:
        if a[n][0] == 200:
            name_it(n, a[n][1]["profile"].get("id"), "guest-id")
    check("import: the other server's bundle makes a new profile", norm("py", list(a["py"])), norm("rs", list(a["rs"])))
    a = each(lambda n: call(n, "POST", I, {"bundle": fresh[n]}))
    check("import: same bundle again merges (nothing new)", norm("py", list(a["py"])), norm("rs", list(a["rs"])))
    both("profiles after import", "GET", "/api/profiles")
    a = each(lambda n: call(n, "POST", I, {"bundle": fresh[n], "into": "p999"}))
    check("import into someone else's profile", norm("py", list(a["py"])), norm("rs", list(a["rs"])))
    both("import from a device without sign-in", "POST", I, {"bundle": {"kind": "nimbus-profile"}}, remote=True)
finally:
    for n, srv in servers.items():
        srv["proc"].terminate()
        try:
            srv["proc"].wait(10)
        except Exception:
            srv["proc"].kill()
    if bad:
        for n, srv in servers.items():
            print("---- %s server log (tail)" % n)
            print("".join(open(srv["dir"] / "server.log", errors="replace").readlines()[-25:]))
print("handoff diff: %d passed, %d failed" % (ok, bad))
sys.exit(1 if bad else 0)
