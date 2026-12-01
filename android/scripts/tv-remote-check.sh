#!/usr/bin/env bash
# A 2-minute remote-control check of Nimbus on an Android TV / Google TV / Fire TV box, driven over adb.
# It presses the same keys a remote sends and, after each step, reads back what has focus.
#
#   adb connect <tv-ip>:5555        (TV: Settings → Developer options → USB / Network debugging)
#   ./scripts/tv-remote-check.sh    (Nimbus must be installed, signed in and on Home; see android/TV_TESTING.md)
#
# Watch the TV while it runs. Each step prints what should be on screen; a step marked FAIL lost focus.
set -u
PKG=app.nimbus.android
A="adb ${ADB_SERIAL:+-s $ADB_SERIAL}"
fails=0

key() { for k in "$@"; do $A shell input keyevent "$k"; sleep "${STEP:-0.7}"; done; }
# what has focus: the focused node from a UI dump (text, or its description)
focus() {
  $A shell uiautomator dump /sdcard/nimbus-ui.xml >/dev/null 2>&1
  $A shell cat /sdcard/nimbus-ui.xml 2>/dev/null | tr '>' '>\n' | grep 'focused="true"' | tail -1 |
    sed -E 's/.*text="([^"]*)".*content-desc="([^"]*)".*/\1 \2/' | sed 's/^ *//;s/ *$//'
}
step() {   # step "what you should see" KEY...
  local want="$1"; shift
  [ $# -gt 0 ] && key "$@"
  local f; f="$(focus)"
  if $A shell cat /sdcard/nimbus-ui.xml 2>/dev/null | grep -q 'focused="true"'; then printf '  ok    %-58s focus: %s\n' "$want" "${f:-(unnamed)}"
  else printf '  FAIL  %-58s nothing has focus\n' "$want"; fails=$((fails + 1)); fi
}

$A get-state >/dev/null 2>&1 || { echo "No device. Run: adb connect <tv-ip>:5555"; exit 2; }
$A shell pm path $PKG >/dev/null 2>&1 || { echo "Nimbus is not installed on this device (adb install Nimbus-android.apk)"; exit 2; }
echo "Launching Nimbus from the TV launcher entry…"
$A shell monkey -p $PKG -c android.intent.category.LEANBACK_LAUNCHER 1 >/dev/null 2>&1 || { echo "FAIL: no Leanback launcher entry"; exit 1; }
sleep 4

echo "Home"
step "Play on the big title has the white ring"                 KEYCODE_DPAD_UP
step "Left: the rail, on Home"                                  KEYCODE_DPAD_LEFT
step "Down: Search on the rail"                                 KEYCODE_DPAD_DOWN
step "Up, Right: back on Play"                                  KEYCODE_DPAD_UP KEYCODE_DPAD_RIGHT
step "Down x2: the first card under the chips"                  KEYCODE_DPAD_DOWN KEYCODE_DPAD_DOWN
step "Right x2: two cards along, each ringed in turn"           KEYCODE_DPAD_RIGHT KEYCODE_DPAD_RIGHT
echo "Details"
step "OK: the title opens, focus on Play or Request"            KEYCODE_DPAD_CENTER
step "Down x2: Rate, then further down the page"                KEYCODE_DPAD_DOWN KEYCODE_DPAD_DOWN
step "Back: Home again, on the SAME card as before"             KEYCODE_BACK
echo "Search"
step "Left x3: along the cards, then the rail (on Home)"        KEYCODE_DPAD_LEFT KEYCODE_DPAD_LEFT KEYCODE_DPAD_LEFT
step "Down, OK: the Search page (focus stays on the rail)"      KEYCODE_DPAD_DOWN KEYCODE_DPAD_CENTER
step "Right: the search box"                                    KEYCODE_DPAD_RIGHT
step "Down: leaves the box for the Films & shows chip"          KEYCODE_DPAD_DOWN
echo "You"
step "Left, Down x2, OK: the You page"                          KEYCODE_DPAD_LEFT KEYCODE_DPAD_DOWN KEYCODE_DPAD_DOWN KEYCODE_DPAD_CENTER
step "Right, Down x2: Appearance"                               KEYCODE_DPAD_RIGHT KEYCODE_DPAD_DOWN KEYCODE_DPAD_DOWN
step "OK: Appearance opens, focus on the first colour"          KEYCODE_DPAD_CENTER
step "Back: the You list, on Appearance"                        KEYCODE_BACK
step "Back: Home (focus on Home in the rail)"                   KEYCODE_BACK

if [ "${PLAY:-0}" = "1" ]; then
  echo "Player (PLAY=1): plays the big title on Home for a few seconds (it must be one that is on your server)"
  key KEYCODE_DPAD_RIGHT; key KEYCODE_DPAD_CENTER; sleep 8
  echo "  now: the film is playing and the controls have faded away"
  key KEYCODE_MEDIA_PLAY_PAUSE;   echo "  Play/Pause key  → paused, controls stay hidden"; sleep 1
  key KEYCODE_MEDIA_PLAY_PAUSE;   echo "  Play/Pause key  → playing";                      sleep 2
  key KEYCODE_DPAD_RIGHT;         echo "  Right           → skips forward";                sleep 1
  key KEYCODE_DPAD_LEFT;          echo "  Left            → skips back";                   sleep 1
  key KEYCODE_MEDIA_FAST_FORWARD; echo "  Fast-forward    → +30 s";                        sleep 1
  key KEYCODE_MEDIA_REWIND;       echo "  Rewind          → −30 s";                        sleep 1
  $A shell input keyevent --longpress KEYCODE_DPAD_RIGHT; echo "  Right held      → skips further"; sleep 2
  key KEYCODE_DPAD_CENTER;        echo "  OK              → paused, controls appear";      sleep 1
  step "focus is on Play/Pause, bottom left"
  step "Right x2: Back 10 s, then Forward 10 s"                 KEYCODE_DPAD_RIGHT KEYCODE_DPAD_RIGHT
  step "Up: the seek bar (Left / Right skip from here too)"     KEYCODE_DPAD_UP
  step "Down: Play/Pause again"                                 KEYCODE_DPAD_DOWN
  step "Menu: the Quality menu opens, focus inside it"          KEYCODE_MENU
  step "Right: focus stays inside the menu"                     KEYCODE_DPAD_RIGHT
  step "Back: the menu closes, focus on Quality"                KEYCODE_BACK
  key KEYCODE_BACK;               echo "  Back            → out of the player (paused, so one press)"
fi

echo
if [ "$fails" = 0 ]; then echo "PASS: something had focus after every step. Compare what you saw with the lines above."; else echo "$fails step(s) lost focus."; exit 1; fi
