# Nimbus for Windows and Linux

The same Nimbus you see in the Mac app: a [Tauri 2](https://v2.tauri.app) window around the web UI in
`../server/static`, with the Nimbus server running beside it, a tray icon, and mpv for playback.
Nothing in the web UI is changed for these apps.

**Status: first version. It is built and smoke-tested by GitHub Actions only; nobody has used it on a real Windows
or Linux computer yet.** Read "Not done yet" before relying on it.

## Getting it

Every release has `Nimbus-windows-setup.exe`, `Nimbus-windows-portable.zip`, `Nimbus-linux.AppImage` and
`Nimbus-linux.deb` (built by `.github/workflows/build-desktop.yml`, which the release workflow starts).

- Windows: run the installer. It installs for the current user and fetches Microsoft's WebView2 runtime if the
  computer does not have it (Windows 11 already does). The app is not code-signed, so SmartScreen will warn once.
- Linux: `sudo apt install ./Nimbus-linux.deb`, or make the AppImage executable and run it. Install `mpv` from your
  distribution for native playback.

Data lives in `%APPDATA%\Nimbus` (Windows) or `~/.local/share/Nimbus` (Linux; `$XDG_DATA_HOME/Nimbus` if set) —
the same files the Mac app and both servers use. Films go in `Videos/Nimbus` until you pick folders in Settings.

## Building

    # once: Rust, the Tauri CLI (cargo install tauri-cli --version "^2"), and on Linux the WebKitGTK packages
    #       listed in .github/workflows/build-desktop.yml
    cd server-rs && cargo build --release && cp target/release/nimbus-server ../desktop/src-tauri/bin/
    cd ../desktop/src-tauri
    cargo test                     # bridge rules, play requests, mpv command line
    cargo tauri build              # installers land in target/release/bundle/
    cargo tauri dev                # run it from source

There is no JavaScript build step: `desktop/ui/index.html` is only the fallback page shown when no server can
run on this computer.

## How it is put together

| Part | Where | What it does |
|---|---|---|
| Shell | `src-tauri/src/main.rs` | One window that loads the server's address (like the Mac app's web view), tray menu (Open, Connect to a Device…, Open at login, Check for Updates…, Quit), single instance, `nimbus://pair` links, update notice. Closing the window keeps Nimbus in the tray when the desktop has one. |
| Server | `src-tauri/src/server.rs` | Starts the Nimbus server on `127.0.0.1:8317` (next free port if taken) and stops it on quit. **Linux:** the Python server (`../server`, bundled) when the computer has Python 3.9+, otherwise the Rust server. **Windows:** always the Rust server (`../server-rs`, built in CI and bundled as `bin/nimbus-server.exe`). `NIMBUS_DESKTOP_SERVER=rust|python` forces one. A server left over from an earlier run is stopped first (`desktop-server.pid`), so an update can never keep serving old code. |
| Bridge | `src-tauri/js/init.js`, `bridge()` in `main.rs` | Gives the page `window.NimbusApp` and `window.webkit.messageHandlers.nimbus.postMessage(obj)` exactly as `app/BRIDGE.md` describes, so the web UI's Mac-app code paths work unchanged. Messages are only accepted from this computer's server or the server the app is connected to; `src/rules.rs` holds the checks (web links are http/https only, magnet links must be real magnets, addresses must be trusted). `js/shim.js` is the Mac app's player shim, copied. |
| Player | `src-tauri/src/player.rs` | Starts mpv in a borderless window over the Nimbus window and talks to it over its JSON IPC (unix socket / named pipe): resume position, subtitles with their timing offset, progress back to the page every 5 s, next episode when one ends, Esc or q to close. In client mode the sign-in token is sent to mpv over that private channel, never on a command line. |

### Which server am I running?

`desktop-state.json` in the data folder says (`"server": "python" | "rust" | null`). With the Rust server the app
shows a one-time note: *"Preview: this computer runs Nimbus on the new Rust core"* and what is missing. The full,
tested list is `../server-rs/COMPAT.md`; today the Rust server has no Prowlarr search, online subtitles, shrinking,
tidy/review, backups, bulk delete, linked devices or remote-access setup. On Linux with Python you get everything
the Mac app's server does.

### Connecting to another device (client mode)

Settings → Account → This device, the tray's "Connect to a Device…", a pasted `nimbus://pair?…` link, or the
fallback page. The app checks the address answers `/api/ping`, remembers it (`desktop.json`), stops its own server
(unless "also use this computer as a server" is on) and loads the other device's pages. The sign-in itself is the
normal web sign-in; the token stays in the web view's cookie store. Works with no local server at all.

## Not done yet

- **Never run by a person.** CI installs the `.deb`, opens the app on a virtual screen, checks its server answers
  and takes a screenshot (branch `ci/desktop-screenshots`); on Windows it starts the portable app and checks the
  server. Nothing has been clicked.
- **Windows needs the Rust server to build on Windows.** If it does not, the workflow says so and the Windows app
  ships without a local library (it can still connect to another device).
- **mpv is a separate window, not embedded.** It sits over the Nimbus window with mpv's own on-screen controls.
  No Nimbus player panel: no Episodes panel, Quality menu, audio-language memory, skip-intro button or black-bar
  handling. Tracks and subtitles are switched with mpv's own keys/menu. Without mpv the web player is used
  (convert-on-the-fly needs a browser engine that plays HLS; WebKitGTK does with GStreamer, WebView2 does not).
  The next step is libmpv rendered into a child window of the Tauri window (`libmpv2` crate + the window's raw
  handle, `wid` embedding), driven by the same panel the Mac app has.
- **mpv on Windows is bundled from the Chocolatey package at build time and is not pinned to a checksum** (the
  build records the SHA-256 in `bin/mpv/README.txt`). Pin a specific official build before calling this stable.
  On Linux mpv is not bundled, not even in the AppImage.
- **Self-signed HTTPS servers (port forwarding) cannot be connected to** — neither WebView2 nor WebKitGTK is told
  to pin the certificate yet. Home Wi-Fi and Tailscale addresses work. Away from home that rarely matters: see *Connecting from anywhere*.
- **The token is in the web view's cookie store, not the OS keyring** (Credential Manager / libsecret).
- **No Wi-Fi discovery** (`lanServers` is always empty), no QR camera, no sleep guard while playing on this computer.
- **Updates**: the app notices a newer release and opens the download page. Tauri's self-updater needs a signing
  key in the repository secrets; not set up.
- **If the app is killed (not quit), the Rust server keeps running** until the next start, which stops it. The
  Python server notices by itself. `server-rs` should honour `NIMBUS_PARENT_PID` like the Python server does.
- Linux: the tray needs an AppIndicator host (GNOME needs the extension); without one, closing the window quits.

## Keep this device awake (`src-tauri/src/awake.rs`)

When this computer shares a library, the server decides whether it should stay awake (`GET /api/awake`, the rule the
person picks in Settings → Account → "Keep this device awake": never / only for big transfers (default, more than
30 GB left to send) / while someone is watching or downloading / always). `awake.rs` polls that every 20 seconds and
holds a system sleep lock: `SetThreadExecutionState` on Windows, a `systemd-inhibit --what=sleep` child on Linux
(without `systemd-inhibit` Nimbus leaves sleep alone). The display is never kept on. It is wired with one
`awake::start(..)` call in `main.rs` and shares no state with the rest of the app. The settings UI is the server's own
page (`server/static/awake.js`), shown when `window.NimbusApp.native` / `.desktop` is set or `window.__TAURI__` exists.
With the Rust core (`server-rs`) `/api/awake` is not ported yet, so the lock is never held there.

## Connecting from anywhere

When the app shows another device's library, `src/anywhere.rs` tries every address it knows for that device at
once. If none answers and the device has a remote-access id (the `n=` in its pairing link, or `server.p2p` in its
`/api/auth/state`), the app starts the iroh client from `server-rs/p2p-client` in its own process: a proxy on
`http://127.0.0.1:<port>` (a fixed port per device, 47100–47899, so the sign-in cookie lasts) that tunnels to the
device, encrypted end to end. The sign-in is copied between the home address and the tunnel, the Account page says
"Connected · Anywhere", and every 15 s the app moves back to a home address as soon as one answers. As a server,
the app's Rust core has the gateway built in; for the Python core it ships `bin/nimbus-p2p-gateway`.

