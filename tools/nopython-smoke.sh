#!/usr/bin/env bash
# Go/no-go item 10: an installed Nimbus starts its Rust core on a machine with NO Python, and works.
# Shell + curl only (it must not need Python itself). Used by CI on macOS (Nimbus.app under a sandbox that refuses to
# run any python) and in a bare ubuntu:22.04 container (.deb and AppImage); Windows has the same checks in PowerShell.
#
#   LABEL=deb DATA=/tmp/d LIB=/tmp/lib PORT_FILE=/tmp/d/desktop-state.json FFMPEG=/path/ffmpeg \
#     tools/nopython-smoke.sh <command that starts the app...>
#
# Checks: no python can be run here; the app's server answers /api/status as the Rust core, not a fallback; the web
# app's page loads; a short clip made with the app's own ffmpeg converts to HLS (a first segment comes back).
set -u
LABEL="${LABEL:-app}"; DATA="${DATA:?}"; LIB="${LIB:?}"; PORT_FILE="${PORT_FILE:?}"; FFMPEG="${FFMPEG:?}"
fail() { echo "::error::$LABEL: $*"; for f in "$DATA"/logs/*.log "$DATA"/*.log "$DATA/app.out"; do [ -f "$f" ] && { echo "--- $f"; tail -40 "$f"; }; done; kill "$APP" 2>/dev/null; exit 1; }
ok() { echo "  PASS $LABEL: $*"; }

# 1. no python here: neither on PATH nor at the usual places (a sandbox may leave the file but refuse to run it)
for p in python3 python python2 /usr/bin/python3 /usr/local/bin/python3 /opt/homebrew/bin/python3; do
  if out=$("$p" -c 'print("py-alive")' 2>/dev/null) && [ "$out" = py-alive ]; then
    echo "::error::$LABEL: $p still runs here, so this check would prove nothing"; exit 1
  fi
done
ok "no python can be run"

# 2. a 6 s clip in the library, made with the ffmpeg the app ships
mkdir -p "$DATA" "$LIB/movies/Clip (2020)"
"$FFMPEG" -hide_banner -loglevel error -y -f lavfi -i testsrc2=size=640x360:rate=24:duration=6 -f lavfi -i sine=f=440:d=6 \
  -c:v libx264 -preset ultrafast -pix_fmt yuv420p -c:a aac "$LIB/movies/Clip (2020)/Clip (2020).mkv" || { echo "::error::$LABEL: the bundled ffmpeg couldn't make a clip"; exit 1; }

# 3. start the app
"$@" > "$DATA/app.out" 2>&1 &
APP=$!
PORT=""
for i in $(seq 1 120); do
  PORT=$(grep -o '"port": *[0-9]*' "$PORT_FILE" 2>/dev/null | head -1 | grep -o '[0-9]*$')
  [ -n "$PORT" ] && curl -sf "http://127.0.0.1:$PORT/api/status" > "$DATA/status.json" 2>/dev/null && break
  kill -0 "$APP" 2>/dev/null || fail "the app exited (code $(wait $APP; echo $?))"
  sleep 1
done
[ -s "$DATA/status.json" ] || fail "the app's server never answered (port file: $(cat "$PORT_FILE" 2>/dev/null))"
cat "$DATA/status.json"; echo
grep -q '"server": *"rust"' "$DATA/status.json" || fail "the server is not the Rust core"
grep -q '"fallback"' "$DATA/status.json" && fail "the server says it is a fallback"
ok "the app started the Rust core on port $PORT"

# 4. the web app loads
curl -sf "http://127.0.0.1:$PORT/" > "$DATA/index.html" || fail "the web app's page didn't load"
grep -qi "<html" "$DATA/index.html" && grep -qi "nimbus" "$DATA/index.html" || fail "the page isn't the Nimbus web app"
ok "the web app loads"

# 5. a conversion: the library sees the clip, a 480p HLS stream starts and its first segment arrives
curl -sf "http://127.0.0.1:$PORT/api/library" > "$DATA/library.json" || fail "no library answer"
VID="movies/Clip (2020)/Clip (2020).mkv"
for i in $(seq 1 30); do grep -q "Clip (2020).mkv" "$DATA/library.json" && break; sleep 1; curl -sf "http://127.0.0.1:$PORT/api/library" > "$DATA/library.json"; done
grep -q "Clip (2020).mkv" "$DATA/library.json" || fail "the clip never showed up in the library"
curl -sf -X POST -H "Content-Type: application/json" -d "{\"video\": \"$VID\", \"quality\": \"480p\", \"client\": \"nopython\"}" \
  "http://127.0.0.1:$PORT/api/stream/start" > "$DATA/start.json" || fail "the stream didn't start: $(cat "$DATA/start.json" 2>/dev/null)"
SESSION=$(grep -o '"session": *"[^"]*"' "$DATA/start.json" | head -1 | sed 's/.*"\([^"]*\)"$/\1/')
[ -n "$SESSION" ] || fail "no stream session: $(cat "$DATA/start.json")"
curl -sf --max-time 180 "http://127.0.0.1:$PORT/api/stream/$SESSION/seg-0.ts" -o "$DATA/seg0.ts" || fail "the first HLS segment never came"
[ "$(wc -c < "$DATA/seg0.ts")" -gt 10000 ] || fail "the first segment is suspiciously small ($(wc -c < "$DATA/seg0.ts") bytes)"
"${FFMPEG%ffmpeg}ffprobe" -v error -show_entries stream=codec_name -of csv=p=0 "$DATA/seg0.ts" | grep -q h264 || fail "the segment isn't h264 video"
ok "a clip converts to HLS with the bundled ffmpeg"

kill "$APP" 2>/dev/null; sleep 2; pkill -x nimbus-server 2>/dev/null || true
echo "$LABEL: all checks passed"
