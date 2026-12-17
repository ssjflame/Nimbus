<h1 align="center">Nimbus ☁️</h1>

<p align="center"><b>Your own streaming app for the films and shows you already have.</b><br>
Mac · Android · Android TV · Windows · Linux · web</p>

<p align="center">
<a href="https://github.com/ssjflame/Nimbus/releases/latest"><img alt="Latest release" src="https://img.shields.io/github/v/release/ssjflame/Nimbus?color=5b8cff"></a>
<a href="LICENSE"><img alt="Licence: AGPL-3.0" src="https://img.shields.io/badge/licence-AGPL--3.0-blue"></a>
<a href="https://github.com/ssjflame/Nimbus/actions/workflows/build-server-rs.yml"><img alt="Server tests" src="https://github.com/ssjflame/Nimbus/actions/workflows/build-server-rs.yml/badge.svg"></a>
<img alt="Server written in Rust" src="https://img.shields.io/badge/server-Rust-orange">
</p>

<p align="center"><img src="docs/img/android-phone.png" alt="Nimbus on Android: home, show details, search and lists" width="720"></p>

Your own streaming app for the films and shows you already have, on every screen you own. Browse it like a
streaming service, press play, and it just works: on your Mac, your phone, your TV, your PC, at home or away.
No account with us, no cloud, no ads, no tracking.

**Your computer is the server.** The Mac (or a Windows/Linux PC, or even an Android phone) that holds your library
streams it to your other devices, at home or from anywhere, with nothing to set up.

Made by [Albert Barbu (@ssjflame)](https://github.com/ssjflame).

## What it does

- **A proper streaming app.** Home rows, trending, recommendations that keep going, collections, My List, Continue
  Watching that follows you between devices, profiles and kids profiles.
- **Plays anything, smoothly.** Native players (mpv on Mac/Windows/Linux, Media3 on Android) play MKV, HEVC 10-bit,
  AV1 and HDR straight from the file. When a device can't, Nimbus converts on the fly with **Auto quality** that
  adapts to the connection without pausing.
- **Preview pictures on the progress bar.** Drag or hover the bar and a little rounded picture shows where you'll land.
- **Skip Intro, Skip Recap and Next Episode**, found automatically, and never auto-playing unless you press it.
- **Cast to your TV.** Chromecast and Google TV from the web player and Android; AirPlay from the Mac and Safari.
- **Watch parties.** Watch together in sync on any of your devices, with one code to join.
- **Downloads.** Take films and episodes with you on your phone; they play from the phone, even in a watch party.
- **Subtitles done properly.** Embedded, external and picture (PGS) subtitles, the file's own styling or Nimbus's,
  adjustable position, online search and automatic timing fixes.
- **Live upscaling** on the Mac, Windows, Linux and Android players (Natural, Sharp, Animation).
- **Works from anywhere.** Your devices find your server on mobile data or other Wi-Fi without port forwarding.
- **A tidy library.** Automatic matching of films, shows and seasons (even across folders), clean-up with undo, the
  best copy of each title kept, converting to save space, and Google Drive folders.

## Download

Get the latest release from **[Releases](https://github.com/ssjflame/Nimbus/releases/latest)**. Every release lists
SHA-256 checksums in `SHA256SUMS.txt`.

| Platform | File | Notes |
|---|---|---|
| **Mac** (Apple Silicon, macOS 14+) | `Nimbus.app.zip` | Unzip, drag to Applications, then right-click → Open the first time. Updates itself. |
| **Android** 8.0+ phones, foldables, tablets, Android TV | `Nimbus-android.apk` | Allow installing from your browser/file manager when asked. |
| **Windows** 10/11 | `Nimbus-windows-setup.exe` or `Nimbus-windows-portable.zip` | Windows may warn about an unknown publisher: More info → Run anyway. |
| **Linux** | `Nimbus-linux.AppImage` or `Nimbus-linux.deb` | `chmod +x` the AppImage and run it. |

**First run:** open Nimbus on the computer that holds your films and choose **Set up this device as a server**, then
add your library folders. On your other devices choose **Connect to a server** and scan the QR code or type the
6-digit code shown on the server.

## Screenshots

<p align="center"><img src="docs/img/android-tablet-tv.png" alt="Nimbus on a tablet and Android TV" width="720"></p>

<sub>Design renders with placeholder titles. Real screenshots of the Mac, Windows and web apps are on their way.</sub>

## Run the server in Docker

For a NAS or an always-on computer: `docker run -d -p 8080:8080 -v nimbus-data:/data -v /path/to/films:/media:ro ghcr.io/ssjflame/nimbus`
and open `http://<that computer>:8080`. Details in [`docs/docker.md`](docs/docker.md).

## Project

How it fits together is in **[`ARCHITECTURE.md`](ARCHITECTURE.md)**.

- [`server-rs/`](server-rs/) the server (Rust) · [`server/static/`](server/static/) the web app · [`server/`](server/) the older Python server
- [`app/`](app/) Mac app · [`android/`](android/) Android app · [`desktop/`](desktop/) Windows and Linux app
- [`CONTRIBUTING.md`](CONTRIBUTING.md) how to help · [`SECURITY.md`](SECURITY.md) · [`PRIVACY.md`](PRIVACY.md) what leaves your devices · [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md) credits

Film and TV data and images come from [TMDB](https://www.themoviedb.org/) and [fanart.tv](https://fanart.tv/). This
product uses the TMDB API but is not endorsed or certified by TMDB.

## Licence

Nimbus © Albert-Stefan Barbu, released under the **[GNU Affero General Public License v3.0](LICENSE)**. You can use,
study, change and share it. If you distribute it, or run a modified version as a service for others, you must share
your changes under the same licence. Third-party components keep their own licences
([`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md)). Releases v0.3.9 to v0.3.11 were published under PolyForm
Noncommercial 1.0.0; everything from here on is AGPL-3.0.
