"""The web app keeps working under its Content-Security-Policy (script-src 'self'), and the policy is sent.

The CSP is what stops a title, file name, person's name or subtitle that ever slipped into the page unescaped from
running as script. It only holds if the app itself never needs inline script, so this checks:
  - index.html has no inline <script> and no on*= attributes
  - no script builds markup with inline event handlers (onerror="…", onclick='…') or calls eval / new Function
  - webcache.CSP forbids inline and remote scripts and plugins, and index.html is served with it
Run with python3.9. Port: QA_PORT (default 8396)."""
import glob, http.client, json, os, re, shutil, subprocess, sys, tempfile, time

SRV = os.environ.get("NIMBUS_SERVER_DIR", os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PY = os.environ.get("QA_PY", sys.executable)
PORT = int(os.environ.get("QA_PORT", "8396"))
STATIC = os.path.join(SRV, "static")
ok = bad = 0


def check(name, cond, info=""):
    global ok, bad
    if cond:
        ok += 1
        print("PASS", name)
    else:
        bad += 1
        print("FAIL", name, info)


html = open(os.path.join(STATIC, "index.html"), encoding="utf-8").read()
inline = [m.group(0)[:80] for m in re.finditer(r"<script(?![^>]*\bsrc=)[^>]*>", html, re.I)]
check("index.html has no inline <script>", not inline, inline)
check("index.html has no on*= attributes", not re.search(r"\son[a-z]+\s*=", html, re.I))

handler = re.compile(r"""<[a-z][^<>]*\son(?:error|load|click|input|change|mouse\w+|key\w+|focus|blur|submit)\s*=\s*["']""", re.I)
evals = re.compile(r"(?<![\w.$])(?:eval|new\s+Function)\s*\(")
for f in sorted(glob.glob(os.path.join(STATIC, "*.js"))):
    src = open(f, encoding="utf-8").read()
    hits = [src[max(0, m.start() - 20):m.end() + 20].replace("\n", " ") for m in handler.finditer(src)]
    check("no inline event handlers in " + os.path.basename(f), not hits, hits[:2])
    ev = [src[max(0, m.start() - 20):m.end() + 20].replace("\n", " ") for m in evals.finditer(src)]
    check("no eval / new Function in " + os.path.basename(f), not ev, ev[:2])

sys.path.insert(0, SRV)
import webcache  # noqa: E402

csp = webcache.CSP
directives = dict((d.strip().split(" ", 1) + [""])[:2] for d in csp.split(";") if d.strip())
check("script-src is 'self' only", directives.get("script-src", "").split() == ["'self'"], directives.get("script-src"))
check("object-src 'none'", directives.get("object-src") == "'none'")
check("base-uri 'none'", directives.get("base-uri") == "'none'")
check("frame-ancestors restricted", directives.get("frame-ancestors") == "'self'")

# served with index.html (and its 304), not with other files
tmp = tempfile.mkdtemp(prefix="nimbus-csp-")
env = dict(os.environ, PORT=str(PORT), NIMBUS_DATA_DIR=os.path.join(tmp, "data"),
           NIMBUS_CONFIG=os.path.join(tmp, "config.json"), NIMBUS_LIBRARY=os.path.join(tmp, "lib"))
os.makedirs(os.path.join(tmp, "lib"), exist_ok=True)
json.dump({}, open(os.path.join(tmp, "config.json"), "w"))
proc = subprocess.Popen([PY, os.path.join(SRV, "server.py")], cwd=SRV, env=env,
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def get(path, headers=None):
    c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=10)
    c.request("GET", path, headers=headers or {})
    r = c.getresponse()
    r.read()
    c.close()
    return r


try:
    for _ in range(100):
        try:
            get("/api/status")
            break
        except OSError:
            time.sleep(0.1)
    r = get("/")
    check("index.html sends the CSP", r.getheader("Content-Security-Policy") == csp, r.getheader("Content-Security-Policy"))
    r2 = get("/", {"If-None-Match": r.getheader("ETag") or ""})
    check("index.html 304 keeps the CSP", r2.status == 304 and r2.getheader("Content-Security-Policy") == csp, r2.status)
    r3 = get("/app.js")
    check("scripts don't carry the page CSP", r3.status == 200 and not r3.getheader("Content-Security-Policy"), r3.status)
finally:
    proc.terminate()
    try:
        proc.wait(5)
    except Exception:
        proc.kill()
    shutil.rmtree(tmp, ignore_errors=True)

print("%d passed, %d failed" % (ok, bad))
sys.exit(1 if bad else 0)
