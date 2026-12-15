"""Watch parties (Rust only; party.rs): host / join by 6-digit code, at most 6 people, host-only settings, playback
permissions, shared clock, long-poll wake-ups, code-guessing limit, token theft, kick / transfer / end revoking access.

    NIMBUS_SERVER_BIN=../target/release/nimbus-server python3 party_test.py
"""
import http.client, json, os, re, sys, urllib.parse
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import harness as H

if not H.BIN:
    print("parties are Rust only: set NIMBUS_SERVER_BIN to the Rust server"); sys.exit(2)
MP, SP = 9971, 8971
PASS = FAIL = 0
FAILS = []
def ok(name, cond, extra=""):
    global PASS, FAIL
    if cond: PASS += 1; print("  ok  ", name)
    else: FAIL += 1; FAILS.append(name); print("  FAIL", name, extra)

LAN = {"Host": "192.168.1.50:%d" % SP}
def req(method, path, body=None, token=None, headers=None, raw=False):
    h = http.client.HTTPConnection("127.0.0.1", SP, timeout=60)
    hd = dict(LAN if headers is None else headers)
    data = None
    if method == "POST":
        data = json.dumps(body if body is not None else {}).encode(); hd["Content-Type"] = "application/json"
    if token: hd["Authorization"] = "Bearer " + token
    try:
        h.request(method, urllib.parse.quote(path, safe="/?&=%"), body=data, headers=hd)
        r = h.getresponse(); b = r.read(400000); st = r.status; hdrs = {k.lower(): v for k, v in r.getheaders()}
    finally:
        h.close()
    if raw: return st, b, hdrs
    try: j = json.loads(b or b"null")
    except Exception: j = {"_raw": b[:80]}
    return st, j
def local(method, path, body=None, raw=False):
    return req(method, path, body, headers={}, raw=raw)

import threading, time

def main():
    H.start_mock(MP)
    app, env = H.make_app("party", MP, extra_cfg={"auto_rename": False})
    H.start_server(app, env, SP)
    try:
        st, j = local("POST", "/api/auth/setup", {"name": "Owner", "password": "correct horse", "serverName": "QA"})
        assert st == 200, (st, j)
        local("POST", "/api/handoff/settings", {"newDevices": "all"})
        st, j = local("POST", "/api/pair/start", {})
        st, j = req("POST", "/api/pair/claim", {"code": j["code"], "deviceName": "owner-phone", "platform": "android"})
        O = j["token"]
        toks, pids = {"own": O}, {}
        st, j = req("POST", "/api/profiles", {"action": "create", "name": "Host", "color": 1, "face": 2}, token=O); assert st == 200, (st, j)
        pids["own"] = j["profiles"][-1]["id"]
        def invite(key, name):
            st, j = local("POST", "/api/users", {"name": name, "role": "member"}); assert st == 200, (st, j)
            st, j = req("POST", "/api/auth/invite/accept", {"code": j["invite"]["code"], "name": name, "password": "password " + name, "deviceName": key + "-dev", "platform": "web"})
            assert st == 200, (st, j)
            toks[key] = j["token"]
            st, j = req("POST", "/api/profiles", {"action": "create", "name": name[:8], "color": 2, "face": 3}, token=toks[key]); assert st == 200, (st, j)
            pids[key] = j["profiles"][-1]["id"]
        for k in "abcdefg": invite(k, "Guest" + k.upper())
        P = lambda k: ("?p=" + pids[k]) if pids.get(k) else ""

        print("== clock / sign-in")
        st, j = req("GET", "/api/party/clock")
        ok("signed out: refused", st == 401, (st, j))
        st, j = req("GET", "/api/party/clock", token=O)
        ok("clock is server time in ms", st == 200 and abs(j["t"] / 1000 - time.time()) < 5, j)

        print("== host and join")
        st, h = req("POST", "/api/party/host" + P("own"), {}, token=O)
        ok("host gets a 6-digit code and a token", st == 200 and len(h.get("code", "")) == 6 and h["code"].isdigit() and h.get("token") and h["host"] is True, (st, h))
        code, HT = h["code"], h["token"]
        st, a = req("POST", "/api/party/join" + P("a"), {"code": code}, token=toks["a"])
        ok("guest joins with the code", st == 200 and len(a["members"]) == 2 and a["host"] is False, (st, a))
        ok("guest sees the host's profile name, not the code", a["code"] == "" and any(m["host"] and m["name"] for m in a["members"]), a)
        AT = a["token"]
        st, j = req("POST", "/api/party/join" + P("b"), {"code": code[:3] + " " + code[3:]}, token=toks["b"])
        ok("code with a space still works", st == 200, (st, j))
        BT = j.get("token")
        gt = {}
        for k in "cde":
            st, j = req("POST", "/api/party/join" + P(k), {"code": code}, token=toks[k]); gt[k] = j.get("token")
        ok("six people fit", st == 200 and len(j["members"]) == 6, (st, j))
        st, j = req("POST", "/api/party/join" + P("f"), {"code": code}, token=toks["f"])
        ok("the seventh is refused: full", st == 409, (st, j))

        print("== red team")
        st, j = req("GET", "/api/party/mine?token=" + AT, token=toks["b"])
        ok("someone else's token is refused", st == 403, (st, j))
        st, j = req("POST", "/api/party/manage", {"token": AT, "action": "end"}, token=toks["a"])
        ok("guest can't end the party", st == 403, (st, j))
        st, j = req("POST", "/api/party/manage", {"token": AT, "action": "transfer", "who": a["me"]}, token=toks["a"])
        ok("guest can't make themself leader", st == 403, (st, j))
        st, j = req("POST", "/api/party/act", {"token": AT, "action": "media", "titleId": "x"}, token=toks["a"])
        ok("guest can't pick a title by default", st == 403, (st, j))
        st, j = req("POST", "/api/party/act", {"token": HT, "action": "play"}, token=O)
        ok("nothing to play yet", st == 403, (st, j))
        wrong = [c for c in ("%06d" % i for i in range(1000000)) if c != code]
        codes = []
        for i in range(10):
            st, j = req("POST", "/api/party/join" + P("g"), {"code": wrong[i * 7919 % len(wrong)]}, token=toks["g"]); codes.append(st)
        ok("wrong codes: 404 then rate-limited (429)", codes[:8] == [404] * 8 and codes[8] == 429, codes)
        st, j = req("POST", "/api/party/join" + P("g"), {"code": code}, token=toks["g"])
        ok("even the right code is refused while limited", st == 429, (st, j))

        print("== playback")
        st, j = req("POST", "/api/party/act", {"token": HT, "action": "media", "titleId": "movie-1", "epId": "", "at": 0}, token=O)
        ok("host starts a title: loading for everyone", st == 200 and j["play"]["state"] == "loading" and j["play"]["seq"] == 1, (st, j))
        ok("waiting lists the people still buffering", len(j["play"]["waiting"]) >= 5, j["play"])
        st, j = req("POST", "/api/party/act", {"token": AT, "action": "pause"}, token=toks["a"])
        ok("guest can't control playback by default", st == 403, (st, j))
        v0 = j.get("version", 0)
        st, j = req("GET", "/api/party/mine?token=" + AT, token=toks["a"]); v0 = j["version"]
        for tk, who in ((HT, "own"), (AT, "a"), (BT, "b")) + tuple((gt[k], k) for k in "cde"):
            req("POST", "/api/party/beat", {"token": tk, "ready": 1}, token=toks[who])
        t0, j, st = time.time(), {}, 0
        while time.time() - t0 < 5:   # each long-poll answers at the next change; the last ready one starts playback
            st, j = req("GET", "/api/party/events?token=%s&since=%d" % (AT, v0), token=toks["a"])
            if st != 200 or j["play"]["state"] == "playing": break
            v0 = j["version"]
        ok("playback starts as soon as everyone is ready", st == 200 and j["play"]["state"] == "playing" and time.time() - t0 < 3, (st, j.get("play")))
        st, j2 = req("GET", "/api/party/mine?token=" + AT, token=toks["a"]); v1 = j2["version"]
        got = {}
        def poll():
            t = time.time(); got["r"] = req("GET", "/api/party/events?token=%s&since=%d" % (AT, v1), token=toks["a"]); got["dt"] = time.time() - t
        th = threading.Thread(target=poll); th.start(); time.sleep(0.6)
        req("POST", "/api/party/act", {"token": HT, "action": "pause"}, token=O)
        th.join(25)
        ok("long-poll wakes at once on a leader's action", got.get("r", (0,))[0] == 200 and got["r"][1]["play"]["state"] == "paused" and got["dt"] < 1.5, (got.get("dt"), (got.get("r") or (0, {}))[1].get("play")))
        req("POST", "/api/party/act", {"token": HT, "action": "play"}, token=O)
        ok("start is scheduled ~1 s after the server's now", 800 <= j["play"]["ref"] - j["now"] <= 1100 or j["play"]["ref"] <= j["now"], j["play"])
        req("POST", "/api/party/manage", {"token": HT, "action": "settings", "anyoneControl": True}, token=O)
        st, j = req("POST", "/api/party/act", {"token": AT, "action": "seek", "pos": 120}, token=toks["a"])
        # a seek while playing is a sync point: everyone holds at 120 until all have buffered there
        ok("with 'anyone can control' a guest can seek", st == 200 and j["play"]["pos"] == 120 and j["play"]["seq"] == 2, (st, j))
        ok("a seek while playing waits for everyone to buffer", j["play"]["state"] == "loading" and j["play"]["resume"] == "playing", j.get("play"))
        st, j = req("POST", "/api/party/act", {"token": AT, "action": "subs", "value": {"track": 2, "offset": -0.5}}, token=toks["a"])
        ok("subtitle choice is shared", st == 200 and j["play"]["subs"] == {"track": 2, "offset": -0.5}, j.get("play"))
        st, j = req("POST", "/api/party/act", {"token": AT, "action": "rate", "rate": 7}, token=toks["a"])
        ok("silly speed refused", st == 403 or st == 400, (st, j))
        st, j = req("POST", "/api/party/act", {"token": AT, "action": "media", "titleId": "movie-2"}, token=toks["a"])
        ok("picking still needs 'guests pick'", st == 403, (st, j))
        st, j = req("POST", "/api/party/act", {"token": HT, "action": "stop"}, token=O)
        ok("leader closing the player stops it for everyone", st == 200 and j["play"]["state"] == "idle" and not j["play"]["titleId"], (st, j.get("play")))
        req("POST", "/api/party/act", {"token": HT, "action": "media", "titleId": "movie-1"}, token=O)

        print("== leader tools")
        st, j = req("POST", "/api/party/manage", {"token": HT, "action": "kick", "who": a["me"]}, token=O)
        ok("leader removes a guest", st == 200 and len(j["members"]) == 5, (st, j))
        st, j = req("GET", "/api/party/mine?token=" + AT, token=toks["a"])
        ok("removed guest's token is dead and says why", st == 410 and "removed" in j.get("reason", ""), (st, j))
        st, j = req("GET", "/api/party/mine?token=" + BT, token=toks["b"]); bid = j["me"]
        st, j = req("POST", "/api/party/manage", {"token": HT, "action": "transfer", "who": bid}, token=O)
        ok("leader hands over", st == 200 and j["host"] is False and j["leader"] == bid, (st, j))
        st, j = req("POST", "/api/party/manage", {"token": HT, "action": "end"}, token=O)
        ok("old leader can't end it any more", st == 403, (st, j))
        st, j = req("GET", "/api/party/mine?token=" + BT, token=toks["b"])
        ok("new leader sees the code", st == 200 and j["code"] == code, j)
        st, j = req("POST", "/api/party/manage", {"token": BT, "action": "end"}, token=toks["b"])
        ok("new leader ends the party", st == 200 and j.get("ended"), (st, j))
        st, j = req("GET", "/api/party/events?token=%s&since=0" % gt["c"], token=toks["c"])
        ok("everyone's access is revoked at once", st == 410 and "ended" in j.get("reason", ""), (st, j))
        st, j = req("POST", "/api/party/join" + P("f"), {"code": code}, token=toks["f"])
        ok("the code dies with the party", st == 404, (st, j))
    finally:
        H.stop_all()
    print("\n%d passed, %d failed" % (PASS, FAIL))
    for f in FAILS: print("  -", f)
    return 1 if FAIL else 0

if __name__ == "__main__":
    sys.exit(main())
