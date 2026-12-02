"""Differential test: /api/library from the Rust server must match the Python server on the same library.

    NIMBUS_SERVER_BIN=../target/release/nimbus-server python3 lib_diff.py

Builds the fixture tree (lib_fixture.py) twice, starts the Python server on one copy and the Rust binary on the
other, and compares the answers title by title. The Python server adds TMDB art fields on top of the scan; those
extra keys are listed but not counted. Every key the scanner itself produces must be present and equal."""
import json, os, shutil, signal, subprocess, sys, time, urllib.request
from pathlib import Path
import lib_fixture
import oracle   # the 'py' side: the Python server, or its recorded answers (NIMBUS_ORACLE)

Q = Path(__file__).resolve().parent
ENV = Q / "env" / "libdiff"
SERVER_DIR = Path(os.environ.get("NIMBUS_SERVER_DIR", str(Q.parent.parent / "server")))
BIN = os.environ.get("NIMBUS_SERVER_BIN", "")
PY = os.environ.get("QA_PY", sys.executable)
PORT_PY, PORT_RS = int(os.environ.get("LIBDIFF_PORT", "8791")), int(os.environ.get("LIBDIFF_PORT", "8791")) + 1
PROCS = []


def start(cmd, cwd, fx, port):
    env = dict(os.environ, PORT=str(port), NIMBUS_DATA_DIR=str(fx / "data"), NIMBUS_CONFIG=str(fx / "config.json"),
               NIMBUS_LIBRARY=str(fx / "library"), NIMBUS_STATIC=str(SERVER_DIR / "static"))
    log = open(fx / "server.log", "w")
    p = subprocess.Popen(cmd, cwd=str(cwd), env=env, stdout=log, stderr=subprocess.STDOUT)
    PROCS.append(p)
    end = time.time() + 40
    while time.time() < end:
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/api/status", timeout=2).read()
            return
        except Exception:
            time.sleep(0.25)
    raise SystemExit(f"server never came up on {port}: {cmd}\n" + (fx / "server.log").read_text()[-2000:])


def library(port, fx):
    raw = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{port}/api/library", timeout=60).read())
    return lib_fixture.normalise(raw, fx)


def diff(path, a, b, out):
    if isinstance(a, dict) and isinstance(b, dict):
        for k in sorted(set(a) | set(b)):
            if k in a and k in b:
                diff(f"{path}.{k}", a[k], b[k], out)
            else:
                out.append(f"{path}.{k}: rust {a.get(k, '<missing>')!r} / python {b.get(k, '<missing>')!r}")
    elif isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            out.append(f"{path}: rust has {len(a)} items, python {len(b)}")
        else:
            for i, (x, y) in enumerate(zip(a, b)):
                diff(f"{path}[{i}]", x, y, out)
    elif isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool) and not isinstance(b, bool):
        if abs(a - b) > 1e-9:
            out.append(f"{path}: rust {a!r} / python {b!r}")
    elif a != b:
        out.append(f"{path}: rust {a!r} / python {b!r}")


def main():
    if not BIN:
        raise SystemExit("set NIMBUS_SERVER_BIN to the Rust binary")
    if ENV.exists():
        shutil.rmtree(ENV)
    fx_py, fx_rs = (ENV / "py" / "fx").resolve(), (ENV / "rs" / "fx").resolve()
    lib_fixture.build(fx_py)
    lib_fixture.build(fx_rs)
    golden = json.loads((Q / "lib_golden.json").read_text("utf-8"))
    scan_keys = {t["id"]: set(t) for t in golden["titles"]}
    out, extra = [], set()
    try:
        start(oracle.py_cmd(SERVER_DIR / "server.py", PY), SERVER_DIR, fx_py, PORT_PY)
        start([str(Path(BIN).resolve())], fx_rs, fx_rs, PORT_RS)
        py, rs = library(PORT_PY, fx_py), library(PORT_RS, fx_rs)
    finally:
        for p in PROCS:
            try:
                p.send_signal(signal.SIGTERM); p.wait(5)
            except Exception:
                p.kill()
    # Deliberate difference (Rust core only): the same show or film in several library folders is ONE title in Rust;
    # server.py keeps each folder's copy apart. Those Rust titles are checked against the Python pieces they absorbed:
    # every Python piece's id must be the Rust title's id or listed in its merged/copies, and every episode the pieces
    # have must be in the Rust title. Everything else must still match exactly.
    absorbed, cross = {}, set()
    for r in rs["titles"]:
        roots = r.get("roots") or []
        if len(set(roots)) > 1 and len({p.get("root") for p in py["titles"] if p["id"] in [r["id"], *r.get("merged", []), *r.get("copies", [])]}) > 1:
            cross.add(r["id"])
            for pid in [r["id"], *r.get("merged", []), *r.get("copies", [])]:
                absorbed[pid] = r
    for t in py["titles"]:
        r = absorbed.get(t["id"])
        if r is None:
            continue
        have = {(e.get("season"), e.get("episode")) for e in r.get("episodes", [])}
        for e in t.get("episodes", []):
            if (e.get("season"), e.get("episode")) not in have:
                out.append(f"{r['id']}: merged title lacks S{e.get('season')}E{e.get('episode')} from {t['id']}")
    ids_py = [t["id"] for t in py["titles"] if t["id"] not in absorbed]
    ids_rs = [t["id"] for t in rs["titles"] if t["id"] not in cross]
    if ids_py != ids_rs:
        out.append(f"titles (order matters):\n  rust   {ids_rs}\n  python {ids_py}")
    by_rs = {t["id"]: t for t in rs["titles"] if t["id"] not in cross}
    print(f"{len(cross)} titles merged across folders (Rust only): {sorted(cross)}")
    for t in py["titles"]:
        if t["id"] in absorbed:
            continue
        r = by_rs.get(t["id"])
        if r is None:
            out.append(f"{t['id']}: missing from the rust server")
            continue
        missing = scan_keys.get(t["id"], set()) - set(r)
        if missing:
            out.append(f"{t['id']}: rust lacks {sorted(missing)}")
        extra |= set(t) - set(r)
        diff(t["id"], {k: v for k, v in r.items()}, {k: v for k, v in t.items() if k in r}, out)
    diff("folders", rs.get("folders"), py.get("folders"), out)
    for k in ("tmdb", "canManage", "version"):
        diff(k, rs.get(k), py.get(k), out)
    for line in out:
        print("DIFF", line)
    print(f"{len(py['titles'])} titles compared; python-only fields (TMDB art, not part of the scan): {sorted(extra)}")
    print(f"{len(out)} differences")
    sys.exit(1 if out else 0)


if __name__ == "__main__":
    main()
