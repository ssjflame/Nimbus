# What the Rust server can do

"Ported" means the Python server's HTTP tests for that area pass against the Rust binary in CI
(workflow "Build server-rs"). Anything else is listed as written-but-unverified or not started.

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
| Reachability | `/api/ping`, `/api/status` | ported (covered by the accounts tests; `/api/status` reports ffmpeg/fanart as off) |
| Profiles, state, ratings, lists | `/api/profiles`, `/api/state`, `/api/lists` | **ported** — `compat/state_diff.py` sends the same 84 requests (list actions incl. priority flags, ratings, progress, prefs, old-client patches, profile create/update/delete, bad input) to both servers; every answer and the saved state file match in CI |
| Web UI files | `/`, `/app.js`, … | written; checked for the page and one script |
| Library scan | `/api/library` | **ported** — full scanner: main library plus extra folders (`@id/…`, movies / shows / auto kinds), overlays, info.json, sidecar art and subtitles, twin copies, season packs, specials, anime numbering, loose episodes grouped into shows, merging. `cargo test` checks it against the Python scanner's answer for a 150-file tree (`compat/lib_golden.json`), and `compat/lib_diff.py` compares `/api/library` from both running servers in CI (39 titles, 0 differences). Not ported: the TMDB art fields the Python server layers on top (`cardImage`, `tags`, `ageRating`, …), tidy/review counts, background marker scans |
| Media | `/media/*` (Range), `/subs/*` | Range streaming with a token is checked by the accounts tests (buffered reads, not sendfile). `/subs/*` applies the saved frame-rate fix (unit-tested against subsync.scale_text) |
| Thumbnails, embedded subtitles | `/api/thumb`, `/api/subtrack`, `/api/subs/list` | written, sharing the Python caches (data/thumbs, data/subcache); no HTTP test yet, so not counted as ported |
| Gates only | `/api/library/sizes`, `/api/browse`, `GET /api/prowlarr/config` | who-may-call rules ported and tested; Prowlarr search itself is not |
| Two-factor sign-in, recovery codes, sign-in notices, where each device connects from | `/api/auth/2fa*`, `/api/auth/notices*`, `lastIp`/`via` on `/api/devices` | **ported** — `compat/sec_tests.py` 30/30 (the same test passes against the Python server); same `security.json`. "Where from" uses a built-in address check (this computer / LAN / Tailscale range / internet), not the Python server's remote.py rules |
| Remote access (HTTPS, fingerprint, port mapping, candidate urls) | `/api/remote/*` | not started |
| Sync | `/api/sync` | **ported** — `compat/sync_http.py` 15/15, and `compat/sync_diff.py` sends the same random mix of web writes and device pushes to the Python and the Rust server (5 seeds × 400 steps, about 1,150 comparisons each) with every answer, pull and state equal. The Python server's pure-function tests (`sync_unit.py`) can't run against a binary; the differential test stands in for them |
| TMDB catalogue: page rows, row paging, search, seasons, people, ratings + hover-card tags, card artwork, the details window (cast, crew, trailers, collection previous/next, age rating), the hero list, the filter bar (genres, franchises, sub-genres, UK age rating, years, runtime, language, score, status) | `/api/catalog/rows`, `/api/catalog/row`, `/api/catalog/search`, `/api/catalog/season`, `/api/catalog/person`, `/api/catalog/details`, `/api/catalog/hero`, `/api/catalog/filter`, `/api/catalog/franchise-match`, `/api/genres`, `/api/franchises`, `/api/franchises/search`, `/api/art`, `/api/catalog/art`, `/api/ratings`, `/api/perf` | **ported** — `compat/cat_diff.py` sends the same 68 requests to the Python and the Rust server against a fake TMDB and compares the settled answers key by key, artwork included (all equal in CI). Shares the Python server's TMDB disk cache, `meta.json`, `artchoice.json`, `hero_cache.json` and fanart cache. Not ported: image brightness measurement (`lum.json` is read, never written), artwork for library ids (`lib:…` in `/api/art`), fanart.tv is written but not exercised by the test. Dates use UTC where Python uses local time |
| Available + Recommended rows, recommendations, image proxy, library filter | `/api/catalog/available-rows`, `/api/recs*`, `/img`, `/api/library/filter` | not ported yet |
| Parental controls (age limits, block / allow lists, profile PINs, locked devices, server-side filtering of every answer, by-id 403s) | `/api/parental*`, `/api/profiles/lock`, `/api/profiles/unlock`, the filter on every JSON answer | **ported** — `compat/parental_http.py` 79/79 in CI (same test passes against the Python server); decide() matrix, PIN hashing (PBKDF2 vectors) and scrubbing are unit-tested. Not yet covered: the walk over catalogue endpoints from qa-parental (needs `/api/recs`, `/api/catalog/details`, hero); library certificates are read from meta.json only |
| Activity log | `/api/activity*`, DATA/activity.jsonl | **ported** — covered by `compat/parental_http.py` and `compat/req_test.py` |
| Title requests | `/api/requests*`, DATA/requests.json | **ported** — `compat/req_test.py` 58/58 in CI. Requests are not yet marked "available" when a scan finds the title (`titlerequests::on_scan` exists, the library scan does not call it yet) |
| Profile pictures | `/api/avatars`, `/api/avatars/u/*`, `/api/profiles/<id>/avatar`, `avatar` on profiles | **ported** — `compat/av_test.py` 47/47 in CI |
| Episode / release-name parser, missing-episode logic | `episodes.rs` (no endpoints of its own) | unit tests = the Python parser corpus, all pass in CI |
| Prowlarr search, grab, episode / complete finder | `/api/prowlarr/*`, `/api/shows/missing` | not ported yet (only the `GET /api/prowlarr/config` gate) |
| On-the-fly conversion (HLS: qualities, seek anywhere, quality switch, 5.1, burned-in text subtitles, HDR to SDR, limits, cleanup after a force-kill) | `/api/stream/start`, `/api/stream/stop`, `/api/stream/<id>/*`, `/api/stream/qualities`, `/api/stream/settings`, `/api/stream/status` | **ported** — the Python server's own tests against the Rust binary in CI: `compat/stream_test.py` 42/42 and `compat/stream_extra_test.py` 6/6 (HDR source, ffmpeg as a real HLS client incl. a seek). Ported from the first version of `transcode.py`: adaptive Auto, picture-subtitle burn-in changes and audio switching added to the Python server later are not ported; parental checks on streams are not wired |
| Black-bar scan for the native player | `GET /api/bars`, `POST /api/bars/playing` | **ported** — `compat/bars_test.py` 8/8 in CI (10-bit letterboxed and full-frame clips, waits while playing, same `bars.json`), plus the decision rules as unit tests |
| File details, the old browser conversion, shrinking, skip-intro markers, online subtitles and auto-sync | `/api/mediainfo`, `/api/play`, `/api/stream` (no slash), `/api/encode/*`, `/api/markers*`, `/api/subs/search`, `download`, `autosync`, `offset` | not started |
| Tidy/rename, review, folder settings, backups, bulk delete | | not started (extra folders are read from config, but can't be added or edited through the Rust server) |
| iroh (zero-setup remote connections) | `server.p2p` in `/api/auth/state`, `n=` in the pairing link, `/api/p2p/status`, `/api/p2p/settings`; client crate `p2p-client/` (Rust API, C API, JNI, `nimbus-p2p-proxy`) | **working, Rust only** (the Python server has no equivalent) — `compat/p2p_test.py` 17/17 in CI: a real server and client proxy on one runner through iroh's public relays; the tunnel is never treated as "this computer", needs the normal sign-in, and carries ranged video intact. Not yet tried between two different networks or on a phone. See `P2P.md` |
