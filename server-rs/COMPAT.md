# What the Rust server can do

"Ported" means the Python server's HTTP tests for that area pass against the Rust binary in CI
(workflow "Build server-rs"). Anything else is listed as written-but-unverified or not started.

| Area | Endpoints | Status |
|---|---|---|
| Accounts, roles, devices, invites, pairing (6-digit + QR) | `/api/auth/*`, `/api/users*`, `/api/devices*`, `/api/pair/*`, the sign-in gate | **ported** — `compat/acct_tests.py` 194/194 in CI, including OpenCV reading the QR code back |
| Reachability | `/api/ping`, `/api/status` | ported (covered by the accounts tests; `/api/status` reports ffmpeg/fanart as off) |
| Profiles, state, lists | `/api/profiles`, `/api/state`, `/api/lists` | written; only what the accounts tests touch is checked (create/delete profiles, save/read state, list create refused for other people's profiles) |
| Web UI files | `/`, `/app.js`, … | written; checked for the page and one script |
| Library | `/api/library`, `/media/*` (Range), `/subs/*` | simplified scanner (main folder only). Range streaming with a token is checked by the accounts tests; titles are not yet compared with the Python scanner's output |
| Gates only | `/api/library/sizes`, `/api/browse`, `GET /api/prowlarr/config` | who-may-call rules ported and tested; Prowlarr search itself is not |
| Two-factor sign-in, recovery codes, sign-in notices, where each device connects from | `/api/auth/2fa*`, `/api/auth/notices*`, `lastIp`/`via` on `/api/devices` | **ported** — `compat/sec_tests.py` 30/30 (the same test passes against the Python server); same `security.json`. "Where from" uses a built-in address check (this computer / LAN / Tailscale range / internet), not the Python server's remote.py rules |
| Remote access (HTTPS, fingerprint, port mapping, candidate urls) | `/api/remote/*` | not started |
| Sync | `/api/sync` | **ported** — `compat/sync_http.py` 15/15, and `compat/sync_diff.py` sends the same random mix of web writes and device pushes to the Python and the Rust server (5 seeds × 400 steps, about 1,150 comparisons each) with every answer, pull and state equal. The Python server's pure-function tests (`sync_unit.py`) can't run against a binary; the differential test stands in for them |
| TMDB catalogue, art, search, details, recommendations | `/api/catalog*`, `/api/art`, `/api/recs`, … | not started |
| Prowlarr, requests, parental controls, activity | | not started |
| ffmpeg: thumbnails, streaming conversion, shrinking | | not started |
| Extra library folders, tidy/rename, review, backups, bulk delete | | not started |
| iroh (zero-setup remote connections) | `server.p2p` in `/api/auth/state`, `n=` in the pairing link, `/api/p2p/status`, `/api/p2p/settings`; client crate `p2p-client/` (Rust API, C API, JNI, `nimbus-p2p-proxy`) | **working, Rust only** (the Python server has no equivalent) — `compat/p2p_test.py` 17/17 in CI: a real server and client proxy on one runner through iroh's public relays; the tunnel is never treated as "this computer", needs the normal sign-in, and carries ranged video intact. Not yet tried between two different networks or on a phone. See `P2P.md` |
