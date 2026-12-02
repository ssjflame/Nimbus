"""HDR detection when only the video bitstream (not the container) says PQ.

FFmpeg 8.1's ffprobe reports such a stream's colour transfer as "unknown"; the first frame still carries smpte2084.
A wrapper ffprobe (NIMBUS_FFMPEG_DIR) reproduces that on any FFmpeg version: answers about streams have "smpte2084"
turned into "unknown", answers about frames pass through. Then, on the Python server and (with NIMBUS_SERVER_BIN) the
Rust one: the file-details badge says HDR10, the shrink screen's source says HDR10, a conversion is tone-mapped to SDR,
SDR files (8- and 10-bit) stay SDR, an 8-bit file never costs an extra probe, and the frame probe runs once per file.

    python3 hdr_test.py                                    # Python server
    NIMBUS_SERVER_BIN=../target/release/nimbus-server python3 hdr_test.py   # Python, then Rust"""
import json, os, shutil, socket, stat, subprocess, sys, time, urllib.parse, urllib.request
from pathlib import Path

Q = Path(__file__).resolve().parent
W = Q / "env" / "hdr"
BIN = os.environ.get("NIMBUS_SERVER_BIN", "")
SRV = Path(os.environ.get("NIMBUS_SERVER_DIR", str(Q.parent.parent / "server")))
FF, FP = shutil.which("ffmpeg"), shutil.which("ffprobe")
if not FF or not FP:
    print("needs ffmpeg + ffprobe on PATH"); sys.exit(2)

ok = bad = 0


def check(n, c, x=""):
    global ok, bad
    if c:
        ok += 1; print("  PASS", n)
    else:
        bad += 1; print("  FAIL", n, x)


if W.exists():
    shutil.rmtree(W)
W.mkdir(parents=True)

# ---- the wrapper ffprobe (and the real ffmpeg beside it)
fake = W / "ff"; fake.mkdir()
log = W / "probe.log"
(fake / "ffprobe").write_text("""#!%s
import subprocess, sys
args = sys.argv[1:]
with open(%r, "a") as f:
    f.write(" ".join(args) + "\\n")
r = subprocess.run([%r] + args, capture_output=True)
out = r.stdout
if not any(a == "-show_frames" or "frame=" in a for a in args):
    out = out.replace(b"smpte2084", b"unknown").replace(b"arib-std-b67", b"unknown")
sys.stdout.buffer.write(out); sys.stderr.buffer.write(r.stderr); sys.exit(r.returncode)
""" % (sys.executable, str(log), FP))
(fake / "ffprobe").chmod(0o755)
os.symlink(FF, fake / "ffmpeg")

# ---- media: PQ in the bitstream only, 10-bit SDR, 8-bit SDR
lib = W / "library" / "movies"
def film(name, extra_v):
    d = lib / name; d.mkdir(parents=True)
    f = d / (name + ".mkv")
    subprocess.run([FF, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=640x360:r=24:d=4", "-f", "lavfi", "-i", "sine=f=300:d=4"]
                   + extra_v + ["-c:a", "aac", str(f)], check=True)
    return "movies/%s/%s.mkv" % (name, name)
HDR = film("PQ Film (2021)", ["-c:v", "libx265", "-preset", "ultrafast", "-pix_fmt", "yuv420p10le",
                              "-x265-params", "log-level=error:colorprim=bt2020:transfer=smpte2084:colormatrix=bt2020nc"])
SDR10 = film("Ten Bit (2020)", ["-c:v", "libx265", "-preset", "ultrafast", "-pix_fmt", "yuv420p10le",
                                "-x265-params", "log-level=error:colorprim=bt709:transfer=bt709:colormatrix=bt709"])
SDR8 = film("Eight Bit (2019)", ["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p"])

# the wrapper really hides it (otherwise this test proves nothing)
r = subprocess.run([str(fake / "ffprobe"), "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=color_transfer",
                    "-of", "default=nw=1:nk=1", str(W / "library" / HDR)], capture_output=True, text=True)
check("wrapper: the stream reads as 'unknown' (FFmpeg 8.1 behaviour)", r.stdout.strip() == "unknown", r.stdout)
r = subprocess.run([str(fake / "ffprobe"), "-v", "error", "-select_streams", "v:0", "-read_intervals", "%+#1",
                    "-show_entries", "frame=color_transfer", "-of", "default=nw=1:nk=1", str(W / "library" / HDR)], capture_output=True, text=True)
check("wrapper: the first frame still says smpte2084", "smpte2084" in r.stdout, r.stdout)


def port():
    k = socket.socket(); k.bind(("127.0.0.1", 0)); p = k.getsockname()[1]; k.close(); return p


def frame_only_probes(path):
    """Probes asking for just the first frame's colour transfer of one file (the shrink screen's extra probe)."""
    if not log.exists():
        return 0
    return sum(1 for l in log.read_text().splitlines() if "frame=color_transfer" in l and "stream=" not in l
               and "side_data_list" not in l and l.rstrip().endswith(str(W / "library" / path)))


def run(label, cmd):
    print("== " + label)
    data = W / ("data-" + label); data.mkdir()
    cfg = W / ("config-" + label + ".json"); cfg.write_text("{}")
    P = port(); B = "http://127.0.0.1:%d" % P
    env = dict(os.environ, PORT=str(P), NIMBUS_LIBRARY=str(W / "library"), NIMBUS_DATA_DIR=str(data), NIMBUS_CONFIG=str(cfg),
               TMDB_BASE="http://127.0.0.1:9/3", NIMBUS_P2P="0", NIMBUS_FFMPEG_DIR=str(fake), NIMBUS_NO_WARM="1")
    if log.exists():
        log.unlink()
    p = subprocess.Popen(cmd, cwd=str(W), env=env, stdout=open(W / ("server-" + label + ".log"), "w"), stderr=subprocess.STDOUT)

    def get(path):
        return json.loads(urllib.request.urlopen(B + path, timeout=120).read())

    def post(path, body):
        rq = urllib.request.Request(B + path, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
        return json.loads(urllib.request.urlopen(rq, timeout=120).read())

    q = urllib.parse.quote
    try:
        for _ in range(150):
            try:
                urllib.request.urlopen(B + "/api/status", timeout=2).read(); break
            except Exception:
                time.sleep(0.2)
        get("/api/library")
        # ---- file details badge
        mi = get("/api/mediainfo?id=" + q(HDR))
        check(label + ": details badge says HDR10 for a bitstream-only PQ film", (mi.get("video") or {}).get("hdr") == "HDR10", str(mi.get("video")))
        mi2 = get("/api/mediainfo?id=" + q(HDR))
        check(label + ": details answer the same the second time (cached)", (mi2.get("video") or {}).get("hdr") == "HDR10")
        for vid, what in ((SDR10, "10-bit SDR"), (SDR8, "8-bit SDR")):
            v = get("/api/mediainfo?id=" + q(vid)).get("video") or {}
            check(label + ": no HDR badge on a %s film" % what, v.get("hdr") is None, str(v))
        # ---- shrink screen: source analysis
        for _ in range(2):
            get("/api/encode/tracks?id=" + q(HDR))
            get("/api/encode/tracks?id=" + q(SDR8))
        check(label + ": the shrink screen probes the first frame once per file", frame_only_probes(HDR) == 1, str(frame_only_probes(HDR)))
        check(label + ": an 8-bit file never costs an extra probe", frame_only_probes(SDR8) == 0, str(frame_only_probes(SDR8)))
        e = post("/api/encode/estimate", {"id": HDR, "preset": "custom", "settings": {"video": "keep", "audio": "aac20"}})
        key = e.get("key") or ""
        end = time.time() + 120
        while time.time() < end and e.get("status") == "running":
            time.sleep(0.5); e = get("/api/encode/estimate?key=" + q(key))
        src = (e.get("result") or {}).get("source") or {}
        check(label + ": the shrink screen calls the source HDR10", src.get("hdr") == "HDR10", json.dumps(e)[:400])
        e = post("/api/encode/estimate", {"id": SDR10, "preset": "custom", "settings": {"video": "keep", "audio": "aac20"}})
        key = e.get("key") or ""
        end = time.time() + 120
        while time.time() < end and e.get("status") == "running":
            time.sleep(0.5); e = get("/api/encode/estimate?key=" + q(key))
        src = (e.get("result") or {}).get("source") or {}
        check(label + ": the shrink screen calls 10-bit SDR plain SDR", src.get("hdr") is None, json.dumps(e)[:400])
        # ---- conversion: tone-mapped to SDR and tagged BT.709
        s = post("/api/stream/start", {"video": HDR, "quality": "480p", "client": "hdr"})
        d = urllib.request.urlopen(B + "/api/stream/%s/seg-0.ts" % s["session"], timeout=180).read()
        (W / ("seg-" + label + ".ts")).write_bytes(d)
        r = subprocess.run([FP, "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=pix_fmt,color_transfer",
                            "-of", "json", str(W / ("seg-" + label + ".ts"))], capture_output=True, text=True)
        st = (json.loads(r.stdout or "{}").get("streams") or [{}])[0]
        check(label + ": a conversion is tone-mapped to 8-bit BT.709", st.get("pix_fmt") == "yuv420p" and st.get("color_transfer") in ("bt709", None), str(st))
    finally:
        p.terminate()
        try:
            p.wait(10)
        except Exception:
            p.kill()


if (SRV / "server.py").exists():   # gone on the python-free branch
    run("python", [os.environ.get("QA_PY", sys.executable), str(SRV / "server.py"), "--no-browser"])
if BIN:
    run("rust", [str(Path(BIN).resolve())])
print("%d passed, %d failed" % (ok, bad))
sys.exit(1 if bad else 0)
