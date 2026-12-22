# Architecture

Nimbus is a personal streaming service. One computer (the **server**) holds the library and everything else
(**clients**) watches it. This page explains how the pieces fit, where to find things, and why a few things are the
way they are.

## The big picture

```mermaid
flowchart LR
  subgraph Server["Server (any always-on computer)"]
    RS["server-rs<br/>Rust core"]
    FF["ffmpeg<br/>previews, probing, conversion"]
    LIB[("Library folders<br/>+ data/ folder")]
    RS --- FF
    RS --- LIB
  end
  Web["Web app<br/>server/static"]
  Mac["Mac app<br/>SwiftUI + mpv"]
  And["Android / TV<br/>Kotlin, Compose, Media3"]
  Desk["Windows / Linux<br/>Tauri + mpv"]
  Web -- "HTTP /api/*" --> RS
  Mac -- "HTTP, starts the core" --> RS
  And -- "HTTP" --> RS
  Desk -- "HTTP, starts the core" --> RS
  RS -. "iroh p2p tunnel<br/>(away from home)" .-> And
  RS -- "metadata, images" --> TMDB[("TMDB / fanart.tv")]
```

- **The server owns everything that matters**: accounts, profiles, watch progress, the library scan, matching titles
  to TMDB, previews, conversion, Live TV, permissions. Clients are thin: they show things and play video.
- **One HTTP/JSON API** (`/api/*`) is shared by every client. The web app is also served by the server, and the Mac
  and desktop apps show that same web app in a window, with a native player layered on top for playback.
- **Data lives in plain files** in one `data/` folder (JSON, a few caches), plus `config.json`. No database to run.
  Back it up by copying the folder (or use Settings → Backup).

## Folders

| Folder | What it is | Language |
|---|---|---|
| [`server-rs/`](server-rs/) | The server. One binary, one module per feature (see below) | Rust |
| [`server/static/`](server/static/) | The web UI: plain HTML/CSS/JS, no bundler. One `.js` file per feature (`live.js`, `party.js`, …) | JavaScript |
| [`server/`](server/) (the `.py` files) | The first version of the server, kept as a fallback and as a *test oracle* | Python |
| [`app/`](app/) | Mac app: starts the server core, hosts the web UI in a WebView, plays video with mpv | Swift |
| [`android/`](android/) | Android phone/tablet/TV app, fully native UI, Media3 player, can also act as a small server | Kotlin |
| [`desktop/`](desktop/) | Windows and Linux app, the Mac app's counterpart | Rust (Tauri) |
| [`tools/`](tools/) | Release notes, ffmpeg/rclone toolchain pins, build helpers | Python, shell |
| [`shaders/`](shaders/) | Upscaling shaders for the mpv players | GLSL |
| [`.github/workflows/`](.github/workflows/) | CI and release automation | YAML |

## The server (`server-rs/src`)

`main.rs` reads settings (`NIMBUS_DATA_DIR`, `NIMBUS_LIBRARY`, `NIMBUS_STATIC`, `PORT`, `--lan`), builds the shared `App`
state, starts the background workers and the HTTP listener. `routes.rs` is the one place where every endpoint is
plugged in; open it to find which module answers a URL. Each module starts with a `//!` doc comment saying what it
does, so `grep -m1 '^//!' src/*.rs` is a table of contents.

| Area | Modules |
|---|---|
| Accounts and safety | `accounts` (users, tokens, pairing), `security` (2FA), `limits` (PINs, device limits), `parental`, `guard` |
| Library | `library` (scan), `tidy` + `titles` (match files to TMDB, *Fix match*), `seasonmap`, `episodes`, `bestcopy`, `libdelete`, `storage` |
| Metadata | `tmdb`, `catalog` (home rows, recommendations), `libmeta` |
| Playback | `playinfo` (how will this file play?), `transcode` (HLS conversion on the fly), `legacystream`, `media` (ffprobe helpers), `subs`, `subsync`, `markers` (skip intro), `previews` (progress-bar pictures), `bars` |
| Watching together | `party`, `presence`, `sync` (progress follows you), `handoff` (profiles between devices) |
| Live TV | `livetv` (M3U/XMLTV, channel pictures, recording) |
| Reaching the server | `remote` (HTTPS, discovery), `p2p` (iroh), `portmap` (router port forwarding), `cast` (Chromecast/AirPlay), `linked` (several servers as one library) |
| Housekeeping | `encode` (shrink files), `backup`, `migrate`, `netmon`, `memtune`, `selfcheck` |
| Requests and downloads | `titlerequests`, `prowlarr`, `dlwatch`, `epget`, `sercomp` |

**Rules of thumb**
- Request handlers are synchronous functions from a `Request` to a `Resp` (`http.rs`). Slow work (ffmpeg, network)
  runs on background threads and answers later ("pending" responses the clients poll), so a handler never holds a
  worker for long.
- Permissions are checked on the server in `accounts.rs`' request gate and the per-feature modules, never only in a UI.
- Anything that spawns ffmpeg goes through `encode.rs`/`media.rs` helpers so concurrency stays bounded.

## Clients

**Web app.** `server/static/index.html` loads `core.js`, `app.js` and one file per feature. It talks only to `/api/*`.
Browsers play through `<video>` (and HLS when conversion is needed).

**Mac app** (`app/Sources/Nimbus`). `Server/ServerController.swift` launches the bundled Rust core and keeps it alive;
`Web/` hosts the web UI in a WKWebView; `Player/` is a native mpv (Metal) player with its own controls
(`PlayerView.swift`) that the web UI opens through a bridge (`Web/WebBridge.swift`, documented in `app/BRIDGE.md`).

**Android** (`android/app/src/main/java/app/nimbus/android`). `data/` holds the API client and models, `ui/` the
Compose screens (phone, tablet, TV), `ui/player/` the Media3 player, `downloads/` offline downloads, `local/` the
optional phone-as-server mode.

**Windows/Linux** (`desktop/`). A Tauri shell (`src-tauri/src`): `server.rs` starts the core, `player.rs` drives mpv.

## Reaching your server from anywhere

At home, clients find the server on the local network (mDNS). The 9-digit pairing code also works from any network: the server publishes a record keyed by the code that points to its iroh id (`server-rs/src/paircode.rs`). Away from home they use
**iroh** (`p2p.rs`, `server-rs/P2P.md`): the server dials out to a relay and clients connect to it by public key, so
no port forwarding or VPN is needed. Linked servers (`linked.rs`) use a key agreement (`linkpake.rs`) to trust each
other.

## Testing

- `cargo test` in `server-rs` runs unit tests.
- `server-rs/compat/` holds ~40 **compat suites**: Python/shell scripts that start the real server binary against a
  fake library (and fake TMDB, qBittorrent, Prowlarr, rclone…) and check its HTTP behaviour. Each suite is a file in
  `compat/suites/` and runs as its own CI job, so one failure never hides another.
- `android/` has Kotlin unit and screenshot tests; `app/` is built and smoke-tested in CI.

## Releases

The "Release Nimbus.app" workflow builds the Mac app (with the Rust core bundled), the Android APK, and the
Windows/Linux packages, and attaches them to a GitHub release with checksums. Release notes are generated from commit
subjects (`tools/release-notes.py`).

## History worth knowing

The server began in Python (`server/*.py`) and was ported to Rust for speed and a single small binary. The port is
done and Rust is the default everywhere; the Python files stay as a fallback and as an *oracle* the compat suites diff
against. See [`docs/python-removal.md`](docs/python-removal.md) for the plan to drop them.
