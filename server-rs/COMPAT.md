# What the Rust server can do

"Ported" means the Python server's HTTP tests for that area pass against the Rust binary in CI
(workflow "Build server-rs"). Anything else is listed as written-but-unverified or not started.

## Streaming answers: `Resp::stream`

An answer whose size is not known up front (a conversion, a file relayed from another device) is a reader:

```rust
// src/http.rs
Resp::stream(reader, "video/mp4")                 // reader: Box<dyn std::io::Read + Send>; 200, chunked, no-store
    .with_header("X-Example", "1")                // more headers as usual; set `.status` for another code
```

The connection thread reads the reader in blocks and writes each as one HTTP chunk until it returns 0; a read error
or a client that went away ends the answer, and the reader is dropped (put clean-up - killing a child process,
closing an upstream connection - in its `Drop`). Nothing is buffered whole and no `Content-Length` is sent; for a
known length with ranges keep using `Resp::file`. The parental scrub only rewrites JSON answers, so a stream passes through as it is.
`src/legacystream.rs` (the old `/api/stream`) is the worked example.

## Parental filtering: nothing to do in your module

Every JSON answer passes through `parental::filter_resp` (called from `features::after` in `handle_sync`), which
removes any title-shaped object (`id` + `title`/`type`, or `tmdbId`) the request's account or profile may not see,
exactly as the Python server's `send_json` does. By-id endpoints (`/media/*`, `/subs/*`, `/api/thumb`, details,
seasons, `/api/shows/missing`, …) are refused with 403 before your module runs; the table is `gate_for` in
`parental.rs` — add a line there when you add an endpoint that takes a title id, file path or TMDB id.
If you build an answer that is not JSON, or need to decide before doing work, call it yourself:

```rust
let layers = crate::parental::layers_for(c.app, c.req, c.a);           // empty = unrestricted
let titles = crate::parental::filter_titles(c.app, &layers, titles);    // Vec<Value> -> Vec<Value>
if !crate::parental::check_title(c.app, &layers, &title) { /* 403 */ }  // one title-shaped object
if !crate::parental::ref_allowed(c.app, &layers, Some(id_or_path), kind, tmdb) { /* 403 */ }
let v = crate::parental::filter_json(c.app, &layers, v);                // any JSON value
```

Certificates come from `DATA/meta.json` (the cache both servers share). The catalogue module can register a live
lookup with `parental::set_meta_source` so titles with no cached certificate are fetched instead of staying hidden
for restricted profiles. `crate::parental::note(..)` / `crate::activity::log(..)` write the activity log.

| Area | Endpoints | Status |
|---|---|---|
| Accounts, roles, devices, invites, pairing (6-digit + QR) | `/api/auth/*`, `/api/users*`, `/api/devices*`, `/api/pair/*`, the sign-in gate | **ported** — `compat/acct_tests.py` 194/194 in CI, including OpenCV reading the QR code back |
| Reachability | `/api/ping`, `/api/status` | ported (covered by the accounts tests; `/api/status` reports whether ffmpeg was found; fanart is always reported off) |
| Profiles, state, ratings, lists | `/api/profiles`, `/api/state`, `/api/lists` | **ported** — `compat/state_diff.py` sends the same 84 requests (list actions incl. priority flags, ratings, progress, prefs, old-client patches, profile create/update/delete, bad input) to both servers; every answer and the saved state file match in CI |
| Web UI files | `/`, `/app.js`, … | written; checked for the page and one script |
| Library scan | `/api/library` | **ported** — full scanner: main library plus extra folders (`@id/…`, movies / shows / auto kinds), overlays, info.json, sidecar art and subtitles, twin copies, season packs, specials, anime numbering, loose episodes grouped into shows, merging. `cargo test` checks it against the Python scanner's answer for a 150-file tree (`compat/lib_golden.json`), and `compat/lib_diff.py` compares `/api/library` from both running servers in CI (39 titles, 0 differences). On top of the scan `/api/library` now adds what the Python server's `library_meta` adds from the meta cache (`ageRating`, `descriptors`, `tags` / `tagsPending`, runtime, season and episode counts; `src/libmeta.rs`, compared by `lib_diff.py`), plus `canAdmin` / `canDelete`, and queues missing meta. **Still missing — for rust-catalog:** the art layer (`library_art`: `cardImage`, `heroImage`, `backdrops`, `tmdbLogo`, `artCached`, `artPending` …). `catalog/art.rs` has `cached_art` / `art_entry` / `card_fields`, but `card_fields` has no `local` title argument yet; once it does, add the fields in `libmeta::layer`. Also not ported: `hd` (ffprobe cache), background marker scans (tidy/review counts: `src/tidy.rs`) |
| Media | `/media/*` (Range), `/subs/*` | **ported** — `compat/media_diff.py`: whole file, HEAD and 16 kinds of Range answered byte-for-byte and header-for-header like the Python server, a 48 MB file intact, 24 seeks at once checked against the bytes on disk, a client hanging up mid-file, path escapes; `/subs/*` srt→vtt and the saved frame-rate fix. Streaming is chunked async reads (hyper can't `sendfile`); the test prints MB/s for both servers |
| Thumbnails, embedded subtitles | `/api/thumb`, `/api/subtrack`, `/api/subs/list` | **ported** — sharing the Python caches (data/thumbs, data/subcache); `compat/media_diff.py` sends the same requests to both servers (embedded track to WebVTT incl. the saved frame-rate fix, missing track / video, thumbnails at every width rule) |
| Gates only | `/api/library/sizes`, `/api/browse`, `GET /api/prowlarr/config` | who-may-call rules ported and tested; Prowlarr search itself is not |
| Two-factor sign-in, recovery codes, sign-in notices, where each device connects from | `/api/auth/2fa*`, `/api/auth/notices*`, `lastIp`/`via` on `/api/devices` | **ported** — `compat/sec_tests.py` 30/30 (the same test passes against the Python server); same `security.json`. "Where from" now follows remote.rs's address rules (the same ones as the Python server's remote.py) |
| Remote access: modes, HTTPS listener and certificate, who may come in from where, addresses to try | `/api/remote/status`, `/api/remote/settings`, `/api/remote/cert`, `/api/remote/publicip`, `/api/remote/test`, `server.fingerprint` and `server.urls` in `/api/auth/state`, the addresses in the pairing link | **ported** — `compat/remote_tests.py` in CI (the same file passes against the Python server, 63 checks there). Same config keys and the same `DATA/tls/cert.pem` + `key.pem`, so the fingerprint devices pinned survives switching servers. Differences: the certificate is made with the `openssl` command like Python, or by the server itself when there is no openssl; extra listeners pipe into an internal loopback listener, so only the first request's headers get the 20 s deadline (later ones fall under the 300 s no-traffic limit); when the main listener is on every interface (`--lan`) it has no header deadline; local-network announcing (`dns-sd` / `avahi-publish`) is written but not tested; Tailscale mode is written but not tested (no tailnet in CI) |
| Automatic port forwarding (NAT-PMP, PCP, UPnP), CGNAT / double-NAT detection | `/api/remote/automap`, the `auto` block in `/api/remote/status` | **ported** — `compat/portmap_tests.py` in CI against fake routers on loopback (25 checks against the Python server): each protocol, a permanent-only UPnP router, refusal, nothing answering, renewing with a new outside port, removal on mode change. Never tried against a real router. UPnP replies are read with a small tag scanner, not a full XML parser |
| Sync | `/api/sync` | **ported** — `compat/sync_http.py` 15/15, and `compat/sync_diff.py` sends the same random mix of web writes and device pushes to the Python and the Rust server (5 seeds × 400 steps, about 1,150 comparisons each) with every answer, pull and state equal. The Python server's pure-function tests (`sync_unit.py`) can't run against a binary; the differential test stands in for them |
| TMDB catalogue: page rows, row paging, search, seasons, people, ratings + hover-card tags, card artwork, the details window (cast, crew, trailers, collection previous/next, age rating), the hero list, the filter bar (genres, franchises, sub-genres, UK age rating, years, runtime, language, score, status) | `/api/catalog/rows`, `/api/catalog/row`, `/api/catalog/search`, `/api/catalog/season`, `/api/catalog/person`, `/api/catalog/details`, `/api/catalog/hero`, `/api/catalog/filter`, `/api/catalog/franchise-match`, `/api/genres`, `/api/franchises`, `/api/franchises/search`, `/api/art`, `/api/art/candidates`, `/api/art/pin`, `/api/catalog/art`, `/api/ratings`, `/api/perf` | **ported** — `compat/cat_diff.py` sends the same requests to the Python and the Rust server against a fake TMDB and compares the settled answers key by key, artwork included (all equal in CI). Shares the Python server's TMDB disk cache, `meta.json`, `artchoice.json`, `hero_cache.json` and fanart cache. Library ids (`lib:…` in `/api/art`) get the title's own pictures as the fallback, and opening the library fetches its titles' card art in the background (both in the test). The host's artwork picker (`/api/art/candidates`, `POST /api/art/pin`) is ported and in the test (candidates, pin, bad URLs refused, reset). The TMDB disk cache is pruned like Python's (4 months / `tmdb_cache_mb`, unit-tested). Not ported: image brightness measurement (`lum.json` is read, never written; it needs a JPEG decoder the Rust server doesn't have), the hourly background warm-up of rows and details, fanart.tv is written but not exercised by the test. Unexpected errors answer 500 with the Python server's wording and `details`, without its `ref` code. Dates use UTC where Python uses local time |
| Recommendations (taste profile from ratings, lists incl. priority weights, finished watches; per-row picks with wild cards, rotation and the two-rows-per-title rule; settings; "not interested" feedback), Available / Available + Recommended rows, the picture proxy with its disk cache | `/api/recs`, `/api/recs/profile`, `/api/recs/rate`, `/api/recs/settings`, `/api/recs/feedback`, `/api/catalog/available-rows`, `/img` | **ported** — part of `compat/cat_diff.py` (144 requests in all, equal in CI): rows for a profile with no signals, after ratings, after a settings change, feedback and a reset; `/img` is compared byte for byte incl. `If-None-Match`. Same `data/recs/<profile>.json` and `data/imgcache` as the Python server. The test library has nine linked titles, so the rows' own titles, the library seeds of the taste profile and "already in the library" are compared too. Differences: a changed profile is rebuilt before answering (Python answers once more from the old one), two requests for the same new picture each fetch it, a deleted profile's `data/recs` file is left behind |
| Library filter bar | `/api/library/filter` | **ported** — 15 requests in `compat/cat_diff.py` against a nine-title library linked to the fake TMDB (genres, years, age rating, runtime, language, country, score, status, sub-genres), equal in CI. The fake TMDB's details carry no language / country / status, so those branches are only compared on "nothing matches" |
| Parental controls (age limits, block / allow lists, profile PINs, locked devices, server-side filtering of every answer, by-id 403s) | `/api/parental*`, `/api/profiles/lock`, `/api/profiles/unlock`, the filter on every JSON answer | **ported** — `compat/parental_http.py` 79/79 in CI (same test passes against the Python server); decide() matrix, PIN hashing (PBKDF2 vectors) and scrubbing are unit-tested. `compat/parental_walk.py` 14/14 walks the 14 title-returning endpoints the Rust server has (library, catalogue rows / hero / search / filter / person, franchises) as a restricted profile and finds nothing over the limit; it picks up `/api/recs`, `available-rows` and `/api/library/filter` by itself once they exist. Library certificates are read from meta.json only |
| Activity log | `/api/activity*`, DATA/activity.jsonl | **ported** — covered by `compat/parental_http.py` and `compat/req_test.py` |
| Title requests | `/api/requests*`, DATA/requests.json | **ported** — `compat/req_test.py` 58/58 in CI. |
| Profile pictures | `/api/avatars`, `/api/avatars/u/*`, `/api/profiles/<id>/avatar`, `avatar` on profiles | **ported** — `compat/av_test.py` 47/47 in CI |
| Episode / release-name parser, missing-episode logic | `episodes.rs` (no endpoints of its own) | unit tests = the Python parser corpus, all pass in CI |
| Prowlarr: connection, indexers, search, grab (.torrent to the default torrent app), episode / pack / complete finder; missing-episode banner | `/api/prowlarr/*`, `/api/shows/missing` | **ported** — `compat/prow_test.py` 89/89 in CI (the Python server's episode-finder, grab and VPN tests; same file passes against the Python server). A title id that a tidy has since moved is not followed (no rename log reader yet) |
| VPN guard for downloads (detect, switch on, require / ask / off, qBittorrent binding) | `/api/vpn/*` | **ported** — in `compat/prow_test.py` (fake `scutil` / `route` / `open` on PATH). The qBittorrent bind call itself is only tested for its error paths |
| On-the-fly conversion (HLS: qualities, seek anywhere, quality switch, 5.1, burned-in text subtitles, HDR to SDR, limits, cleanup after a force-kill) | `/api/stream/start`, `/api/stream/stop`, `/api/stream/<id>/*`, `/api/stream/qualities`, `/api/stream/settings`, `/api/stream/status` | **ported** — the Python server's own tests against the Rust binary in CI: `compat/stream_test.py` 42/42 and `compat/stream_extra_test.py` 6/6 (HDR source, ffmpeg as a real HLS client incl. a seek). Adaptive Auto ladder, picture-subtitle burn-in and sound-track choice are ported too (`compat/adapt_test.py`; known issue in BOTH servers with CI's static ffmpeg: one rung can start one AAC frame (21 ms) later than another, so the alignment checks allow 30 ms); parental checks are wired on qualities, start and every playlist and segment (same rule as playing the file; no test of their own yet) |
| Black-bar scan for the native player | `GET /api/bars`, `POST /api/bars/playing` | **ported** — `compat/bars_test.py` 8/8 in CI (10-bit letterboxed and full-frame clips, waits while playing, same `bars.json`), plus the decision rules as unit tests. Scans now wait while a conversion (old stream or HLS session) is running |
| How a file will play; what is in a file | `/api/play`, `/api/mediainfo` | **ported** — `compat/play_diff.py` sends 59 requests (four test files: plain MP4, 10-bit HDR HEVC with 5.1 and a forced subtitle, two audio languages with saved subtitle timing fixes, VP9/Opus WebM; Safari and Chrome abilities, audio choice, language preference, forced conversion, visitors, bad input) to both servers and compares every answer |
| The old browser conversion (one ffmpeg piped to the client as fragmented MP4) | `GET /api/stream` (no slash) | **ported** — `compat/play_diff.py` (suite `play`) plays the same six requests on both servers and compares headers, tracks and length with ffprobe, plus eight refusals byte for byte; hanging up stops ffmpeg, a fifth viewer stops the oldest. Built on the new streaming response body (`Body::Stream` in http.rs: chunked, read only as fast as the client takes it, source dropped on hang-up), which linked-device proxying can reuse |
| Subtitle timing fixes and removal | `GET /api/subs/syncstatus`, `POST /api/subs/offset`, `POST /api/subs/delete` | **ported** — `compat/subs_diff.py` (suite `subs`): the same 29 requests to both servers, answers and saved `sub_offsets.json` / `sub_scales.json` compared. `syncstatus` always says `idle` (auto-sync itself is not ported). Who may delete is left to the role matrix |
| Skip-intro markers, online subtitles and auto-sync | `/api/markers*`, `/api/subs/search`, `download`, `auto`, `autosync`, `POST /api/subs/config` | **ported** — `compat/markers_diff.py` (suite `markers`: lookups, manual intro / credits corrections, prefetch) and `compat/subs_online_diff.py` (suite `subs`). Before accounts, Rust treats a loopback request carrying X-Forwarded-For as remote (Python still counts it as this computer) |
| Shrinking files | `/api/encode/*` | not started — who may call them follows the `convert` grant (unported.rs, suite `roles`) |
| Profiles on devices, hand-off codes, roaming profiles | `/api/handoff/*`, `/api/profiles/export`, `import`, `find`, `/api/sync?portable=1` | written (`src/handoff.rs`, same DATA/handoff.json; device limits keep their list there too). Suite `pins` exercises `/api/handoff/devices/*`; the code flow and export/import have no differential test yet |
| Backups: export (keys redacted unless asked), the backups kept on this computer, import (raw zip or upload, safety backup first), weekly automatic backup | `/api/backup`, `/api/backups`, `/api/backup/import` | **ported** — `compat/backup_test.py` 27/27 in CI (same file passes against the Python server); zips are interchangeable between the two servers. File names use UTC dates (Python uses local time) |
| Bulk delete: dry-run plan, type-to-confirm, Trash for local folders / permanent for remote ones, links never followed, empty folders pruned | `/api/library/delete`, `/api/library/sizes` | **ported** (rust-features, `src/libdelete.rs`) — `compat/libdelete_test.py` 39/39 in CI (the Python server's own test, same file passes against it). On macOS the Finder trash call (osascript) is used as in Python but is not covered by CI (Linux) |
| Who may call what, for every route (owner, co-owner, admin, member, switched permissions, signed-out, this computer) | every route in the Python server's role matrix (`server/API_NOTES.md`) | **ported** - `compat/roles_matrix.py` (the Python server's own role matrix; `compat/suites/roles.sh`) 1442/1442 against the Rust binary, 1926/1926 against the Python server. Routes with no Rust port yet still refuse the right people (`src/unported.rs`, always the last line in `routes::dispatch`), then answer `404 {"unported": true}`; the test lists them (73 after backups landed; the test prints the current list). Skipped for the Rust port and said so in the output: callers from the internet (needs `remote.rs`), the open `/api/link/info`, and three `/api/vpn/*` POSTs the Rust port keeps to this computer |
| Settings kept in config.json (rust-admin) | `POST /api/config` (TMDB key, tried straight away), `POST /api/tidy/config`, `POST /api/reveal`, `GET /api/folders`, `GET /api/subs/config`, `GET /api/fanart/config`, `GET /api/media-info` | written (`src/admin.rs`), with the Python server's order of refusals; the answers' shapes are unit-tested and the role matrix calls every one, but there is no answer-by-answer comparison with the Python server yet, so not counted as ported. Known differences: `/api/folders` reports `count: 0` and no scan errors; saving a TMDB key does not clear the genre cache; a missing file in `/api/reveal` says "outside your library folders" |
| Auto-match & tidy: preview, automatic tidy (films into `Title (Year)/`, loose episodes into `Show/Season N/Show - S01E02 - Name`), subtitles and art moved along, info.json linked, review queue (grouped questions), apply / keep as is / skip, match memory, undo (rename log), read-only folders matched through the overlay only, folder tidy jobs on add / rescan, background auto-tidy on `/api/library`, `reviewCount` / `reviewFiles` | `POST /api/tidy`, `/api/tidy/apply`, `/api/tidy/undo`, `GET /api/tidy/status` | **ported** (`src/tidy.rs`) — `compat/tidy_test.py` (suite `tidy`) 37/37 against the Rust binary in CI and against the Python server, with the fake TMDB. The workers analyse in parallel like Python's pool, so preview / review order can differ (Python's is not fixed either). Not compared: what the background auto-tidy picks up on a real library, folder-tidy job ids |
| Linked devices: codes and the SPAKE2 handshake, merged library (sources / versions / servers chips), `/linked/` streaming proxy, direct-play tickets, signed peer requests and what a peer may ask for, nearby servers + approve, offline / back, unlink, sharing grants, re-keying, hidden titles, accounts | `/api/link/*`, `/linked/*` | **ported** (`src/linked.rs`) — suite `linked`: the Python server's qa-linked tests (`compat/linked/link_test.py` 111, `link_test2.py` 53, `link_test3.py` 40, `acct_test.py` 13) with three Rust servers, and `link_test` / `link_test3` / `acct_test` again with Rust and Python servers mixed both ways; all pass in CI |
| Still to do in this area | `POST /api/folders` is checked by suite `folders` (`compat/folders_test.py` 17/17 on both servers: add, refusals, update, rescan, remove, folder tidy job); `POST /api/subs/config`, `POST /api/fanart/config` (written in `src/admin.rs`, no answer-by-answer comparison yet); `/api/titles*`, `/api/tmdb`, `/api/episodes*`, `/api/upload`, `/api/autothumb` (written in `src/titles.rs`); `/api/art/pin`, `/api/art/candidates` | see the rows above |
| iroh (zero-setup remote connections) | `server.p2p` in `/api/auth/state`, `n=` in the pairing link, `/api/p2p/status`, `/api/p2p/settings`; client crate `p2p-client/` (Rust API, C API, JNI, `nimbus-p2p-proxy`) | **working, Rust only** (the Python server has no equivalent) — `compat/p2p_test.py` 17/17 in CI: a real server and client proxy on one runner through iroh's public relays; the tunnel is never treated as "this computer", needs the normal sign-in, and carries ranged video intact. Not yet tried between two different networks or on a phone. See `P2P.md` |

## Working in server-rs (every agent)

- **Endpoints** go in your own module as `pub fn endpoints(c: &crate::routes::Ctx) -> Option<Resp>` plus ONE line in
  `routes::dispatch` (`src/routes.rs` explains the rules). Don't add `if path == …` blocks to `main.rs`.
- **Tests** are suites: one file `compat/suites/<name>.sh` (see `compat/run_suite.sh`). CI runs each suite as its own
  job, discovered automatically, so nobody needs to edit the workflow. Prefer differential tests (the same requests
  to the Python and the Rust server) like `lib_diff.py`, `state_diff.py`, `media_diff.py`.
- **This file**: the table above is prose kept by hand; the table below is generated. After adding endpoints run
  `make parity` (in `server-rs/`) and commit COMPAT.md. A route only counts as verified when it is listed in
  `compat/parity_verified.txt` with the suite that proves it.
- **Before every push**: `git fetch && git rebase origin/main`, then `git diff --stat origin/main...HEAD` must show
  only `server-rs/` and its workflow.
- `Cargo.lock` is committed. The Mac build loop and CI may update it; commit the updated file when you add a crate.

## Route by route

<!-- parity:start (generated by compat/parity.py --write; don't edit by hand) -->
**Parity: 183 of 183 Python routes written in Rust (100%), 170 verified by a CI suite (92%).**

| Owner | Routes | Written | Verified |
|---|---|---|---|
| core | 3 | 3 | 3 |
| core (accounts) | 17 | 17 | 17 |
| rust-catalog | 24 | 24 | 19 |
| rust-features | 34 | 34 | 34 |
| rust-integrate | 3 | 3 | 3 |
| rust-lib | 9 | 9 | 8 |
| rust-media | 33 | 33 | 31 |
| rust-media5 | 12 | 12 | 12 |
| rust-net | 13 | 13 | 13 |
| rust-net2 | 7 | 7 | 7 |
| unassigned | 27 | 27 | 22 |
| unassigned (Python feature still landing) | 1 | 1 | 1 |

<details><summary>Every route</summary>

| Route | Python file | Owner | Rust | Verified by |
|---|---|---|---|---|
| `/api/activity` | parental.py | rust-features | written | features |
| `/api/activity/` | parental.py | rust-features | written | features |
| `/api/activity/log` | guard.py, parental.py | rust-features | written | features |
| `/api/art` | server.py | rust-catalog | written | catalog |
| `/api/art/candidates` | server.py | rust-catalog | written | catalog |
| `/api/art/pin` | server.py | rust-catalog | written | catalog |
| `/api/auth/` | accounts.py, limits.py | core (accounts) | written | accounts |
| `/api/auth/2fa` | security.py | rust-net | written | sec |
| `/api/auth/2fa/` | security.py | rust-net | written | sec |
| `/api/auth/2fa/begin` | security.py | rust-net | written | sec |
| `/api/auth/2fa/disable` | security.py | rust-net | written | sec |
| `/api/auth/2fa/enable` | security.py | rust-net | written | sec |
| `/api/auth/2fa/policy` | security.py | rust-net | written | sec |
| `/api/auth/2fa/recovery` | security.py | rust-net | written | sec |
| `/api/auth/account` | accounts.py | core (accounts) | written | accounts |
| `/api/auth/invite/accept` | accounts.py | core (accounts) | written | accounts |
| `/api/auth/login` | accounts.py | core (accounts) | written | accounts |
| `/api/auth/logout` | accounts.py | core (accounts) | written | accounts |
| `/api/auth/notices` | security.py | rust-net | written | sec |
| `/api/auth/notices/` | security.py | rust-net | written | sec |
| `/api/auth/notices/seen` | security.py | rust-net | written | sec |
| `/api/auth/password` | accounts.py | core (accounts) | written | accounts |
| `/api/auth/settings` | accounts.py | core (accounts) | written | accounts |
| `/api/auth/setup` | accounts.py | core (accounts) | written | accounts |
| `/api/auth/state` | accounts.py | core (accounts) | written | accounts |
| `/api/autothumb` | server.py | rust-media | written | — |
| `/api/avatars` | limits.py, server.py | rust-features | written | features |
| `/api/avatars/` | limits.py | rust-features | written | features |
| `/api/avatars/u/` | server.py | rust-features | written | features |
| `/api/awake` | server.py | unassigned | written | awake |
| `/api/awake/release` | server.py | unassigned | written | awake |
| `/api/awake/settings` | server.py | unassigned | written | awake |
| `/api/backup` | server.py | rust-features | written | features |
| `/api/backup/import` | server.py | rust-features | written | features |
| `/api/backups` | server.py | rust-features | written | features |
| `/api/bars` | server.py | rust-media | written | bars |
| `/api/bars/playing` | server.py | rust-media | written | bars |
| `/api/browse` | server.py | core | written | accounts |
| `/api/catalog/` | server.py | rust-catalog | written | catalog |
| `/api/catalog/art` | server.py | rust-catalog | written | catalog |
| `/api/catalog/details` | server.py | rust-catalog | written | catalog |
| `/api/catalog/person` | server.py | rust-catalog | written | catalog |
| `/api/config` | server.py | unassigned | written | misc |
| `/api/devices` | accounts.py | core (accounts) | written | accounts |
| `/api/devices/` | accounts.py | core (accounts) | written | accounts |
| `/api/encode/` | server.py | rust-media | written | encode (caps, defaults, tracks, estimate, queue, control, log; tidy + 720p jobs finished on both) |
| `/api/encode/caps` | server.py | rust-media | written | encode (caps, defaults, tracks, estimate, queue, control, log; tidy + 720p jobs finished on both) |
| `/api/encode/control` | server.py | rust-media | written | encode (caps, defaults, tracks, estimate, queue, control, log; tidy + 720p jobs finished on both) |
| `/api/encode/defaults` | server.py | rust-media | written | encode (caps, defaults, tracks, estimate, queue, control, log; tidy + 720p jobs finished on both) |
| `/api/encode/estimate` | server.py | rust-media | written | encode (caps, defaults, tracks, estimate, queue, control, log; tidy + 720p jobs finished on both) |
| `/api/encode/log` | server.py | rust-media | written | encode (caps, defaults, tracks, estimate, queue, control, log; tidy + 720p jobs finished on both) |
| `/api/encode/queue` | server.py | rust-media | written | encode (caps, defaults, tracks, estimate, queue, control, log; tidy + 720p jobs finished on both) |
| `/api/encode/tracks` | server.py | rust-media | written | encode (caps, defaults, tracks, estimate, queue, control, log; tidy + 720p jobs finished on both) |
| `/api/episodes` | server.py | rust-catalog | written | — |
| `/api/episodes/tmdb` | server.py | rust-catalog | written | — |
| `/api/epthumb` | server.py | rust-media | written | misc |
| `/api/fanart/config` | server.py | rust-catalog | written | misc |
| `/api/folders` | server.py | unassigned | written | folders |
| `/api/franchises` | server.py | rust-catalog | written | catalog |
| `/api/franchises/search` | server.py | rust-catalog | written | catalog |
| `/api/genres` | server.py | rust-catalog | written | catalog |
| `/api/handoff/` | handoff.py | rust-media5 | written | handoff |
| `/api/handoff/approve` | handoff.py | rust-media5 | written | handoff |
| `/api/handoff/deny` | handoff.py | rust-media5 | written | handoff |
| `/api/handoff/devices` | handoff.py | rust-media5 | written | handoff |
| `/api/handoff/devices/` | handoff.py | rust-media5 | written | handoff |
| `/api/handoff/me` | handoff.py | rust-media5 | written | handoff |
| `/api/handoff/pending` | handoff.py | rust-media5 | written | handoff |
| `/api/handoff/request` | handoff.py | rust-media5 | written | handoff |
| `/api/handoff/settings` | handoff.py | rust-media5 | written | handoff |
| `/api/library` | limits.py, server.py | rust-lib | written | library |
| `/api/library/delete` | server.py | rust-features | written | features |
| `/api/library/filter` | server.py | rust-lib | written | catalog |
| `/api/library/sizes` | server.py | rust-lib | written | features |
| `/api/limits` | limits.py | unassigned | written | pins |
| `/api/limits/` | limits.py | unassigned | written | pins |
| `/api/limits/close` | limits.py | unassigned | written | pins |
| `/api/limits/device` | limits.py | unassigned | written | pins |
| `/api/limits/devices` | limits.py | unassigned | written | pins |
| `/api/limits/open` | limits.py | unassigned | written | pins |
| `/api/limits/pin` | limits.py | unassigned | written | pins |
| `/api/limits/pin/reset` | limits.py | unassigned | written | pins |
| `/api/limits/settings` | limits.py | unassigned | written | pins |
| `/api/limits/state` | limits.py | unassigned | written | pins |
| `/api/limits/trust` | limits.py | unassigned | written | pins |
| `/api/link/treq` | titlerequests.py | unassigned | written | linked |
| `/api/lists` | server.py | rust-lib | written | state |
| `/api/markers` | server.py | rust-media | written | markers |
| `/api/markers/prefetch` | server.py | rust-media | written | markers |
| `/api/markers/status` | server.py | rust-media | written | markers |
| `/api/media-info` | server.py | rust-media | written | — |
| `/api/mediainfo` | server.py | rust-media | written | play |
| `/api/p2p/settings` | server.py | rust-net | written | p2p |
| `/api/p2p/status` | server.py | rust-net | written | p2p |
| `/api/pair/` | accounts.py, limits.py | core (accounts) | written | accounts |
| `/api/pair/claim` | accounts.py | core (accounts) | written | accounts |
| `/api/pair/qr.svg` | accounts.py | core (accounts) | written | accounts |
| `/api/pair/start` | accounts.py | core (accounts) | written | accounts |
| `/api/parental` | parental.py | rust-features | written | features |
| `/api/parental/` | limits.py, parental.py | rust-features | written | features |
| `/api/parental/enter` | parental.py | rust-features | written | features |
| `/api/parental/leave` | parental.py | rust-features | written | features |
| `/api/parental/me` | parental.py | rust-features | written | features |
| `/api/parental/profile` | parental.py | rust-features | written | features |
| `/api/parental/user` | parental.py | rust-features | written | features |
| `/api/perf` | server.py | rust-catalog | written | misc |
| `/api/ping` | limits.py, server.py | core | written | accounts |
| `/api/play` | server.py | rust-media | written | play |
| `/api/presence` | server.py | unassigned | written | awake |
| `/api/profiles` | limits.py, server.py | rust-lib | written | state |
| `/api/profiles/` | limits.py | rust-lib | written | — |
| `/api/profiles/export` | handoff.py | rust-media5 | written | handoff |
| `/api/profiles/find` | handoff.py | rust-media5 | written | handoff |
| `/api/profiles/import` | handoff.py | rust-media5 | written | handoff (incl. the other server's bundle) |
| `/api/prowlarr/complete` | server.py | rust-features | written | features |
| `/api/prowlarr/config` | server.py | rust-features | written | features |
| `/api/prowlarr/episode` | server.py | rust-features | written | features |
| `/api/prowlarr/grab` | server.py | rust-features | written | features |
| `/api/prowlarr/indexers` | server.py | rust-features | written | features |
| `/api/prowlarr/search` | server.py | rust-features | written | features |
| `/api/ratings` | server.py | rust-catalog | written | catalog |
| `/api/recs` | server.py | rust-catalog | written | catalog |
| `/api/recs/feedback` | server.py | rust-catalog | written | catalog |
| `/api/recs/profile` | server.py | rust-catalog | written | catalog |
| `/api/recs/rate` | server.py | rust-catalog | written | catalog |
| `/api/recs/settings` | server.py | rust-catalog | written | catalog |
| `/api/remote/` | server.py | rust-net2 | written | remote |
| `/api/remote/automap` | server.py | rust-net2 | written | portmap |
| `/api/remote/cert` | server.py | rust-net2 | written | remote |
| `/api/remote/publicip` | server.py | rust-net2 | written | remote |
| `/api/remote/settings` | server.py | rust-net2 | written | remote |
| `/api/remote/status` | server.py | rust-net2 | written | remote |
| `/api/remote/test` | server.py | rust-net2 | written | remote |
| `/api/requests` | titlerequests.py | rust-features | written | features |
| `/api/requests/` | titlerequests.py | rust-features | written | features |
| `/api/reveal` | server.py | unassigned | written | — |
| `/api/selfcheck` | server.py | unassigned | written | — |
| `/api/shows/missing` | server.py | rust-features | written | features |
| `/api/state` | server.py | rust-lib | written | state |
| `/api/status` | limits.py, server.py | core | written | accounts |
| `/api/stream` | server.py | rust-media | written | stream |
| `/api/stream/` | server.py | rust-media | written | stream |
| `/api/stream/qualities` | server.py | rust-media | written | stream |
| `/api/stream/settings` | server.py | rust-media | written | stream |
| `/api/stream/start` | server.py | rust-media | written | stream |
| `/api/stream/status` | server.py | rust-media | written | stream |
| `/api/stream/stop` | server.py | rust-media | written | stream |
| `/api/subs/auto` | server.py | rust-media | written | subs |
| `/api/subs/autosync` | server.py | rust-media | written | subs |
| `/api/subs/config` | server.py | rust-media | written | subs |
| `/api/subs/delete` | server.py | rust-media | written | subs |
| `/api/subs/download` | server.py | rust-media | written | subs |
| `/api/subs/list` | server.py | rust-integrate | written | media |
| `/api/subs/offset` | server.py | rust-media | written | subs |
| `/api/subs/search` | server.py | rust-media | written | subs |
| `/api/subs/syncstatus` | server.py | rust-media | written | subs |
| `/api/subtrack` | server.py | rust-integrate | written | media |
| `/api/sync` | server.py | rust-net | written | sync |
| `/api/thumb` | server.py | rust-integrate | written | media |
| `/api/tidy` | server.py | unassigned | written | tidy |
| `/api/tidy/apply` | server.py | unassigned | written | tidy |
| `/api/tidy/config` | server.py | unassigned | written | — |
| `/api/tidy/search` | server.py | unassigned | written | — |
| `/api/tidy/status` | server.py | unassigned | written | tidy |
| `/api/tidy/undo` | server.py | unassigned | written | tidy |
| `/api/titles` | server.py | rust-catalog | written | — |
| `/api/titles/update` | server.py | rust-catalog | written | — |
| `/api/tmdb` | server.py | rust-catalog | written | — |
| `/api/upload` | server.py | unassigned | written | — |
| `/api/users` | accounts.py | core (accounts) | written | accounts |
| `/api/users/` | accounts.py | core (accounts) | written | accounts |
| `/api/vpn/` | server.py | rust-features | written | features |
| `/api/vpn/connect` | server.py | rust-features | written | features |
| `/api/vpn/ensure` | server.py | rust-features | written | features |
| `/api/vpn/open` | server.py | rust-features | written | features |
| `/api/vpn/qbt` | server.py | rust-features | written | features |
| `/api/vpn/qbt/bind` | server.py | rust-features | written | features |
| `/api/vpn/settings` | server.py | rust-features | written | features |
| `/api/vpn/status` | server.py | rust-features | written | features |
| `/img/` | server.py | rust-catalog | written | img |
| `/linked/` | limits.py, linked.py | unassigned (Python feature still landing) | written | linked |
| `/media/` | limits.py, server.py | rust-lib | written | accounts (ranged streaming with a token) + media |
| `/subs/` | limits.py, server.py | rust-lib | written | media |

Rust only (no Python equivalent): `/api/catalog`, `/api/catalog/available-rows`, `/api/prowlarr/`, `/api/stream/{}/master.m3u8`, `/api/stream/{}/v-{}.m3u8`, `/media/{}`, `/subs/{}{}`

</details>
<!-- parity:end -->
## Notes from the Python side (macpy, 1 Dec)
- **Password records: support `pbkdf2-sha256` as well as `scrypt`.** On Macs the Python server writes
  `{"alg":"pbkdf2-sha256","iter":600000,"salt":hex,"hash":hex}` (PBKDF2-HMAC-SHA256, 32-byte key) because the system
  Python has no scrypt. server-rs must verify both formats or Mac users can't sign in after switching. Not ported yet.
- **`/api/status` must include `build`** (any non-empty string identifying the binary). The web UI treats a server
  without it as an old server mid-update and covers the page with "Nimbus is restarting its server…". Not ported yet.
- New Python endpoint `GET /api/selfcheck` (this computer only). Not ported.

## To follow: three roles + granular permissions (Python server, accounts.py `rolesV: 2`)
The Python server now has owner / admin / member ("coowner" is accepted as the old name of admin) and per-person, per-device grants
(`download`, `upload`, `editLibrary`, `approveRequests`, `convert`); see `server/API_NOTES.md` "Who may call what" and the contract in
`compat/acct_tests.py`. `accounts.rs` still implements the four-role model: it must read `rolesV: 2` files (roles + `grants`) before it is
pointed at a data folder the Python server has migrated. Until then run the accounts suite against the Python server only for the new cases.
