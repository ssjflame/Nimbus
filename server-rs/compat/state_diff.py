"""Differential test for profiles, state, ratings and lists: the same requests go to the Python server and to the
Rust server (each on its own fresh data folder) and every answer must match.

    NIMBUS_SERVER_BIN=../target/release/nimbus-server python3 state_diff.py

Ids made by the server (lists "l…", profiles "p…") are compared by order of appearance; clock values are ignored."""
import json, os, re, shutil, signal, subprocess, sys, time, urllib.request, urllib.error
from pathlib import Path
import oracle   # the 'py' side: the Python server, or its recorded answers (NIMBUS_ORACLE)

Q = Path(__file__).resolve().parent
ENV = Q / "env" / "statediff"
SERVER_DIR = Path(os.environ.get("NIMBUS_SERVER_DIR", str(Q.parent.parent / "server")))
BIN = os.environ.get("NIMBUS_SERVER_BIN", "")
PY = os.environ.get("QA_PY", sys.executable)
PORT = int(os.environ.get("STATEDIFF_PORT", "8795"))
P = "p123"
L = "/api/lists?p=" + P
S = "/api/state?p=" + P
V = {"Tailscale-Funnel-Request": "1"}       # a visitor (not this computer)

STEPS = [
    ("GET", S, None),
    ("GET", L, None),
    ("POST", L, {"action": "create", "title": "MCU", "subtitle": "In release order"}),
    ("POST", L, {"action": "create", "title": ""}),
    ("POST", L, {"action": "create", "title": "  spaced   out  ", "subtitle": "x" * 200}),
    ("POST", L, {"action": "add", "id": "{L1}", "key": "movie:10"}),
    ("POST", L, {"action": "add", "id": "{L1}", "key": "movie:11"}),
    ("POST", L, {"action": "add", "id": "{L1}", "key": "movie:12"}),
    ("POST", L, {"action": "add", "id": "{L1}", "key": "movie:11"}),
    ("POST", L, {"action": "add", "ids": ["{L1}", "{L2}", "nope"], "key": "tv:5"}),
    ("POST", L, {"action": "move", "id": "{L1}", "key": "movie:12", "to": 2}),
    ("POST", L, {"action": "move", "id": "{L1}", "key": "movie:12", "to": 99}),
    ("POST", L, {"action": "move", "id": "{L1}", "key": "movie:12", "to": -3}),
    ("POST", L, {"action": "move", "id": "{L1}", "key": "nope", "to": 0}),
    ("POST", L, {"action": "set", "key": "movie:10", "ids": ["mylist"]}),
    ("POST", L, {"action": "set", "key": "movie:77", "ids": ["mylist", "{L1}", "{L2}"]}),
    ("POST", L, {"action": "set", "key": "movie:77", "ids": []}),
    ("POST", L, {"action": "rename", "id": "{L1}", "title": "Marvel", "subtitle": ""}),
    ("POST", L, {"action": "rename", "id": "nope", "title": "x"}),
    ("POST", L, {"action": "rename", "id": "mylist", "title": "Mine"}),
    ("POST", L, {"action": "home", "id": "{L1}", "on": True}),
    ("POST", L, {"action": "home", "id": "{L1}", "on": False}),
    ("POST", L, {"action": "home", "id": "{L2}"}),
    ("POST", L, {"action": "create", "title": "Watch soon"}),
    ("POST", L, {"action": "reorderLists", "ids": ["{L3}", "{L1}", "mylist"]}),
    ("POST", L, {"action": "reorderLists", "ids": "nope"}),
    ("POST", L, {"action": "delete", "id": "mylist"}),
    ("POST", L, {"action": "delete", "id": "{L3}"}),
    ("POST", L, {"action": "delete", "id": "{L3}"}),
    ("POST", L, {"action": "update", "id": "{L1}", "prioList": True, "noRecs": False}),
    ("POST", L, {"action": "prio", "id": "{L1}", "key": "movie:11", "on": True}),
    ("POST", L, {"action": "add", "id": "{L1}", "key": "movie:11"}),
    ("POST", L, {"action": "add", "id": "{L1}", "key": "movie:13", "prio": True}),
    ("POST", L, {"action": "add", "id": "{L1}", "key": "movie:14", "prio": "yes"}),
    ("POST", L, {"action": "move", "id": "{L1}", "key": "movie:13", "to": 3}),
    ("POST", L, {"action": "sortPrio", "id": "{L1}"}),
    ("POST", L, {"action": "prio", "id": "{L1}", "key": "movie:11", "on": False}),
    ("POST", L, {"action": "prio", "id": "{L1}", "key": "movie:99", "on": True}),
    ("POST", L, {"action": "update", "id": "{L1}", "noRecs": True, "prioList": False}),
    ("POST", L, {"action": "remove", "id": "{L1}", "key": "movie:13"}),
    ("POST", L, {"action": "remove", "id": "{L1}", "key": "not-there"}),
    ("POST", L, {"action": "add", "id": "{L1}", "key": "a\x01b"}),
    ("POST", L, {"action": "add", "id": "{L1}", "key": ""}),
    ("POST", L, {"action": "add", "id": "{L1}", "key": "k" * 600}),
    ("POST", L, {"action": "frobnicate"}),
    ("POST", L, {"action": "create", "title": "Visitor list"}, V),
    ("POST", "/api/lists?p=p999", {"action": "create", "title": "x"}),
    ("POST", "/api/lists", {"action": "create", "title": "x"}),
    ("GET", L, None),
    # ---- state patches
    ("POST", S, {"mylist": ["tv:2", "movie:99"]}),
    ("GET", S, None),
    ("POST", S, {"progress": {"movies/A (2000)/a.mkv": {"t": 12.5, "d": 100, "at": 5}}}),
    ("POST", S, {"progress": {"shows/B/S01E01.mkv": {"t": 3, "d": 1300, "done": True}}}),
    ("POST", S, {"progress": "nope", "prefs": ["nope"]}),
    ("POST", S, {"prefs": {"theme": {"accent": "#fff"}, "priorityLists": True, "sub": None}}),
    ("POST", S, {"prefs": {"rateSkip": ["movie:1"]}}),
    ("POST", S, {"ratings": {"movie:1": 7, "movie:2": 10, "movie:3": 1}}),
    ("POST", S, {"ratings": {"movie:1": 11, "movie:2": 0, "movie:4": "5", "movie:5": 7.0, "movie:6": 7.5, "movie:7": None}}),
    ("POST", S, {"ratings": {"movie:3": None, "movie:8": 4}}),
    ("POST", S, {"ratings": ["nope"]}),
    ("POST", S, {"likes": {"movie:20": True, "movie:8": True, "movie:21": False}}),
    ("POST", S, {"likes": {"movie:22": True}, "ratings": {"movie:23": 3}}),
    ("POST", S, {"plays": {"movie:1": 3}}),
    ("POST", S, {"unknown": 1}),
    ("POST", S, {"mylist": "nope"}),
    ("POST", S, {"mylist": ["movie:99", {"key": "tv:2"}, 5, "tv:2", "movie:1"]}),
    ("GET", S, None),
    ("POST", "/api/state?p=p999", {"prefs": {}}),
    ("GET", "/api/state?p=p999", None),
    ("GET", "/api/state", None),
    ("GET", "/api/state?p=../../etc", None),
    # ---- profiles
    ("GET", "/api/profiles", None),
    ("POST", "/api/profiles", {"action": "create", "name": "  Second  ", "color": 3, "face": 2}),
    ("POST", "/api/profiles", {"action": "create", "name": ""}),
    ("POST", "/api/profiles", {"action": "create", "name": "N" * 80, "kids": True}),
    ("POST", "/api/profiles", {"action": "update", "id": "{P1}", "name": "Renamed", "color": "7"}),
    ("POST", "/api/profiles", {"action": "update", "id": "p000000000", "name": "x"}),
    ("POST", "/api/state?p={P1}", {"ratings": {"movie:1": 9}}),
    ("GET", "/api/state?p={P1}", None),
    ("POST", "/api/profiles", {"action": "delete", "id": "{P1}"}, V),
    ("POST", "/api/profiles", {"action": "delete", "id": "{P1}"}),
    ("GET", "/api/state?p={P1}", None),
    ("POST", "/api/profiles", {"action": "nope"}),
    ("GET", "/api/profiles", None),
]

PROCS = []


def seed(d):
    (d / "data" / "state").mkdir(parents=True)
    (d / "lib" / "movies").mkdir(parents=True)
    (d / "lib" / "shows").mkdir(parents=True)
    (d / "data" / "profiles.json").write_text(json.dumps({"profiles": [{"id": P, "name": "A", "color": 0, "face": 0}]}))
    (d / "data" / "state" / (P + ".json")).write_text(json.dumps({
        "mylist": ["movie:1", "tv:2", "Some Show"], "likes": {"movie:50": True, "movie:51": False},
        "lists": None, "progress": {"old.mkv": {"t": 1, "d": 2}}}))


def start(cmd, cwd, d, port):
    env = dict(os.environ, PORT=str(port), NIMBUS_DATA_DIR=str(d / "data"), NIMBUS_CONFIG=str(d / "config.json"),
               NIMBUS_LIBRARY=str(d / "lib"), NIMBUS_STATIC=str(SERVER_DIR / "static"))
    p = subprocess.Popen(cmd, cwd=str(cwd), env=env, stdout=open(d / "server.log", "w"), stderr=subprocess.STDOUT)
    PROCS.append(p)
    end = time.time() + 40
    while time.time() < end:
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/api/status", timeout=2).read()
            return
        except Exception:
            time.sleep(0.25)
    raise SystemExit(f"server never came up on {port}\n" + (d / "server.log").read_text()[-2000:])


class Run:
    def __init__(self, port):
        self.base = f"http://127.0.0.1:{port}"
        self.ids = {}        # real id -> "L1" / "P1"

    def note(self, x):
        if isinstance(x, dict):
            for k, v in x.items():
                self.note(k); self.note(v)
        elif isinstance(x, list):
            for i in x:
                self.note(i)
        elif isinstance(x, str) and x not in self.ids and x != P:
            if re.fullmatch(r"l[0-9a-f]{10}", x):
                self.ids[x] = "L%d" % (1 + sum(1 for v in self.ids.values() if v[0] == "L"))
            elif re.fullmatch(r"p\d{9}", x) and x not in ("p000000000",):
                self.ids[x] = "P%d" % (1 + sum(1 for v in self.ids.values() if v[0] == "P"))

    def fill(self, text):
        for real, name in self.ids.items():
            text = text.replace("{" + name + "}", real)
        return text

    def norm(self, x, key=None):
        if isinstance(x, dict):
            return {self.ids.get(k, k): self.norm(v, k) for k, v in x.items()}
        if isinstance(x, list):
            return [self.norm(i, key) for i in x]
        if isinstance(x, str):
            if key == "uuid" and len(x) == 32 and all(ch in "0123456789abcdef" for ch in x):
                return "<uuid>"      # made at random by each server
            return self.ids.get(x, x)
        if isinstance(x, (int, float)) and not isinstance(x, bool) and x > 1e9:
            return "<time>"
        return x

    def call(self, step):
        method, path, body = step[0], step[1], step[2]
        headers = dict({"Content-Type": "application/json"}, **(step[3] if len(step) > 3 else {}))
        data = None if body is None else self.fill(json.dumps(body)).encode()
        r = urllib.request.Request(self.base + self.fill(path), data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(r, timeout=15) as f:
                status, raw = f.status, f.read()
        except urllib.error.HTTPError as e:
            status, raw = e.code, e.read()
        try:
            js = json.loads(raw or b"null")
        except Exception:
            js = {"<not json>": raw[:200].decode("utf-8", "replace")}
        self.note(js)
        return status, self.norm(js)


def main():
    if not BIN:
        raise SystemExit("set NIMBUS_SERVER_BIN to the Rust binary")
    if ENV.exists():
        shutil.rmtree(ENV)
    d_py, d_rs = ENV / "py", ENV / "rs"
    seed(d_py); seed(d_rs)
    bad = 0
    try:
        start(oracle.py_cmd(SERVER_DIR / "server.py", PY), SERVER_DIR, d_py, PORT)
        start([str(Path(BIN).resolve())], d_rs, d_rs, PORT + 1)
        py, rs = Run(PORT), Run(PORT + 1)
        for i, step in enumerate(STEPS):
            a, b = py.call(step), rs.call(step)
            same = a[0] == b[0] and (a[1] == b[1] if a[0] < 400 else True)      # error wording may differ; the status may not
            if not same:
                bad += 1
                print(f"DIFF step {i} {step[0]} {step[1]} {json.dumps(step[2])[:160]}")
                print("   python", a[0], json.dumps(a[1], sort_keys=True)[:1500])
                print("   rust  ", b[0], json.dumps(b[1], sort_keys=True)[:1500])
        # the files on disk must be interchangeable too
        for name in sorted(x.name for x in (d_py / "data" / "state").iterdir()):
            f_py, f_rs = d_py / "data" / "state" / name, d_rs / "data" / "state" / name
            if name == P + ".json":
                a = py.norm(json.loads(f_py.read_text("utf-8")))
                b = rs.norm(json.loads(f_rs.read_text("utf-8"))) if f_rs.exists() else None
                if a != b:
                    bad += 1
                    print("DIFF state file", name, "\n   python", json.dumps(a, sort_keys=True)[:1500], "\n   rust  ", json.dumps(b, sort_keys=True)[:1500])
    finally:
        for p in PROCS:
            try:
                p.send_signal(signal.SIGTERM); p.wait(5)
            except Exception:
                p.kill()
    print(f"{len(STEPS)} requests compared, {bad} differences")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
