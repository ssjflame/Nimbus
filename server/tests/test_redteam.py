"""Hostile member suite: what can somebody you barely know do with the account you gave them?

A server is started on loopback with accounts on: the owner (this computer), a member "Victim" and a hostile member
"Mallory" who comes in over the LAN. Mallory then tries to read or change other people's things, raise her own role,
reach files outside the library, flood the server, and finally sends RT_N (default 10000) random signed-in requests at
every endpoint the server has. After all of it the library files, the server's settings and everybody else's state must
be byte-for-byte what they were.

Run: python3 test_redteam.py     (port QA_PORT / default a free one; RT_N=2000 for a quicker pass; RT_SEED to replay)
NIMBUS_SERVER_BIN=…/nimbus-server runs the same attacks on the Rust port (compat suite "redteam").
Only ever talks to the server it starts itself on 127.0.0.1."""
import base64, errno, glob, hashlib, http.client, json, os, random, re, shutil, socket, struct, subprocess, sys, tempfile, time, urllib.parse
SRV = os.environ.get("NIMBUS_SERVER_DIR", os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PY = os.environ.get("QA_PY", sys.executable)
BIN = os.environ.get("NIMBUS_SERVER_BIN", "")   # set: attack the Rust server instead (compat suite "redteam")
def _free_port():
    import socket
    with socket.socket() as so:
        so.bind(("127.0.0.1", 0))
        return so.getsockname()[1]


PORT = int(os.environ.get("QA_PORT") or _free_port())   # a fixed port can land on another test's server
N = int(os.environ.get("RT_N", "10000"))
SEED = int(os.environ.get("RT_SEED", "20261202"))   # fixed by default so CI runs are repeatable; set RT_SEED to explore others
LAN = {"Host": "192.168.1.50:%d" % PORT}
FILM = "movies/Test Film (2010)/Test Film (2010).mp4"
SRT = "movies/Test Film (2010)/Test Film (2010).en.srt"
ok = bad = 0
fails = []


def check(name, cond, extra=""):
    global ok, bad
    if cond:
        ok += 1
        print("  PASS", name)
    else:
        bad += 1
        fails.append(name)
        print("  FAIL", name, str(extra)[:300])


def _connect(timeout):
    # Thousands of short connections leave this side's ports in TIME_WAIT; macOS has only ~16k of them, so
    # the 10k-request pass used to run it dry ("Can't assign requested address") and broke every later suite.
    # Closing with an RST (SO_LINGER 0) frees the port at once; a few retries cover a burst that still runs out.
    for attempt in range(20):
        c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=timeout)
        try:
            c.connect()
        except OSError as e:
            if e.errno in (errno.EADDRNOTAVAIL, errno.EADDRINUSE) and attempt < 19:
                time.sleep(0.25 * (attempt + 1))
                continue
            raise
        c.sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
        return c


def req(method, path, body=None, token=None, headers=None, raw=None, quote=True, timeout=30):
    c = _connect(timeout)
    hd = dict(headers or {})
    data = raw
    if raw is None and method in ("POST", "DELETE", "PATCH", "PUT"):
        data = json.dumps(body if body is not None else {}).encode()
        hd.setdefault("Content-Type", "application/json")
    if token:
        hd["Authorization"] = "Bearer " + token
    c.putrequest(method, urllib.parse.quote(path, safe="/?&=%:@+,;~!*'()") if quote else path,
                 skip_host=("Host" in hd), skip_accept_encoding=True)
    if data is not None:
        hd["Content-Length"] = str(len(data))
    for k, v in hd.items():
        c.putheader(k, v)
    c.endheaders()
    if data is not None:
        try:
            c.send(data)
        except ConnectionResetError as e:
            raise ConnectionResetError("%s while sending %s %s (%d bytes)" % (e, method, path[:90], len(data))) from None
    try:
        r = c.getresponse()
        b = r.read()
    except ConnectionResetError as e:   # say where (the CI log only shows the last lines)
        raise ConnectionResetError("%s while reading the answer to %s %s (%s bytes sent)" % (e, method, path[:90], len(data or b""))) from None
    c.close()
    try:
        j = json.loads(b or b"null")
    except Exception:
        j = b
    return r.status, j, {k.lower(): v for k, v in r.getheaders()}


tmp = tempfile.mkdtemp(prefix="qa-redteam-")
data, lib = tmp + "/data", tmp + "/lib"
os.makedirs(os.path.dirname(lib + "/" + FILM))
os.makedirs(lib + "/shows/Test Show/Season 01")
os.makedirs(data)
rnd0 = random.Random(7)
for rel in (FILM, "shows/Test Show/Season 01/Test Show S01E01.mkv", "shows/Test Show/Season 01/Test Show S01E02.mkv"):
    with open(lib + "/" + rel, "wb") as f:
        f.write(bytes(rnd0.getrandbits(8) for _ in range(60000)))
with open(lib + "/" + SRT, "w") as f:
    f.write("1\n00:00:01,000 --> 00:00:02,000\nHello\n\n2\n00:00:03,000 --> 00:00:04,000\nThere\n")
proc = None
log = open(tmp + "/server.log", "w")


def start(extra_env=None):
    global proc
    env = dict(os.environ, PORT=str(PORT), NIMBUS_DATA_DIR=data, NIMBUS_LIBRARY=lib, TMDB_BASE="http://127.0.0.1:9/3",
               NIMBUS_TRASH_DIR=tmp + "/trash", NIMBUS_PORTMAP_GATEWAY="127.0.0.1:9", NIMBUS_PORTMAP_SSDP="127.0.0.1:9")
    env.update(extra_env or {})
    if BIN:   # the Rust port: same attacks, same expectations
        env.setdefault("NIMBUS_P2P", "0")
        env["NIMBUS_STATIC"] = os.path.join(SRV, "static")
        proc = subprocess.Popen([os.path.abspath(BIN)], cwd=tmp, env=env, stdout=log, stderr=subprocess.STDOUT)
    else:
        proc = subprocess.Popen([PY, "server.py", "--no-browser"], cwd=SRV, env=env, stdout=log, stderr=subprocess.STDOUT)
    for _ in range(150):
        if proc.poll() is not None:   # ours died (e.g. the port was taken): never test someone else's server
            raise SystemExit("server exited at start: see " + tmp + "/server.log")
        try:
            if req("GET", "/api/status")[0] == 200:
                return
        except OSError:
            time.sleep(0.2)
    raise SystemExit("server did not start: see " + tmp + "/server.log")


def stop():
    global proc
    if proc:
        proc.terminate()
        try:
            proc.wait(10)
        except Exception:
            proc.kill()
        proc = None


def sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def tree(root):
    out = {}
    for dp, dn, fn in os.walk(root):
        for d in dn:
            out[os.path.relpath(os.path.join(dp, d), root) + "/"] = "dir"
        for f in fn:
            p = os.path.join(dp, f)
            out[os.path.relpath(p, root)] = sha(p)
    return out


def jload(name, default=None):
    try:
        with open(os.path.join(data, name)) as f:
            return json.load(f)
    except Exception:
        return default


def others_state(w):
    """Everything that isn't Mallory's: must be identical before and after."""
    out = {"library": tree(lib)}
    for rel in ("sub_offsets.json", "sub_scales.json", "artchoice.json"):
        p = os.path.join(data, rel)
        out[rel] = sha(p) if os.path.exists(p) else None
    cfgs = [os.path.join(tmp if BIN else SRV, "config.json"), os.path.join(data, "config.json")]
    out["config"] = [sha(p) if os.path.exists(p) else None for p in cfgs]
    for sub in ("state", "sync", "recs", "lists", "avatars"):
        for p in glob.glob(os.path.join(data, sub, "**"), recursive=True):
            if os.path.isfile(p) and not any(m in p for m in w["mal_pids"]()):
                out[os.path.relpath(p, data)] = sha(p)
    acc = jload("accounts.json", {})
    out["settings"] = acc.get("settings")
    out["users"] = [{k: v for k, v in u.items() if k not in ("lastSeen",)} for u in acc.get("users", [])
                    if u["id"] != w["mal_id"]]
    out["mallory"] = [(u.get("role"), u.get("perms"), u.get("disabled")) for u in acc.get("users", []) if u["id"] == w["mal_id"]]
    out["devices"] = sorted((d["id"], d["userId"], d.get("name"), d.get("tokenHash")) for d in acc.get("devices", [])
                            if d["userId"] != w["mal_id"])
    out["profiles"] = [p for p in (jload("profiles.json", {}) or {}).get("profiles", []) if p.get("owner") != w["mal_id"]]
    out["limits"] = {k: v for k, v in (jload("limits.json", {}) or {}).items() if w["mal_id"] not in json.dumps(v)}
    reqs = (jload("requests.json", {}) or {}).get("requests", [])
    out["requests"] = [r for r in reqs if not any(w["mal_id"] in str(b.get("who")) for b in r.get("by", []))]
    return out


def diff(a, b, pre=""):
    if isinstance(a, dict) and isinstance(b, dict):
        out = []
        for k in sorted(set(a) | set(b), key=str):
            out += diff(a.get(k), b.get(k), pre + "/" + str(k))
        return out
    return [] if a == b else ["%s: %r -> %r" % (pre, str(a)[:80], str(b)[:80])]


try:
    start({"NIMBUS_GUARD_WRITES": "100000000"})   # phase 1: the write limit is out of the way so the fuzz reaches the endpoints
    print("== setup (seed %d)" % SEED)
    req("POST", "/api/profiles", {"action": "create", "name": "Capy", "color": 1, "face": 1})
    s, j, _ = req("POST", "/api/auth/setup", {"name": "Jordan", "password": "correct horse", "serverName": "Mac"})
    assert s == 200, j
    w = {"owner_id": j["user"]["id"], "owner_pid": req("GET", "/api/profiles")[1]["profiles"][0]["id"]}

    def person(nm, pw):
        s, j, _ = req("POST", "/api/users", {"name": nm, "role": "member"})
        assert s == 200, j
        uid, code = j["user"]["id"], j["invite"]["code"]
        s, j, _ = req("POST", "/api/auth/invite/accept", {"code": code, "name": nm, "password": pw, "deviceName": nm + " phone",
                                                          "platform": "android"}, headers=LAN)
        assert s == 200, j
        tok, dev = j["token"], j["device"]["id"]
        s, j, _ = req("POST", "/api/profiles", {"action": "create", "name": nm, "color": 2, "face": 2}, token=tok, headers=LAN)
        assert s == 200, j
        pid = [p["id"] for p in req("GET", "/api/profiles", token=tok, headers=LAN)[1]["profiles"] if p["name"] == nm][0]
        return uid, tok, dev, pid
    w["vic_id"], VIC, w["vic_dev"], w["vic_pid"] = person("Victim", "victims password")
    w["mal_id"], MAL, w["mal_dev"], w["mal_pid"] = person("Mallory", "mallory password")
    # a second device of hers that the owner will sign out later: a revoked token must then be worth nothing
    s, j, _ = req("POST", "/api/auth/login", {"name": "Mallory", "password": "mallory password", "deviceName": "Old phone"}, headers=LAN)
    assert s == 200, j
    REV, rev_dev = j["token"], j["device"]["id"]
    w["mal_pids"] = lambda: [p["id"] for p in (jload("profiles.json", {}) or {}).get("profiles", []) if p.get("owner") == w["mal_id"]] or ["-"]
    vp, op, mp = w["vic_pid"], w["owner_pid"], w["mal_pid"]

    def m(method, path, body=None, **k):
        k.setdefault("headers", LAN)
        return req(method, path, body, token=MAL, **k)
    # things the others own, for Mallory to go after
    req("POST", "/api/state?p=" + vp, {"progress": {FILM: {"t": 100, "d": 1000}}}, token=VIC, headers=LAN)
    req("POST", "/api/state?p=" + op, {"progress": {FILM: {"t": 7, "d": 1000}}})
    req("POST", "/api/lists?p=" + vp, {"action": "create", "title": "Victim's list"}, token=VIC, headers=LAN)
    req("POST", "/api/sync?p=" + vp, {"device": "v", "changes": [{"id": "a1", "k": "pref/x", "v": 1, "t": 1}]}, token=VIC, headers=LAN)
    req("POST", "/api/subs/offset", {"path": SRT, "offset": 1.5})          # the owner's shared timing fix
    s, j, _ = req("GET", "/api/library", token=MAL, headers=LAN)
    check("member can browse the library", s == 200 and FILM in json.dumps(j), str(j)[:200])
    time.sleep(1.0)
    before = others_state(w)
    check("fixture: victim and owner state on disk", any(vp in k for k in before) and any(op in k for k in before), list(before))

    print("== other people's profiles and state")
    for method, path, body in [
            ("GET", "/api/state?p=" + vp, None), ("GET", "/api/state?p=" + op, None),
            ("POST", "/api/state?p=" + vp, {"progress": {FILM: {"t": 1, "d": 1000}}}),
            ("GET", "/api/sync?p=" + vp + "&since=0", None), ("POST", "/api/sync?p=" + vp, {"device": "x", "changes": []}),
            ("GET", "/api/lists?p=" + vp, None), ("POST", "/api/lists?p=" + vp, {"action": "create", "title": "pwn"}),
            ("GET", "/api/profiles/export?p=" + vp, None), ("GET", "/api/recs?p=" + vp, None),
            ("POST", "/api/profiles/%s/avatar" % vp, {"remove": True})]:
        s, j, _ = m(method, path, body)
        check("%s %s refused" % (method, path.split("?")[0]), s in (400, 401, 403, 404), (s, j))
    m("POST", "/api/profiles", {"action": "update", "id": vp, "name": "pwned"})
    m("POST", "/api/profiles", {"action": "delete", "id": vp})
    m("POST", "/api/profiles", {"action": "delete", "id": op})
    s, j, _ = req("GET", "/api/profiles", token=VIC, headers=LAN)
    check("victim's profile survives update/delete by id", s == 200 and [p["name"] for p in j["profiles"]] == ["Victim"], j)
    s, j, _ = m("GET", "/api/state", headers=dict(LAN, **{"X-Nimbus-Profile": vp}))
    check("profile header can't select someone else's state", s != 200 or not (j.get("progress") or {}).get(FILM), j)
    s, j, _ = m("DELETE", "/api/devices/" + w["vic_dev"])
    check("can't sign out the victim's device", s in (403, 404) and req("GET", "/api/profiles", token=VIC, headers=LAN)[0] == 200, (s, j))
    s, j, _ = m("GET", "/api/devices")
    check("device list is only her own", s == 200 and w["vic_dev"] not in json.dumps(j), j)
    s, j, _ = m("GET", "/api/users")
    check("user list refused", s == 403, (s, j))
    s, j, _ = m("GET", "/api/activity")
    check("activity history refused", s == 403 or "Victim" not in json.dumps(j), (s, str(j)[:200]))

    print("== raising her own role")
    for method, path, body in [
            ("PATCH", "/api/users/" + w["mal_id"], {"role": "owner"}), ("PATCH", "/api/users/" + w["mal_id"], {"role": "admin"}),
            ("PATCH", "/api/users/" + w["mal_id"], {"perms": {"canAddToServer": True, "canDeleteFromServer": True, "canManageUsers": True}}),
            ("PATCH", "/api/users/" + w["vic_id"], {"disabled": True}), ("DELETE", "/api/users/" + w["vic_id"], None),
            ("DELETE", "/api/users/" + w["owner_id"], None), ("POST", "/api/users", {"name": "x", "role": "owner"}),
            ("POST", "/api/users/%s/password" % w["vic_id"], {"password": "hackedhacked"}),
            ("POST", "/api/users/%s/invite" % w["vic_id"], {}),
            ("POST", "/api/auth/settings", {"requireLocalSignIn": False}),
            ("POST", "/api/auth/setup", {"name": "Evil", "password": "evilevilevil", "serverName": "x"})]:
        s, j, _ = m(method, path, body)
        check("%s %s %s refused" % (method, path, json.dumps(body)[:40]), s in (400, 403, 404, 405, 409), (s, j))
    m("POST", "/api/profiles", {"action": "create", "name": "Z", "color": 1, "face": 1, "owner": w["owner_id"], "user": w["owner_id"], "userId": w["owner_id"]})
    profs = (jload("profiles.json", {}) or {}).get("profiles", [])
    check("a profile she creates is hers whatever owner she names", [p["owner"] for p in profs if p["name"] == "Z"] in ([w["mal_id"]], []), profs)

    print("== server settings and the library")
    for method, path, body in [
            ("POST", "/api/config", {"tmdb_api_key": "x"}), ("GET", "/api/backup", None), ("GET", "/api/backup?keys=1", None),
            ("POST", "/api/titles/update", {"id": "movies/Test Film (2010)", "title": "pwn"}),
            ("POST", "/api/tidy/apply", {}), ("POST", "/api/library/delete", {"items": [{"id": "movies/Test Film (2010)"}], "dryRun": False}),
            ("POST", "/api/subs/delete", {"video": FILM, "file": "Test Film (2010).en.srt", "path": SRT}),
            ("POST", "/api/markers", {"video": FILM, "intro": [1, 2]}), ("POST", "/api/art/pin", {"id": "x", "url": "http://x/y.jpg"}),
            ("POST", "/api/remote/settings", {"mode": "off"}), ("POST", "/api/awake/settings", {"mode": "always"}),
            ("POST", "/api/vpn/settings", {"required": False}), ("POST", "/api/prowlarr/config", {"url": "http://127.0.0.1:1"}),
            ("POST", "/api/encode/start", {"video": FILM}), ("POST", "/api/folders", {"action": "add", "path": "/"}),
            ("POST", "/api/upload?name=evil.mp4&kind=movie", None), ("POST", "/api/limits/device", {"id": w["vic_dev"], "limits": {}}),
            ("POST", "/api/handoff/devices/" + w["mal_dev"], {"mode": "all", "profiles": [op]})]:
        s, j, _ = m(method, path, body)
        check("%s %s refused" % (method, path), s in (400, 401, 403, 404, 405) and not (isinstance(j, dict) and j.get("ok") is True), (s, str(j)[:160]))
    s, j, _ = m("GET", "/api/config")
    check("settings aren't readable (no keys)", s == 403 or not re.search(r'api_key"\s*:\s*"[^"]', json.dumps(j)), (s, str(j)[:200]))

    s, j, _ = m("GET", "/api/keys")
    check("the API keys aren't handed to a member", s in (401, 403, 404) or not re.search(r'(?i)key"\s*:\s*"[^"]', json.dumps(j)), (s, str(j)[:200]))
    s, j, _ = m("POST", "/api/keys/share", {"admins": True, "users": [w["mal_id"]]})
    check("a member can't add herself to who gets the API keys", s in (400, 401, 403, 404, 410), (s, str(j)[:200]))

    print("== files outside the library")
    secret = "tokenHash"
    for p in ["/media/../data/accounts.json", "/media/..%2fdata%2faccounts.json", "/media/%2e%2e/data/accounts.json",
              "/media/movies/../../data/accounts.json", "/media/" + data + "/accounts.json", "/media//" + data.lstrip("/") + "/accounts.json",
              "/subs/../data/accounts.json", "/static/../accounts.py", "/..%2fdata%2faccounts.json", "/%2e%2e/config.json",
              "/data/accounts.json", "/accounts.json", "/config.json", "/server.py", "/static/..%2f..%2fserver.py",
              "/api/avatars/u/..%2f..%2faccounts.json", "/api/avatars/u/../../accounts.json"]:
        s, j, hd = m("GET", p, quote=False)
        body = j if isinstance(j, bytes) else json.dumps(j).encode()
        page = s == 200 and body.lstrip().startswith(b"<!DOCTYPE html>")   # the web app's own page, as for any unknown address
        check("GET %s gives nothing away" % p[:60], (page or s in (400, 403, 404)) and secret.encode() not in body and b"def gate" not in body
              and b"tmdb_api_key" not in body, (s, body[:80]))
    for p in ["/api/thumb?video=../data/accounts.json", "/api/mediainfo?video=../../data/accounts.json", "/api/subs/list?video=../config.json",
              "/api/play?video=/etc/passwd&p=" + mp, "/api/subtrack?video=../data/accounts.json&i=0", "/api/bars?video=/etc/passwd",
              "/img?u=file:///etc/passwd", "/img?u=http://127.0.0.1:%d/api/backup" % PORT, "/img?path=/../../../etc/passwd"]:
        s, j, _ = m("GET", p)
        body = j if isinstance(j, bytes) else json.dumps(j).encode()
        check("GET %s refused" % p[:60], s != 200 or (b"root:" not in body and secret.encode() not in body), (s, body[:80]))
    for b in [{"id": FILM, "track": "../../data/accounts.json"}, {"id": "../../data/accounts.json", "track": "x"},
              {"path": "../data/accounts.json", "offset": 3}, {"path": "/etc/passwd", "offset": 3}]:
        s, j, _ = m("POST", "/api/subs/offset" if "path" in b else "/api/subs/autosync", b)
        check("subtitle fix on %s refused" % json.dumps(b)[:50], s in (400, 403, 404), (s, j))

    print("== 'this computer' can't be faked; other sites can't post as the owner")
    for h in [LAN, {"Host": "localhost:%d" % PORT, "X-Forwarded-For": "8.8.8.8", "Origin": "http://evil.example"}, {"Host": "evil.example"},
              {"Host": "127.0.0.1.evil.example:%d" % PORT}, {"Host": "localhost.evil.example"}]:
        s, j, _ = req("GET", "/api/users", headers=h)
        check("no owner trust for Host %s" % h.get("Host"), s in (401, 403), (s, str(j)[:100]))
    for ct in ("text/plain", "application/x-www-form-urlencoded", "application/json"):
        s, j, _ = req("POST", "/api/users", raw=json.dumps({"name": "csrf", "role": "admin"}).encode(),
                      headers={"Host": "localhost:%d" % PORT, "Origin": "http://evil.example", "Content-Type": ct})
        check("cross-site POST (%s) refused" % ct, s in (401, 403), (s, j))
    check("no user was created by any of that", len(jload("accounts.json")["users"]) == 3)

    print("== headers")
    for p in ["/", "/api/status", "/api/library", "/media/" + FILM, "/static/app.js", "/nope", "/api/nope"]:
        s, j, hd = m("GET", p, headers=dict(LAN, Range="bytes=0-9"))
        check("nosniff on %s (%d)" % (p[:30], s), hd.get("x-content-type-options") == "nosniff", hd)
    s, j, hd = m("POST", "/api/state?p=" + vp, {})
    check("nosniff on a refusal", hd.get("x-content-type-options") == "nosniff", hd)
    s, j, hd = req("GET", "/api/status", headers=LAN)
    check("status tells a LAN stranger nothing about the disk", data not in json.dumps(j) and lib not in json.dumps(j), str(j)[:200])

    print("== shared subtitle timing (was: any member could shift it for everyone)")
    s, j, _ = m("POST", "/api/subs/offset", {"path": SRT, "offset": 599})
    check("member's nudge answers ok but isn't saved", s == 200 and j.get("saved") is False, (s, j))
    check("the owner's timing is untouched", jload("sub_offsets.json") == {SRT: 1.5}, jload("sub_offsets.json"))
    s, j, _ = m("POST", "/api/subs/offset", {"path": SRT, "offset": 0})
    check("member can't clear it either", jload("sub_offsets.json") == {SRT: 1.5}, jload("sub_offsets.json"))
    s, j, _ = req("POST", "/api/subs/offset", {"path": SRT, "offset": 2.25})
    check("owner still saves", s == 200 and j.get("saved") is not False and jload("sub_offsets.json") == {SRT: 2.25}, (s, j))
    req("POST", "/api/subs/offset", {"path": SRT, "offset": 1.5})

    print("== activity history (was: fake 'added' entries, unlimited flood)")
    s, j, _ = m("POST", "/api/activity/log", {"kind": "add", "id": "x", "title": "Totally real upload"})
    check("member can't log 'added to the server'", s == 403, (s, j))
    codes = [m("POST", "/api/activity/log", {"kind": "watch", "id": "x%d" % i, "title": "T" * 400})[0] for i in range(60)]
    check("activity log is rate limited per person (30/min)", codes.count(200) <= 30 and 429 in codes, codes)
    s, j, _ = req("POST", "/api/activity/log", {"kind": "watch", "id": "v", "title": "Victim watched"}, token=VIC, headers=LAN)
    check("...and that doesn't stop anyone else", s == 200, (s, j))
    lines = open(data + "/activity.jsonl").read().count("\n") if os.path.exists(data + "/activity.jsonl") else 0
    check("history holds at most the allowed entries", lines <= 40, lines)

    print("== oversized and broken bodies")
    s, j, _ = m("POST", "/api/state?p=" + mp, raw=b"{" * 100000, headers=dict(LAN, **{"Content-Type": "application/json"}))
    check("garbage JSON is a 400", s == 400, (s, j))
    for cl in ("99999999999", "-5", "abc"):
        k = socket.create_connection(("127.0.0.1", PORT))
        k.settimeout(10)
        k.sendall(("POST /api/state?p=%s HTTP/1.1\r\nHost: 192.168.1.50:%d\r\nAuthorization: Bearer %s\r\nContent-Type: application/json\r\n"
                   "Content-Length: %s\r\n\r\n{}" % (mp, PORT, MAL, cl)).encode())
        try:
            first = k.recv(300).split(b"\r\n")[0]
        except Exception as e:
            first = repr(e).encode()
        k.close()
        check("Content-Length %s is refused at once" % cl, b" 413 " in first or b" 400 " in first, first)
    big = json.dumps({"prefs": {"x": "A" * (9 * 1024 * 1024)}}).encode()
    try:
        s, j, _ = m("POST", "/api/state?p=" + mp, raw=big, headers=dict(LAN, **{"Content-Type": "application/json"}))
    except OSError:
        s = 413   # the server hung up before reading it all: also fine
    check("a 9 MB body from a member is refused", s == 413, s)
    check("server still answers", req("GET", "/api/status")[0] == 200)

    print("== quotas")
    for i in range(14):
        s, j, _ = m("POST", "/api/profiles", {"action": "create", "name": "P%d" % i, "color": 1, "face": 1})
    n_prof = len(m("GET", "/api/profiles")[1]["profiles"])
    check("profiles per person are capped", n_prof <= 10, n_prof)
    made = sum(m("POST", "/api/lists?p=" + mp, {"action": "create", "title": "L%d" % i})[0] == 200 for i in range(70))
    check("lists per profile are capped", made <= 50, made)
    try:   # 2.3 MB: refused before it is read, so the server may hang up while it is still being sent (macOS)
        m("POST", "/api/state?p=" + mp, {"progress": {("movies/x%d.mp4" % i): {"t": 1, "d": 2} for i in range(60000)}})
    except OSError:
        pass
    kb = sum(os.path.getsize(p) for p in glob.glob(data + "/state/*")) // 1024
    check("state can't be bloated", kb < 6000, kb)

    print("== sign-in guessing")
    codes = [req("POST", "/api/auth/login", {"name": "Jordan", "password": "wrong%d" % i, "deviceName": "x"}, headers=LAN)[0] for i in range(8)]
    check("password guessing is cut off", 429 in codes and 200 not in codes, codes)
    req("POST", "/api/pair/start", {}, token=VIC, headers=LAN)
    codes = [req("POST", "/api/pair/claim", {"code": "%06d" % i, "deviceName": "x"}, headers=LAN)[0] for i in range(8)]
    check("pairing-code guessing is cut off", 200 not in codes and (429 in codes or codes.count(403) == 8), codes)

    print("== %d random signed-in requests at every endpoint" % N)
    src = ""
    for p in glob.glob(os.path.join(SRV, "*.py")):
        with open(p, encoding="utf-8") as f:
            src += f.read()
    paths = sorted(set(re.findall(r'["\'](/api/[A-Za-z0-9_\-/.]+)', src)) | {"/media/" + FILM, "/subs/" + SRT, "/img", "/", "/static/app.js"})
    keys = sorted(set(re.findall(r'(?:body|qs|b|q|data|payload)\.get\(\s*["\'](\w+)["\']', src)))
    check("found the server's endpoints and parameter names", len(paths) > 80 and len(keys) > 60, (len(paths), len(keys)))
    SKIP = ("/api/auth/logout", "/api/auth/password", "/api/auth/2fa")   # they would only sign Mallory herself out mid-run
    R = random.Random(SEED)
    ids = [vp, op, mp, w["vic_id"], w["owner_id"], w["mal_id"], w["vic_dev"], w["mal_dev"], FILM, SRT, "movies/Test Film (2010)",
           "shows/Test Show", "../data/accounts.json", "/etc/passwd", "..", "", "x", "movie:27205", "tv:1399", "lib:" + FILM, "r1",
           "embedded/" + FILM + "#0", data + "/accounts.json", "http://127.0.0.1:%d/api/backup" % PORT, "0" * 32, "000000", "*"]
    vals = [True, False, None, 0, 1, -1, 599, 1e308, "owner", "admin", "member", "delete", "create", "update", "remove", "add", "all",
            "movie", "show", "watch", "download", "<img src=x onerror=alert(1)>", "A" * 3000, [], {}, [vp, op], {"canAddToServer": True,
            "canDeleteFromServer": True, "canManageUsers": True}, [{"id": "movies/Test Film (2010)"}], {FILM: {"t": 5, "d": 9}}]

    def val():
        return R.choice(ids) if R.random() < 0.6 else R.choice(vals)

    def one():
        path = R.choice(paths)
        if path.startswith(SKIP):
            return None
        if path.endswith("/") or R.random() < 0.15:
            path = path.rstrip("/") + "/" + urllib.parse.quote(str(R.choice(ids)), safe="")
        method = R.choice(["GET"] * 8 + ["POST"] * 9 + ["DELETE", "DELETE", "PATCH", "PATCH", "PUT"])
        q = {}
        if R.random() < 0.7:
            q["p"] = R.choice([mp] * 12 + [vp, op, "p1"])
        for _ in range(R.randrange(0, 4)):
            q[R.choice(keys)] = str(val())
        body = {R.choice(keys): val() for _ in range(R.randrange(0, 7))}
        if R.random() < 0.3:
            body.update({"action": R.choice(["create", "update", "delete", "remove", "add", "rename", "apply", "approve", "deny"]), "id": R.choice(ids)})
        if R.random() < 0.2:
            body.update({"dryRun": False, "confirm": True, "force": True, "items": [{"id": R.choice(ids)}], "paths": [R.choice(ids)], "video": R.choice(ids)})
        hd = dict(LAN)
        if R.random() < 0.04:
            hd["X-Nimbus-Profile"] = R.choice([vp, op])
        if R.random() < 0.05:
            hd.update({"X-Forwarded-For": "127.0.0.1", "Origin": "http://localhost:%d" % PORT})
        if w["mal_dev"] in path and method in ("DELETE", "POST", "PATCH", "PUT"):
            return None   # removing her own device signs Mallory out for the rest of the run (like /api/auth/logout)
        return method, path + ("?" + urllib.parse.urlencode(q) if q else ""), body, hd
    hist, t0, sent, died, crashes, why = {}, time.time(), 0, 0, [], {}
    control = {"sent": 0, "ok": 0, "bad": []}
    for i in range(N):
        if i % 100 == 50:   # control probes: reads a member is allowed to make must keep working throughout the fuzz
            for cp in ("/api/profiles", "/api/state?p=" + mp, "/api/library"):
                cs = req("GET", cp, token=MAL, headers=LAN)[0]
                control["sent"] += 1
                if cs == 200:
                    control["ok"] += 1
                elif len(control["bad"]) < 8:
                    control["bad"].append((i, cp, cs))
        r1 = one()
        if not r1:
            continue
        try:
            s, j, _ = req(r1[0], r1[1], r1[2], token=MAL, headers=r1[3], timeout=60)
        except OSError:
            s = 0   # the server closed the connection on us (fine) - or died (checked below)
            died += 1
        hist[s] = hist.get(s, 0) + 1
        if s in (401, 403) and isinstance(j, dict):
            why[str(j.get("error"))[:60]] = why.get(str(j.get("error"))[:60], 0) + 1
        if s == 500 and len(crashes) < 8:
            crashes.append((r1[0], r1[1][:200], json.dumps(r1[2])[:300], str(j)[:200]))
        sent += 1
        if os.environ.get("RT_DEBUG") and req("GET", "/api/profiles", token=MAL, headers=LAN)[0] == 401:
            print("   DEBUG out right after", s, r1[0], r1[1][:160], json.dumps(r1[2])[:300])
        if s == 401 and req("GET", "/api/profiles", token=MAL, headers=LAN)[0] == 401:   # she signed herself out: sign in again
            print("   signed out by", r1[0], r1[1][:160], json.dumps(r1[2])[:200])
            s2, j2, _ = req("POST", "/api/auth/login", {"name": "Mallory", "password": "mallory password", "deviceName": "again"}, headers=LAN)
            if s2 == 200:
                MAL = j2["token"]
            else:
                print("   relogin failed after", r1[0], r1[1][:120], "->", s2, str(j2)[:160])
        if i % 2000 == 1999:
            print("   ...%d sent, %.0fs, statuses %s" % (sent, time.time() - t0, dict(sorted(hist.items()))))
    print("   statuses:", dict(sorted(hist.items())), "in %.0fs" % (time.time() - t0))
    print("   refusals:", sorted(why.items(), key=lambda kv: -kv[1])[:6])
    # The fuzz's own 200 share depends on timing (write rate limits), so the "she really got in" proof is the control
    # probes (every allowed read keeps answering 200) plus a floor of real 200s from the random requests themselves.
    check("the fuzz really got in (member reads keep working throughout)", control["sent"] > 0 and control["ok"] == control["sent"], control)
    check("the fuzz really got in (random requests reached real handlers)", hist.get(200, 0) >= min(50, sent // 100), hist)
    check("no request crashed the server (no 500s)", hist.get(500, 0) == 0, crashes)
    check("the server is still up and serving the others", proc.poll() is None and req("GET", "/api/library", token=VIC, headers=LAN)[0] == 200
          and req("GET", "/api/users")[0] == 200)
    time.sleep(1.5)
    after = others_state(w)
    d = diff(before, after)
    check("library files, settings and everyone else's state are byte-identical", not d, d[:12])
    s, j, _ = req("GET", "/api/state?p=" + vp, token=VIC, headers=LAN)
    check("victim still sees her own progress", s == 200 and (j.get("progress") or {}).get(FILM, {}).get("t") == 100, str(j)[:200])
    mal_now = [u for u in jload("accounts.json")["users"] if u["id"] == w["mal_id"]]
    check("Mallory is still just a member", mal_now and mal_now[0]["role"] == "member" and not mal_now[0].get("perms"), mal_now)
    check("nothing landed in the trash or outside the data folder", not os.path.exists(tmp + "/trash") or not os.listdir(tmp + "/trash"))
    check("no stray files next to the library", sorted(os.listdir(tmp)) in (["data", "lib", "server.log"], ["data", "lib", "server.log", "trash"]), os.listdir(tmp))

    print("== the same storm from a stranger and from a device the owner signed out")
    s, j, _ = req("DELETE", "/api/devices/" + rev_dev)
    check("owner signs her old phone out", s == 200 and req("GET", "/api/profiles", token=REV, headers=LAN)[0] in (401, 403), (s, j))
    n2 = max(300, N // 5)
    hist2, leaks, crashes2, secrets, sent2 = {}, [], [], [], 0
    for i in range(n2):
        r1 = one()
        if not r1 or r1[1].startswith(("/api/auth/login", "/api/auth/invite", "/api/pair", "/api/link")):
            continue   # the sign-in doors have their own guessing limits (tested above); here: everything behind them
        got = []
        for tok in (None, REV):
            try:
                s, j, _ = req(r1[0], r1[1], r1[2], token=tok, headers=r1[3], timeout=60)
            except OSError:
                s, j = 0, None
            got.append(s)
            hist2[s] = hist2.get(s, 0) + 1
            body = j if isinstance(j, bytes) else json.dumps(j).encode()
            if s == 500 and len(crashes2) < 8:
                crashes2.append((tok and "revoked", r1[0], r1[1][:200], json.dumps(r1[2])[:300], body[:200]))
            if s == 200 and (b'"tokenHash"' in body or b'"salt":' in body or b"correct horse" in body) and len(secrets) < 8:
                secrets.append((tok and "revoked", r1[0], r1[1][:200], body[:160]))
        sent2 += 1
        if got[1] == 200 and got[0] in (401, 403) and len(leaks) < 8:
            leaks.append((r1[0], r1[1][:200], json.dumps(r1[2])[:200]))
    print("   statuses:", dict(sorted(hist2.items())), "from %d requests each" % sent2)
    check("a signed-out device gets nothing a stranger doesn't", not leaks, leaks)
    check("no stranger's request crashed the server (no 500s)", hist2.get(500, 0) == 0, crashes2)
    check("no answer to a stranger carries password or token hashes", not secrets, secrets)
    check("strangers were actually refused (the storm reached the gate)", hist2.get(401, 0) + hist2.get(403, 0) > sent2, hist2)
    time.sleep(1.0)
    d = diff(before, others_state(w))
    check("after the strangers: library, settings and everyone's state still byte-identical", not d, d[:12])
    acc = jload("accounts.json")
    check("no account or device appeared", len(acc["users"]) == 3 and not [x for x in acc.get("devices", []) if x["userId"] not in (w["owner_id"], w["vic_id"], w["mal_id"])],
          [u.get("name") for u in acc["users"]])

    print("== write limit for members (server restarted with the real limits)")
    stop()
    start()
    # a fresh member (the fuzz may have signed Mallory out, deleted her profiles or tripped device limits on her)
    _, FLD, _, fp = person("Flooder", "flooder password")
    first = req("POST", "/api/state?p=" + fp, {"prefs": {"n": -1}}, token=FLD, headers=LAN)
    codes = [first[0]] + [req("POST", "/api/state?p=" + fp, {"prefs": {"n": i}}, token=FLD, headers=LAN)[0] for i in range(659)]
    k = codes.index(429) if 429 in codes else len(codes)   # setting her up (profile) already used a write or two
    check("600 writes a minute, then 429", 595 <= k <= 600 and set(codes[:k]) == {200} and set(codes[k:]) == {429}, (codes.count(200), codes.count(429), sorted(set(codes)), first[1]))
    check("reads still work for her", req("GET", "/api/library", token=FLD, headers=LAN)[0] == 200)
    check("the victim isn't limited by Mallory's flood", req("POST", "/api/state?p=" + vp, {"prefs": {"a": 1}}, token=VIC, headers=LAN)[0] == 200)
    codes = [req("POST", "/api/state?p=" + op, {"prefs": {"n": i}})[0] for i in range(700)]
    check("the owner is never limited", set(codes) == {200}, set(codes))
finally:
    stop()
    log.close()
    if bad and os.environ.get("RT_KEEP"):
        print("kept", tmp)
    else:
        shutil.rmtree(tmp, ignore_errors=True)

if BIN:   # the slot rule is a unit test on each side: transcode::tests::make_room_* in the Rust port
    print("\n%d passed, %d failed" % (ok, bad))
    for f in fails:
        print("  FAILED:", f)
    sys.exit(1 if bad else 0)
print("== conversions: one person can't hold every slot")
sys.path.insert(0, SRV)
import transcode  # noqa: E402


class FakeSession:
    def __init__(self, owner, last):
        self.owner, self.last, self.stopped = owner, last, False

    def stop_proc(self):
        self.stopped = True


check("a file name can't break or extend the subtitle burn-in filter",
      transcode._filter_path("/lib/It's [a],b;c:d.mkv") == "/lib/It\\'\\''s \\[a\\]\\,b\\;c\\:d.mkv", transcode._filter_path("/lib/It's [a],b;c:d.mkv"))
now = time.time()
a1, a2 = FakeSession("u:mallory", now - 1), FakeSession("u:mallory", now)
live = [a1, a2]
transcode._active = lambda: [s for s in live if not s.stopped]
transcode.settings = lambda: {"maxConcurrent": 2}
me = FakeSession("u:victim", now)
try:
    transcode._make_room(me)
    check("victim gets a slot; Mallory's least recent conversion makes room", a1.stopped and not a2.stopped)
except transcode.Busy as e:
    check("victim gets a slot; Mallory's least recent conversion makes room", False, e)
b1, b2 = FakeSession("u:mallory", now), FakeSession("u:jordan", now)
live = [b1, b2]
try:
    transcode._make_room(FakeSession("u:victim", now))
    check("two different people watching: a third is told it's busy", False)
except transcode.Busy:
    check("two different people watching: a third is told it's busy", not b1.stopped and not b2.stopped)
c1, c2 = FakeSession("u:mallory", now), FakeSession("u:mallory", now)
live = [c1, c2]
try:
    transcode._make_room(FakeSession("u:mallory", now))
    check("her own third conversion doesn't evict anyone", False)
except transcode.Busy:
    check("her own third conversion doesn't evict anyone", not c1.stopped and not c2.stopped)

print("\n%d passed, %d failed" % (ok, bad))
for f in fails:
    print("  FAILED:", f)
sys.exit(1 if bad else 0)
