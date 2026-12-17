# Third-party software in Nimbus

Nimbus itself is © Albert-Stefan Barbu under the GNU Affero General Public License v3.0 (see [`LICENSE`](LICENSE)); that
licence covers Nimbus's own code only. The apps include, link or run the following projects, each under its own licence,
which still applies to that project. GPL programs (ffmpeg, the Windows/Linux mpv player) are separate programs shipped
alongside Nimbus, with their sources listed next to them; the Mac player links the LGPL build of libmpv/FFmpeg (MPVKit).
The full licence texts are in each project's repository (linked) and, where a file is bundled, next to it.

| Component | Used in | Licence |
|---|---|---|
| [mpv / libmpv](https://mpv.io/) | Mac player (via MPVKit), Windows/Linux player | GPL-2.0-or-later (built with GPL parts) |
| [MPVKit](https://github.com/mpvkit/MPVKit) — libmpv, FFmpeg, libplacebo, MoltenVK as xcframeworks | Mac app | LGPL/GPL (per component); MoltenVK Apache-2.0 |
| [FFmpeg](https://ffmpeg.org/) `ffmpeg` / `ffprobe` programs | Shipped with the apps for conversion, thumbnails and intro detection: Mac (`Contents/Resources/ffmpeg`, built from source by `tools/build-ffmpeg-mac.sh`), Windows/Linux (`bin/ffmpeg`, the static GPL builds from [BtbN FFmpeg-Builds](https://github.com/BtbN/FFmpeg-Builds)). Exact sources in `SOURCES.txt` next to them; versions pinned in `tools/ffmpeg.lock`. Not used on Android. | GPL (built with `--enable-gpl`) — `LICENSE.ffmpeg.txt` next to them |
| FFmpeg libraries | Mac player (inside MPVKit) | LGPL-2.1-or-later / GPL-2.0-or-later depending on the build |
| [x264](https://www.videolan.org/developers/x264.html), [x265](https://x265.org/) | Inside the shipped ffmpeg (Shrink, converting) | GPL-2.0-or-later |
| [dav1d](https://code.videolan.org/videolan/dav1d), [Opus](https://opus-codec.org/), [zimg](https://github.com/sekrit-twc/zimg), [libass](https://github.com/libass/libass), [FreeType](https://freetype.org/), [FriBidi](https://github.com/fribidi/fribidi), [HarfBuzz](https://harfbuzz.github.io/) | Inside the shipped ffmpeg (AV1, Opus, HDR tone-mapping, burned-in subtitles) | BSD-2-Clause, BSD-3-Clause, WTFPL, ISC, FreeType License, LGPL-2.1-or-later, MIT (old-style) |
| [uosc](https://github.com/tomasklaen/uosc) | Windows/Linux player controls | LGPL-2.1-only |
| [Anime4K](https://github.com/bloc97/Anime4K) shaders | "Animation" upscaling preset | MIT — [`shaders/upscale/LICENSE.Anime4K`](shaders/upscale/LICENSE.Anime4K) |
| [RAVU (mpv-prescalers)](https://github.com/bjin/mpv-prescalers) | "Natural" / "Sharp" upscaling presets | LGPL-3.0 — [`shaders/upscale/LICENSE.mpv-prescalers`](shaders/upscale/LICENSE.mpv-prescalers) |
| [iroh](https://github.com/n0-computer/iroh) | Remote access from anywhere (Rust server, p2p helper, Android library) | MIT OR Apache-2.0 |
| [Tauri](https://tauri.app/) | Windows/Linux app | MIT OR Apache-2.0 |
| Rust crates (tokio, axum, serde, rustls, ureq, …; see `server-rs/Cargo.lock`, `desktop/src-tauri/Cargo.lock`) | Rust server, desktop app, p2p helper | Mostly MIT OR Apache-2.0 |
| [AndroidX, Jetpack Compose, Media3 / ExoPlayer](https://developer.android.com/jetpack/androidx) | Android app | Apache-2.0 |
| [OkHttp](https://square.github.io/okhttp/), [Kotlin](https://kotlinlang.org/) coroutines & serialization, [Coil](https://coil-kt.github.io/coil/) | Android app | Apache-2.0 |
| [ZXing](https://github.com/zxing/zxing) and [zxing-android-embedded](https://github.com/journeyapps/zxing-android-embedded) | QR codes (Android) | Apache-2.0 |
| [NanoHTTPD](https://github.com/NanoHttpd/nanohttpd) | "Nimbus on this phone" | BSD-3-Clause |
| Anton, Inter, Poppins, DM Sans fonts | Logo and badges | SIL Open Font License 1.1 |
| [rclone](https://rclone.org/) | Shipped with the Mac, Windows and Linux apps next to ffmpeg for Storage (copy / move to cloud storage) and Google Drive libraries; version pinned in `tools/rclone.lock` | MIT |

## Data services

- Film and TV information and artwork come from [TMDB](https://www.themoviedb.org/). *This product uses the TMDB API
  but is not endorsed or certified by TMDB.* Extra artwork can come from [fanart.tv](https://fanart.tv/).
- Subtitles can be searched on OpenSubtitles and SubDL when you add your own keys.

If you spot a missing credit, please open an issue.
