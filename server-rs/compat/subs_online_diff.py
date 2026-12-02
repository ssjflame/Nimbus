"""Differential test for finding subtitles online: /api/subs/search, /api/subs/download, /api/subs/auto, POST
/api/subs/config and the /api/subs/autosync refusals go to the Python server and the Rust server (separate copies of
one library), both talking to the fake OpenSubtitles / SubDL in mock/mock.py. Every answer, the subtitle files on disk,
config.json and sub_offsets.json / sub_scales.json must match.

    NIMBUS_SERVER_BIN=../target/release/nimbus-server python3 subs_online_diff.py"""
import json, os, shutil, socket, subprocess, sys, time, urllib.request, urllib.parse, urllib.error
import oracle   # the 'py' side: the Python server, or its recorded answers (NIMBUS_ORACLE)
from pathlib import Path
Q = Path(__file__).resolve().parent
W = Q / "env" / "subsonline"
SRV = Path(os.environ.get("NIMBUS_SERVER_DIR", str(Q.parent.parent / "server")))
BIN = os.environ.get("NIMBUS_SERVER_BIN", "")
PY = os.environ.get("QA_PY", sys.executable)
if not BIN:
    print("set NIMBUS_SERVER_BIN to the Rust server"); sys.exit(2)
def port():
    k = socket.socket(); k.bind(("127.0.0.1", 0)); p = k.getsockname()[1]; k.close(); return p
if W.exists(): shutil.rmtree(W)
W.mkdir(parents=True)
PATH = os.environ.get("NIMBUS_NO_FFMPEG_PATH", os.environ["PATH"])
NO_FFMPEG = not shutil.which("ffmpeg", path=PATH) and not any(Path(d, "ffmpeg").is_file() for d in ("/opt/homebrew/bin", "/usr/local/bin", "/usr/bin"))
MP = port()
procs = [subprocess.Popen([sys.executable, str(Q / "mock" / "mock.py")], env=dict(os.environ, MOCK_PORT=str(MP), MOCK_LATENCY="0"),
                          cwd=str(Q / "mock"), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)]
MB = "http://127.0.0.1:%d" % MP
for _ in range(100):
    try: urllib.request.urlopen(MB + "/__stats", timeout=2).read(); break
    except Exception: time.sleep(0.1)
BURSTS = [(3.0, 5.5), (8.2, 9.1), (12.0, 15.4), (19.3, 20.0), (23.5, 27.9), (31.0, 31.8), (35.2, 38.0), (41.7, 43.3),
          (47.0, 47.6), (50.1, 54.9), (58.8, 60.2), (64.0, 66.6), (70.3, 71.0), (74.4, 78.8), (83.0, 84.2)]
TONE = None
if not NO_FFMPEG:   # a "video" whose sound is tone bursts; the subtitle cues are the same bursts 2.3 s early
    ff = shutil.which("ffmpeg", path=PATH) or next(str(Path(d, "ffmpeg")) for d in ("/opt/homebrew/bin", "/usr/local/bin", "/usr/bin") if Path(d, "ffmpeg").is_file())
    expr = "+".join("between(t,%s,%s)" % b for b in BURSTS)
    TONE = W / "tone.mkv"
    subprocess.run([ff, "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "aevalsrc='(0.002+0.6*(%s))*sin(2*PI*700*t)':s=16000:d=90" % expr,
                    "-c:a", "pcm_s16le", "-y", str(TONE)], check=True)
    srt = "".join("%d\n00:%02d:%06.3f --> 00:%02d:%06.3f\nLine %d\n\n" % (i + 1, (a - 2.3) // 60, (a - 2.3) % 60, (b - 2.3) // 60, (b - 2.3) % 60, i + 1)
                  for i, (a, b) in enumerate(BURSTS)).replace(".", ",")
servers = {}
for name in ("py", "rs"):
    d = W / name; lib = d / "library"
    m = lib / "movies" / "Plain (2020)"; m.mkdir(parents=True)
    (m / "Plain (2020).mp4").write_bytes(bytes(range(256)) * 800)          # > 128 KB: has an OpenSubtitles hash
    (m / "Plain (2020).en.srt").write_text("1\n00:00:01,000 --> 00:00:04,000\nOld\n")
    e = lib / "shows" / "Show" / "Season 1"; e.mkdir(parents=True)
    (e / "Show.S01E02.mkv").write_bytes(b"\0" * 4096)
    if TONE:
        t = lib / "movies" / "Tone (2021)"; t.mkdir(parents=True)
        shutil.copy(TONE, t / "Tone (2021).mkv"); (t / "Tone (2021).en.srt").write_text(srt)
    (d / "data").mkdir(parents=True); (d / "config.json").write_text("{}")
    p = port()
    env = dict(os.environ, PORT=str(p), NIMBUS_LIBRARY=str(lib), NIMBUS_DATA_DIR=str(d / "data"), NIMBUS_CONFIG=str(d / "config.json"),
               TMDB_BASE=MB + "/3", NIMBUS_P2P="0", PATH=PATH, OS_BASE=MB + "/os/api/v1", SUBDL_BASE=MB + "/subdl/api/v1", SUBDL_DL=MB + "/subdl-dl")
    cmd = [str(Path(BIN).resolve())] if name == "rs" and BIN != "python" else (oracle.py_cmd(SRV / "server.py", PY) if name == "py" else [PY, str(SRV / "server.py"), "--no-browser"])
    servers[name] = (subprocess.Popen(cmd, cwd=str(d), env=env, stdout=open(d / "server.log", "w"), stderr=subprocess.STDOUT), p, d)
    procs.append(servers[name][0])
def call(name, method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    h = {"Content-Type": "application/json"} if data is not None else {}
    req = urllib.request.Request("http://127.0.0.1:%d%s" % (servers[name][1], path), data=data, headers=h, method=method)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        try: return e.code, json.loads(e.read() or b"null")
        except Exception: return e.code, None
def files(name):
    d = servers[name][2]
    out = {"config": json.loads((d / "config.json").read_text())}
    for f in ("sub_offsets.json", "sub_scales.json"):
        out[f] = json.loads((d / "data" / f).read_text()) if (d / "data" / f).exists() else None
    lib = d / "library"
    out["subs"] = {str(x.relative_to(lib)): x.read_text() for x in sorted(lib.rglob("*")) if x.suffix in (".srt", ".vtt")}
    return out
ok = bad = 0
def scrub(v):
    if isinstance(v, dict): return {k: scrub(x) for k, x in v.items() if k not in ("at", "seconds", "sync")}   # background sync timing
    if isinstance(v, (list, tuple)): return [scrub(x) for x in v]
    return v
def same(label, method, path, body=None):
    global ok, bad
    a, b = scrub(call("py", method, path, body)), scrub(call("rs", method, path, body))
    fa, fb = files("py"), files("rs")
    if a == b and fa == fb: ok += 1; print("  PASS", label)
    else:
        bad += 1; print("  FAIL", label, method, path, json.dumps(body))
        print("     python:", json.dumps(a, sort_keys=True)[:1500], json.dumps(fa, sort_keys=True)[:700])
        print("     rust:  ", json.dumps(b, sort_keys=True)[:1500], json.dumps(fb, sort_keys=True)[:700])
    return a
try:
    q = urllib.parse.quote
    for name in servers:
        for _ in range(150):
            try:
                if call(name, "GET", "/api/status")[0] == 200: break
            except Exception: pass
            time.sleep(0.2)
    V = "movies/Plain (2020)/Plain (2020).mp4"
    E = "shows/Show/Season 1/Show.S01E02.mkv"
    S, C = "/api/subs/search?video=", "/api/subs/config"
    same("search with no keys saved", "GET", S + q(V))
    same("auto with no keys saved", "POST", "/api/subs/auto", {"video": V})
    same("config: a bad OpenSubtitles key", "POST", C, {"os_api_key": "bad-key-1"})
    same("config: good keys, languages, auto on", "POST", C, {"os_api_key": " \"Bearer good-key\" ", "subdl_api_key": "dl-key",
                                                            "sub_langs": "EN, es ,", "sub_auto": 1, "sub_single": True})
    same("config: wrong OpenSubtitles password", "POST", C, {"os_username": "me", "os_password": "wrong"})
    same("config: right password", "POST", C, {"os_password": "right"})
    same("config: empty values keep the saved ones", "POST", C, {"os_api_key": "", "subdl_api_key": None})
    same("config: clear the SubDL key", "POST", C, {"subdl_api_key": "", "clear_subdl_api_key": True})
    same("config: SubDL key back", "POST", C, {"subdl_api_key": "dl-key"})
    same("config read back", "GET", C)
    same("search a film (saved languages, hash sent)", "GET", S + q(V))
    same("search a film in Spanish only", "GET", S + q(V) + "&langs=es")
    same("search an episode", "GET", S + q(E))
    same("search an unknown video", "GET", S + q("movies/Nope.mkv"))
    same("search without a video", "GET", "/api/subs/search")
    D = "/api/subs/download"
    same("download without an id", "POST", D, {"video": V})
    same("download an unknown kind of id", "POST", D, {"video": V, "id": "xx:1"})
    same("download for an unknown video", "POST", D, {"video": "movies/Nope.mkv", "id": "os:100"})
    same("download over the daily limit", "POST", D, {"video": V, "id": "os:999", "lang": "en"})
    same("download from OpenSubtitles (replaces the old one)", "POST", D, {"video": V, "id": "os:100", "lang": "EN!", "hashMatch": True})
    same("same download again", "POST", D, {"video": V, "id": "os:101", "lang": "en", "hashMatch": True})
    same("SubDL zip for an episode picks S01E02", "POST", D, {"video": E, "id": "subdl:/subtitle/abc.zip", "lang": "en", "hashMatch": True})
    same("config: keep every subtitle", "POST", C, {"sub_single": False})
    same("a second language next to the first", "POST", D, {"video": V, "id": "os:102", "lang": "es", "hashMatch": True})
    same("auto: already has English", "POST", "/api/subs/auto", {"video": V})
    same("auto: no video given", "POST", "/api/subs/auto", {})
    same("auto: unknown video", "POST", "/api/subs/auto", {"video": "movies/Nope.mkv"})
    A = "/api/subs/autosync"
    same("autosync: unknown video", "POST", A, {"id": "movies/Nope.mkv"})
    if TONE:
        T = "movies/Tone (2021)/Tone (2021).mkv"
        same("autosync measures and saves a 2.3 s shift", "POST", A, {"id": T})
        same("autosync status", "GET", "/api/subs/syncstatus?path=" + q("movies/Tone (2021)/Tone (2021).en.srt"))
        same("autosync again (cached)", "POST", A, {"id": T, "track": "movies/Tone (2021)/Tone (2021).en.srt"})
        same("autosync a track that isn't a subtitle", "POST", A, {"id": T, "track": "movies/Tone (2021)/Tone (2021).mkv"})
    if NO_FFMPEG:
        same("autosync without ffmpeg", "POST", A, {"id": V})
        same("autosync status after", "GET", "/api/subs/syncstatus?path=" + q("movies/Plain (2020)/Plain (2020).en.srt"))
    for name in servers:   # remove the episode's subtitle on both, then sync has nothing to work with
        call(name, "POST", "/api/subs/delete", {"path": "shows/Show/Season 1/Show.S01E02.en.srt", "video": E})
    same("autosync: no downloaded subtitles", "POST", A, {"video": E})
    same("auto: downloads the best English one", "POST", "/api/subs/auto", {"video": E})
finally:
    for p in procs:
        p.terminate()
print("subs online diff: %d passed, %d failed" % (ok, bad))
sys.exit(1 if bad else 0)
