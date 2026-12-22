# Changelog

Every release, newest first. Notes are generated from the commits in each release; the full text and downloads are on the
[Releases page](https://github.com/ssjflame/Nimbus/releases).

## [v0.3.12](https://github.com/ssjflame/Nimbus/releases/tag/v0.3.12) · 2026-12-22

Changes since v0.3.11.

- Connect a device with just a 9-digit code, from any network: no server address, QR or port forwarding. The server
  publishes a small record keyed by the code that points the new device to it (`server-rs/src/paircode.rs`); the Mac,
  Windows/Linux and Android apps look it up and connect through the zero-setup tunnel. "Add one of my devices" is now
  **Connect a device**. Pairing codes are 9 digits (6-digit codes from older servers still work with an address).
- Settings: everything about connecting is in **People & devices** (Devices, This device / Servers, People, Remote
  access, Combine libraries); the Sharing & remote group is gone and old links still land in the right place.
  "Linked devices" is now **Combine libraries**. "This device" takes a pairing code as well as an address.
- "Picked for you" is never empty for a new profile: it starts from what's popular and trending until there are ratings
  or history.
- Security: serde_json 1.0.157 (RUSTSEC-2026-0649, -0650, -0659).

## [v0.3.11](https://github.com/ssjflame/Nimbus/releases/tag/v0.3.11) · 2026-12-16

Changes since v0.3.10.

#### Other
- Remove the preview pointer; Live page draws a screenful of channels at a time and updates what's on in place (no full redraw every minute); channel pictures one grab at a time, kept 30 min; clients wait longer for previews of Drive files
- drop the duplicate Library::path_of (one already existed)
- Stop hammering Google Drive and the server: previews read Drive files one at a time (80 pictures), never touch the Drive mount when it's disconnected (no more 'connection was interrupted'), stop early if it goes away, and don't pre-make next episodes from Drive; Live channel pictures are grabbed in the background a few at a time instead of holding a server thread per card; HLS channels play natively in Safari / the Mac app

## [v0.3.10](https://github.com/ssjflame/Nimbus/releases/tag/v0.3.10) · 2026-12-16

Changes since v0.3.9.

#### Mac app
- The progress-bar preview floats over the bar (overlay) instead of sitting inside it — the bar keeps its normal size
- Build with macOS TLS (SecureTransport) so https sources work (Live TV channels were all failing); toolchain smoke test checks https

#### Other
- identify test: plant the wrong memory after start-up
- identify test: memory keys are normalised (no leading 'the')
- ffmpeg toolchain r2: the Mac ffmpeg can open https streams again (Live TV channels on Mac)
- Fix match: only 19xx/20xx count as years when guessing episode numbers (South Park 1207 = S12E07)
- Fix match: say what any title really is — another film or series, film<->series, or which season a folder is (POST /api/identify, web sheet from the card menu and the editor); the wrong old answer is forgotten; undoable
- Progress-bar preview: a small pointer under the picture aimed at the spot on the bar (Mac, web, Android)
- Continue Watching: 2 minutes really watched is enough (was half the film, which kept almost everything off the row); ffmpeg toolchain: publish the Mac build even when BtbN can't be reached, carrying over Windows/Linux
- Live: channel pictures (a recent frame every 15 min, tuners excepted) on rounded 16:9 cards with the logo and a LIVE badge (web + Android); a clear message when this ffmpeg can't open https; suite checks pictures
- previews: grab each picture by seeking to its keyframe (a few ffmpegs at once) instead of reading the whole file — works for big Google Drive films; fewer pictures on Drive; the video being watched jumps the queue; players keep asking for up to 12 min; skip cover-art streams

## [v0.3.9](https://github.com/ssjflame/Nimbus/releases/tag/v0.3.9) · 2026-12-16

Changes since v0.3.8.

#### Mac app
- AirPlay button (AVRoutePickerView + an AVPlayer on the server's TV address); controls drive the TV, carries on here when it ends

#### Phone, tablet & TV (Android)
- Live tab (shows when the server has channels) with now/next, and a Live player (channel up/down, Record)
- Play this phone's download even after the server's file moved (Tidy / best copy / Drive) — matched by title + season/episode — so party guests with a download don't stream

#### Web app
- Live page — channels with now/next, guide with Record / Every episode, recordings, set up (find HDHomeRun, add M3U, XMLTV guide), live player (MediaSource, channel up/down, record)

#### Server
- Live TV (livetv.rs) — HDHomeRun (discovery + lineup) and M3U channels, XMLTV guide, live stream as fragmented MP4 (pass-through or converted + deinterlaced), recordings (one-off + every episode) into the library
- Casting tickets (/api/cast/start|stop, /cast/<ticket>/… on the home network: the file when a TV plays it, else converted HLS)
- Progress-bar preview pictures (/api/previews, sheets, rounded BGRA tiles for mpv)

#### Other
- livetv suite: serve the test streams from their folder; web live player: say so when a channel sends nothing
- livetv suite: its source folder can't share the app folder's name (make_app clears that)
- livetv suite: absolute paths; webui walk: /api/live is Rust-only
- TvShell: import LiveState (a local 'app' shadowed the package)
- webui walk: /api/previews and /api/cast are Rust-only (Python answers 404, the players carry on without)
- README + licence: Nimbus is now source-available under PolyForm Noncommercial 1.0.0 (© Albert-Stefan Barbu; earlier releases stay GPL-3.0); README describes the app for your own home, without the sharing / security / Prowlarr pitch
- casting: Chromecast + AirPlay in the web player (cast.js), Chromecast in the Android player (Caster.kt); the player becomes the TV's remote
- progress-bar previews in every player: web, Android, Mac (rounded pictures above the bar), Windows/Linux (uosc via a thumbfast-protocol script fed by the app)
- release: the Android job waits for the macOS release, so give it 75 min (30 cancelled v0.3.7 and v0.3.8)

## [v0.3.8](https://github.com/ssjflame/Nimbus/releases/tag/v0.3.8) · 2026-12-15

Changes since v0.3.7.

#### Windows & Linux
- Hold on the last moments with Next episode up instead of keep-open (which left HLS paused); mpv test checks it never moves on by itself

#### Web app
- Never auto-play the next episode; Skip Intro / Next Episode show a little earlier

#### Other
- party tests: use LEAD instead of the old 0.5 s
- party + phone fixes: seeks are sync points, real buffering, smooth phone catch-up, party follows the tunnel; TMDB covers on phones; one "Watch party" menu item
- fetch-uosc/fetch-rclone: fall back to Python's zipfile when unzip is missing (Windows runners dropped it)

## [v0.3.7](https://github.com/ssjflame/Nimbus/releases/tag/v0.3.7) · 2026-12-10

Changes since v0.3.6.

#### Web app
- Full screen button at the far right (web, Mac, Windows/Linux uosc); the rest move one slot left

#### Other
- party: our own speed nudges never count as the user's; the one who presses play/seeks while playing reports where it will be at the shared start
- party: guests catch up after a seek by starting in step (joinAt) instead of drifting; brisker guest nudges; PIN-testing suites (sec_audit, objauth, handoff) run with NIMBUS_PINS=1
- profiles: switch the profile PIN system off
- party: smooth leader playback, leader can exit (stops for all), native players stay in use
- release: bundle libnimbus_p2p.so in the Android APK and fail the release without it

## [v0.3.6](https://github.com/ssjflame/Nimbus/releases/tag/v0.3.6) · 2026-12-09

Changes since v0.3.5.

#### Other
- party: speed nudges in fixed steps with hysteresis (fewer decoder hiccups); drift test prints each client's own drift
- party: TV test uses the button's label
- party: tell our own media events from the user's by counting them; hard seek past 0.3 s; lighter film for the drift test
- party: TV focus test knows the Watch party button
- party: tests wait for the right moment
- party: fix You.kt line break
- party: test fixes (owner profile, P is not on window, keep the drift test offline)
- party: fix token sweep type
- party: Android watch parties (host/join dialog, picks for everyone, ExoPlayer sync on the shared clock, avatars + waiting overlay) + PartyMath tests
- party: ask for network permission at launch (Windows firewall prompt, macOS Local Network) so guests can join
- party: web client (menu, host/join dialog, avatars, party settings, shared-clock sync engine, waiting overlay), Mac/desktop use the web player in a party, 2-client drift test

## [v0.3.5](https://github.com/ssjflame/Nimbus/releases/tag/v0.3.5) · 2026-12-09

Changes since v0.3.4.

#### Phone, tablet & TV (Android)
- Import ContinueRules/CardMenu (the local 'app' shadowed the package name)

#### Other
- Card right-click menu, Continue Watching needs half watched + on/off switch, same filters in Complete the series, minimum seeders setting
- Identify the Nimbus maintainer and disable automated Claude trailers

## [v0.3.4](https://github.com/ssjflame/Nimbus/releases/tag/v0.3.4) · 2026-12-08

Changes since v0.3.3.

#### Other
- Season layout: Re:Zero splits on its own, and a picked layout shows at once

## [v0.3.3](https://github.com/ssjflame/Nimbus/releases/tag/v0.3.3) · 2026-12-08

Changes since v0.3.2.

#### Other
- Regrouped shows: absolutely numbered files get their episode names (filed under the absolute number too)
- seasons test: poll for the library instead of wait_for_function (page CSP)
- Regrouped seasons 2+ answer from the episode group instead of TMDB's 404

## [v0.3.2](https://github.com/ssjflame/Nimbus/releases/tag/v0.3.2) · 2026-12-08

Changes since v0.3.1.

#### Other
- Anime seasons: split one giant TMDB season via episode groups, map absolute episode numbers onto real seasons, per-show Season layout override (web ⋯ menu + Android manage sheet)
- For You: past the 400 ids the app sends, titles this row served in the last 15 minutes count as already shown
- For You top-up remembers where each row's walk stopped, so later asks move on instead of re-walking pages whose titles were already shown
- Endless lists: one shared set of related sources (row genre, then broad genres x popular/votes/score/newest, then trending); For You tops up by walking page 1 of every source, then page 2…, parental cap applied; web grid rides over empty pages while the server says there's more
- endless suite: find the new profile's id in the profiles list (the create call returns the list)
- Endless For You: /api/recs tops up from popular and trending once the scored pool is used up (n = titles already shown); Android sends n; endless suite asks 20 times in a row
- endless suite: the web check opens the grid as a signed-in profile, like webui_walk
- cat_diff ten-pages walk: pages past Python's end where Rust keeps going are the deliberate endless View more
- endless suite: wait for the TMDB stand-in and for the server to see it online
- endless suite: distinct mock lists per sort order, web check past the welcome sheet; cat_diff: 'more' never compared, rows past Python's own pages are a deliberate difference
- Endless View more: rows page past their own TMDB pages (related sources, then trending); recommended grids never run dry; web + Android honour 'more'
- Retry alternate title spellings and let users override the series query
- Prefer Japanese and Korean original audio with English subtitles by default
- Protect destination files during storage moves and trash verified originals
- Sync owner device keys on sign-in and allow per-account artwork sharing

## [v0.3.1](https://github.com/ssjflame/Nimbus/releases/tag/v0.3.1) · 2026-12-06

Changes since v0.3.0.

#### Mac app
- A new server certificate is learned over the tunnel (iroh proves the server), so a regenerated certificate can't lock it out

#### Other
- Home-network HTTPS comes back for configs older versions wrote (tls:false wasn't a choice); a certificate rustls can't load is replaced; listener and panic messages in the log; apps re-learn a new certificate over the tunnel and say when only plain http answers
- Series planner: restore skipped episodes and allow a new search

## [v0.3.0](https://github.com/ssjflame/Nimbus/releases/tag/v0.3.0) · 2026-12-04

#### Changes since 0.2.10

- **Web** — The show’s `⋯` menu has **Complete this series…** again, including on catalogue shows you haven’t added to your library. The planner can mix season packs and individual episodes.
- **Prowlarr** — Results prioritise matches to your selected quality and source. On web and Android, the app explains why the best available result differs from what you requested.
- **Windows and Linux** — Connecting to another Nimbus device now shows which addresses were tried and why they failed. You can open the connection log from the tray.

## [v0.2.10](https://github.com/ssjflame/Nimbus/releases/tag/v0.2.10) · 2026-12-03

Changes since v0.2.9.

#### Rust server (preview)
- A job lists which copies it kept or set aside (replaced)
- Best_copy_on reads the library's config through inner
- Keep only the best copy of each episode (library, Tidy, Storage copy/move); owner setting, on by default

## [v0.2.9](https://github.com/ssjflame/Nimbus/releases/tag/v0.2.9) · 2026-12-03

Changes since v0.2.8.

#### Rust server (preview)
- Specials (Season 0 / Specials folders) stay episodes even when named like bonus material
- Tidy keeps Blu-ray extras together in an Extras folder; the scanner never lists extras
- One show or film across every library folder; qBittorrent's torrents count as downloading; downloads folder joins the library

#### Mac app
- Windows open on a branded launch view, never an empty web view

#### Phone, tablet & TV (Android)
- Missing-episodes banner uses a solid colour (Accent is a gradient brush)
- Kotlin installSplashScreen() extension
- Launch screen until real content (no empty Home skeleton); "Can't reach" only when the address in use really stops answering
- One 'Complete the series' button in the missing-episodes banner, manual search behind ⋯; Get turns into Queued / a thin 'Downloading 42%' bar (no torrent-app text)
- Screenshot tests for Complete this series (best available, storage, Save space, outer and unfolded screens)
- Next best badge uses the sky tint
- Best-available ranking, presets and strict toggles in the finder, Get and Complete this series

#### Web app
- No blank layout on start — branded splash until the real page is drawn
- Best quality / Balanced / Save space presets, Must match exactly, Next best badges

#### Other
- API keys: the removed share setting answers the owner with a no-op, others 403 (roles matrix)
- API keys: only the owner's own devices, no setting (admins never; the old share setting answers 410)
- Show window: one 'Complete the series' button; manual release search moves to the ⋯ menu; Get turns into a compact progress bar (no 'Sent to your torrent app' text)
- sercomp: quality summary, storage block, max total size and strict in the plan
- sercomp planner: best available per episode, never a worse pack over better singles

## [v0.2.8](https://github.com/ssjflame/Nimbus/releases/tag/v0.2.8) · 2026-12-02

Changes since v0.2.7.

#### Rust server (preview)
- Complete this series (planner, Prowlarr search job, add all to qBittorrent) + release tags

#### Mac app
- Transparent appearance — clear window, system blur behind it, web view stops painting its background
- Branch-test queue for agents (.agentwork/requests -> results), one at a time, 30 min limit, 15 GB guard

#### Phone, tablet & TV (Android)
- Import GlassWindow (a local 'app' hides the package name)
- Transparent appearance — wallpaper behind the app (blurred on Android 12+), frosted panels on TV
- Colours are Colors (Nimbus.Accent is a gradient), reuse the package's gb()
- Every TMDB season ("Not downloaded" / "3/8" under each), missing episodes in order with Get, Get season, 3 choices → confirm → torrent app
- Comments on title pages and episodes (Disqus thread full screen), Settings -> Watching -> Comments
- Complete this series screen
- Not on TV (copies are started from a phone or computer); keeps the TV settings rows as they were
- Explicit types for the lazy library and storage (recursive inference)
- Copy and move to Google Drive, folders and other apps from the phone itself
- One filter bar on Search, Episodes and Complete seasons, with Pack and codec; remembered per profile

#### Windows & Linux
- Transparent appearance — see-through window (Mica/blur on Windows), frosted fallback without a compositor

#### Web app
- Closing a title window keeps your place (page pinned while it's open, exact scroll back, focus back on the card)
- Prowlarr rows give phones the full width (Download under the size line); 'Fix this' never wraps; ui_sweep.py checks dialogs for big icons, overlaps and wrapped pills
- Complete this series sheet
- VPN pill in Prowlarr is a compact one-line pill again (icons keep the size they're written with)

#### Server
- One filter bar for every result list; Rust rows carry parsed release tags

#### Other
- webui walk: the Python fallback's 404 for /api/storage is expected
- Transparent theme (web): device setting in Appearance; tokens get an alpha; frosted panels; tells the app over the bridge
- Storage: refuse relayed requests before accounts; upload into the library's own Drive folder
- Ship pinned rclone with the Mac, Windows and Linux apps (Storage)
- Storage: copy or move titles to cloud storage, drives and folders (Rust core)
- scrollkeep: measure the card without its own hover/press transform; mouse off the card before checking
- Redraw in place keeps the row at the top of the screen where it was (anchored, not by pixel), rows matched by key or title
- Scroll restore follows a page that's still growing (up to 6 s, stops when you scroll); scrollkeep waits for it
- scrollkeep: one failing check never hides the others
- TV remote test walks the new 'Show 3 choices before downloading' row
- Show page: season pills that scroll, every TMDB season and episode with 'Not downloaded', one-tap Get / Get season
- webui walk: /api/comments is Rust-only, a 404 on the Python fallback is expected
- Comments: Disqus threads for films, shows and episodes (Rust core), sandboxed embed page with its own CSP
- gitignore: .agentwork (agents' test clones on the build Mac)
- sercomp: an unknown or forgotten plan id is not found
- Repo hygiene: no personal names in docs, design notes or test fixtures

## [v0.2.7](https://github.com/ssjflame/Nimbus/releases/tag/v0.2.7) · 2026-12-02

Changes since v0.2.6.

#### Rust server (preview)
- Tell files from folders by the directory read's entry type, not a stat per entry
- One library build at a time (32 viewers peaked at 2.7-3.4 GB building copies together); big answers gzipped once at level 5

#### Windows & Linux
- Conversions no longer killed the moment they start (Rust core)

#### Other
- RUST_VS_PYTHON: the seek gap was the bench's nightly ffmpeg (Rust 2.2x faster with the shipped build); macOS first scan fixed; cold Home waves explained
- Seek: no Rust regression with the shipped ffmpeg; bench-compare uses the pinned build; webui suite times seeks and fails if Rust falls behind Python
- docs/python-removal.md: item 10 (no-Python start on every platform) done in CI
- Conversion: say why ffmpeg didn't start instead of 'Conversion stopped unexpectedly' (Rust); AppImage no-Python check gets the desktop libraries AppImages leave to the system
- HDR badges and the shrink screen find PQ/HLG from the first frame too (FFmpeg 8.1), cached per file (both servers)
- RUST_VS_PYTHON: honest list updated after the rust-perf4 round (loopback gzip/ETag, memory, streaming, cold Home, a seek regression)

## [v0.2.6](https://github.com/ssjflame/Nimbus/releases/tag/v0.2.6) · 2026-12-02

Changes since v0.2.5.

#### Rust server (preview)
- Real build id (hash of its sources), --build-id; Mac app replaces a running core whose build differs, either core
- File pieces are read into pooled buffers (whole-file streaming on macOS ran at a third of Python's)
- A page answer never waits behind a background TMDB call for the same thing
- Big answers gzipped and ETag'd for this computer too; cached answers shared, not copied per request
- Give freed memory back on macOS too (malloc_zone_pressure_relief after big answers)
- Kept library answers stay under 64 MB together (a 10k-title answer is tens of MB)
- Sync writes of a big sidecar schedule a heap trim (memory stayed at the peak after 50k-key pushes)
- A TMDB connect that hasn't finished in 350 ms is made again at once
- A big library's answer isn't rebuilt on every request while its ratings are being looked up
- 512 KB file pieces (half the syscalls; still under the mmap threshold)
- File pieces of 256 KB (1 MB pieces crossed the mmap threshold: an mmap and munmap per piece)
- Faster whole-file streaming; ETag / 304 for the library, catalogue and recommendations
- Fix type inference in the caches list

#### Phone, tablet & TV (Android)
- Fix main build (local 'app' hid the package in You.kt's animations choice)
- Tighter line spacing for small explanatory text; folder browser Back goes up a folder
- Library folders, intro & credits corrections, Animations Full/Subtle/Off, poster tiles never blank
- Preferred audio language, anime in original language, subtitles for other languages
- Walk the new Audio language and Watching rows
- Import the new screens (the test's own 'app' hid the package name)
- Fix build (For You pages keep their source, Hidden page catch)
- Browse filters, versions / Play from / hide, Watching settings (recommendations, audio language, hidden titles, activity)
- Walk the new Sign-in security, Parental controls, Linked devices, Remote access, Prowlarr & VPN, Server status and Backups rows
- Server management for owners and admins (linked devices, parental limits, sign-in security, backups, server status, Prowlarr & VPN, remote access)
- Fix trailer build (package name shadowed by a local, systemBarsBehavior)
- Subtitle timing (nudge, reset, auto-sync), find + download subtitles, File's own / Nimbus style; trailer plays inside the app

#### Windows & Linux
- Deterministic - uosc opacity clamp, errors attributed by script tag
- Home-network https through a local proxy pinned to the server's certificate

#### Web app
- The kept library copy is revalidated with its ETag (an unchanged library comes back as a 304)

#### Other
- Conversion: find HDR from the first frame too, and tag tone-mapped output as BT.709 (both servers)
- Oracle: map recorded paths by whole components; all 14 goldens re-recorded in CI's exact environment
- Mark the apps' Python launch code (python-fallback) so python-free.sh removes it; python-free stops building the gateway helper
- ffmpeg.lock: pin toolchain-ffmpeg-r1 (Mac universal 8.1 from source, BtbN 8.1 GPL for Windows/Linux)
- Toolchain ffmpeg: read otool output of universal binaries correctly
- Toolchain ffmpeg: x265 must link a test program, else it's rebuilt without assembly
- Toolchain ffmpeg: empty arrays work under macOS's bash 3.2
- Toolchain ffmpeg: every build step stops the script on failure; x265 on Apple Silicon gets HAVE_NEON (C fallback if it still fails), Intel half is a real cross build
- Toolchain ffmpeg: pin the Mac build's source commits; x265 builds with CMake 4
- Apps ship ffmpeg: Mac (Resources/ffmpeg, universal), Windows/Linux (bin/ffmpeg); licence texts in the desktop bundles
- Servers use the ffmpeg shipped with the app first; Diagnostics says which ffmpeg and its version
- Rust vs Python report (docs/RUST_VS_PYTHON.md); bench waits for the scan by title count, longer Home patience
- docs/python-removal: migration, Nimbus folder, gateway, Android CI and recorded answers done
- p2p gateway never outlives its server or runs beside the Rust core's endpoint
- Rust core copies an old Nimbus folder's data on first start; the Mac app no longer forces Python for it
- Servers: no Secure flag on cookies for requests addressed to 127.0.0.1 (the desktop app's pinned-TLS proxy)
- Release: the main Mac download defaults to the Rust core (matches the apps' default)
- Python removal plan: measured app sizes and what CI checked on the python-free branch

## [v0.2.5](https://github.com/ssjflame/Nimbus/releases/tag/v0.2.5) · 2026-12-02

Changes since v0.2.4.

#### Rust server (preview)
- Cargo.lock for zip 9.9.0 (as resolved by CI)
- Zip 9 (no open advisories), audit no longer ignores any
- /api/remote/status never waits for the Tailscale CLI; shadow_diff labels the live side by its core and times files three times
- A temp name per JSON write (no shared .tmp between requests)
- The red-team limits for guests (write and activity floods, subtitle jobs, shared subtitle timing, fake 'added' history, conversion slots, 413 before reading)
- Cross-site cookie requests refused, frame/CSP headers, nosniff everywhere, 0600 config, owner can't be locked out
- Fix build (gate_state follows the new TMDB connection counters)
- Request log for slow and stuck requests, /api/diag/inflight; stalling-TMDB stress suite; Android row pages say Try again when TMDB failed
- Cold home rows wait for one top-up round trip, not two
- Home rows get a head start at launch and when a TMDB key is saved
- A waiting page may make 24 TMDB calls at once (background keeps to 6), started 3 ms apart past the first 6
- Shared TMDB answers on hot paths, cached gzip of big answers, library sizes cached with one stat per file
- A log file on a full disk can't stop the server (quietio)
- Catalogue warm-up at start and every 6 h; backup names in local time
- Reveal says a vanished file is gone (not outside), unknown endpoints answer like server.py
- Background online probe, run.json, Google Drive folder, status flags like server.py; workers suite
- Home rows fetch genre names and rows at the same time (cold start waits for TMDB once)
- P2p status has Python's shape (available, customRelays, error), remote status carries p2p; library folders cached between /media/ range requests

#### Mac app
- Https first at each place, moves off plain http once, never goes back
- The Rust core doesn't need server.py beside it; a Rust server left over from before an update is replaced
- Remote-access id and relay are checked before the tunnel helper gets them; weekly dependency audit
- Fix build (release is optional in the install step)
- Only official release assets, same app, newer version
- Only this Mac's own Nimbus page drives the app; player takes web URLs only
- Every button presses like the rest of Nimbus (PressFeedback dip + spring back)
- One type scale, no clipped or run-away text, side panels scroll on short windows

#### Phone, tablet & TV (Android)
- Why cleartext stays allowed at the OS level
- Explicit comparator type
- Https first with the pinned certificate, never back to plain http; tokens sealed with the Keystore
- Run the library from the phone - review unmatched files, fix match, edit title and episodes, shrink queue, upload, select and delete, Mark available and one-click Download on requests
- KeyVault import in MainShell ('app' is a local there)
- No RECOMMENDED label on For You cards; subtitle shift test uses a cue that really ends before 0
- Approve / Decline on the Requests page for people who can add; lists overview clears the floating bar
- Trailer and Not for me on a title's page; saved subtitle timing is applied
- Named lists - Save to picker, every list on My List, new / rename / order / delete, Home rows, priority lists
- Says when the server is on the Python fallback, and why
- The page opens at its top
- Every section has View more (its own grid that keeps loading)
- The next episode is warmed near the end; unsent saves retry by themselves
- Keep loading batches (the wheel turned forever after a batch with few or no new titles)
- Floating bar is the only bottom bar, For You tab, Home rows loop and grids scroll sideways
- Keep loading pages until the list is well past the screen
- Title pages open filled in (details warmed on press/focus and kept 10 min), skeletons instead of spinners in search and Requests
- Ask before following a pairing link opened from another app
- Tells you when a newer Nimbus is out; Mac: an ffmpeg shipped in the app wins
- The same groups and names as the web, a settings search, reset asks first
- Next episode skips duplicate copies and double-episode parts; films in parts play on; search ignores accents and punctuation
- Long account/server line stays inside the screen, centred, at most 2 lines
- Fix player bar label threshold (Kotlin read '<' as type arguments)
- Text never cut off mid-word; menus don't cover their own badge; filters wrap

#### Windows & Linux
- Cargo.lock committed, so a build picks the same dependency versions every time
- Upscaling from the shared shaders/upscale set (presets.json format, lite step-down, nimbus.upscale.* settings); player test checks shaders switch live
- A closed channel after quit counts as quitting
- End mpv when it has closed its control channel (uosc on mpv 0.34 lingers after quit)
- Screen grabs, log tail
- Menus open (format_json's 2nd value), ready until init, reload fallback when an mpv can't switch HLS variants live
- Uosc command controls (Episodes + Next episode last for shows), robust script messages
- Keep mpv's log
- Match ladder variants on mpv 0.34 (no hls-bitrate); player test diagnostics
- Mpv + uosc controls + nimbus.lua (seamless Quality, Skip intro, Episodes, Next episode last, subtitle style, upscaling hooks); window opens instantly while connecting
- Window stays on Nimbus pages; remote pages get only the bridge

#### Web app
- The bar highlights the group you're reading
- People list loads in the grouped Settings; invites show a reachable address; first-time invitees start by making a profile
- An empty library tells the owner to add a folder, shows scan progress, then hands over to Home
- A save that can't reach the server is kept and retried, not dropped; bench checks it
- Content-Security-Policy (scripts only from this server) on both servers
- Home paints at once from the kept library, Back puts the page you left straight back; e2e bench times taps
- About and keyboard shortcuts sit under every group, not in This server
- Grouped by what people want to do, with search, a Danger zone and deep links
- Card titles clear the Recently Added tab, phone player bar fits, smooth panel reveals, scaled seek bar
- No 401s behind the sign-in screen (genres, franchises, early library/profiles wait for sign-in)
- A film in parts plays on into the next part and resumes in the right one; Mac Next episode skips duplicate copies

#### Accounts, sharing & security
- A member can't read the API keys or add herself to who gets them
- 'this computer' before accounts means the same on both servers; subtitle burn-in survives apostrophes; 413 reaches the client
- The same storm from a stranger and from a signed-out device; server-rs: slowloris cut-off on an open main port
- Index.html keeps its full CSP (no second, weaker header)
- /media serves only video/audio/pictures/subtitles, /subs only subtitle files <=16 MB, whole drives / home / system / private / Nimbus data folders refused as library folders, backups can't bring back library folders unless the owner restores (Python + Rust)
- Library and linked files that aren't video/audio/pictures are never rendered on this server's origin (stored XSS via .html/.svg)
- DNS rebinding before setup, admin backup escalation, PIN guessing across devices; backup restore crash fixed
- Refuse cross-site cookie requests, frame/CSP headers on the web app, 0600 config, slowloris deadline, owner can't be locked out
- A damaged accounts file is only replaced when the owner asks; robustness test suite

#### Server
- An unread POST/DELETE body can't poison a kept-alive connection; web walk suite on both servers
- Redteam fuzz is repeatable and really stays signed in; free ports so suites can't hit each other's servers

#### Other
- Release: Python flavour says python explicitly (with no server-core-default the app now starts Rust)
- Home network: HTTPS on by default, apps are told the https address first (Python + Rust)
- python-free.sh: the upgrade test finds the repo from its new place
- API keys can be copied to the owner's (and chosen admins') devices
- Plan and script for removing the Python server (docs/python-removal.md, tools/python-free.sh)
- Rust is the default server core on the Mac, Windows and Linux; Python is the fallback and says why
- webui suite: an owner account like a real install; nothing outside this machine
- Toolchain ffmpeg: FFmpeg 8.1 on every platform (BtbN no longer builds 7.1)
- Toolchain: pinned ffmpeg for the app bundles (universal Mac build from source, checked BtbN builds for Windows/Linux)
- Tailscale is only looked at: never run unless remote access is set to it, never as the app
- Release prep: real full-disk test (tmpfs), server survives an unwritable log, robustness suite on Rust, default-core switch for the Mac release
- Settings search says where a setting lives when it isn't on this page; Account has a one-line description; slot for the version card
- Dependency audit: one workspace lock covers server and p2p-client; zip 2.x extract advisories noted as not reachable
- About: every app shows its own version and the server's release and core (Python or Rust)
- Release prep: clock-jump robustness checks; desktop README no longer says the Rust core is missing features
- Upgrade test: data from every release since v0.1.4 works on this server (Python and Rust)
- Docs for a public release: README, PRIVACY, SECURITY, CONTRIBUTING, third-party notices; About page in every app
- Releases: grouped release notes from commits, SHA256SUMS.txt on every release, updater never hops core flavour
- Repo hygiene: fictional names in test fixtures and examples; neutral username placeholder
- Sign-in notices: a newly joined device isn't told about sign-ins from before it joined (Python + Rust)
- Films in parts (CD1/CD2, Part1/Part2) are one title; converted streams last as long as the video (Python + Rust)

## [v0.2.4](https://github.com/ssjflame/Nimbus/releases/tag/v0.2.4) · 2026-12-02

**Full Changelog**: https://github.com/ssjflame/Nimbus/compare/v0.2.2...v0.2.4

## [v0.2.3](https://github.com/ssjflame/Nimbus/releases/tag/v0.2.3) · 2026-12-02

**Full Changelog**: https://github.com/ssjflame/Nimbus/compare/v0.2.2...v0.2.3

## [v0.2.2](https://github.com/ssjflame/Nimbus/releases/tag/v0.2.2) · 2026-12-01

**Full Changelog**: https://github.com/ssjflame/Nimbus/compare/v0.2.0...v0.2.2

## [v0.2.0](https://github.com/ssjflame/Nimbus/releases/tag/v0.2.0) · 2026-12-01

**Full Changelog**: https://github.com/ssjflame/Nimbus/compare/v0.1.5...v0.2.0

## [v0.1.5](https://github.com/ssjflame/Nimbus/releases/tag/v0.1.5) · 2026-12-01

**Full Changelog**: https://github.com/ssjflame/Nimbus/compare/v0.1.4...v0.1.5

## [v0.1.4](https://github.com/ssjflame/Nimbus/releases/tag/v0.1.4) · 2026-12-01

**Full Changelog**: https://github.com/ssjflame/Nimbus/compare/v0.1.3...v0.1.4

## [v0.1.3](https://github.com/ssjflame/Nimbus/releases/tag/v0.1.3) · 2026-12-01

* Fix Prowlarr title matching and let users choose indexers by @ssjflame in https://github.com/ssjflame/Nimbus/pull/2


**Full Changelog**: https://github.com/ssjflame/Nimbus/compare/v0.1.2...v0.1.3

## [v0.1.2](https://github.com/ssjflame/Nimbus/releases/tag/v0.1.2) · 2026-12-01

* Add Prowlarr search to movie and show details by @ssjflame in https://github.com/ssjflame/Nimbus/pull/1

## New Contributors
* @ssjflame made their first contribution in https://github.com/ssjflame/Nimbus/pull/1

**Full Changelog**: https://github.com/ssjflame/Nimbus/compare/v0.1.1...v0.1.2

## [v0.1.1](https://github.com/ssjflame/Nimbus/releases/tag/v0.1.1) · 2026-12-01

**Full Changelog**: https://github.com/ssjflame/Nimbus/compare/v0.1.0...v0.1.1

## [v0.1.0](https://github.com/ssjflame/Nimbus/releases/tag/v0.1.0) · 2026-11-30

**Full Changelog**: https://github.com/ssjflame/Nimbus/commits/v0.1.0
