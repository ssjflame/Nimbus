#!/bin/bash
# Nimbus — one command for everything.
#
#   nimbus              start Nimbus (connects Google Drive too if you've set up rclone)
#   nimbus --host       ...and put it online with Tailscale Funnel
#   nimbus --no-drive   start without Google Drive
#   nimbus --lan        also reachable from other devices on your Wi-Fi
#   nimbus stop         stop Nimbus, take it offline and disconnect Drive
#   ./nimbus.sh --install   one-time: lets you type `nimbus` in any Terminal window
#
# Close the window or press Ctrl+C to stop everything this window started.

# A double-clicked .command (or a fresh Terminal) may not have Homebrew / rclone on its PATH yet.
ORIG_PATH="$PATH"
export PATH="/opt/homebrew/bin:/usr/local/bin:$HOME/bin:$HOME/.local/bin:$PATH"

# A real Python 3? (on a Mac without the developer tools, `python3` exists but only offers to install them)
have_python() { python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 8) else 1)' >/dev/null 2>&1; }

# ---- where Nimbus lives (works through the `nimbus` symlink too)
SELF="$0"
if have_python; then
  SELF="$(python3 -c 'import os,sys; print(os.path.realpath(sys.argv[1]))' "$0")"
fi
HERE="$(cd "$(dirname "$SELF")" && pwd)"
cd "$HERE" || exit 1

PORT="${PORT:-8080}"
REMOTE="${NIMBUS_REMOTE:-gdrive}"          # the name you gave the remote in `rclone config`
FOLDER="${NIMBUS_DRIVE_FOLDER:-Nimbus}"    # the folder in your Drive that holds movies/ and shows/
# How much disk the Drive cache may use (GB): NIMBUS_CACHE_GB, else "drive_cache_gb" in config.json, else 100.
# A big cache = films you've started play back from your Mac's disk, so seeking a 4K film doesn't re-download it.
_cfg_cache_gb() {
  _c="${NIMBUS_CONFIG:-$(cd "$(dirname "$0")" && pwd)/config.json}"
  [ -f "$_c" ] && python3 -c 'import json,sys;v=json.load(open(sys.argv[1])).get("drive_cache_gb");print(int(v) if v else "")' "$_c" 2>/dev/null
}
CACHE_GB="${NIMBUS_CACHE_GB:-$(_cfg_cache_gb)}"
CACHE_GB="${CACHE_GB:-100}"
MNT="${NIMBUS_MOUNT:-$HOME/NimbusDrive}"

HOST=0; DRIVE=1; INSTALL=0; STOP=0; PAUSE=0; SERVER_ARGS=()
for a in "$@"; do
  case "$a" in
    --host) HOST=1 ;;
    --no-drive) DRIVE=0 ;;
    --install) INSTALL=1 ;;
    stop|--stop) STOP=1 ;;
    --pause-on-exit) PAUSE=1 ;;        # used by the double-click .command files
    -h|--help) sed -n '2,12p' "$SELF" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) SERVER_ARGS+=("$a") ;;          # --lan, --no-browser, --library … go to server.py
  esac
done

# where server.py keeps its data/settings (NIMBUS_DATA_DIR / NIMBUS_CONFIG; default: next to this script)
DATA_DIR="${NIMBUS_DATA_DIR:-$HERE/data}"
if [ -n "${NIMBUS_CONFIG:-}" ]; then CONFIG="$NIMBUS_CONFIG"
elif [ -n "${NIMBUS_DATA_DIR:-}" ]; then CONFIG="$NIMBUS_DATA_DIR/config.json"
else CONFIG="$HERE/config.json"; fi

say()  { echo "  $*"; }
ok()   { echo "  ✓ $*"; }
miss() { echo "  – $*"; }
pause_exit() { [ "$PAUSE" = 1 ] && read -r -p "  Press Enter to close…"; exit "${1:-0}"; }
is_mounted() { mount | grep -qF " on ${MNT} "; }
find_ts() {
  TS="$(command -v tailscale 2>/dev/null)"
  [ -z "$TS" ] && [ -x "/Applications/Tailscale.app/Contents/MacOS/Tailscale" ] && TS="/Applications/Tailscale.app/Contents/MacOS/Tailscale"
}
run_port() {   # port of the Nimbus started from this folder (data/run.json), else $PORT
  python3 - "$DATA_DIR/run.json" "$PORT" <<'PY' 2>/dev/null || echo "$PORT"
import json, sys
try:
    print(json.load(open(sys.argv[1])).get("port") or sys.argv[2])
except Exception:
    print(sys.argv[2])
PY
}
nimbus_up() { curl -s -m 2 "http://127.0.0.1:$1/api/status" 2>/dev/null | grep -q '"version"'; }

# ---- one-time install of the `nimbus` command
if [ "$INSTALL" = 1 ]; then
  chmod +x "$HERE/nimbus.sh" "$HERE"/*.command 2>/dev/null
  BIN="$HOME/.local/bin"
  mkdir -p "$BIN"
  ln -sf "$HERE/nimbus.sh" "$BIN/nimbus"
  ok "Made the 'nimbus' command: $BIN/nimbus → $HERE/nimbus.sh"
  case ":$ORIG_PATH:" in
    *":$BIN:"*) ok "$BIN is already on your PATH." ;;
    *)
      for rc in "$HOME/.zshrc" "$HOME/.bash_profile"; do
        if [ -f "$rc" ] || [ "$rc" = "$HOME/.zshrc" ]; then
          if ! grep -qs 'NIMBUS_PATH' "$rc"; then
            printf '\nexport PATH="$HOME/.local/bin:$PATH"  # NIMBUS_PATH (added by nimbus.sh --install)\n' >> "$rc"
            ok "Added $BIN to your PATH in $rc"
          fi
        fi
      done
      say "Open a new Terminal window (or run: source ~/.zshrc) and then just type:  nimbus"
      ;;
  esac
  say "If you move the Nimbus folder, run ./nimbus.sh --install again from its new place."
  exit 0
fi

have_python || { echo ""; say "Python 3 isn't installed. Run:  xcode-select --install   then try again."; pause_exit 1; }

# ---- nimbus stop
if [ "$STOP" = 1 ]; then
  P="$(run_port)"
  PID="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("pid",""))' "$DATA_DIR/run.json" 2>/dev/null)"
  if [ -n "$PID" ] && kill -0 "$PID" 2>/dev/null; then kill "$PID" && ok "Stopped Nimbus."; else miss "Nimbus wasn't running from this folder."; fi
  find_ts
  if [ -n "$TS" ] && "$TS" funnel status 2>/dev/null | grep -q "https://"; then
    "$TS" funnel reset >/dev/null 2>&1 && ok "Nimbus is no longer online."
  fi
  if is_mounted; then
    (umount "$MNT" 2>/dev/null || diskutil unmount "$MNT" >/dev/null 2>&1) && ok "Disconnected Google Drive."
  fi
  exit 0
fi

# ---- what's installed
echo ""
echo "  Nimbus"
ok "Python $(python3 -c 'import sys; print("%d.%d" % sys.version_info[:2])')"
if command -v ffmpeg >/dev/null 2>&1; then ok "ffmpeg (MKV, HEVC, subtitles all play)"; else miss "ffmpeg not found — only MP4/WebM will play.  Install:  brew install ffmpeg"; fi
HAVE_RCLONE=0; command -v rclone >/dev/null 2>&1 && HAVE_RCLONE=1
if [ "$HAVE_RCLONE" = 1 ]; then ok "rclone"; else miss "rclone not found — Google Drive is off (see README → Google Drive)"; fi
find_ts
if [ -n "$TS" ]; then ok "Tailscale"; else miss "Tailscale not found — 'nimbus --host' needs it (tailscale.com/download/mac)"; fi
# config.json "auto_host": true = always put Nimbus online
if [ "$HOST" = 0 ] && python3 -c 'import json,sys; sys.exit(0 if json.load(open(sys.argv[1])).get("auto_host") else 1)' "$CONFIG" 2>/dev/null; then HOST=1; fi
echo ""

# ---- Google Drive
MOUNTED_HERE=0
if [ "$DRIVE" = 1 ] && [ "$HAVE_RCLONE" = 1 ]; then
  if rclone listremotes 2>/dev/null | grep -q "^${REMOTE}:"; then
    mkdir -p "$MNT" "$HOME/.cache/nimbus-rclone"
    if is_mounted; then
      ok "Google Drive is already connected."
    else
      say "Connecting Google Drive…"
      rclone mount "${REMOTE}:" "$MNT" \
        --vfs-cache-mode full --vfs-cache-max-size "${CACHE_GB}G" --vfs-cache-max-age 336h \
        --vfs-read-chunk-size 32M --vfs-read-chunk-size-limit 2G --vfs-read-ahead 2G --buffer-size 256M \
        --dir-cache-time 1000h --poll-interval 1m --attr-timeout 30s \
        --cache-dir "$HOME/.cache/nimbus-rclone" --volname "Google Drive" --allow-non-empty --daemon \
        && for _ in $(seq 1 40); do is_mounted && break; sleep 0.5; done
      if is_mounted; then MOUNTED_HERE=1; ok "Google Drive connected at $MNT"; else miss "Couldn't connect Google Drive (is FUSE-T installed? see README). Carrying on without it."; fi
    fi
    if is_mounted; then
      mkdir -p "$MNT/$FOLDER/movies" "$MNT/$FOLDER/shows" 2>/dev/null
      export NIMBUS_DRIVE_PATH="$MNT/$FOLDER"
    fi
  else
    miss "No rclone remote called '${REMOTE}' — Google Drive is off. (Set one up with: rclone config)"
  fi
fi

# ---- clean up whatever this window started, however it ends (Ctrl+C, closing the window, nimbus stop)
SPID=""; FUNNEL_HERE=0; HANDED_OFF=0; CAFF=""; DONE=0
cleanup() {
  [ "$DONE" = 1 ] && return; DONE=1
  trap - INT TERM HUP EXIT
  if [ -n "$SPID" ] && kill -0 "$SPID" 2>/dev/null; then kill "$SPID" 2>/dev/null; wait "$SPID" 2>/dev/null; fi
  [ -n "$CAFF" ] && kill "$CAFF" 2>/dev/null
  if [ "$FUNNEL_HERE" = 1 ]; then "$TS" funnel reset >/dev/null 2>&1; say "Nimbus is offline."; fi
  if [ "$MOUNTED_HERE" = 1 ]; then
    if [ "$HANDED_OFF" = 1 ]; then say "Leaving Google Drive connected for the Nimbus that's already running."
    else (umount "$MNT" 2>/dev/null || diskutil unmount "$MNT" >/dev/null 2>&1) && say "Google Drive disconnected."; fi
  fi
  say "Bye!"
}
trap 'cleanup; exit 0' INT TERM HUP
trap cleanup EXIT

# ---- start the server (if one's already running it hands over: adds Drive to it and opens the browser)
python3 server.py "${SERVER_ARGS[@]}" &
SPID=$!
UP=""
for _ in $(seq 1 60); do
  if ! kill -0 "$SPID" 2>/dev/null; then break; fi
  # data/run.json is written by *our* server once it's listening (a Nimbus already running from this folder has its own pid)
  RP="$(python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); print("%s %s" % (d.get("pid",""), d.get("port","")))' "$DATA_DIR/run.json" 2>/dev/null)"
  if [ "${RP%% *}" = "$SPID" ] && nimbus_up "${RP##* }"; then UP="${RP##* }"; break; fi
  sleep 0.25
done
if [ -z "$UP" ] && ! kill -0 "$SPID" 2>/dev/null; then
  wait "$SPID"; code=$?; SPID=""
  case "$code" in
    10) HANDED_OFF=1; UP="$PORT" ;;
    11|12) pause_exit 1 ;;
    *) say "Nimbus stopped with an error (code $code) — see above."; pause_exit 1 ;;
  esac
fi

# ---- put it online
if [ "$HOST" = 1 ]; then
  if [ -z "$TS" ]; then
    miss "Can't put Nimbus online: Tailscale isn't installed (opening the download page)."
    open "https://tailscale.com/download/mac" 2>/dev/null
  else
    say "Turning on Tailscale Funnel for port ${UP:-$PORT}…  (the first time it may ask you to approve Funnel in your browser)"
    if "$TS" funnel --bg "${UP:-$PORT}"; then
      FUNNEL_HERE=1
      URL="$("$TS" funnel status 2>/dev/null | grep -Eo 'https://[^ ]+' | head -1)"
      echo ""
      echo "  ================================================================"
      echo "   Nimbus is online at:  ${URL:-see 'tailscale funnel status'}"
      echo "   Anyone with that link can watch. Adding/editing titles only"
      echo "   works from this Mac (http://localhost:${UP:-$PORT})."
      echo "  ================================================================"
      command -v caffeinate >/dev/null 2>&1 && { caffeinate -i -w $$ & CAFF=$!; }   # keep the Mac awake while hosting (dies with this window)
    else
      miss "Funnel couldn't start — see the message above. Nimbus still works on this Mac."
    fi
  fi
fi

if [ -n "$SPID" ] || [ "$FUNNEL_HERE" = 1 ]; then
  echo ""
  say "Close this window or press Ctrl+C to stop everything this window started."
fi
if [ -n "$SPID" ]; then
  wait "$SPID"
  SPID=""
elif [ "$FUNNEL_HERE" = 1 ]; then
  # handed over to an already-running Nimbus: stay open so it stays online as long as this window
  while true; do sleep 3600 & wait $!; done
fi
