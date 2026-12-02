# Replacing the Python server with the Rust core

Written 2 Dec 2026 by the rust-default agent. Where this stands: Rust answers 183/183 of Python's routes;
`server-rs/COMPAT.md` has the verified count and the deliberate differences.

## Stage 1 — what still depends on Python today

| Where | What depends on Python | After stage 2 (on main) | In `python-free` |
|---|---|---|---|
| **Mac app** `app/Sources/Nimbus/Server/ServerController.swift`, `ServerCore.swift` | Started `python3 server.py` by default; Rust only in Nimbus-rust.app or when picked in Settings | Rust is the default (no `server-core-default` file = Rust). Python only when Rust isn't bundled, won't start, doesn't answer in 20 s, or stops twice. Reason shown in Settings and kept in `data/core-fallback.log` | Python launch code, `PythonLocator`, the "Python 3 isn't installed" state and the core picker go |
| Mac: first start with an old Nimbus folder (`NIMBUS_MIGRATE_FROM`, `AppModel.swift`) | ~~Forced onto Python~~ **Done:** the Rust core does the copy (`server-rs/src/migrate.rs`, same rules and `.migrated.json` as server.py); `test_upgrade.py` checks it for every release on both cores | runs the preferred (Rust) core | nothing left |
| Mac: "Use a Nimbus folder" (external folder, `useFolder`) | **Decided:** a developer option (Developer menu + the failed-start screen). It now runs the bundled Rust core on that folder's data/, config.json and web app; a folder no longer needs server.py | Rust, Python only as the usual fallback | nothing left |
| Mac: stale-server check (`bundledBuild`, `differentCode`) | The build id is a hash of the Python files | unchanged (only used when Python runs) | Replace with the Rust binary's build id (`/api/status.build`) |
| Mac: bundle step (`app/project.yml` "Bundle Nimbus server") | Copies `server/*.py` + `server/static` into `Resources/server` | unchanged | Copy only the web app (`web/` → `Resources/web`), no `.py` |
| Mac: `Resources/p2p/nimbus-p2p-gateway` | Helper only the Python server needs for remote access (Rust has it built in) | Kept for the fallback only. It quits with its server on every OS (`--exit-on-stdin-eof`), and the Rust core stops a leftover one on its data folder before its own endpoint starts, so the same id is never online twice | Not built, not bundled. `nimbus-p2p-proxy` (client side) stays |
| Mac system Python (3.9 on LibreSSL) | The whole "Server tests (Mac system Python)" workflow and the LibreSSL shim exist for it | unchanged | Workflow and shim deleted |
| **Windows/Linux** `desktop/src-tauri/src/server.rs` | Linux preferred Python when the computer had 3.9+; Windows was always Rust | Rust first everywhere; Python only as the fallback on Linux, told why (`NIMBUS_CORE_FALLBACK`) | `Kind::Python`, `find_python`, the bundled `server/` folder and the gateway helper go |
| Desktop bundles | `.deb`/AppImage/Windows zip ship `server/*.py` (about 1.3 MB) | unchanged | Only the web app is shipped |
| **Android** `android/.../local/LocalServer.kt` | Nothing. The phone-as-server is Kotlin (NanoHTTPD), not Python | n/a | n/a. Later: embed the Rust core there too (its own project) |
| **Web app** `server/static` (2.6 MB) | Lives inside the Python folder; Rust serves it via `NIMBUS_STATIC` | unchanged | Stays at `server/static` for now (three apps and ~40 test scripts know that path); the Python files around it leave. Renaming it to `web/` is a later, separate change |
| **Tests** `server/tests/*.py` (16 files) | 7 import Python modules directly (sync, parental, portmap/TOTP, vpn, remote, intros, write_json); 9 drive a server over HTTP, of which 3 already also run against Rust (awkward, catalog_tv, upgrade) | unchanged | See "Coverage" below |
| **Compat suites** `server-rs/compat` (39 suites) | 28 scripts start a Python server as the *oracle* and diff Rust against it; 29 need no Python server | unchanged | Python is frozen as a test-only oracle (`server-rs/compat/oracle/`), never shipped |
| **CI** | `test-server.yml` (Python-only), build-app's "bundled Python server starts" smoke check, py_compile | Android's full unit + integration run talks to the Rust core (built in that job); the Python fallback gets a separate integration-only step. Desktop smoke test requires the default server to be Rust | `test-server.yml` removed; Mac smoke checks start the Rust core only and fail the build if it isn't bundled; Android's Python step removed |
| **Tooling** | `tools/shadow_diff.py` + `tools/mac-buildloop.sh` shadow run compare against the installed Python app; `server/nimbus.sh`, `start.command`, `start.bat`, `host.command` start server.py | unchanged | Shadow run retired (nothing to compare with); launch scripts start `nimbus-server` |
| **Docs** | README "run it: `python3 server.py`", `server/README.md`, CONTRIBUTING (Python 3.9 rules), `app/README.md`, `desktop/README.md` | desktop + app README updated | Rewritten for the Rust core |

Things that look like Python but aren't a runtime dependency: `tools/release-notes.py`, `server-rs/compat/*.py`
(test scripts) and `server-rs/bench/*.py` are developer tools and stay.

## Stage 2 — on main now

- Mac: Rust is the default core in the standard Nimbus.app. Settings → This server → Server core still switches.
- Windows/Linux: Rust first on every platform.
- When Python runs as the fallback, the app passes the reason to it; `/api/status` carries `fallback`; Settings →
  About says "Python core (fallback)" plus the reason and a "Tell us why" link, on web, Mac, desktop and Android.
- Fallback triggers (Mac): Rust not bundled · couldn't be started · no answer in 20 s · stopped while starting ·
  stopped twice. (Desktop): not bundled · couldn't be started · stopped while starting · no answer in 40 s.
- Data: both cores read and write the same files. The `switch`, `state`, `upgrade` and `workers` compat suites
  (rust-100) are the proof for switching cores on one data folder; this change adds no second copy of that test.

## Stage 3 — branch `python-free` (not merged)

Made by `tools/python-free.sh`, so it can be re-made on top of main on the day (main moves too fast for a
hand-edited branch to stay mergeable). What the script does:

1. Moves `server/*.py` and `server/tests` to `server-rs/compat/oracle/`: a frozen reference the diff suites compare
   the Rust core with. Test-only, never shipped. `oracle/static` is a link to the web app.
2. Leaves the web app at `server/static`.
3. Mac and desktop bundles copy the web app only; CI fails a Mac build that still contains a `.py` file or has no
   Rust core.
4. Deletes `test-server.yml`, the "bundled Python server starts" checks and the Python launch scripts
   (`start.command`, `nimbus.sh`, `start.bat`, …).
5. Points the compat scripts, `parity.py`, the bench and Android's CI at the oracle.

Checked in CI on the branch (2 Dec): Mac app builds with no `.py` inside and the Rust core answering; Windows and Linux
apps build and start on the Rust core; Android builds and passes its tests. Checked locally on the branch: `parity.py --check` passes (183/183), and oracle tests run from their new place
(`test_sync_unit` 44/0, `test_csp` 77/0, `sec_tests` 30/0 against the oracle).

Not done by the script (hand work, in the checklist): deleting the Python launch code from the Mac and desktop
apps (it is inert once no `server.py` is bundled), not building/bundling the `nimbus-p2p-gateway` helper, and
recording the remaining oracle suites (below) so the oracle can go too.

### Recorded answers (`server-rs/compat/oracle.py`, `compat/goldens/`)

A diff suite's "py" side can be the live Python server, a recording proxy (`NIMBUS_ORACLE=record`) or a replay server
(`NIMBUS_ORACLE=replay`) that answers from `goldens/<suite>.<n>.json.gz` and re-applies the files Python wrote after
each exchange (so file comparisons still hold). Re-record with `tools/record-goldens.sh` while Python exists.

| Recorded and replay-checked against Python (same result as the live reference) | Still need the live oracle |
|---|---|
| misc, awake, handoff, img, keyshare, markers, rest, subs, cat, lib, state, titles, encode (with the pinned FFmpeg 8.1 from `tools/ffmpeg.lock`, which compat CI now installs) | subs_online (auto-sync measures 2.3 s on one machine and 2.4 s on another with the same ffmpeg), media and play (ffmpeg, stream processes), sync (its random traffic carries wall-clock times, so a recording can't be matched — keep the frozen oracle or give the suite a fake clock), and the "same test against either server" scripts that only need Python when run without `NIMBUS_SERVER_BIN` (those need nothing once Python is gone) |

The recorded suites run in replay against the Rust core in CI now, beside their live run; `tools/python-free.sh`
keeps only the replay line.

### Coverage: where each Python-only test goes

| Python test | What it covers | Rust side |
|---|---|---|
| test_sync_unit | merge rules of the sync log | port to a black-box suite over `/api/sync` (sync_diff/sync_http cover most) |
| test_parental_decide | 89 allow/deny decisions | `parental_walk.py` + `parental_http.py` already run on Rust; add the missing table rows |
| test_portmap_totp | NAT-PMP/UPnP + TOTP vectors | `portmap` + `security` suites; add the RFC 6238 vectors as a cargo unit test |
| test_vpn_unit | VPN detection on recorded outputs | cargo unit test over the same recorded files (`fixtures/`) |
| test_remote, test_remote2_http | TLS, modes, fingerprint | `remote` suite; LibreSSL cases no longer apply |
| test_p2p_gateway | the Python-only gateway helper | goes with the helper; `p2p` + `p2p_relay` suites cover Rust's built-in gateway |
| test_libdelete | delete + type-to-confirm | `libdelete_test.py` already runs on both |
| test_write_json_race | atomic state writes | cargo unit test (Rust has its own writer) |
| test_intros_unit | marker maths | `markers` suite + cargo unit tests |
| test_csp | no inline script in the web app | core-neutral already (checks `web/`); runs against Rust |
| **test_redteam** | hostile member, 132 checks + 10k-request invariant | **must run against Rust before merging** (sec-server is porting it) |
| test_robustness | corrupt state, no ffmpeg, unplugged drives | run against the Rust binary (needs a `NIMBUS_SERVER_BIN` switch like test_upgrade has) |
| test_upgrade, test_awkward_names, test_catalog_tv | | already run on Rust |

### Sizes and start-up

| | With Python (today) | Python-free |
|---|---|---|
| `server/*.py` shipped in every app | 1.3 MB (31 files, 28,570 lines) | 0 |
| Web app | 2.6 MB | 2.6 MB |
| Rust core binary (macOS arm64 release, from the Mac build loop) | 19 MB | 19 MB (universal is about double) |
| Mac: `nimbus-p2p-gateway` helper (universal) | bundled | not bundled |
| Server start to first answer (release bench, ubuntu) | Python 227 ms | Rust 16 ms |
| Needs on the computer | Mac: Apple's Python 3.9 (Xcode tools). Linux: Python 3.9+ for the Python path | nothing |

Mac app zip from CI (Apple-silicon runner, same day): 57.1 MB with Python, 56.2 MB Python-free. The saving is small because
the Rust binary and mpv are most of the app; the gain is one engine to maintain and no need for Python on the computer.

## Stage 4 — go / no-go for merging `python-free`

All must be true on the commit being merged:

1. **Parity:** COMPAT.md says 183/183 written **and** 183/183 verified; every remaining difference is listed under
   "Deliberate differences".
2. **Every compat suite green on Rust** in "Build server-rs", on Linux and macOS, with no `retry` rescue.
3. **Red team on Rust:** `test_redteam` (132 checks + the 10,000-request invariant) passes against the Rust binary;
   sec-server's audit has no open High/Medium item for Rust.
4. **Switch safety:** `switch`, `state`, `upgrade` (data from every release since v0.1.4) and `workers` suites green.
5. **The owner's real library:** shadow run N/N identical (or every difference explained in writing), on a release build.
6. **The paging hang is fixed** (grids stop after two pages on the phone against the Rust core) with its 10-page
   regression suite green on both cores.
7. **Speed:** Rust ≤ Python on every row of `shots/bench_rust_vs_python.md`, including first Home on an empty cache;
   memory ≤ Python on Linux and measured on macOS.
8. **A week on Rust as the default** (stage 2) with no fallback reported: `data/core-fallback.log` empty on the owner's
   Mac, no "Tell us why" issues.
9. **No Python-only path left in the apps:** ~~old-folder migration works without Python~~ (done); ~~"Use a Nimbus
   folder" decided~~ (done: runs Rust); ~~Mac build id check uses the Rust build~~ (done: `nimbus-server --build-id`,
   a hash of its sources); ~~release workflow fails when the Rust core doesn't build~~ (done for Rust-default
   releases, including a missing Intel slice); ~~Python launch code marked for removal~~ (done: `python-fallback`
   blocks, removed by `tools/python-free.sh` step 8, which also stops building `nimbus-p2p-gateway`).
10. **Platforms:** ~~Mac (universal), Windows, Linux `.deb` + AppImage all start the Rust core on a machine with no
    Python; Android unaffected~~ (done: CI proves it on every build with `tools/nopython-smoke.sh` - shell + curl
    only. Mac: Nimbus.app under a sandbox profile that refuses to exec any python. Linux: the `.deb` (no
    recommends) and the AppImage each in a bare `ubuntu:22.04` container, failing if installing Nimbus pulls Python
    in. Windows: the portable app with Python off PATH and the py launcher deleted. Each checks the server is the
    Rust core and not a fallback, the web app loads, and a clip made with the bundled ffmpeg converts to HLS. This
    found a Windows bug: Git's MSYS `sh`/`kill` made the converter's watchdog kill every ffmpeg as it started.)
11. **One release ships with Rust default + Python fallback first** (v0.3.0), and the python-free build is the one
    after it.
