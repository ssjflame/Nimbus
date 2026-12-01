# What the Rust server can do

"Ported" means the Python server's HTTP tests for that area pass against the Rust binary in CI
(workflow "Build server-rs"). Anything else is listed as written-but-unverified or not started.

| Area | Endpoints | Status |
|---|---|---|
| Accounts, roles, devices, invites, pairing (6-digit + QR) | `/api/auth/*`, `/api/users*`, `/api/devices*`, `/api/pair/*`, the sign-in gate | written; `compat/acct_tests.py` decides (see the latest CI run) |
| Reachability | `/api/ping`, `/api/status` | written; covered by the accounts tests |
| Profiles, state, lists | `/api/profiles`, `/api/state`, `/api/lists` | written; only the parts the accounts tests touch are checked |
| Web UI files | `/`, `/app.js`, … | written; checked for the page and one script |
| Library | `/api/library`, `/media/*` (Range), `/subs/*` | simplified scanner (main folder only); unit tests only, no HTTP comparison with Python yet |
| Two-factor sign-in, sign-in notices | `/api/auth/2fa*`, `/api/auth/notices*` | not started |
| Remote access (HTTPS, fingerprint, port mapping, candidate urls) | `/api/remote/*` | not started |
| Sync | `/api/sync` | not started |
| TMDB catalogue, art, search, details, recommendations | `/api/catalog*`, `/api/art`, `/api/recs`, … | not started |
| Prowlarr, requests, parental controls, activity | | not started |
| ffmpeg: thumbnails, streaming conversion, shrinking | | not started |
| Extra library folders, tidy/rename, review, backups, bulk delete | | not started |
| iroh (zero-setup remote connections) | | not started |
