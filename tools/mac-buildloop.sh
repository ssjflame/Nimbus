#!/bin/bash
# Nimbus build loop for the Mac. Run it in Terminal and leave it open:
#     ~/Dev/Nimbus/tools/mac-buildloop.sh
# Every 20 s it pulls the latest code. When android/ or server-rs/ changed it builds them with the tools on this Mac
# and writes the output to .buildlogs/ in this folder. It only ever runs the fixed commands below.
cd "$(dirname "$0")/.." || exit 1
ROOT="$PWD"; LOGS="$ROOT/.buildlogs"; mkdir -p "$LOGS"
[ -f "$HOME/.cargo/env" ] && . "$HOME/.cargo/env"
export ANDROID_HOME="${ANDROID_HOME:-$HOME/Library/Android/sdk}"
[ -d "/Applications/Android Studio.app/Contents/jbr/Contents/Home" ] && export JAVA_HOME="/Applications/Android Studio.app/Contents/jbr/Contents/Home"
export PATH="$ANDROID_HOME/platform-tools:$PATH"
status() { printf '%s %s\n' "$(date '+%H:%M:%S')" "$*" | tee -a "$LOGS/status.log"; }
tools() {
  { echo "time: $(date)"; echo "cargo: $(command -v cargo || echo MISSING) $(cargo --version 2>/dev/null)"
    echo "android sdk: $([ -d "$ANDROID_HOME/platforms" ] && ls "$ANDROID_HOME/platforms" | tr '\n' ' ' || echo MISSING)"
    echo "java: $([ -n "$JAVA_HOME" ] && "$JAVA_HOME/bin/java" -version 2>&1 | head -1 || echo MISSING)"
    echo "adb devices: $(adb devices 2>/dev/null | sed 1d | tr '\n' ' ')"
    echo "head: $(git rev-parse --short HEAD)"; } > "$LOGS/tools.txt"
}
build_android() {
  status "android: building $(git rev-parse --short HEAD)"
  ( cd android && { [ -x ./gradlew ] && ./gradlew --console=plain assembleDebug || gradle --console=plain assembleDebug; } ) > "$LOGS/android.log" 2>&1
  rc=$?; echo "exit=$rc head=$(git rev-parse --short HEAD) at=$(date '+%H:%M:%S')" > "$LOGS/android.result"
  if [ $rc -eq 0 ] && adb devices 2>/dev/null | sed 1d | grep -q 'device$'; then
    apk=$(ls -t android/app/build/outputs/apk/debug/*.apk 2>/dev/null | head -1)
    [ -n "$apk" ] && adb install -r "$apk" > "$LOGS/android.install.log" 2>&1 && status "android: installed on phone"
  fi
  status "android: exit $rc"
}
build_rust() {
  status "server-rs: building $(git rev-parse --short HEAD)"
  ( cd server-rs && cargo build --message-format=short 2>&1 && cargo test 2>&1 ) > "$LOGS/rust.log"
  rc=$?; echo "exit=$rc head=$(git rev-parse --short HEAD) at=$(date '+%H:%M:%S')" > "$LOGS/rust.result"
  status "server-rs: exit $rc"
}
tools; status "build loop started"; LAST=""; FIRST=1
while true; do
  git fetch -q origin main 2>/dev/null
  NEW=$(git rev-parse origin/main 2>/dev/null)
  if [ -n "$NEW" ] && [ "$NEW" != "$LAST" ]; then
    OLD=$(git rev-parse HEAD); git merge -q --ff-only origin/main 2>>"$LOGS/status.log"
    CH=$(git diff --name-only "$OLD" "$NEW" 2>/dev/null)
    if [ $FIRST = 1 ] || echo "$CH" | grep -q '^android/'; then [ -d android ] && build_android; fi
    if [ -d server-rs ] && { [ $FIRST = 1 ] || echo "$CH" | grep -q '^server-rs/'; }; then build_rust; fi
    LAST="$NEW"; FIRST=0; tools
  fi
  sleep 20
done
