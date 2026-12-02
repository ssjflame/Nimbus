"""Differential test for adding and editing titles (titles.rs / episodes): the same requests to the Python server and
to the Rust server, each with its own copy of the library, then the libraries are compared.

    NIMBUS_SERVER_BIN=../target/release/nimbus-server python3 titles_diff.py

Status codes must match; for JSON objects the top-level keys must match; at the end both libraries must list the same
titles (name, year, type) and the same files on disk."""
import json, os, shutil, sys, urllib.request, urllib.error
import harness

V = {"Tailscale-Funnel-Request": "1"}
MOVIE = "movies/Test Film (2020)"
SHOW = "shows/Test Show"
JPG = b"\xff\xd8\xff\xe0" + b"\x00" * 64 + b"\xff\xd9"
STEPS = [
    ("POST", "/api/titles", {"type": "movie", "title": "Home Video", "year": 2001, "description": "Birthday"}, V),
    ("POST", "/api/titles", {"type": "movie", "title": "Home Video", "year": 2001, "description": "Birthday", "genres": ["Family"]}, {}),
    ("POST", "/api/titles", {"type": "show", "title": "Kid Show"}, {}),
    ("POST", "/api/titles", {"type": "movie", "title": "../../escape", "year": "x"}, {}),
    ("POST", "/api/titles/update", {"id": "movies/Home Video (2001)", "fields": {"title": "Home Video 2", "year": 2002, "genres": ["Drama"]}}, {}),
    ("POST", "/api/titles/update", {"id": "movies/Home Video (2001)", "fields": {"description": ""}}, {}),
    ("POST", "/api/titles/update", {"id": "movies/nope", "fields": {"title": "x"}}, {}),
    ("POST", "/api/titles/update", {"id": "../etc", "fields": {}}, {}),
    ("POST", "/api/titles/update", {"id": MOVIE, "fields": {"maturity": "PG", "runtime": 95}}, V),
    ("POST", "/api/episodes", {"id": SHOW, "skipIntro": {"start": 2, "end": 31}}, {}),
    ("POST", "/api/episodes", {"id": SHOW, "skipIntro": None}, {}),
    ("POST", "/api/episodes", {"id": "shows/Nope"}, {}),
    ("POST", "/upload:poster", JPG, {}),
    ("POST", "/upload:bad", b"hello", {}),
    ("POST", "/upload:unknown", JPG, {}),
    ("POST", "/api/art/pin", {}, V),
    ("GET", "/api/art/candidates", None, {}),
]
UPLOADS = {
    "/upload:poster": "/api/upload?role=poster&name=p.jpg&id=" + urllib.request.quote(MOVIE),
    "/upload:bad": "/api/upload?role=poster&name=p.txt&id=" + urllib.request.quote(MOVIE),
    "/upload:unknown": "/api/upload?role=poster&name=p.jpg&id=movies/Nope",
}
EXTRA = {"server", "build"}


def call(port, method, path, body, hdr):
    if path in UPLOADS:
        req = urllib.request.Request(f"http://127.0.0.1:{port}{UPLOADS[path]}", data=body, method=method,
                                     headers=dict({"Content-Type": "application/octet-stream"}, **hdr))
    else:
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=data, method=method,
                                     headers=dict({"Content-Type": "application/json"}, **hdr))
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            code, raw = r.status, r.read()
    except urllib.error.HTTPError as e:
        code, raw = e.code, e.read()
    try:
        return code, json.loads(raw or b"null")
    except ValueError:
        return code, None


def keys(v):
    return sorted(set(v.keys()) - EXTRA) if isinstance(v, dict) else type(v).__name__


def titles(port):
    _, j = call(port, "GET", "/api/library", None, {})
    return sorted((t.get("type"), t.get("title"), t.get("year")) for t in (j or {}).get("titles", []))


def files(root):
    out = []
    for d, _, fs in os.walk(root):
        for f in fs:
            p = os.path.relpath(os.path.join(d, f), root)
            if f.startswith(".") or f.endswith((".lock", ".tmp")):
                continue
            out.append(p)
    return sorted(out)


def info(root, rel):
    try:
        j = json.load(open(os.path.join(root, rel, "info.json")))
    except (OSError, ValueError):
        return None
    j.pop("added", None)
    return j


def main():
    if not harness.BIN:
        print("set NIMBUS_SERVER_BIN to the Rust binary"); return 2
    mport = 8871
    harness.start_mock(mport)
    rust_bin = harness.BIN
    ports, libs = {}, {}
    try:
        for name, binv, port in (("py", "", 8872), ("rs", rust_bin, 8873)):
            harness.BIN = binv
            app, env = harness.make_app("titlesdiff_" + name, mport, extra_cfg={"auto_rename": False})
            lib = harness.ENV / ("titleslib_" + name)
            if lib.exists():
                shutil.rmtree(lib)
            harness.make_app("titlesdiff_seed", mport)   # makes sure the shared fixture library exists
            shutil.copytree(harness.ENV / "library", lib)
            harness.REFERENCE = name == "py"
            harness.start_server(app, env, port, library=lib)
            harness.REFERENCE = False
            ports[name], libs[name] = port, lib
        bad = 0
        for method, path, body, hdr in STEPS:
            a = call(ports["py"], method, path, body, hdr)
            b = call(ports["rs"], method, path, body, hdr)
            who = "visitor" if hdr else "local"
            ok = a[0] == b[0] and (a[0] >= 400 or keys(a[1]) == keys(b[1]))
            print(("ok  " if ok else "BAD ") + f"{method} {path} ({who}): python {a[0]} {keys(a[1])}"
                  + ("" if ok else f" | rust {b[0]} {keys(b[1])} {json.dumps(b[1])[:200]}"))
            bad += not ok
        ta, tb = titles(ports["py"]), titles(ports["rs"])
        ok = ta == tb
        print(("ok  " if ok else "BAD ") + "library titles after the edits: %s" % (ta if ok else "\n   python %s\n   rust   %s" % (ta, tb)))
        bad += not ok
        fa, fb = files(libs["py"]), files(libs["rs"])
        ok = fa == fb
        print(("ok  " if ok else "BAD ") + "files on disk: %d" % len(fa) + ("" if ok else "\n   only python %s\n   only rust   %s" % (sorted(set(fa) - set(fb)), sorted(set(fb) - set(fa)))))
        bad += not ok
        for rel in ("movies/Home Video (2001)", "shows/Kid Show", MOVIE, SHOW):
            ia, ib = info(libs["py"], rel), info(libs["rs"], rel)
            ok = ia == ib
            print(("ok  " if ok else "BAD ") + f"info.json of {rel}" + ("" if ok else f"\n   python {ia}\n   rust   {ib}"))
            bad += not ok
        print("%s" % ("all identical" if not bad else "%d differences" % bad))
        return 1 if bad else 0
    finally:
        harness.stop_all()
        for name in ("py", "rs"):
            shutil.rmtree(harness.ENV / ("titleslib_" + name), ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
