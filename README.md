# Nimbus ☁️

Your own Netflix: a streaming app for the films and shows you already have, on every screen you own, shared safely
with family and friends. Free and open source (GPL-3.0). No account with us, no cloud, no tracking.

**Every device can be a server.** Your Mac (or a Windows/Linux PC, or even an Android phone) holds the library;
phones, tablets, TVs and laptops watch from it, at home or from anywhere, with nothing to set up. Link several servers
and their libraries appear as one.

Maintained by [Albert Barbu (@ssjflame)](https://github.com/ssjflame).

## Features

- **A real streaming app.** Home rows, trending, recommendations, collections, My List, Continue Watching across
  devices, profiles with PINs, kids profiles and parental controls.
- **Plays anything.** Native players (mpv on Mac/Windows/Linux, Media3 on Android) play MKV, HEVC 10-bit, AV1 and HDR
  directly. When a device can't, the server converts on the fly with **Auto quality** that adapts to the connection
  without pausing.
- **Subtitles done properly.** Embedded, external and picture (PGS) subtitles, the file's own styling or Nimbus's,
  adjustable position, online search and automatic timing fixes.
- **Skip intro / credits and Up next**, detected automatically.
- **Live upscaling** on the Mac, Windows, Linux and Android players (Natural, Sharp, Animation presets).
- **Share without fear.** Owner, Admin and Member roles with per-person permissions (download, upload, edit library,
  approve requests, convert). Only owners and admins can delete. New devices start with no profiles until you allow
  them, device limits, two-factor sign-in, new-device alerts.
- **Works anywhere.** Encrypted peer-to-peer remote access on mobile data or other Wi-Fi, no port forwarding (Tailscale
  and port forwarding are options too).
- **Linked servers.** Pool libraries across homes, see "versions" of the same title, save a copy to another device,
  send requests to the servers you choose.
- **Library tools.** Automatic matching and tidy-up with undo, a review queue, a shrink/convert queue, Google Drive
  folders via rclone, optional Prowlarr search and qBittorrent hand-off.

## Download

Get the latest release from **[Releases](https://github.com/ssjflame/Nimbus/releases/latest)**. Every release lists
SHA-256 checksums in `SHA256SUMS.txt`.

| Platform | File | Notes |
|---|---|---|
| **Mac** (Apple Silicon, macOS 14+) | `Nimbus.app.zip` | Unzip, drag to Applications, then right-click → Open the first time (the app isn't notarised). Updates itself. `Nimbus-rust.app.zip` is the same app with the faster Rust server core as a preview. |
| **Android** 8.0+ phones, foldables, tablets, Android TV | `Nimbus-android.apk` | Allow installing from your browser/file manager when asked. |
| **Windows** 10/11 | `Nimbus-windows-setup.exe` or `Nimbus-windows-portable.zip` | Windows may warn about an unknown publisher: More info → Run anyway. |
| **Linux** | `Nimbus-linux.AppImage` or `Nimbus-linux.deb` | `chmod +x` the AppImage and run it. |

**First run:** open Nimbus on the computer that holds your films and choose **Set up this device as a server**, then
add your library folders. On every other device choose **Connect to a server** and scan the QR code or type the
6-digit code shown on the server.

For converting and thumbnails the server uses **ffmpeg**; on a Mac install it with `brew install ffmpeg` if Nimbus
says it's missing.

## Run the server from source

```
git clone https://github.com/ssjflame/Nimbus.git
cd Nimbus/server && python3 server.py        # Python 3.9+, standard library only
```

Open <http://localhost:8080>. See [`server/README.md`](server/README.md) for options, and
[`CONTRIBUTING.md`](CONTRIBUTING.md) for building the apps.

Your API keys and data live in the server's data folder (`server/config.json` and `server/data/` when run from
source), which are never committed.

## Project

- [`server/`](server/) Python server and web app · [`server-rs/`](server-rs/) Rust server ([parity](server-rs/COMPAT.md))
- [`app/`](app/) Mac app · [`android/`](android/) Android app · [`desktop/`](desktop/) Windows and Linux app
- [`PRIVACY.md`](PRIVACY.md) what leaves your devices · [`SECURITY.md`](SECURITY.md) reporting vulnerabilities
- [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md) open-source components and credits

Film and TV data and images come from [TMDB](https://www.themoviedb.org/) and [fanart.tv](https://fanart.tv/). This
product uses the TMDB API but is not endorsed or certified by TMDB.

## Licence

Nimbus is free software under the **GNU General Public License v3.0**, see [`LICENSE`](LICENSE). You can use, study,
share and modify it; if you distribute a modified version, it must stay open source under the same licence.
