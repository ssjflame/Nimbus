"""HDR tone-mapping + a real HLS client (ffmpeg) reading the stream, incl. a seek. Port 8935."""
import json, os, shutil, subprocess, sys, time, urllib.request
from pathlib import Path
Q = Path(__file__).resolve().parent; W = Q / "env" / "stream_x"
BIN = os.environ.get("NIMBUS_SERVER_BIN", "")
SRV = Path(os.environ.get("NIMBUS_SERVER_DIR", str(Path(__file__).resolve().parent.parent.parent / "server")))
def server_cmd():
    """The Rust binary when NIMBUS_SERVER_BIN is set, else the Python server."""
    return [str(Path(BIN).resolve())] if BIN else [os.environ.get("QA_PY", sys.executable), str(SRV / "server.py"), "--no-browser"]
import socket as _s
_k = _s.socket(); _k.bind(('127.0.0.1', 0)); PORT = _k.getsockname()[1]; _k.close()
B = "http://127.0.0.1:%d" % PORT
ok = bad = 0
def check(n, c, x=""):
    global ok, bad
    if c: ok += 1; print("  PASS", n)
    else: bad += 1; print("  FAIL", n, x)
def post(path, body):
    r = urllib.request.Request(B + path, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(r, timeout=60).read())
if W.exists(): shutil.rmtree(W)
lib = W / "library" / "movies" / "HDR Film (2021)"; lib.mkdir(parents=True); (W / "data").mkdir(); (W / "config.json").write_text("{}")
clip = lib / "HDR Film (2021).mkv"
subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=1920x800:r=24:d=40", "-f", "lavfi", "-i", "sine=f=300:d=40",
                "-c:v", "libx265", "-preset", "ultrafast", "-pix_fmt", "yuv420p10le", "-x265-params", "log-level=error:colorprim=bt2020:transfer=smpte2084:colormatrix=bt2020nc",
                "-color_primaries", "bt2020", "-color_trc", "smpte2084", "-colorspace", "bt2020nc", "-c:a", "aac", str(clip)], check=True)
env = dict(os.environ, PORT=str(PORT), NIMBUS_LIBRARY=str(W / "library"), NIMBUS_DATA_DIR=str(W / "data"), NIMBUS_CONFIG=str(W / "config.json"), TMDB_BASE="http://127.0.0.1:9/3")
env["NIMBUS_P2P"] = "0"
p = subprocess.Popen(server_cmd(), cwd=str(W), env=env, stdout=open(W / "server.log", "w"), stderr=subprocess.STDOUT)
try:
    for _ in range(100):
        try: urllib.request.urlopen(B + "/api/status", timeout=2).read(); break
        except Exception: time.sleep(0.2)
    vid = "movies/HDR Film (2021)/HDR Film (2021).mkv"
    q = json.loads(urllib.request.urlopen(B + "/api/stream/qualities?video=" + urllib.request.quote(vid)).read())
    check("a 1920x800 film is offered 1080p but not 4K", "1080p" in [o["id"] for o in q["options"]] and "2160p" not in [o["id"] for o in q["options"]], str([o["id"] for o in q["options"]]))
    s = post("/api/stream/start", {"video": vid, "quality": "720p", "client": "x"})
    check("scope film keeps its shape at 720p (1280x534)", (s["width"], s["height"]) == (1280, 532) or (s["width"], s["height"]) == (1280, 534), str((s["width"], s["height"])))
    d = urllib.request.urlopen(B + "/api/stream/%s/seg-0.ts" % s["session"], timeout=120).read(); (W / "h0.ts").write_bytes(d)
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=pix_fmt,color_transfer,codec_name", "-of", "json", str(W / "h0.ts")], capture_output=True, text=True)
    st = json.loads(r.stdout)["streams"][0]
    check("HDR source comes out 8-bit SDR h264", st.get("pix_fmt") == "yuv420p" and st.get("codec_name") == "h264" and st.get("color_transfer") in ("bt709", None, "unknown"), str(st))
    # a real HLS client: play 6 s from the start, then 6 s from 0:26 (forces a server-side seek)
    url = B + s["url"]
    r = subprocess.run(["ffmpeg", "-v", "error", "-i", url, "-t", "6", "-f", "null", "-"], capture_output=True, text=True, timeout=200)
    check("ffmpeg plays the stream from the start", r.returncode == 0 and not r.stderr.strip(), r.stderr[:300])
    r = subprocess.run(["ffmpeg", "-v", "error", "-ss", "26", "-i", url, "-t", "6", "-f", "null", "-"], capture_output=True, text=True, timeout=200)
    check("ffmpeg seeks to 0:26 in the stream", r.returncode == 0 and not r.stderr.strip(), r.stderr[:300])
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", url], capture_output=True, text=True, timeout=120)
    check("the client sees the full 40 s duration", abs(float(r.stdout.strip() or 0) - 40) < 1.0, r.stdout)
finally:
    p.terminate()
print("%d passed, %d failed" % (ok, bad)); sys.exit(1 if bad else 0)
