# Testing Nimbus on a TV

Nimbus runs on Android TV, Google TV and Fire TV from the same APK as the phone app. A TV has no touch screen, so
everything must work from the remote: the D-pad, OK, Back, and the play / pause / rewind / fast-forward keys.

There are three layers of checking. The first two run on every push without a TV; the third takes two minutes with one.

## 1. Automated remote tests (no TV needed)

`app/src/test/java/app/nimbus/android/tv/`

- `TvRemoteTest` builds each real screen as a 1080p TV would show it, presses remote keys, and checks what has focus
  after every press (`TvFixture` is the fake server and the remote): Welcome, Connect (the on-screen number pad), Sign in, Who's watching, the PIN pad, Home (rail, hero,
  rows, View more), Search, a film, a show, a title to request, You and its pages, and the player with each of its menus.
  It also checks that nothing you can select sits in the overscan margin and that focus is never lost.
- `PlayerKeysTest` checks what every remote key does in the player in every state (controls hidden or showing, a panel
  open, playing or paused).

```
cd android
./gradlew testDebugUnitTest -PnoShots --tests 'app.nimbus.android.tv.*'
```

## 2. Pictures of the TV screens (no TV needed)

`TvScreenshotTest` renders the TV screens with the focus ring where a few presses would put it.

```
./gradlew testDebugUnitTest -PonlyShots --tests 'app.nimbus.android.shots.TvScreenshotTest'
open app/build/outputs/roborazzi/        # tv_*.png
```

CI publishes them with the other screenshots on the `ci/android-screenshots` branch.

## 3. Two-minute check on a real TV

You need the TV (or box, or the Android TV emulator in Android Studio) and a computer with `adb` on the same network.

1. On the TV: Settings → System → About → press OK on "Android TV OS build" seven times. Then Settings → System →
   Developer options → turn on USB debugging (called Network debugging or ADB debugging on some sets; on Fire TV it is
   Settings → My Fire TV → Developer options → ADB debugging).
2. On the computer: `adb connect <the TV's IP address>:5555` and accept the prompt on the TV.
3. Install: `adb install -r Nimbus-android.apk`. Nimbus appears in the TV's app row with its banner.
4. Open Nimbus with the remote, connect it to your server (type the 6-digit code on the on-screen number pad), pick a
   profile, and stop on Home.
5. Run the script and watch the TV:

```
./scripts/tv-remote-check.sh            # browse: Home, a title, Search, You
PLAY=1 ./scripts/tv-remote-check.sh     # the same, then plays the big title on Home and tries the player keys
```

The script presses the keys a remote sends (`adb shell input keyevent …`) and, after every step, asks the TV what has
focus. Each line says what you should be seeing. `FAIL` means nothing had focus after that step, which is the one thing
that must never happen on a TV. With more than one device attached: `ADB_SERIAL=<ip>:5555 ./scripts/tv-remote-check.sh`.
On a slow box: `STEP=1.2 ./scripts/tv-remote-check.sh`.

### What to look for by eye

| Do this on the remote | You should see |
|---|---|
| Open Nimbus | A white ring on Play on the big title. Nothing is cut off at the edges of the picture. |
| Left | The rail on the left, on the page you are on. Up / Down move between pages, OK opens one, Right goes into it. |
| Down from Play, then Right a few times | Cards get a white ring and grow slightly; the row scrolls to keep the card in view. |
| OK on a card, then Back | The title opens with focus on Play (or Request). Back returns to the same card, same scroll position. |
| In Search, Right into the box, OK | The TV's keyboard opens. Down leaves the box for the chips, then the results. |
| You → Appearance → Back | Focus returns to the Appearance row, not to the top of the page. |
| Play something and wait | The controls fade away after a few seconds. |
| Left / Right while it plays | Skips back / forward. Holding the key scrubs faster the longer you hold. |
| OK or Play/Pause | Pauses and shows the controls; again to play. |
| Up or Down | Shows the controls with focus on Play/Pause (bottom left). Left / Right move along the row of buttons; they stay up while you move. |
| Up from the row of buttons | The seek bar gets the ring. Left / Right skip back / forward from there too. Up again is the Back arrow. |
| OK on Subtitles | A small menu opens above the buttons with focus inside it. The D-pad cannot leave the menu. |
| Back, Back, Back | Closes the menu (focus back on Subtitles), hides the controls, leaves the player. While paused the middle step is skipped. |
| Menu (if the remote has one) | Opens the Quality menu. |
| Rewind / Fast-forward keys | Jump 30 seconds. |
| "Skip intro" appears while the controls are hidden, press OK | Skips the intro. With the controls up it is Up, Up from Play/Pause. |

### Sending single keys by hand

```
adb shell input keyevent KEYCODE_DPAD_UP | KEYCODE_DPAD_DOWN | KEYCODE_DPAD_LEFT | KEYCODE_DPAD_RIGHT
adb shell input keyevent KEYCODE_DPAD_CENTER          # OK
adb shell input keyevent KEYCODE_BACK
adb shell input keyevent KEYCODE_MENU
adb shell input keyevent KEYCODE_MEDIA_PLAY_PAUSE | KEYCODE_MEDIA_PLAY | KEYCODE_MEDIA_PAUSE
adb shell input keyevent KEYCODE_MEDIA_FAST_FORWARD | KEYCODE_MEDIA_REWIND | KEYCODE_MEDIA_NEXT | KEYCODE_MEDIA_PREVIOUS
adb shell input keyevent --longpress KEYCODE_DPAD_RIGHT    # a held key
adb shell input text 482913                                 # types into a focused text box
```

## How the app handles a remote

Everything TV-specific lives in `app/src/main/java/app/nimbus/android/ui/tv/`.

- `Tv.kt`: `TvHost` wraps every screen. On a TV it draws the white focus ring around whatever has focus, and if the
  focused thing disappears it puts focus back on screen. It also holds the small helpers screens use: where focus starts
  (`tvInitialFocus`, `tvEnter`), returning to where you were (`tvRemember`, `tvFocusKey`), panels the D-pad can't leave
  (`tvTrap`), text boxes the D-pad can leave (`tvField`), and the overscan margins (`tvSafe`: 48dp at the sides, 27dp top
  and bottom; lists also scroll so the focused card stays clear of the edge). On phones and tablets every helper does nothing.
- `TvShell.kt`: the rail + page layout, and `PlayerKeys`, the single table of what each remote key does in the player.
- The manifest declares the Leanback launcher entry and banner and marks touch screen, camera, Wi-Fi and screen
  orientation as not required, so TV stores list the app.
- Downloads are off by default on TVs (little storage), so the Downloads page is left out of the rail. Turning on
  You → Advanced → "Don't store downloads on this device" → off brings it back.
