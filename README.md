# Nimbus ☁️

A personal, Netflix-style streaming site for your own movie and TV library — plus a native macOS app.

- **`server/`** — Python (stdlib) server + web UI: TMDB catalogue, profiles, direct/remux/transcode streaming via ffmpeg, subtitles (OpenSubtitles/SubDL) with audio auto-sync, skip-intro detection, Google Drive via rclone, Tailscale Funnel hosting. Start with `server/Nimbus.command` (macOS) — see `server/README.md`.
- **`app/`** — native macOS app (SwiftUI + libmpv): runs the server, menu-bar icon, lossless TrueHD/DTS playback. Work in progress — see `app/README.md`. Built on every push by GitHub Actions.

Your API keys and data live in `server/config.json` and `server/data/`, which are git-ignored.

Fonts used for the logo/badges (Anton, Inter, Poppins, DM Sans) are under the SIL Open Font License. Movie data and images come from [TMDB](https://www.themoviedb.org/) and [fanart.tv](https://fanart.tv/); this product uses the TMDB API but is not endorsed or certified by TMDB.

## Licence

Nimbus is free software, licensed under the **GNU General Public License v3.0** — see [`LICENSE`](LICENSE). You can use, study, share and modify it; if you distribute a modified version, it must stay open source under the same licence. The macOS app links [libmpv](https://mpv.io/) (GPL), which this licence is compatible with.
