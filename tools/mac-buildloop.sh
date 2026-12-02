#!/bin/bash
# Nimbus build loop for the Mac. Run it in Terminal and leave it open:
#     ~/Dev/Nimbus/tools/mac-buildloop.sh
# Every 20 s it pulls the latest code. When android/ or server-rs/ changed (or the tools on this Mac changed, e.g. the
# Android SDK finished installing, or the last build failed and something is new) it builds them and writes the output
# to .buildlogs/ in this folder. After a good Android build it installs the app on a phone connected over USB, opens it,
# and saves a screenshot and the error log. It also notes which VPN this Mac has (read-only) in .buildlogs/vpn.txt.
# It only ever runs the fixed commands below.
cd "$(dirname "$0")/.." || exit 1
ROOT="$PWD"; LOGS="$ROOT/.buildlogs"; mkdir -p "$LOGS"; APP_ID="app.nimbus.android"
[ -f "$HOME/.cargo/env" ] && . "$HOME/.cargo/env"
export ANDROID_HOME="${ANDROID_HOME:-$HOME/Library/Android/sdk}"
# Java: a 21 or 17 install if this Mac has one, else Android Studio's bundled one
for v in 21 17; do J=$(/usr/libexec/java_home -v $v 2>/dev/null) && [ -n "$J" ] && { export JAVA_HOME="$J"; break; }; done
[ -z "$JAVA_HOME" ] && [ -d "/Applications/Android Studio.app/Contents/jbr/Contents/Home" ] && export JAVA_HOME="/Applications/Android Studio.app/Contents/jbr/Contents/Home"
export PATH="$ANDROID_HOME/platform-tools:$PATH"
# One-time: install the Android SDK with Google's command-line tools if Android Studio hasn't done it.
# Running this script with NIMBUS_ACCEPT_ANDROID_LICENSES=1 accepts the Android SDK licence terms for you.
sdk_bootstrap() {
  [ -d "$ANDROID_HOME/platforms/android-35" ] && return 0
  [ "$NIMBUS_ACCEPT_ANDROID_LICENSES" = "1" ] || { echo "Android SDK missing. Re-run with NIMBUS_ACCEPT_ANDROID_LICENSES=1 to install it (accepts Google's SDK licences), or finish Android Studio's setup."; return 1; }
  arch=$([ "$(uname -m)" = "arm64" ] && echo mac_arm64 || echo mac_x86_64)
  zip="commandlinetools-${arch}-15859902_latest.zip"; tmp="$(mktemp -d)"
  echo "Downloading Android command-line tools…"
  curl -fL --retry 3 -o "$tmp/$zip" "https://dl.google.com/android/repository/$zip" || return 1
  mkdir -p "$ANDROID_HOME/cmdline-tools" && unzip -q -o "$tmp/$zip" -d "$tmp" || return 1
  rm -rf "$ANDROID_HOME/cmdline-tools/latest" && mv "$tmp/cmdline-tools" "$ANDROID_HOME/cmdline-tools/latest" || return 1
  sm="$ANDROID_HOME/cmdline-tools/latest/bin/sdkmanager"
  yes | "$sm" --licenses > /dev/null 2>&1
  "$sm" "platform-tools" "platforms;android-35" "build-tools;35.0.0" || return 1
  echo "Android SDK installed."
}
mkdir -p "$PWD/.buildlogs"; sdk_bootstrap 2>&1 | tee -a "$PWD/.buildlogs/sdk.log"
status() { printf '%s %s\n' "$(date '+%H:%M:%S')" "$*" | tee -a "$LOGS/status.log"; }
toolsig() { echo "$([ -d "$ANDROID_HOME/platforms" ] && ls "$ANDROID_HOME/platforms" | tr '\n' ' ')|$("$JAVA_HOME/bin/java" -version 2>&1 | head -1)|$(command -v cargo)"; }
tools() {
  { echo "time: $(date)"; echo "cargo: $(command -v cargo || echo MISSING) $(cargo --version 2>/dev/null)"
    echo "android sdk: $([ -d "$ANDROID_HOME/platforms" ] && ls "$ANDROID_HOME/platforms" | tr '\n' ' ' || echo MISSING)"
    echo "java: $([ -n "$JAVA_HOME" ] && "$JAVA_HOME/bin/java" -version 2>&1 | head -1 || echo MISSING) ($JAVA_HOME)"
    echo "adb devices: $(adb devices 2>/dev/null | sed 1d | tr '\n' ' ')"
    echo "disk: $(df -h "$ROOT" | awk 'NR==2 {print $4 " free of " $2}')"
    echo "server-rs build folder: $(du -sh "$ROOT/server-rs/target" 2>/dev/null | awk '{print $1}')"
    echo "head: $(git rev-parse --short HEAD)"; } > "$LOGS/tools.txt"
}
# Screenshots of every display (a foldable has two: cover and inner) plus the app's own log lines and any crash.
# Fixed adb commands only; files go through /data/local/tmp + adb pull so warnings never end up inside a PNG.
# shots <prefix>: one PNG per display, saved as <prefix>_<n>.png
shots() {
  ids=$(adb shell dumpsys SurfaceFlinger --display-id 2>/dev/null | tr -d '\r' | grep -oE 'Display [0-9]+' | awk '{print $2}')
  n=0
  if [ -z "$ids" ]; then
    adb shell screencap -p /data/local/tmp/nimbus_screen.png > /dev/null 2>&1 && adb pull /data/local/tmp/nimbus_screen.png "$1_0.png" > /dev/null 2>&1
  else
    for id in $ids; do
      adb shell screencap -d "$id" -p "/data/local/tmp/nimbus_screen_$n.png" > /dev/null 2>&1 && adb pull "/data/local/tmp/nimbus_screen_$n.png" "$1_$n.png" > /dev/null 2>&1
      adb shell rm -f "/data/local/tmp/nimbus_screen_$n.png" > /dev/null 2>&1
      n=$((n + 1))
    done
  fi
  adb shell rm -f /data/local/tmp/nimbus_screen.png > /dev/null 2>&1
}
capture_phone() {
  rm -f "$LOGS"/screen*.png
  { adb shell cmd display get-displays 2>&1; echo "--- wm size"; adb shell wm size 2>&1; echo "--- wm density"; adb shell wm density 2>&1
    echo "--- font scale"; adb shell settings get system font_scale 2>&1; echo "--- device state"; adb shell cmd device_state print-state 2>&1; } > "$LOGS/displays.txt"
  shots "$LOGS/screen"
  pid=$(adb shell pidof "$APP_ID" 2>/dev/null | tr -d '\r')
  if [ -n "$pid" ]; then adb logcat -d -t 400 --pid="$pid" '*:W' > "$LOGS/logcat.txt" 2>&1
  else echo "the app is not running (pidof $APP_ID found nothing): it may have crashed on start" > "$LOGS/logcat.txt"; fi
  adb logcat -d -b crash -t 200 > "$LOGS/logcat_crash.txt" 2>&1
  adb logcat -d -t 200 -s StrictMode:D > "$LOGS/strictmode.txt" 2>&1      # slow work on the main thread (debug builds log it)
}
# The screen tour (debug builds): opens each screen of the app with invented data in a separate "tour" process and
# photographs it. It never touches the real sign-in on the phone. It only runs when asked: writing a new word into
# .buildlogs/tour.request starts one tour (optionally followed by the screen names to visit).
TOUR_ALL="welcome connect signin setup profiles editprofile home recommended search lists downloads you film show request player player_eps player_subs player_quality player_converting more"
tour_phone() {
  adb devices 2>/dev/null | sed 1d | grep -q 'device$' || { status "tour: no phone connected"; return; }
  set -- $(cat "$LOGS/tour.request" 2>/dev/null); shift
  screens="$*"; [ -z "$screens" ] && screens="$TOUR_ALL"
  mkdir -p "$LOGS/tour"; rm -f "$LOGS/tour"/*.png
  status "tour: started"
  adb logcat -c 2>/dev/null
  for s in $screens; do
    case "$s" in *[!a-z_]*) continue;; esac
    adb shell am start -n "$APP_ID/$APP_ID.debug.TourActivity" --es screen "$s" > /dev/null 2>&1
    sleep 3
    shots "$LOGS/tour/$s"
  done
  tpid=$(adb shell pidof "$APP_ID:tour" 2>/dev/null | tr -d '\r')
  [ -n "$tpid" ] && adb logcat -d -t 600 --pid="$tpid" '*:W' > "$LOGS/tour/logcat.txt" 2>&1
  adb logcat -d -b crash -t 200 > "$LOGS/tour/logcat_crash.txt" 2>&1
  { adb shell cmd device_state print-state 2>&1; adb shell wm size 2>&1; adb shell wm density 2>&1; adb shell settings get system font_scale 2>&1; } > "$LOGS/tour/device.txt"
  adb shell am start -n "$APP_ID/$APP_ID.ui.MainActivity" > /dev/null 2>&1     # hand the phone back to the real app
  status "tour: done ($(ls "$LOGS/tour"/*.png 2>/dev/null | wc -l | tr -d ' ') pictures)"
}
tour_check() {
  [ -f "$LOGS/tour.request" ] || return
  want=$(cat "$LOGS/tour.request" 2>/dev/null); [ -n "$want" ] || return
  [ "$want" = "$(cat "$LOGS/tour.done" 2>/dev/null)" ] && return
  echo "$want" > "$LOGS/tour.done"
  tour_phone
}

build_android() {
  if low_disk "android"; then return; fi
  status "android: building $(git rev-parse --short HEAD)"
  [ -d "$ANDROID_HOME" ] && printf 'sdk.dir=%s\n' "$ANDROID_HOME" > android/local.properties
  tools/fetch-p2p-libs.sh > "$LOGS/p2p-libs.txt" 2>&1     # "connect from anywhere" library, built by CI
  ( cd android && { [ -x ./gradlew ] && ./gradlew --console=plain assembleDebug || gradle --console=plain assembleDebug; } ) > "$LOGS/android.log" 2>&1
  ARC=$?; echo "exit=$ARC head=$(git rev-parse --short HEAD) at=$(date '+%H:%M:%S')" > "$LOGS/android.result"
  if [ $ARC -eq 0 ] && adb devices 2>/dev/null | sed 1d | grep -q 'device$'; then
    apk=$(ls -t android/app/build/outputs/apk/debug/*.apk 2>/dev/null | head -1)
    if [ -n "$apk" ] && adb install -r "$apk" > "$LOGS/android.install.log" 2>&1; then
      status "android: installed on phone"
      adb logcat -c 2>/dev/null
      adb shell monkey -p "$APP_ID" 1 > /dev/null 2>&1
      sleep 4
      capture_phone
      status "android: opened on phone, screenshots + logs saved"
    fi
  fi
  status "android: exit $ARC"
}
free_gb() { df -g "$ROOT" 2>/dev/null | awk 'NR==2 {print $4}'; }
target_gb() { du -sg "$ROOT/server-rs/target" 2>/dev/null | awk '{print $1}'; }
low_disk() {
  f=$(free_gb); f=${f:-99}
  if [ "$f" -lt 5 ]; then status "SKIPPED $1: only ${f} GB free on this disk (need 5 GB). Free some space; builds resume on their own."; return 0; fi
  return 1
}
build_rust() {
  t=$(target_gb); t=${t:-0}
  # debug (for the tests) + release (for the shadow run's timings) together stay around 3-5 GB
  if [ "$t" -ge 7 ]; then status "server-rs: build folder is ${t} GB, clearing it"; rm -rf "$ROOT/server-rs/target"; fi
  if low_disk "server-rs"; then echo "exit=skipped-low-disk head=$(git rev-parse --short HEAD) at=$(date '+%H:%M:%S')" > "$LOGS/rust.result"; return; fi
  status "server-rs: building $(git rev-parse --short HEAD)"
  # the server only (the default member); the p2p client library is built in CI
  ( cd server-rs && cargo build --message-format=short 2>&1 && cargo test 2>&1 ) > "$LOGS/rust.log"
  rc=$?; echo "exit=$rc head=$(git rev-parse --short HEAD) at=$(date '+%H:%M:%S')" > "$LOGS/rust.result"
  status "server-rs: exit $rc (build folder $(target_gb) GB, $(free_gb) GB free)"
  [ $rc = 0 ] || return
  # the shadow run times a RELEASE build (what ships); a debug build is several times slower and says nothing
  if ! low_disk "server-rs release"; then
    status "server-rs: release build for the shadow run"
    ( cd server-rs && cargo build --release --message-format=short 2>&1 ) > "$LOGS/rust_release.log"
    echo "exit=$? head=$(git rev-parse --short HEAD) at=$(date '+%H:%M:%S')" > "$LOGS/rust_release.result"
  fi
  shadow_run
}
# VPN facts for the download guard (read-only; changes nothing on this Mac). Written once when the loop starts and
# again whenever a new word is put in .buildlogs/vpn.request. Values that could be secrets are never printed.
# Read-only shadow run: the freshly built Rust server on a temp copy of the app's small JSON state files, compared
# with the running Python server. NIMBUS_READONLY=1 refuses every non-GET request, never creates folders in the
# library and starts no p2p / port mapping / mDNS / backups. The temp copy is deleted afterwards.
shadow_run() {
  bin="$ROOT/server-rs/target/release/nimbus-server"; build=release
  [ -x "$bin" ] && [ "$bin" -nt "$ROOT/server-rs/target/debug/nimbus-server" ] || { bin="$ROOT/server-rs/target/debug/nimbus-server"; build=debug; }
  [ -x "$bin" ] || return
  src="$HOME/Library/Application Support/Nimbus"; [ -d "$src" ] || { echo "no app data folder" > "$LOGS/rust_shadow.txt"; return; }
  tmp=$(mktemp -d "${TMPDIR:-/tmp}/nimbus-shadow.XXXXXX") || return
  ( cd "$src" && find . -maxdepth 3 -type f -name '*.json' -size -20M ! -path './.*' | while IFS= read -r f; do
      mkdir -p "$tmp/$(dirname "$f")" && cp "$f" "$tmp/$f"; done )
  pyport=$(/usr/bin/python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("port",""))' "$src/run.json" 2>/dev/null)
  curl -fsS -m 3 "http://127.0.0.1:$pyport/api/status" 2>/dev/null | grep -q '"version"' || pyport=""
  port=$((18100 + RANDOM % 800))
  rm -f "$tmp/run.json"
  NIMBUS_READONLY=1 NIMBUS_P2P=0 NIMBUS_DATA_DIR="$tmp" NIMBUS_CONFIG="$tmp/config.json" NIMBUS_STATIC="$ROOT/server/static" PORT=$port \
    "$bin" > "$LOGS/rust_shadow_server.log" 2>&1 &
  spid=$!
  for _ in $(seq 1 40); do curl -fsS -m 2 "http://127.0.0.1:$port/api/status" >/dev/null 2>&1 && break; sleep 0.5; done
  { echo "head $(git rev-parse --short HEAD)"; SHADOW_BUILD=$build /usr/bin/python3 tools/shadow_diff.py "$port" "$pyport" 2>&1; } > "$LOGS/rust_shadow.txt"
  kill "$spid" 2>/dev/null; sleep 1; kill -9 "$spid" 2>/dev/null; wait "$spid" 2>/dev/null
  rm -rf "$tmp"
  status "shadow run: $(tail -2 "$LOGS/rust_shadow.txt" | tr '\n' ' ')"
}
shadow_check() { [ -f "$LOGS/shadow.request" ] && { rm -f "$LOGS/shadow.request"; shadow_run; }; }

vpn_diag() {
  { echo "time: $(date)"; echo "macOS: $(sw_vers -productVersion 2>/dev/null)"
    echo "=== scutil --nc list"; scutil --nc list 2>&1
    echo "=== scutil --nwi"; scutil --nwi 2>&1
    echo "=== route -n get 1.1.1.1"; route -n get 1.1.1.1 2>&1
    echo "=== route -n get default"; route -n get default 2>&1
    echo "=== netstat -rn -f inet (first 40)"; netstat -rn -f inet 2>&1 | head -40
    echo "=== ifconfig -l"; ifconfig -l 2>&1
    echo "=== tunnel interfaces (addresses only)"
    for i in $(ifconfig -l 2>/dev/null); do case "$i" in utun*|ipsec*|ppp*|tun*|tap*|wg*)
      echo "$i: $(ifconfig "$i" 2>/dev/null | grep -E 'flags=|inet ' | sed -E 's/^[[:space:]]+//' | tr '\n' ' ')";; esac; done
    echo "=== VPN apps in /Applications"; ls /Applications 2>/dev/null | grep -i -E "vpn|proton|mullvad|nord|wireguard|tailscale|surfshark|express|windscribe"
    echo "=== VPN processes"; ps -axo comm 2>/dev/null | grep -i -E "vpn|proton|mullvad|nord|wireguard|tailscale" | grep -v grep | sed -E 's#.*/##' | sort | uniq -c
    echo "=== system extensions"; systemextensionsctl list 2>/dev/null | grep -i -E "vpn|proton|wireguard|mullvad|nord"
    echo "=== ProtonVPN settings (names of connect/start/kill-switch keys; long values hidden)"
    defaults read ch.protonvpn.mac 2>/dev/null | grep -i -E "connect|kill|start" | head -20 | sed -E 's/= *"?[A-Za-z0-9+\/=_-]{24,}"?;/= <hidden>;/'
    echo "=== Nimbus /api/vpn/status"
    for port in $(lsof -nP -iTCP -sTCP:LISTEN 2>/dev/null | grep -i -E "^python|^Python" | grep -E '127\.0\.0\.1|\*|localhost' | sed -E 's/.*:([0-9]+) \(LISTEN\).*/\1/' | sort -u | head -6); do
      r=$(curl -s --max-time 5 "http://127.0.0.1:$port/api/vpn/status" 2>/dev/null)
      case "$r" in *active*) echo "port $port: $r";; esac
    done
  } > "$LOGS/vpn.txt" 2>&1
}
vpn_check() {
  [ -f "$LOGS/vpn.request" ] || return
  want=$(cat "$LOGS/vpn.request" 2>/dev/null); [ -n "$want" ] || return
  [ "$want" = "$(cat "$LOGS/vpn.done" 2>/dev/null)" ] && return
  echo "$want" > "$LOGS/vpn.done"; vpn_diag; status "vpn: facts saved"
}
# .buildlogs/logcat.request (any new word): the phone app's recent log at every level (player, ExoPlayer, network), the
# Mac's Nimbus server log tail and the installed app's version, for diagnosing playback. Read-only.
logcat_dump() {
  pid=$(adb shell pidof "$APP_ID" 2>/dev/null | tr -d '\r')
  { echo "app pid: ${pid:-not running}"; date
    if [ -n "$pid" ]; then adb logcat -d -t 6000 --pid="$pid" 2>&1 | grep -E 'NimbusPlayer|Nimbus|ExoPlayer|MediaCodec|HlsMedia|Hls|Playback|okhttp|Http|AndroidRuntime| E | W ' | tail -1500
    else adb logcat -d -t 6000 2>&1 | grep -E 'NimbusPlayer|ExoPlayer|HlsMedia' | tail -800; fi
  } > "$LOGS/logcat_play.txt" 2>&1
  { /usr/libexec/PlistBuddy -c 'Print CFBundleShortVersionString' /Applications/Nimbus.app/Contents/Info.plist 2>&1
    ls -la /Applications/Nimbus.app/Contents/Resources/server/transcode.py 2>&1
    echo "--- server.log (last 600 lines)"; tail -600 "$HOME/Library/Logs/Nimbus/server.log" 2>&1
    echo "--- ffmpeg processes"; ps -axo pid,etime,pcpu,command 2>/dev/null | grep -i '[f]fmpeg' | cut -c1-400
  } > "$LOGS/mac_server.txt" 2>&1
}
logcat_check() {
  [ -f "$LOGS/logcat.request" ] || return
  want=$(cat "$LOGS/logcat.request" 2>/dev/null); [ -n "$want" ] || return
  [ "$want" = "$(cat "$LOGS/logcat.done" 2>/dev/null)" ] && return
  echo "$want" > "$LOGS/logcat.done"; logcat_dump; status "logcat: saved"
}
tools; vpn_diag; status "build loop started"; LAST=""; FIRST=1; SIG="$(toolsig)"; ARC=1; SELF=$(cksum < "$0")
while true; do
  git fetch -q origin main 2>/dev/null
  NEW=$(git rev-parse origin/main 2>/dev/null)
  NOWSIG="$(toolsig)"
  if [ -n "$NEW" ] && [ "$NEW" != "$LAST" ]; then
    # server-rs/Cargo.lock is tracked in the repo: drop a copy cargo generated or touched here, so the fast-forward can't fail
    if git ls-files --error-unmatch server-rs/Cargo.lock >/dev/null 2>&1; then git checkout -q -- server-rs/Cargo.lock 2>/dev/null
    elif git cat-file -e origin/main:server-rs/Cargo.lock 2>/dev/null; then rm -f server-rs/Cargo.lock; fi
    OLD=$(git rev-parse HEAD); git merge -q --ff-only origin/main 2>>"$LOGS/status.log"
    # this script itself changed: start the new version
    [ "$(cksum < "$0")" != "$SELF" ] && { status "build loop updated, restarting"; exec "$0"; }
    CH=$(git diff --name-only "$OLD" "$NEW" 2>/dev/null)
    if [ $FIRST = 1 ] || echo "$CH" | grep -q '^android/'; then [ -d android ] && build_android; fi
    if [ -d server-rs ] && { [ $FIRST = 1 ] || echo "$CH" | grep -q '^server-rs/'; }; then build_rust; fi
    LAST="$NEW"; FIRST=0; SIG="$NOWSIG"; tools
  elif [ "$NOWSIG" != "$SIG" ]; then
    # new tools on this Mac (SDK installed, different Java): try again
    SIG="$NOWSIG"; tools; status "tools changed, rebuilding"
    [ -d android ] && build_android
    [ -d server-rs ] && build_rust
  fi
  tour_check
  vpn_check
  logcat_check
  shadow_check
  sleep 20
done
