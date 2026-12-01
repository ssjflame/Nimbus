# Nimbus web ↔ Mac app bridge (v1)

The Mac app shows the normal Nimbus web UI (served by `server.py`) in a WKWebView and adds a native
player (libmpv) that plays TrueHD, DTS-HD MA, E-AC-3, MKV, HEVC 10-bit and HDR/Dolby Vision directly —
no transcoding. This file is the contract between `static/app.js` and the app.

## Detecting the app

Injected **before** the page's scripts:

```js
window.NimbusApp = {
  native: true, platform: "macos", version: "1.0.0",
  nativePlayer: true,      // user setting (menu bar → "Play in Nimbus Player"); updated live
  spatialAudio: true,      // user setting; updated live
  canPlay: ["truehd","dts","dts-hd","eac3","ac3","flac","mkv","hevc","av1","vp9","hdr10","dolby-vision"]
};
document.documentElement.classList.add("in-mac-app");
```

Message channel: `window.webkit.messageHandlers.nimbus.postMessage(obj)`.

```js
const inApp = !!window.webkit?.messageHandlers?.nimbus;
const useNative = inApp && window.NimbusApp?.nativePlayer;
```

In the app, the server's `/api/play` plan doesn't matter: the native player always plays the raw file.

## Page → app

### `play`
```js
{
  action: "play", v: 1,
  titleId: "show:south-park",           // Nimbus title id (passed back with progress)
  title: "South Park", type: "show" | "movie",
  start: 523.4,                          // seconds to start the CURRENT item at (resume point; 0 = beginning)
  current: 3,                            // index into items
  items: [{                              // films: one item; shows: every playable episode in order (enables Next Episode)
    id: "shows/South Park/Season 10/South Park - S10E11.mkv",   // video id = library path (same as /api/play ?v= and /api/markers ?id=)
    path: "shows/South Park/Season 10/South Park - S10E11.mkv", // key used for progress (STATE.progress[path])
    url: "http://127.0.0.1:8080/media/shows/South%20Park/…",    // raw file (absolute or relative to the page)
    title: "South Park", subtitle: "S10:E11 “Hell on Earth 2006”",
    season: 10, episode: 11, episodeTitle: "Hell on Earth 2006",
    thumb: "http://…/still.jpg" | null,
    overview: "The town is excited when…" | null,                // episode synopsis  ┐ optional, for the player's
    runtime: 23 | null,                                          // minutes           │ Episodes panel
    progress: { t: 310.2, d: 1320, done: false } | null,         // saved position    │ (design/PLAYER_EPISODES.md)
    remote: false,                                               // on a cloud folder ┘
    subtitles: [{ url: "/subs/…srt?s=1.0427", label: "English", lang: "en", offset: -3.7 }]   // offset = seconds added to cue times
  }],
  backdrop: "https://image.tmdb.org/…" | null
}
```
A simple form is accepted too: `{action:"play", id, path, url, title, start, subtitles:[…]}` (one item).
If `url` is missing the app builds `<origin>/media/<path>`.

### Others
| action | fields | what happens |
|---|---|---|
| `openExternal` | `url` | opens in the default browser |
| `revealInFinder` | `path` (absolute) | shows the file in Finder |
| `log` | `message` | written to the app log (Console.app, "Nimbus page") |

### Server core (`core.js`)
`window.NimbusApp.serverCore = {chosen: "python"|"rust", active, rustAvailable, bundled, override?, fallback?}`,
refreshed with the `nimbus:servercore` event (after `getServerCore`, when the server is up, and when Rust falls back).
- `{action: "getServerCore"}` → the app pushes `serverCore`.
- `{action: "setServerCore", core: "python"|"rust"}` → saved in UserDefaults `serverCore` and this Mac's server is
  restarted with that core (this Mac's own pages only, never a server it is connected to). `NIMBUS_CORE` in the
  app's environment overrides the choice; `Resources/server-core-default` (`rust` in `Nimbus-rust.app`) is the
  build's default. The Rust binary is `Resources/server-rs/nimbus-server`; if it won't start, doesn't answer within
  20 s or stops twice, the app starts Python instead and sets `fallback` to the reason.

### Keep Nimbus available (`alwayson.js`)
`window.NimbusApp.alwaysOn = {available, loginItem, loginItemStatus: "enabled"|"needsApproval"|"off", keepSharing, stayAwake, asked}`,
refreshed with the `nimbus:alwayson` event (on every page load and after each change).
- `{action: "getLoginItem"}` / `{action: "getBackgroundMode"}` → the app pushes `alwaysOn` again.
- `{action: "setLoginItem", on}` → `SMAppService.mainApp` register / unregister ("Open at Login"). Marks `asked`.
- `{action: "setBackgroundMode", keepSharing?, stayAwake?, asked?}` → "Keep sharing when the window is closed"
  (`stayAwake` is kept for old pages but no longer drives sleep: the app asks its own server `GET /api/awake` every
  20 s and holds a system sleep lock while `hold` is true; the rule is edited by `static/awake.js` through
  `POST /api/awake/settings`. Menu bar: the `line` text plus "Let It Sleep" → `POST /api/awake/release`.)
  (off = closing the main window quits Nimbus), "Stay awake while another device is watching", and "the one-time
  step was answered".
The two setters are ignored while this Mac is connected to another server (only this Mac's own pages may change what
this Mac does at login). Like every message they are accepted from the main frame of a Nimbus page only.

Native side (`AlwaysOn.swift`): polls this Mac's own `GET /api/presence` every 20 s → menu bar line
("Sharing · 2 devices connected"), a "Quit Nimbus?" warning naming connected devices (skipped during an update), and an
idle-system-sleep assertion held only while `busy` is true. Launched as a login item, Nimbus starts in the menu bar
with no window (unless "Keep sharing when the window is closed" is off).

## App → page

The app calls these if they exist (define them on `window.NimbusNative`):

```js
window.NimbusNative = {
  // every ~5 s while playing, and on "pause", "ended" (position = duration), "closed"
  onProgress({ id, path, titleId, position, duration, event }) { … },
  // the player window closed (after the final onProgress)
  onClosed({ titleId, path }) { … },
  // set this to true once app.js handles `play` itself — the app's fallback shim then steps aside
  handlesBridge: false
};
```

## The fallback shim (works with today's app.js, no web changes needed)

Injected after `app.js` loads. Because `app.js` is a classic script, its top-level functions are globals, so the shim:

- wraps `openPlayer(t, ep, from)`: when `NimbusApp.nativePlayer` is on and the title is in the library, it builds the
  `play` message (resume point from `getProg(path)`, every episode of the show, subtitles with their offsets), pauses
  previews / the hero trailer (`hidePreview`, `stopPreviews`, `closeModal`, `overlayPauseHero`), counts the play
  (`bumpPlays`) and posts it — the web player never opens. If anything fails it falls back to the original `openPlayer`;
- defines `NimbusNative.onProgress` → `setProg(path, position, duration, titleId)` and `flushState(true)` on
  pause / ended / closed — progress lands in `data/state/<profile>.json` exactly like the web player's;
- defines `NimbusNative.onClosed` → `overlayPauseHero(false)` and `history.back()` if the URL is still `#/watch/…`
  (so Continue Watching refreshes through the normal route).

When `app.js` adopts this contract directly it should set `window.NimbusNative.handlesBridge = true` and define its own
`onProgress` / `onClosed` (the shim never overwrites functions that already exist).

## Things the native player does on its own

- `GET /api/markers?id=<id>` → Skip Intro / Skip Recap button and the Next Episode countdown at `credits.start`
  (polls every 10 s while `pending`), last 30 s if there are no credits markers.
- `GET /api/mediainfo?id=<id>` → audio track names ("Dolby TrueHD 7.1 + Atmos") matched to mpv tracks by stream index,
  and the "4K · Dolby Vision" badge.
- Subtitle on/off and volume are remembered by the app; timing offsets from Nimbus are applied (`sub-delay`), and the
  server-side frame-rate fix is already inside the subtitle URL (`?s=`).

## Client mode ("Connect to a server")

The Mac app can show another Nimbus server's library instead of running its own. Nothing changes for existing
installs: the app only becomes a client when the page (or the menu bar's "Connect to a Server…") asks.

`window.NimbusApp` gains: `canSwitchServer: true`, `deviceName`, `client: {mode: "server"}` or
`{mode: "client", server, url, pinned}`, `lanServers: [{name, url}]` (Bonjour `_nimbus._tcp`), `alsoServe`.
The app fires `nimbus:device` on `document` whenever these change.

Page → app messages (only from the current Nimbus origin's main frame: `127.0.0.1` in server mode, the connected
server's own addresses in client mode — never both):

| action | fields | effect |
|---|---|---|
| `connectServer` | `url`, `hash`, `fingerprint?`, `urls?` | Save the link, stop this Mac's server (unless "also serve"), open `url/hash` (`#/pair?c=…`, `#/signin`). Bad address → `nimbus:connect-failed` event. |
| `pairLink` | `link` (`nimbus://pair?u=…&c=…&s=…&f=…`) | Same, from the pairing QR's content. |
| `switchServer` | – | Back to this Mac's own server; the token stays valid on the other server. |
| `signOutDevice` | – | `POST /api/auth/logout` there, forget the link, back to this Mac's own server. |
| `alsoServe` | `on` | Keep this Mac's own server running in the background while connected elsewhere. |
| `browseServers` | – | Start looking for servers on the Wi-Fi (macOS asks for Local Network access the first time). |

What the app does in client mode:
- **Link**: addresses, server id/name and certificate fingerprint in the app's preferences; the device token in the
  Keychain. The token is taken from the page's `nimbus_token` cookie (set by pairing / sign-in) and handed back to the
  page as a cookie when the address changes, so moving between Wi-Fi and Tailscale doesn't ask for sign-in again.
- **Addresses**: tries `GET /api/ping` on each candidate in order (`server.urls` from `/api/auth/state`: LAN → direct →
  Tailscale), checks the server id, re-checks on every network change and every 20 s while unreachable.
- **HTTPS**: a self-signed certificate is accepted only if its SHA-256 matches the pinned fingerprint (from the pairing
  link or `server.fingerprint`); with no fingerprint yet, the first certificate seen is pinned (trust on first use).
  Applies to the web view, the app's own requests and video: for an https server mpv is given a loopback address
  (`MediaProxy`, 127.0.0.1 + random port + random path secret) and the app fetches the media through the pinned
  session, adding the token itself — mpv never sees the real address or the token. Plain-http servers play directly.
- **Player**: mpv streams `/media/…` and `/api/stream/…` with `Authorization: Bearer <token>` (`http-header-fields`),
  starts at the server's `lanDefault` / `remoteDefault` quality depending on the address in use, and never tries to
  open files by path.


### Versions (linked devices)
The `play` message may carry `versions: [{path, label, selected}]` for a film that linked devices hold more than
once. The Quality tab lists them above the conversion sizes. Picking one calls
`NimbusLinked.playVersion(titleId, path)` in the page, which saves the position (shared between copies) and sends a
new `play` message for that copy. Item URLs may start with `/linked/<device>/media/…` as well as `/media/…`.
