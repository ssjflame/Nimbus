# Nimbus for Mac

A real Mac app for Nimbus:

- **Runs the Nimbus server for you.** No Terminal window. If Nimbus is already running (e.g. from `nimbus` in Terminal) it just uses that one.
- **Shows the Nimbus you know** in its own window (same web UI, same profiles, progress and My List).
- **Everything in one download.** The Nimbus server is bundled inside the app; your profiles, progress, keys and caches live in `~/Library/Application Support/Nimbus`, so updating never loses them. The first launch copies them over from your old Nimbus folder (the old folder is left untouched).
- **One-click updates** from GitHub Releases (*Check for Updates…*).
- **Plays everything natively** with mpv (the engine inside IINA): MKV, HEVC 10-bit, AV1, HDR10 / HDR10+ / HLG / Dolby Vision on your XDR screen, and **Dolby TrueHD, DTS-HD MA, E-AC-3, FLAC — decoded losslessly**, no converting while you watch, instant seeking.
- **Lives in the menu bar.** Close the window and Nimbus keeps running up there (server, Google Drive, and later the encoding queue). Optional *Open at Login*.
- Connects **Google Drive** with rclone (same settings as `nimbus.sh`) if you've set up the `gdrive` remote.

## Install (first time)

1. Open the latest release: <https://github.com/ssjflame/Nimbus/releases/latest> and download **Nimbus.app.zip**.
2. Unzip it and drag **Nimbus.app** into your **Applications** folder (it needs to live there to update itself).
3. First launch: right-click Nimbus.app → **Open** → **Open** (it's ad-hoc signed, not notarised). If macOS says it's
   damaged, run once in Terminal: `xattr -dr com.apple.quarantine /Applications/Nimbus.app`
4. On first launch Nimbus copies your profiles, progress and keys from your old Nimbus folder (if it finds one in
   Downloads, Desktop, Documents or your home folder) into `~/Library/Application Support/Nimbus`. Your old folder is
   left untouched. If it doesn't find it: menu-bar icon → Developer → Choose Nimbus Folder… once.

After that, updates are one click (see **Updates** below) — you never copy `config.json` or `data/` again.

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
  S skip intro (or subtitles on/off) · N next episode · Esc close the player.
- **Full screen**: green button, ⌃⌘F, ⌃Esc, or F in the player. **Esc never leaves full screen** — it only closes things
  (menus, the details window, the player), so you can browse in full screen without getting thrown out.
- **Audio & subtitles** (speech-bubble button): every audio track with its real name ("Dolby TrueHD 7.1 + Atmos"),
  Spatial Audio switch, subtitles from Nimbus and the file, and ±0.1 s / ±0.5 s timing.
- Progress is saved to your Nimbus profile every few seconds, on pause and when you close the player — Continue
  Watching works exactly like the web player.
- Server log: `~/Library/Logs/Nimbus/server.log` (menu → Show Server Log).
- Your data: `~/Library/Application Support/Nimbus` (menu → Show Data Folder) — `config.json` (keys/settings) plus
  profiles, progress and caches.
- **Developer option** (menu → Developer → Use External Nimbus Folder): run `server.py` from a Nimbus folder you choose,
  with that folder's own `data/` and `config.json`, instead of the bundled copy.

## Updates

The app checks GitHub Releases once a day (and whenever you pick *Check for Updates…* in the Nimbus menu or the menu
bar). If there's a newer version you get the release notes and an **Update** button: it downloads `Nimbus.app.zip`,
checks its signature, quits Nimbus, moves the old app to the Trash, puts the new one in its place and reopens it.
Nimbus needs to live somewhere it can replace itself — your Applications folder is ideal.

### Publishing a release (for the developer)

1. Commit and push your changes to `main` (the *Build Nimbus.app* workflow checks every push compiles).
2. Tag the version and push the tag:
   ```bash
   git tag v0.2.0
   git push origin v0.2.0
   ```
3. The *Release Nimbus.app* workflow builds the app with that version number, bundles `server/`, ad-hoc signs it and
   publishes a GitHub Release with `Nimbus.app.zip` and auto-generated notes. Every Nimbus.app out there will offer it.

Versions are plain `vMAJOR.MINOR.PATCH`; untagged CI builds report `0.1.0`, so any release counts as newer.

## Smooth 4K playback and seeking

- **Files on this Mac are opened directly.** When the video is in a library folder on this Mac (or on the Google Drive mount), the player reads the file itself instead of streaming it back through the Nimbus server — seeking in a 15 GB 4K film is much quicker. Files Nimbus can't reach as a path still stream over HTTP. Press ⌥⌘D while playing to see which (`source: localFile / driveFile / http`).
- **Big cache:** up to ~1.5 GB ahead and 500 MB behind the playhead in memory, so skipping back is instant. Dragging the seek bar jumps to keyframes as you drag and lands exactly where you let go.
- **Google Drive (when the app mounts it):** rclone reads ahead 2 GB, grows its download chunks up to 2 GB, and keeps watched parts in an on-disk cache in `~/.cache/nimbus-rclone` for two weeks, **capped at 100 GB of disk** (change with `defaults write io.github.ssjflame.nimbus driveCacheMaxGB 50`, then restart). Trade-off: a bigger cache = more disk used, but seeking back into anything recently watched comes from disk instead of the internet. If you mounted Drive yourself before opening the app, your own rclone flags are used instead.
- Seeking *forward* into a part of a Drive file that isn't downloaded yet still has to fetch it from Google — that's limited by your internet speed (and anything else using it, like torrents or uploads).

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
    Server/     ServerController (Rust core, or python3 server.py as the fallback), Drive mount, folder + Python finder
    Web/        WKWebView, JS bridge + fallback shim
    Player/     libmpv wrapper, Metal view, player model + SwiftUI controls, player window
    Support/    theme (colours from static/style.css), shell + HTTP helpers
  Resources/    Info.plist, entitlements (not sandboxed), app icon + menu-bar glyph
  ../.github/workflows/build-app.yml    builds every push on GitHub's macOS runners (artifact: Nimbus.app.zip)
  ../.github/workflows/release-app.yml  on a v* tag: builds, signs and publishes a GitHub Release
```

## Troubleshooting

| Problem | Fix |
|---|---|
| "Nimbus couldn't start" | Menu → Show Server Log. Usually an old Nimbus still running in Terminal (close that window, then Restart Server). |
| My profiles/keys didn't come across | They're copied once from your old Nimbus folder on first launch. Menu → Show Data Folder to check; copy `config.json` and the contents of `data/` there by hand if needed. |
| Update says it can't replace itself | Move Nimbus.app into Applications (not run from Downloads or a disk image), then try again. |
| "Python 3 isn't installed" | `xcode-select --install` |
| Google Drive: not set up | Set up the `gdrive` rclone remote (Nimbus README → Google Drive), then restart the app. |
| No picture, sound only | Turn off *Play in Nimbus Player* and report a playback issue — it's the Metal/MoltenVK output. |
| macOS says the app is damaged | `xattr -cr /Applications/Nimbus.app` then right-click → Open. |
