"""write_json must survive many threads saving the same file at once (the /api/play probe cache used to 500).
Run: python3 test_write_json_race.py   (no server needed; imports server.py's function only)"""
import importlib.util, json, os, sys, tempfile, threading
from pathlib import Path

HERE = Path(__file__).resolve().parent
src = (HERE.parent / "server.py").read_text("utf-8")
start = src.index("def write_json(path, data):")
end = src.index("\n\n\n", start)
ns = {"json": json, "os": os, "threading": threading}
exec(src[start:end], ns)            # just the function: importing server.py would start scanning a library
write_json = ns["write_json"]


def main():
    d = Path(tempfile.mkdtemp(prefix="nimbus-wj-"))
    target = d / "probe.json"
    errors = []

    def worker(n):
        try:
            for i in range(300):
                write_json(target, {"writer": n, "i": i, "pad": "x" * 2000})
        except Exception as e:      # noqa: BLE001
            errors.append(repr(e))

    threads = [threading.Thread(target=worker, args=(n,)) for n in range(16)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    ok = True
    def check(name, cond, extra=""):
        nonlocal ok
        print(("  PASS " if cond else "  FAIL ") + name + (" " + extra if extra and not cond else ""))
        ok = ok and cond
    check("16 threads x 300 saves of one file: no errors", not errors, "; ".join(errors[:3]))
    try:
        data = json.loads(target.read_text("utf-8"))
        check("the file is whole JSON afterwards", data.get("pad") == "x" * 2000)
    except Exception as e:          # noqa: BLE001
        check("the file is whole JSON afterwards", False, repr(e))
    check("no temp files left behind", [p.name for p in d.iterdir()] == ["probe.json"], str([p.name for p in d.iterdir()]))
    print("3 checks," if ok else "FAILED,", "write_json race test")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
