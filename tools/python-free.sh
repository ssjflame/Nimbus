#!/bin/bash
# Makes a checkout "Python-free": the apps ship the Rust core and the web app only.
#
#   tools/python-free.sh          run from the repo root on a clean checkout of main, then commit the result
#
# main changes every few minutes, so the python-free branch is made by this script (and re-made on the day of the
# merge) instead of being edited by hand. The plan and the go / no-go list: docs/python-removal.md.
#
# What it does
#   1. server/*.py and server/tests  ->  server-rs/compat/oracle/   (a frozen reference the diff suites compare the
#      Rust core with; test-only, never shipped). oracle/static is a link to the web app.
#   2. The web app stays where it is (server/static) so no app code has to move with it.
#   3. Bundles: the Mac app and the desktop apps copy the web app only, no .py files.
#   4. CI: the Python-only workflow and the "bundled Python server starts" checks go; suites find the oracle.
#   5. The Python launch scripts (start.command, nimbus.sh, ...) go.
#   6. Android CI drops its Python-fallback integration run (the full run already talks to the Rust core).
#   7. Differential suites that have recorded answers (server-rs/compat/goldens, see oracle.py) stop starting the
#      Python reference and only replay; the rest still start the frozen oracle.
#   8. The apps' Python launch code (marked "python-fallback" on main) goes, and the remote-access helper for the
#      Python core (nimbus-p2p-gateway) is no longer built or bundled.
# What it leaves for a person (see the checklist): moving the web app to web/, recording the remaining oracle suites.
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
[ -f server/server.py ] || { echo "server/server.py is not here: already Python-free?"; exit 1; }
O=server-rs/compat/oracle
mkdir -p "$O"

# 1. the frozen reference
git mv server/*.py "$O"/
git mv server/tests "$O"/tests
ln -s ../../../server/static "$O/static"
git add "$O/static"
cat > "$O/README.md" <<'EOF'
# The old Python server, kept as a test reference

Nothing here ships in any app. The compatibility suites start this server next to the Rust core and compare
answers, until each suite has been turned into recorded answers. Don't add features here: fix the Rust core, and
change this only when a suite needs both sides to agree on a deliberate change. `static` is a link to the web app.
EOF
git add "$O/README.md"

# 5. launchers that start server.py
git rm -q -f --ignore-unmatch server/nimbus.sh server/start.command server/start.bat server/host.command \
  server/drive-host.command server/drive.command server/stop-hosting.command server/Nimbus.command

# 4a. test tooling finds the oracle
python3 - <<'PY'
import glob, io, os, re
def edit(path, pairs, must=True):
    s = io.open(path, encoding="utf-8").read(); t = s
    for a, b in pairs:
        t = t.replace(a, b)
    if t == s:
        if must: print("  (nothing to change in %s)" % path)
        return
    io.open(path, "w", encoding="utf-8").write(t)
C = "server-rs/compat"
pairs = [
    ('Path(__file__).resolve().parent.parent.parent / "server"', 'Path(__file__).resolve().parent / "oracle"'),
    ('Q.parent.parent.parent / "server"', 'Q.parent / "oracle"'),
    ('Q.parent.parent / "server"', 'Q / "oracle"'),
    ('HERE.parent.parent / "server"', 'HERE / "oracle"'),
]
for f in glob.glob(C + "/*.py") + glob.glob(C + "/linked/*.py"):
    edit(f, pairs, must=False)
edit(C + "/parity.py", [('PY = os.path.join(os.path.dirname(RS), "server")', 'PY = os.path.join(HERE, "oracle")')])
edit("server-rs/bench/bench.py", [('PYSERVER = REPO / "server"', 'PYSERVER = REPO / "server-rs" / "compat" / "oracle"')])
for f in glob.glob(C + "/suites/*.sh"):
    edit(f, [("../../server/tests/", "oracle/tests/")], must=False)
edit(C + "/oracle/tests/run_all.sh", [("C=../../server-rs/compat", "C=../..")])
edit(C + "/oracle/tests/test_upgrade.py", [("REPO = HERE.parent.parent\n", "REPO = HERE.parents[3]   # tests -> oracle -> compat -> server-rs -> the repo\n")])
PY

# 3. bundles: web app only
python3 - <<'PY'
import io, re
def edit(path, pairs):
    s = io.open(path, encoding="utf-8").read(); t = s
    for a, b in pairs:
        if a not in t: print("  !! not found in %s: %s" % (path, a[:70])); continue
        t = t.replace(a, b)
    io.open(path, "w", encoding="utf-8").write(t)
for proj in ("app/project.yml", "app/project-homebrew.yml"):
    try:
        edit(proj, [
            ('if [ ! -f "$SRC/server.py" ]; then', 'if [ ! -f "$SRC/static/index.html" ]; then'),
            ('          for f in "$SRC"/*.py; do\n            cp "$f" "$DST/"\n          done\n', ''),
        ])
    except FileNotFoundError:
        pass
smoke_py = re.compile(r'          TMP=\$\(mktemp -d\)\n          \(cd "\$SRV" && NIMBUS_DATA_DIR="\$TMP/data" NIMBUS_CONFIG="\$TMP/config.json" PORT=8765 python3 server\.py.*?\n(?:          .*\n)*?          pkill -f "python3 server\.py --no-browser" \|\| true\n')
for wf in (".github/workflows/build-app.yml", ".github/workflows/release-app.yml"):
    s = io.open(wf, encoding="utf-8").read()
    s = s.replace('          for f in ../server/*.py; do test -f "$SRV/$(basename "$f")" || { echo "::error::$(basename "$f") wasn\'t bundled"; exit 1; }; done\n', '          test -z "$(ls "$SRV"/*.py 2>/dev/null)" || { echo "::error::Python files must not ship any more"; exit 1; }\n')
    s = s.replace('test -f "$APP/Contents/Resources/server/server.py" || { echo "::error::server wasn\'t bundled"; exit 1; }', 'test -f "$APP/Contents/Resources/server/static/index.html" || { echo "::error::the web app wasn\'t bundled"; exit 1; }')
    s, n = smoke_py.subn("", s)
    if not n: print("  !! Python smoke test not found in", wf)
    # the Rust core is the only core now: a build without it is a failed build, not a warning
    s = s.replace('echo "::warning::The Rust core wasn\'t bundled in this build (Python only)."', 'echo "::error::The Rust core wasn\'t bundled, so this build has no server"; exit 1')
    io.open(wf, "w", encoding="utf-8").write(s)
wf = ".github/workflows/build-desktop.yml"
s = io.open(wf, encoding="utf-8").read()
s = re.sub(r'          run_once python python\n(?:          grep -q .*nimbus-python.*\n)+', '', s)
io.open(wf, "w", encoding="utf-8").write(s)
wf = ".github/workflows/build-android.yml"
s = io.open(wf, encoding="utf-8").read()
s, n1 = re.subn(r"          # the Python fallback, for its own integration run below\n(?:          .*\n)+?(?=\n)", "", s)
s, n2 = re.subn(r"      - name: Integration tests against the Python fallback.*?\n\n(?=      - name: )", "", s, flags=re.S)
assert n1 == 1 and n2 == 1, ("android workflow changed", n1, n2)
io.open(wf, "w", encoding="utf-8").write(s)
# 7. suites with recorded answers only replay (the live-Python line goes, the NIMBUS_ORACLE=replay line stays)
import glob
for f in glob.glob("server-rs/compat/suites/*.sh"):
    s = io.open(f, encoding="utf-8").read()
    replayed = set(re.findall(r"^NIMBUS_ORACLE=replay python3 (\S+)", s, flags=re.M))
    for script in replayed:
        s = re.sub(r"^python3 %s\n" % re.escape(script), "", s, flags=re.M)
    io.open(f, "w", encoding="utf-8").write(s)
PY
git rm -q -f --ignore-unmatch .github/workflows/test-server.yml

# 8. the apps' Python launch code: blocks between "// >>> python-fallback" and "// <<< python-fallback" go, lines
#    ending in "// python-fallback" go, and "//rust-only: <code>" lines become code. The remote-access helper
#    (nimbus-p2p-gateway) was the Python core's way in from anywhere (the Rust core has it built in): no longer built
#    or bundled; the Mac keeps nimbus-p2p-proxy (client mode).
python3 - <<'PY'
import glob, io, re
files = glob.glob("app/Sources/**/*.swift", recursive=True) + glob.glob("desktop/src-tauri/src/**/*.rs", recursive=True)
changed = 0
for f in files:
    s = io.open(f, encoding="utf-8").read()
    if "python-fallback" not in s and "//rust-only:" not in s:
        continue
    out, skip = [], False
    for line in s.split("\n"):
        t = line.strip()
        if t.startswith("// >>> python-fallback"):
            skip = True; continue
        if t.startswith("// <<< python-fallback"):
            skip = False; continue
        if skip or t.endswith("// python-fallback"):
            continue
        out.append(re.sub(r"^(\s*)//rust-only: ", r"\1", line))
    assert not skip, "unclosed python-fallback block in " + f
    io.open(f, "w", encoding="utf-8").write("\n".join(out)); changed += 1
print("  python-fallback code removed from %d files" % changed)
def edit(path, pairs, regex=()):
    s = io.open(path, encoding="utf-8").read(); t = s
    for a, b in pairs:
        if a not in t: print("  !! not found in %s: %s" % (path, a[:70])); continue
        t = t.replace(a, b)
    for a, b in regex:
        t, n = re.subn(a, b, t, flags=re.S)
        if not n: print("  !! pattern not found in %s: %s" % (path, a[:70]))
    io.open(path, "w", encoding="utf-8").write(t)
for wf in (".github/workflows/build-app.yml", ".github/workflows/release-app.yml"):
    edit(wf, [
        ("--bin nimbus-p2p-gateway --bin nimbus-p2p-proxy", "--bin nimbus-p2p-proxy"),
        ("for b in nimbus-p2p-gateway nimbus-p2p-proxy; do", "for b in nimbus-p2p-proxy; do"),
        ('            cp target/aarch64-apple-darwin/release/nimbus-p2p-gateway "$OUT"\n', ""),
        ('chmod 755 "$OUT" "$PROXY"', 'chmod 755 "$PROXY"'),
        ('lipo -info "$OUT"; lipo -info "$PROXY"', 'lipo -info "$PROXY"'),
    ], regex=[(r'          TMP=\$\(mktemp -d\)\n          "\$OUT" --data .*?ls -lh "\$OUT"\n', '          ls -lh "$PROXY"\n')])
edit(".github/workflows/build-desktop.yml", [], regex=[
    (r"      - name: Build the remote-access helper \(the Python server's way in from anywhere\)\n.*?\n\n", ""),
    (r"      - name: Build the remote-access helper\n        continue-on-error: true\n.*?\n\n", ""),
])
PY

# docs
python3 - <<'PY'
import io
p = "README.md"
s = io.open(p, encoding="utf-8").read()
s = s.replace("cd Nimbus/server && python3 server.py        # Python 3.9+, standard library only",
              "cd Nimbus/server-rs && cargo run --release   # the web app is served from ../server/static")
s = s.replace("- [`server/`](server/) Python server and web app · [`server-rs/`](server-rs/) Rust server ([parity](server-rs/COMPAT.md))",
              "- [`server-rs/`](server-rs/) the server (Rust) · [`server/static`](server/static) the web app")
io.open(p, "w", encoding="utf-8").write(s)
PY
git add -A
echo
echo "Python files left outside the test folders:"
git ls-files '*.py' | grep -v '^server-rs/compat/\|^server-rs/bench/\|^tools/\|^desktop/src-tauri/tests/' || echo "  none"
echo "Done. Review 'git status', then commit."
