<h1 align="center">Nimbus</h1>

<p align="center"><b>The free software media system that streams the films and shows you already have.</b><br>
Browse your own library like a streaming service, on every screen you own.</p>

<p align="center">
<a href="https://github.com/ssjflame/Nimbus/releases/latest"><img alt="Latest release" src="https://img.shields.io/github/v/release/ssjflame/Nimbus?display_name=tag&color=5b8cff"></a>
<a href="LICENSE"><img alt="Licence: AGPL-3.0" src="https://img.shields.io/badge/licence-AGPL--3.0-blue"></a>
<a href="https://github.com/ssjflame/Nimbus/actions/workflows/build-server-rs.yml"><img alt="Server build" src="https://github.com/ssjflame/Nimbus/actions/workflows/build-server-rs.yml/badge.svg"></a>
<a href="https://github.com/ssjflame/Nimbus/actions/workflows/docker.yml"><img alt="Docker image" src="https://github.com/ssjflame/Nimbus/actions/workflows/docker.yml/badge.svg"></a>
<a href="https://github.com/ssjflame/Nimbus/discussions"><img alt="Discussions" src="https://img.shields.io/github/discussions/ssjflame/Nimbus?color=8a5cf6"></a>
</p>

<p align="center">
<a href="#download">Download</a> ·
<a href="#quick-start">Quick start</a> ·
<a href="docs/docker.md">Docker</a> ·
<a href="ARCHITECTURE.md">Architecture</a> ·
<a href="CONTRIBUTING.md">Contribute</a> ·
<a href="CHANGELOG.md">Changelog</a>
</p>

<p align="center"><img src="docs/img/screenshot-home.jpg" alt="The Nimbus Mac app: a featured film with its poster, logo and buttons, then Continue Watching" width="900"></p>

Nimbus turns the computer that holds your films and shows into your own streaming service. Home rows,
recommendations, Continue Watching that follows you from device to device, profiles, subtitles, watch parties and
casting, with no account, no cloud, no ads and no tracking. Your files stay where they are.

**Your computer is the server.** A Mac, a Windows or Linux PC, a NAS (via Docker) or even an Android phone serves your
library to your other devices, at home or away, without port forwarding.

> [!NOTE]
> Nimbus is young and moving fast (see [Status](#status)) and is built by one person, so expect rough edges. Bug
> reports are very welcome.

## Screenshots

<table>
<tr>
<td width="50%"><img src="docs/img/screenshot-browse.jpg" alt="Home rows: Top 10 films and shows this week, New on Nimbus"></td>
<td width="50%"><img src="docs/img/screenshot-details.jpg" alt="A film's page with Resume, your rating, cast and its collection"></td>
</tr>
<tr>
<td align="center"><sub>Home rows, trending and recommendations</sub></td>
<td align="center"><sub>Film page, ratings and collections</sub></td>
</tr>
<tr>
<td width="50%"><img src="docs/img/screenshot-player.jpg" alt="The player with a preview picture above the progress bar"></td>
<td width="50%"><img src="docs/img/screenshot-search.jpg" alt="Search results for a word, as a grid of posters"></td>
</tr>
<tr>
<td align="center"><sub>Player with progress-bar previews and live upscaling</sub></td>
<td align="center"><sub>Search across your whole library</sub></td>
</tr>
</table>

<sub>The screenshots show the Mac app. Titles and artwork belong to their owners and come from TMDB and fanart.tv.</sub>

## Features

- **A proper streaming app.** Home rows, trending, endless recommendations, collections, My List, Continue Watching
  across devices, profiles and kids profiles.
- **Plays anything.** Native players (mpv on Mac, Windows and Linux; Media3 on Android) play MKV, HEVC 10-bit, AV1 and
  HDR straight from the file. When a device can't, Nimbus converts on the fly, and **Auto quality** adapts to the
  connection without pausing.
- **Preview pictures on the progress bar.** Hover or drag to see where you'll land.
- **Skip Intro, Skip Recap, Next Episode**, found automatically and never auto-played unless you press them.
- **Cast to your TV.** Chromecast and Google TV from the web player and Android; AirPlay from the Mac and Safari.
- **Watch parties.** Watch in sync on any of your devices with one code to join.
- **Downloads.** Take films and episodes on your phone; they play offline, even in a watch party.
- **Subtitles done properly.** Embedded, external and picture (PGS) subtitles, the file's own styling or Nimbus's,
  adjustable position, online search and automatic timing fixes.
- **Live upscaling** on Mac, Windows, Linux and Android (Natural, Sharp, Animation).
- **Remote access** without port forwarding: your devices find your server from mobile data or other Wi-Fi.
- **A tidy library.** Automatic matching of films, shows and seasons (even across folders), clean-up with undo, the best
  copy of each title kept, converting to save space, and Google Drive folders.

## Download

Get the latest build from **[Releases](https://github.com/ssjflame/Nimbus/releases/latest)**. Every release lists
SHA-256 checksums in `SHA256SUMS.txt`.

| Platform | File | Notes |
|---|---|---|
| **Mac** (Apple Silicon, macOS 14+) | `Nimbus.app.zip` | Unzip, drag to Applications, right-click → Open the first time. Updates itself. |
| **Android** 8.0+: phone, tablet, foldable, Android TV | `Nimbus-android.apk` | Allow installing from your browser or file manager when asked. |
| **Windows** 10/11 | `Nimbus-windows-setup.exe` or `Nimbus-windows-portable.zip` | Windows may warn about an unknown publisher: More info → Run anyway. |
| **Linux** | `Nimbus-linux.AppImage` or `Nimbus-linux.deb` | `chmod +x` the AppImage and run it. |
| **Docker** (NAS, home server) | `ghcr.io/ssjflame/nimbus` | See [`docs/docker.md`](docs/docker.md). |

The builds are not code-signed or notarised yet, which is why the operating systems warn on first launch.

## Quick start

1. Install Nimbus on the computer that holds your films and choose **Set up this device as a server**.
2. Add your library folders. Nimbus finds titles and downloads artwork and details.
3. On the server open **Settings → People & devices → Connect a device**. On the other device choose **Connect to a server** and type the 9-digit code (or scan the QR). It works from any Wi-Fi or mobile data; no address or port forwarding needed.

Prefer a headless server? One line:

```sh
docker run -d --name nimbus -p 8080:8080 \
  -v nimbus-data:/data -v /path/to/films:/media:ro \
  ghcr.io/ssjflame/nimbus
```

then open `http://<that computer>:8080`.

## Status

| Part | State |
|---|---|
| Mac app | The most complete client, and the one the screenshots show. |
| Web app | Served by every server; works in any modern browser. |
| Android phone, tablet and TV | Built and released with every version; less tested than the Mac app. |
| Windows and Linux | Built by CI on every release; **lightly tested**. Reports welcome. |
| Server | Being moved from Python to Rust. The Rust server is the default on `main` and in the Docker image; the published Mac, Windows and Linux builds can still fall back to the older Python core. Progress: [`docs/python-removal.md`](docs/python-removal.md). |

What changed in each version is in the [changelog](CHANGELOG.md).

## Documentation

| | |
|---|---|
| [`docs/docker.md`](docs/docker.md) | Run the server in Docker |
| [`ARCHITECTURE.md`](ARCHITECTURE.md) | How the server, web app and clients fit together |
| [`docs/android-google-drive.md`](docs/android-google-drive.md) | Google Drive on Android |
| [`docs/RUST_VS_PYTHON.md`](docs/RUST_VS_PYTHON.md) | Measured speed of the Rust server against the old one |
| [`PRIVACY.md`](PRIVACY.md) | What leaves your devices (very little) |

## Contributing

Nimbus is free software and contributions are welcome: code, bug reports, translations, testing on hardware I don't
have. Start with [`CONTRIBUTING.md`](CONTRIBUTING.md), pick something labelled
[**good first issue**](https://github.com/ssjflame/Nimbus/labels/good%20first%20issue), and ask questions in
[Discussions](https://github.com/ssjflame/Nimbus/discussions). Please read the
[Code of Conduct](CODE_OF_CONDUCT.md). Security problems go through [`SECURITY.md`](SECURITY.md), not public issues.

| Folder | What |
|---|---|
| [`server-rs/`](server-rs/) | The server (Rust) |
| [`server/static/`](server/static/) | The web app (plain HTML, CSS, JavaScript) |
| [`app/`](app/) | Mac app (SwiftUI + libmpv) |
| [`android/`](android/) | Android phone, tablet and TV app (Kotlin, Compose, Media3) |
| [`desktop/`](desktop/) | Windows and Linux app (Tauri) |

## Credits and licence

Film and TV data and images come from [TMDB](https://www.themoviedb.org/) and [fanart.tv](https://fanart.tv/). This
product uses the TMDB API but is not endorsed or certified by TMDB. Nimbus builds on mpv, ffmpeg, Media3 and others, see
[`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md).

Nimbus © Albert-Stefan Barbu, released under the **[GNU Affero General Public License v3.0](LICENSE)**. You can use,
study, change and share it; if you distribute it, or run a modified version as a service for others, share your
changes under the same licence. Releases v0.3.9 to v0.3.11 were published under PolyForm Noncommercial 1.0.0;
everything from here on is AGPL-3.0.
