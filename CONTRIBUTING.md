# Contributing to Nimbus

Thanks for helping. Nimbus is source-available under the PolyForm Noncommercial License 1.0.0 (see [`LICENSE`](LICENSE)).
By contributing you agree that Albert-Stefan Barbu may use, relicense and sell your contribution as part of Nimbus,
including under commercial terms.

## Layout

| Folder | What | Build / run |
|---|---|---|
| `server/` | Python server (standard library only, Python 3.9+) and the web app in `server/static/` | `python3 server/server.py` |
| `server-rs/` | Rust port of the server (preview); `server-rs/COMPAT.md` tracks parity | `cd server-rs && cargo run` |
| `app/` | Mac app (SwiftUI + libmpv) | `app/build.sh` (needs Xcode) |
| `android/` | Android phone, tablet, foldable and TV app (Kotlin, Compose, Media3) | `cd android && ./gradlew assembleDebug` |
| `desktop/` | Windows and Linux app (Tauri) | see `desktop/README.md` |

## Ground rules

- **The Python server must run on macOS's system Python 3.9 with LibreSSL** (no `hashlib.scrypt`, no
  `ssl.minimum_version`). `server/tests/run_all.sh --shim` imitates it.
- **Python and Rust behave the same.** A change to one server needs the same change in the other, plus a compat suite
  under `server-rs/compat/suites/` that runs against both.
- **Usability problems are bugs.** Every action needs clear wording, a confirmation if it can't be undone, and an
  empty state.
- **Security first.** Anything reachable by a member, guest or linked server must check permissions on the server,
  never only in the UI. Add a case to `test_redteam.py` or the compat suites for every permission you touch.
- Never commit API keys, `config.json`, `data/` or personal information. Use fictional names in tests.

## Tests

```
server/tests/run_all.sh            # Python server suites
server/tests/run_all.sh --shim     # same, as macOS's LibreSSL Python
cd server-rs && make parity        # Rust parity dashboard
cd android && ./gradlew testDebugUnitTest
```

CI runs all of these, plus Mac, Android, Windows and Linux builds, on every push.

## Releases

Releases are cut from a tested commit with the "Release Nimbus.app" workflow. Release notes come from commit subjects
(`tools/release-notes.py`), so start subjects with the area: `Android: …`, `Web: …`, `server-rs: …`, `Mac player: …`.
