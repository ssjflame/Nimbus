# Nimbus for Mac

A real Mac app for Nimbus:

- **Runs the Nimbus server for you.** No Terminal window. If Nimbus is already running (e.g. from `nimbus` in Terminal) it just uses that one.
- **Shows the Nimbus you know** in its own window (same web UI, same profiles, progress and My List — they live in your Nimbus folder's `data/`).
- **Plays everything natively** with mpv (the engine inside IINA): MKV, HEVC 10-bit, AV1, HDR10 / HDR10+ / HLG / Dolby Vision on your XDR screen, and **Dolby TrueHD, DTS-HD MA, E-AC-3, FLAC — decoded losslessly**, no converting while you watch, instant seeking.
- **Lives in the menu bar.** Close the window and Nimbus keeps running up there (server, Google Drive, and later the encoding queue). Optional *Open at Login*.
- Connects **Google Drive** with rclone (same settings as `nimbus.sh`) if you've set up the `gdrive` remote.

## Build it (about 10 minutes the first time)

You need **Xcode** (you have it) and **Homebrew**.

1. Put this `NimbusApp` folder anywhere — e.g. next to your `Nimbus` folder in Downloads.
2. Open **Terminal**, then:
   ```bash
   cd ~/Downloads/NimbusApp      # wherever you put it
   ./build.sh
   ```
   It installs XcodeGen if needed, generates `Nimbus.xcodeproj`, downloads MPVKit (libmpv + FFmpeg, ~150 MB, first time only) and builds.
   When it says **Done!**, `Nimbus.app` is in the `NimbusApp` folder.
3. Drag **Nimbus.app** into **Applications**.
4. First launch: **right-click Nimbus.app → Open → Open** (it's signed "to run locally", not by an Apple developer account, so macOS asks once).
5. If it can't find your Nimbus folder automatically it asks you to pick it — choose the folder that contains `server.py`.

### Prefer Xcode's buttons?
```bash
./build.sh --open
```
In Xcode: select the **Nimbus** scheme → **Signing & Capabilities** → Team: *None*, Signing Certificate: **Sign to Run Locally** → press **▶ Run** (⌘R).

### If MPVKit won't download/build
Use Homebrew's mpv instead (the app then needs Homebrew's mpv installed to run):
```bash
brew install mpv
./build.sh --homebrew
```

## Using it

- **Menu bar icon (N)** → Open Nimbus · status · *Encoding queue* (coming next) · settings · Restart Server · Show Server Log · Quit.
- **Play in Nimbus Player** (on by default): pressing Play on anything in your library opens the native player.
  Turn it off to use the web player inside the app instead.
- **Player keys**: space / K play-pause · ← → (J / L) 10 s · ↑ ↓ volume · F full screen · M mute ·
  S skip intro (or subtitles on/off) · N next episode · Esc leave full screen / close.
- **Audio & subtitles** (speech-bubble button): every audio track with its real name ("Dolby TrueHD 7.1 + Atmos"),
  Spatial Audio switch, subtitles from Nimbus and the file, and ±0.1 s / ±0.5 s timing.
- Progress is saved to your Nimbus profile every few seconds, on pause and when you close the player — Continue
  Watching works exactly like the web player.
- Server log: `~/Library/Logs/Nimbus/server.log` (menu → Show Server Log).

## About the sound (honest version)

- **TrueHD / DTS-HD MA are decoded bit-for-bit** (lossless) to 7.1 PCM. Nothing is converted to AAC like in a browser.
- **MacBook Pro speakers / AirPods**: with **Spatial Audio on**, the app uses mpv's AVFoundation audio output, which hands
  the full multichannel PCM to macOS so Apple's Spatial Audio can virtualise the 7.1 bed (surround that seems to come
  from around you). With it off, mpv mixes the 7.1 down to the device's channels through CoreAudio. If your mpv build
  doesn't include the AVFoundation output, the app quietly falls back to CoreAudio.
- **Dolby Atmos height objects are not rendered.** Atmos in TrueHD/E-AC-3 is extra metadata that only licensed Dolby
  decoders understand — no open-source player (mpv, VLC, IINA, Infuse's open parts) can decode it. You get the complete
  lossless 7.1 mix underneath, which is what most of the sound is. Proper Atmos needs an AV receiver/soundbar fed by a
  device that bitstreams (e.g. Apple TV + Infuse), not laptop speakers.

## Folder layout

```
NimbusApp/
  project.yml              XcodeGen spec (MPVKit via Swift Package Manager)
  project-homebrew.yml     fallback spec linking Homebrew's libmpv (Vendor/Cmpv module map)
  build.sh                 one-command build
  BRIDGE.md                web page ↔ app contract (play messages, progress callbacks)
  Sources/Nimbus/
    App/        NimbusApp (scenes), AppDelegate, AppModel, main window, menu bar
    Server/     ServerController (python3 server.py), Drive mount, folder + Python finder
    Web/        WKWebView, JS bridge + fallback shim
    Player/     libmpv wrapper, Metal view, player model + SwiftUI controls, player window
    Support/    theme (colours from static/style.css), shell + HTTP helpers
  Resources/    Info.plist, entitlements (not sandboxed), app icon + menu-bar glyph
  .github/workflows/build.yml   builds on GitHub's macOS runners and uploads Nimbus.app.zip
```

## Troubleshooting

| Problem | Fix |
|---|---|
| "Nimbus couldn't start" | Menu → Show Server Log. Usually the wrong folder (Choose Nimbus Folder…) or an old Nimbus still running in Terminal (close that window, then Restart Server). |
| "Python 3 isn't installed" | `xcode-select --install` |
| Google Drive: not set up | Set up the `gdrive` rclone remote (Nimbus README → Google Drive), then restart the app. |
| No picture, sound only | Turn off *Play in Nimbus Player* and report a playback issue — it's the Metal/MoltenVK output. |
| macOS says the app is damaged | `xattr -cr /Applications/Nimbus.app` then right-click → Open. |
