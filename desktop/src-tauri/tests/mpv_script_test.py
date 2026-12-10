#!/usr/bin/env python3
"""Checks the desktop player's mpv side (mpv/scripts/nimbus.lua + config) with a real mpv, the way the app drives it.

Run on Linux with mpv, ffmpeg and an X display (CI: Xvfb):  python3 mpv_script_test.py [shots_dir]
- nimbus.lua says it's ready and answers init/item
- an adaptive ladder (2 HLS variants): a Quality pick inside the ladder is an mpv `vid` switch — no reload request
- "Original file" from the ladder asks the app for a reload (nimbus-load)
- Skip intro: ENTER while the button shows seeks to the end of the intro
- the end of an episode with another one queued holds there and sends nimbus-finished (never moves on by itself);
  the end of the last one sends nimbus-ended
- a screenshot with the controls (shots/desktop_player_linux.png)
"""
import http.server, json, os, shutil, socket, socketserver, subprocess, sys, tempfile, threading, time

HERE = os.path.dirname(os.path.abspath(__file__))
CONF = os.path.normpath(os.path.join(HERE, "..", "mpv"))
SHOTS = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "shots")
ok = fail = 0


EV = None


def check(cond, what):
    global ok, fail
    if not cond and EV is not None:
        print("       script messages so far:", EV.msgs)
    if cond:
        ok += 1
        print("  ok  ", what)
    else:
        fail += 1
        print("  FAIL", what)


def make_media(d):
    v = os.path.join(d, "film.mkv")
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=24", "-f", "lavfi", "-i",
                    "sine=frequency=440", "-t", "40", "-c:v", "libx264", "-g", "48", "-pix_fmt", "yuv420p", "-c:a", "aac", v], check=True)
    hls = os.path.join(d, "hls")
    os.makedirs(hls)
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-i", v,
                    "-filter_complex", "[0:v]split=2[a][b];[a]scale=1280:720[v1];[b]scale=854:480[v2]",
                    "-map", "[v1]", "-map", "0:a", "-map", "[v2]", "-map", "0:a",
                    "-c:v", "libx264", "-g", "48", "-keyint_min", "48", "-sc_threshold", "0", "-c:a", "aac",
                    "-b:v:0", "2000k", "-b:v:1", "800k",
                    "-f", "hls", "-hls_time", "4", "-hls_playlist_type", "vod", "-master_pl_name", "master.m3u8",
                    "-var_stream_map", "v:0,a:0 v:1,a:1", os.path.join(hls, "v%v.m3u8")], check=True)
    return v, os.path.join(hls, "master.m3u8")


class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass


class Ipc:
    def __init__(self, path):
        self.s = socket.socket(socket.AF_UNIX)
        for _ in range(100):
            try:
                self.s.connect(path)
                break
            except OSError:
                time.sleep(0.1)
        self.f = self.s.makefile("rwb")
        self.n = 0
        self.events = []

    def cmd(self, *args):
        self.n += 1
        self.f.write((json.dumps({"command": list(args), "request_id": self.n}) + "\n").encode())
        self.f.flush()
        while True:
            line = self.f.readline()
            if not line:
                return None
            v = json.loads(line)
            if v.get("request_id") == self.n:
                return v
            self.events.append(v)

    def get(self, prop):
        r = self.cmd("get_property", prop)
        return r and r.get("data")


class Events(threading.Thread):
    def __init__(self, path):
        super().__init__(daemon=True)
        self.ipc = Ipc(path)
        self.msgs = []

    def run(self):
        while True:
            line = self.ipc.f.readline()
            if not line:
                return
            v = json.loads(line)
            if v.get("event") == "client-message" and v["args"] and v["args"][0].startswith("nimbus-"):
                self.msgs.append((v["args"][0][7:], json.loads(v["args"][1]) if len(v["args"]) > 1 and v["args"][1] else None))

    def wait(self, name, t=10):
        end = time.time() + t
        while time.time() < end:
            for m in self.msgs:
                if m[0] == name:
                    self.msgs.remove(m)
                    return m
            time.sleep(0.05)
        return None


def shot(name):
    # the x11 output can't screenshot its own window with the controls: grab the screen instead
    subprocess.run(["import", "-window", "root", "-crop", "1280x720+0+0", os.path.join(SHOTS, name)], check=False)


def wait_until(f, t=10):
    end = time.time() + t
    while time.time() < end:
        try:
            if f():
                return True
        except Exception:
            pass
        time.sleep(0.1)
    return False


def main():
    d = tempfile.mkdtemp()
    try:
        film, master = make_media(d)
        os.chdir(d)
        srv = socketserver.TCPServer(("127.0.0.1", 0), Quiet)
        port = srv.server_address[1]
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{port}"
        sock = os.path.join(d, "mpv.sock")
        uosc = os.path.isfile(os.path.join(CONF, "scripts", "uosc", "main.lua"))
        args = ["mpv", f"--input-ipc-server={sock}", f"--config-dir={CONF}", "--config=yes", "--idle=yes", "--keep-open=no",
                "--no-terminal", "--vo=x11", "--hwdec=no", "--ao=null", "--geometry=1280x720+0+0",
                f"--log-file={os.path.join(d, 'mpv-full.log')}"]
        if not uosc:
            args.append("--osc=yes")
        log = open(os.path.join(d, "mpv.log"), "w")
        mpv = subprocess.Popen(args, stdout=log, stderr=subprocess.STDOUT)
        print("mpv config:", CONF, "uosc:", uosc)
        cmd = Ipc(sock)
        ev = Events(sock)
        ev.start()
        global EV
        EV = ev
        check(ev.wait("ready", 8) is not None, "nimbus.lua says it's ready")
        items = [{"title": "Test", "subtitle": "S1:E1"}, {"title": "Test", "subtitle": "S1:E2"}]
        cmd.cmd("script-message-to", "nimbus", "init", json.dumps({"items": items, "index": 0, "type": "show", "quality": "auto", "uosc": uosc,
                                                                  "subStyle": {"size": 100, "bg": "box"}, "upscale": {"mode": "off"},
                                                                  "shaderDir": os.path.join(CONF, "shaders")}))
        # --- the adaptive ladder
        rend = [{"id": "720p", "label": "720p", "height": 720, "kbps": 2000}, {"id": "480p", "label": "480p", "height": 480, "kbps": 800}]
        cmd.cmd("script-message-to", "nimbus", "item", json.dumps({"index": 0, "mode": "ladder", "renditions": rend, "current": "720p", "quality": "auto"}))
        cmd.cmd("loadfile", base + "/hls/master.m3u8", "replace")
        check(wait_until(lambda: (cmd.get("time-pos") or 0) > 0.5, 15), "the ladder plays")
        tracks = [t for t in (cmd.get("track-list") or []) if t.get("type") == "video"]
        print("  video tracks:", [(t.get("id"), t.get("hls-bitrate"), t.get("demux-h")) for t in tracks])
        check(len(tracks) >= 2, "mpv lists both variants as video tracks")
        low = min(tracks, key=lambda t: ((t.get("hls-bitrate") or 0), (t.get("demux-bitrate") or 0), (t.get("demux-h") or 0))) if tracks else {}
        cmd.cmd("script-message-to", "nimbus", "quality", "480p")
        check(wait_until(lambda: cmd.get("vid") == low.get("id"), 5), "Quality 480p switches the variant (vid %s)" % low.get("id"))
        # newer mpv switches live; an mpv that can't (0.34 ends or freezes the stream) makes nimbus.lua ask the app to
        # reload at the same place with that step — play the app's part here
        m = ev.wait("load", 7)
        if m is None:
            print("  (this mpv switched the variant live)")
            check(True, "…without asking for a reload")
        else:
            print("  (this mpv can't switch live: nimbus.lua asked for a reload)", m)
            check(m[1].get("step") == "480p", "…the reload keeps the 480p step")
            cmd.cmd("script-message-to", "nimbus", "item", json.dumps({"index": 0, "mode": "ladder", "renditions": rend, "current": "720p",
                                                                      "step": m[1].get("step"), "quality": m[1].get("quality")}))
            cmd.cmd("set_property", "start", "%.1f" % (m[1].get("start") or 0))
            cmd.cmd("loadfile", base + "/hls/master.m3u8", "replace")
            check(wait_until(lambda: (cmd.get("time-pos") or 0) >= (m[1].get("start") or 0) + 0.5, 15), "…and plays on from the same place")
            check(cmd.get("vid") == low.get("id"), "…on the 480p variant")
        pos_before = cmd.get("time-pos") or 0
        time.sleep(2)
        check((cmd.get("time-pos") or 0) > pos_before, "…and keeps playing")
        # --- upscaling (shaders copied from shaders/upscale by tools/fetch-uosc.sh)
        if os.path.exists(os.path.join(CONF, "shaders", "presets.json")):
            cmd.cmd("script-message-to", "nimbus", "upscale", json.dumps({"mode": "always", "preset": "natural", "when": "always"}))
            check(wait_until(lambda: any("ravu" in str(x) for x in (cmd.get("glsl-shaders") or [])), 5), "Upscaling Natural sets the RAVU shader live")
            cmd.cmd("script-message-to", "nimbus", "upscale", json.dumps({"mode": "always", "preset": "animation"}))
            check(wait_until(lambda: any("Anime4K" in str(x) for x in (cmd.get("glsl-shaders") or [])), 5), "…Animation switches to Anime4K")
            check((cmd.get("time-pos") or 0) > 1.0 and not cmd.get("idle-active"), "…while the stream keeps playing")
            cmd.cmd("script-message-to", "nimbus", "upscale", json.dumps({"mode": "off"}))
            check(wait_until(lambda: not (cmd.get("glsl-shaders") or []), 5), "Upscaling Off clears the shaders")
        else:
            print("  (no presets.json: upscaling checks skipped)")
        os.makedirs(SHOTS, exist_ok=True)
        cmd.cmd("script-message-to", "nimbus", "quality", "original")
        m = ev.wait("load", 5)
        check(m is not None and m[1].get("quality") == "original", "Original file from the ladder asks the app to reload")
        ev.msgs.clear()
        # --- the file itself, Skip intro, Next episode, end of file
        cmd.cmd("script-message-to", "nimbus", "item", json.dumps({"index": 0, "mode": "direct", "quality": "auto",
                                                                  "markers": {"intro": {"start": 0, "end": 9}}}))
        cmd.cmd("loadfile", base + "/film.mkv", "replace")
        check(wait_until(lambda: (cmd.get("time-pos") or 0) > 1.0, 10), "the file plays")
        time.sleep(0.6)
        cmd.cmd("mouse", 640, 600)   # show the controls for the screenshot
        time.sleep(0.4)
        shot("desktop_player_linux.png")
        cmd.cmd("keypress", "ENTER")
        check(wait_until(lambda: (cmd.get("time-pos") or 0) >= 8.5, 5), "ENTER on Skip intro jumps past the intro")
        cmd.cmd("seek", 35, "absolute")
        time.sleep(0.8)
        shot("desktop_player_next_linux.png")
        # another episode is queued: the next one never starts by itself — playback holds on the last moments, the
        # episode is reported as finished and Next episode stays up
        m = ev.wait("finished", 12)
        check(m is not None, "the end of the episode is reported (nimbus-finished)")
        time.sleep(1.0)
        check(cmd.get("pause") is True and not cmd.get("idle-active"), "…and it holds there instead of moving on")
        check(ev.wait("next", 1) is None and ev.wait("ended", 1) is None, "…without asking for the next episode")
        # the last episode: the file ends as before
        cmd.cmd("script-message-to", "nimbus", "item", json.dumps({"index": 1, "mode": "direct", "quality": "auto"}))
        cmd.cmd("loadfile", base + "/film.mkv", "replace")
        check(wait_until(lambda: (cmd.get("time-pos") or 0) > 0.5, 10) and cmd.get("pause") is False, "the next file plays (not left paused)")
        cmd.cmd("seek", 35, "absolute")
        m = ev.wait("ended", 12)
        check(m is not None, "the end of the last episode is reported (nimbus-ended)")
        # the Quality menu, for the screenshot (last: an open menu takes the keys)
        cmd.cmd("loadfile", base + "/film.mkv", "replace")
        wait_until(lambda: (cmd.get("time-pos") or 0) > 0.5, 10)
        cmd.cmd("script-message-to", "nimbus", "quality-menu")
        time.sleep(1.2)
        shot("desktop_player_menu_linux.png")
        print("  script messages left over:", ev.msgs)
        cmd.cmd("quit")
        try:
            mpv.wait(5)
            check(True, "mpv quits when told to")
        except subprocess.TimeoutExpired:
            # uosc 5.2 on mpv 0.34 keeps the process alive after "Exiting... (Quit)"; the app ends it once mpv has closed
            # its control channel (player.rs). What matters: the channel is closed.
            try:
                closed = cmd.cmd("get_property", "pid") is None
            except OSError:
                closed = True   # broken pipe: the channel is closed
            check(closed, "mpv closes its control channel on quit (the app ends the process)")
            mpv.kill()
        log.close()
        text = open(os.path.join(d, "mpv-full.log"), errors="replace").read()
        # attribute by mpv's script tag, not by path: the repo folder is called Nimbus, so every script's path has "nimbus"
        def errs(tag, fname):
            return [l for l in text.splitlines() if (("[" + tag + "]") in l or fname in l) and ("lua error" in l.lower() or "stack traceback" in l.lower() or "][e][" in l.lower())]
        bad = errs("nimbus", "scripts/nimbus.lua")
        check(not bad, "no Lua errors from nimbus.lua")
        bad_uosc = errs("uosc", "scripts/uosc/")
        check(not bad_uosc, "no Lua errors from uosc (controls keep drawing)")
        if bad or bad_uosc:
            print("\n".join((bad + bad_uosc)[:20]))
        print("---- mpv log (last lines) ----")
        print("\n".join(text.splitlines()[-40:]))
        print("---- mpv log (script, warnings, errors) ----")
        keep = [l for l in text.splitlines() if "[nimbus]" in l or "[uosc]" in l or "[ipc" in l or " e]" in l.lower() or "[e]" in l.lower() or " w]" in l.lower()]
        print("\n".join(keep[-150:]))
    finally:
        os.chdir("/")
        shutil.rmtree(d, ignore_errors=True)
    print(f"\n{ok} passed, {fail} failed")
    sys.exit(1 if fail else 0)


if __name__ == "__main__":
    main()
