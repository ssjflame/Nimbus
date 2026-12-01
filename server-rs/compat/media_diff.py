"""Differential test for the media endpoints: the same requests go to the Python server and the Rust server, each
on its own copy of the same small library, and status, headers and bytes must match.

    NIMBUS_SERVER_BIN=../target/release/nimbus-server python3 media_diff.py
    MEDIA_DIFF_SELF=1 python3 media_diff.py        # Python against Python (checks the test itself)

Covers /media/* (whole file, HEAD, every kind of Range incl. unsatisfiable and malformed, a 48 MB file, 24 seeks at
once checked against the bytes on disk, path escapes), /subs/* (srt -> vtt, vtt as is, the saved frame-rate fix),
/api/subs/list, /api/subtrack (embedded track -> WebVTT) and /api/thumb. Needs ffmpeg on PATH."""
import hashlib, json, os, random, shutil, signal, subprocess, sys, threading, time, urllib.request, http.client
from pathlib import Path

Q = Path(__file__).resolve().parent
ENV = Q / "env" / "mediadiff"
SERVER_DIR = Path(os.environ.get("NIMBUS_SERVER_DIR", str(Q.parent.parent / "server")))
BIN = os.environ.get("NIMBUS_SERVER_BIN", "")
SELF = os.environ.get("MEDIA_DIFF_SELF") == "1"
PY = os.environ.get("QA_PY", sys.executable)
P0 = int(os.environ.get("MEDIADIFF_PORT", "8795"))
PROCS, FAILS, PASSES = [], [], [0]
CLIP = "movies/Clip (2020)/Clip (2020).mkv"
BIG = "movies/Big (2021)/Big (2021).mkv"
BIG_SIZE = 48 * 1024 * 1024 + 12345
SRT = "﻿1\r\n00:00:00,500 --> 00:00:01,500\r\nHello there\r\n\r\n2\r\n00:00:01,600 --> 00:00:02,400\r\n<i>Second</i> line\r\nand a third\r\n"
VTT = "WEBVTT\n\n00:00.500 --> 00:01.500\nBonjour\n"
EMB = "1\n00:00:00,200 --> 00:00:01,000\nEmbedded one\n\n2\n00:00:01,200 --> 00:00:02,000\nEmbedded two\n"


def big_bytes():
    rnd = random.Random(1234)
    block = bytes(rnd.getrandbits(8) for _ in range(65536))
    out = bytearray()
    i = 0
    while len(out) < BIG_SIZE:
        out += hashlib.sha256(str(i).encode()).digest() + block
        i += 1
    return bytes(out[:BIG_SIZE])


def build(fx, big):
    lib = fx / "library"
    clip = lib / CLIP
    clip.parent.mkdir(parents=True)
    (fx / "data").mkdir()
    emb = fx / "emb.srt"
    emb.write_text(EMB, "utf-8")
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-f", "lavfi", "-i", "testsrc=duration=3:size=320x240:rate=12",
           "-f", "lavfi", "-i", "sine=frequency=440:duration=3", "-i", str(emb), "-map", "0:v", "-map", "1:a", "-map", "2:s",
           "-c:v", "mpeg4", "-q:v", "6", "-c:a", "aac", "-b:a", "48k", "-c:s", "srt", "-y", str(clip)]
    r = subprocess.run(cmd, capture_output=True)
    if r.returncode != 0:
        raise SystemExit("ffmpeg couldn't make the test clip:\n" + r.stderr.decode("utf-8", "replace")[-1500:])
    emb.unlink()
    (clip.parent / "Clip (2020).en.srt").write_bytes(SRT.encode("utf-8"))
    (clip.parent / "Clip (2020).fr.vtt").write_text(VTT, "utf-8")
    (clip.parent / "poster.jpg").write_bytes(b"\xff\xd8\xff\xe0" + b"x" * 300)
    (clip.parent / "empty.bin").write_bytes(b"")
    b = lib / BIG
    b.parent.mkdir(parents=True)
    b.write_bytes(big)
    (lib / "shows").mkdir()
    (fx / "outside.txt").write_text("never served")
    (fx / "config.json").write_text(json.dumps({"tmdb_api_key": ""}))
    # the frame-rate fix auto-sync saves: one sidecar file and the embedded track
    (fx / "data" / "sub_scales.json").write_text(json.dumps({"movies/Clip (2020)/Clip (2020).en.srt": 1.04271, "embedded/" + CLIP + "#0": 0.959}))


def start(cmd, cwd, fx, port):
    env = dict(os.environ, PORT=str(port), NIMBUS_DATA_DIR=str(fx / "data"), NIMBUS_CONFIG=str(fx / "config.json"),
               NIMBUS_LIBRARY=str(fx / "library"), NIMBUS_STATIC=str(SERVER_DIR / "static"), NIMBUS_P2P="0")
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


def call(port, method, path, headers=None, timeout=120):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        c.request(method, urllib.parse.quote(path, safe="/?=&%#.+"), headers=headers or {})
        r = c.getresponse()
        body = r.read()
        return r.status, {k.lower(): v for k, v in r.getheaders()}, body
    finally:
        c.close()


def ok(name, cond, detail=""):
    if cond:
        PASSES[0] += 1
    else:
        FAILS.append(name + (": " + detail if detail else ""))
        print("FAIL", name, detail)


HDRS = ("content-type", "content-length", "content-range", "accept-ranges", "cache-control")


def same(name, method, path, headers=None, hdrs=HDRS, body=True, want=None):
    a = call(P0, method, path, headers)
    b = call(P0 + 1, method, path, headers)
    d = []
    if a[0] != b[0]:
        d.append(f"status python {a[0]} / rust {b[0]}")
    for h in hdrs:
        if a[1].get(h) != b[1].get(h):
            d.append(f"{h}: python {a[1].get(h)!r} / rust {b[1].get(h)!r}")
    if body and a[2] != b[2]:
        d.append(f"body differs (python {len(a[2])} bytes sha {hashlib.sha1(a[2]).hexdigest()[:10]}, rust {len(b[2])} bytes sha {hashlib.sha1(b[2]).hexdigest()[:10]}"
                 + (f"; python starts {a[2][:160]!r}, rust starts {b[2][:160]!r}" if max(len(a[2]), len(b[2])) < 4000 else "") + ")")
    if want is not None and a[0] != want:
        d.append(f"expected status {want}, python answered {a[0]}")
    ok(name, not d, "; ".join(d))
    return a, b


def main():
    if not BIN and not SELF:
        raise SystemExit("set NIMBUS_SERVER_BIN to the Rust binary (or MEDIA_DIFF_SELF=1)")
    if not shutil.which("ffmpeg"):
        raise SystemExit("ffmpeg is needed for this test")
    import urllib.parse  # noqa: F401
    if ENV.exists():
        shutil.rmtree(ENV)
    fx_py, fx_rs = (ENV / "py" / "fx").resolve(), (ENV / "rs" / "fx").resolve()
    big = big_bytes()
    for fx in (fx_py, fx_rs):
        fx.mkdir(parents=True)
        build(fx, big)
    clip_bytes = (fx_py / "library" / CLIP).read_bytes()
    shutil.copyfile(fx_py / "library" / CLIP, fx_rs / "library" / CLIP)      # byte-identical clip on both sides
    try:
        start([PY, "server.py", "--no-browser"], SERVER_DIR, fx_py, P0)
        other = [PY, "server.py", "--no-browser"] if SELF else [str(Path(BIN).resolve())]
        start(other, SERVER_DIR if SELF else fx_rs, fx_rs, P0 + 1)
        run(clip_bytes, big)
    finally:
        for p in PROCS:
            try:
                p.send_signal(signal.SIGTERM); p.wait(5)
            except Exception:
                p.kill()
    print(f"{PASSES[0]} passed, {len(FAILS)} failed")
    sys.exit(1 if FAILS else 0)


def run(clip_bytes, big):
    n = len(clip_bytes)
    m = "/media/" + CLIP
    # ---- /media: whole file, HEAD, ranges
    a, _ = same("media whole file", "GET", m, want=200)
    ok("media whole file is the file on disk", a[2] == clip_bytes)
    same("media HEAD", "HEAD", m, want=200)
    for label, rng, want in [
        ("first 100 bytes", "bytes=0-99", 206), ("one byte", "bytes=0-0", 206), ("open-ended", f"bytes={n // 2}-", 206),
        ("last 500", "bytes=-500", 206), ("last more than the file", f"bytes=-{n * 3}", 206), ("end past the file", f"bytes=10-{n * 5}", 206),
        ("last byte", f"bytes={n - 1}-{n - 1}", 206), ("start at the size", f"bytes={n}-", 416), ("start past the size", f"bytes={n + 99}-{n + 200}", 416),
        ("end before start", "bytes=50-10", 416), ("both empty", "bytes=-", None), ("not bytes", "items=0-5", 200),
        ("not numbers", "bytes=a-b", None), ("two ranges", "bytes=0-9,20-29", None), ("spaces", "  bytes=5-14  ", None),
        ("suffix zero", "bytes=-0", None),
    ]:
        same("media range: " + label, "GET", m, {"Range": rng}, want=want)
        same("media HEAD range: " + label, "HEAD", m, {"Range": rng}, want=want)
    same("media: sidecar picture", "GET", "/media/movies/Clip (2020)/poster.jpg", want=200)
    same("media: empty file", "GET", "/media/movies/Clip (2020)/empty.bin")
    same("media: empty file with a range", "GET", "/media/movies/Clip (2020)/empty.bin", {"Range": "bytes=0-"})
    same("media: missing file", "GET", "/media/movies/Clip (2020)/nope.mkv", hdrs=("content-type",), body=False, want=404)
    same("media: a folder", "GET", "/media/movies/Clip (2020)", hdrs=("content-type",), body=False, want=404)
    for label, p in [("dot-dot", "/media/../outside.txt"), ("encoded dot-dot", "/media/%2e%2e/outside.txt"), ("deeper", "/media/movies/../../outside.txt"),
                     ("encoded slash", "/media/..%2foutside.txt"), ("config", "/media/../config.json"), ("absolute", "/media//etc/hostname"),
                     ("subs dot-dot", "/subs/../outside.txt"), ("subs encoded", "/subs/%2e%2e%2foutside.txt")]:
        a, b = same("escape: " + label, "GET", p, hdrs=(), body=False)
        ok("escape answers no file: " + label, a[0] in (400, 403, 404) and b[0] in (400, 403, 404) and b"never served" not in b[2], f"python {a[0]} rust {b[0]}")
    # ---- a big file: whole, far seeks, many seeks at once
    mb = "/media/" + BIG
    t0 = time.time(); a = call(P0, "GET", mb); t1 = time.time(); b = call(P0 + 1, "GET", mb); t2 = time.time()
    ok("big file: python sends it intact", a[0] == 200 and a[2] == big)
    ok("big file: rust sends it intact", b[0] == 200 and b[2] == big, f"status {b[0]}, {len(b[2])} of {len(big)} bytes")
    print(f"   48 MB over loopback: python {len(big) / 1048576 / max(t1 - t0, 1e-6):.0f} MB/s, other {len(big) / 1048576 / max(t2 - t1, 1e-6):.0f} MB/s")
    for start_, ln in [(0, 1), (BIG_SIZE - 1, 1), (BIG_SIZE // 2, 3 * 1024 * 1024), (BIG_SIZE - 70000, 70000), (1, 2 * 1024 * 1024 + 7)]:
        a, b = same(f"big range {start_}+{ln}", "GET", mb, {"Range": f"bytes={start_}-{start_ + ln - 1}"}, want=206)
        ok(f"big range {start_}+{ln} is the right bytes", b[2] == big[start_:start_ + ln])
    for port, who in ((P0, "python"), (P0 + 1, "rust")):
        rnd = random.Random(7)
        jobs = [(rnd.randrange(0, BIG_SIZE - 1), rnd.randrange(1, 4 * 1024 * 1024)) for _ in range(24)]
        bad = []

        def seek(s, ln):
            e = min(s + ln - 1, BIG_SIZE - 1)
            try:
                st, h, body = call(port, "GET", mb, {"Range": f"bytes={s}-{e}"})
                if st != 206 or body != big[s:e + 1] or h.get("content-range") != f"bytes {s}-{e}/{BIG_SIZE}":
                    bad.append((s, e, st, len(body)))
            except Exception as ex:
                bad.append((s, e, repr(ex), 0))
        ts = [threading.Thread(target=seek, args=j) for j in jobs]
        [t.start() for t in ts]; [t.join() for t in ts]
        ok(f"24 seeks at once ({who})", not bad, str(bad[:3]))
        # a client that goes away mid-file must not hurt the next request
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
        c.request("GET", urllib.parse.quote(mb)); r = c.getresponse(); r.read(100000); c.close()
        st, _, body = call(port, "GET", mb, {"Range": "bytes=0-9"})
        ok(f"still answering after a client hung up mid-file ({who})", st == 206 and body == big[:10])
    # ---- /subs
    s = "/subs/movies/Clip (2020)/Clip (2020)"
    a, _ = same("subs: srt comes back as WebVTT (with the saved frame-rate fix)", "GET", s + ".en.srt", want=200)
    ok("subs: srt answer is WebVTT", a[2].lstrip(b"\xef\xbb\xbf").startswith(b"WEBVTT"), repr(a[2][:60]))
    ok("subs: frame-rate fix applied", b"00:00:00.521" in a[2] or b"00:00.521" in a[2], repr(a[2][:200]))
    same("subs: vtt as it is", "GET", s + ".fr.vtt", want=200)
    same("subs: HEAD", "HEAD", s + ".en.srt")
    same("subs: range is ignored the same way", "GET", s + ".fr.vtt", {"Range": "bytes=0-5"})
    same("subs: missing", "GET", s + ".de.srt", hdrs=("content-type",), body=False, want=404)
    # ---- /api/subs/list
    q = urllib.parse.quote(CLIP)
    a, _ = same("subs list for a video", "GET", "/api/subs/list?video=" + q, hdrs=("content-type",), want=200)
    ok("subs list has both sidecar files", len(json.loads(a[2])["subtitles"]) == 2, a[2].decode()[:300])
    same("subs list: not a video", "GET", "/api/subs/list?video=" + urllib.parse.quote("movies/Clip (2020)/poster.jpg"), hdrs=("content-type",))
    same("subs list: missing video", "GET", "/api/subs/list?video=movies/none.mkv", hdrs=("content-type",))
    same("subs list: no parameter", "GET", "/api/subs/list", hdrs=("content-type",))
    same("subs list: escape", "GET", "/api/subs/list?video=../outside.txt", hdrs=("content-type",))
    # ---- /api/subtrack (embedded track -> WebVTT, with its saved frame-rate fix)
    a, _ = same("subtrack 0", "GET", f"/api/subtrack?v={q}&i=0", hdrs=("content-type",), want=200)
    ok("subtrack 0 is WebVTT with the embedded text", a[2].startswith(b"WEBVTT") and b"Embedded one" in a[2], repr(a[2][:120]))
    same("subtrack 0 again (from the cache)", "GET", f"/api/subtrack?v={q}&i=0", hdrs=("content-type",), want=200)
    same("subtrack: no such track", "GET", f"/api/subtrack?v={q}&i=5", hdrs=("content-type",), body=False, want=404)
    same("subtrack: no index means the first", "GET", f"/api/subtrack?v={q}", hdrs=("content-type",), want=200)
    same("subtrack: index not a number", "GET", f"/api/subtrack?v={q}&i=x", hdrs=("content-type",), body=False, want=404)
    same("subtrack: unknown video", "GET", "/api/subtrack?v=movies/none.mkv&i=0", hdrs=("content-type",), want=404)
    same("subtrack: not a video", "GET", "/api/subtrack?v=" + urllib.parse.quote("movies/Clip (2020)/poster.jpg"), hdrs=("content-type",), want=404)
    # ---- /api/thumb
    for w in ("", "&w=320", "&w=640", "&w=641", "&w=4000", "&w=abc", "&w=-5"):
        a, b = same("thumb" + (w or " (default width)"), "GET", f"/api/thumb?v={q}{w}", hdrs=("content-type", "accept-ranges", "cache-control"), body=False, want=200)
        ok("thumb is a JPEG on both" + w, a[2][:2] == b"\xff\xd8" and b[2][:2] == b"\xff\xd8")
        ok("thumb is the same picture size on both" + w, jpeg_size(a[2]) == jpeg_size(b[2]) and jpeg_size(a[2]) is not None, f"python {jpeg_size(a[2])} rust {jpeg_size(b[2])}")
    same("thumb: range", "GET", f"/api/thumb?v={q}", {"Range": "bytes=0-1"}, hdrs=("content-type", "content-length", "accept-ranges"), want=206)
    same("thumb: unknown video", "GET", "/api/thumb?v=movies/none.mkv", hdrs=("content-type",), want=404)
    same("thumb: not a video", "GET", "/api/thumb?v=" + urllib.parse.quote("movies/Clip (2020)/poster.jpg"), hdrs=("content-type",), want=404)
    same("thumb: no parameter", "GET", "/api/thumb", hdrs=("content-type",), want=404)
    same("thumb: escape", "GET", "/api/thumb?v=../outside.txt", hdrs=("content-type",), want=404)
    # ---- wrong method
    same("POST to /media", "POST", m, hdrs=(), body=False)


def jpeg_size(data):
    """(width, height) from a JPEG's start-of-frame marker"""
    i = 2
    while i + 9 < len(data):
        if data[i] != 0xFF:
            i += 1
            continue
        mk = data[i + 1]
        if 0xC0 <= mk <= 0xCF and mk not in (0xC4, 0xC8, 0xCC):
            return int.from_bytes(data[i + 7:i + 9], "big"), int.from_bytes(data[i + 5:i + 7], "big")
        ln = int.from_bytes(data[i + 2:i + 4], "big")
        i += 2 + ln
    return None


if __name__ == "__main__":
    main()
