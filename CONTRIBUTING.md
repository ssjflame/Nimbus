# Contributing to Nimbus

Thanks for helping. Nimbus is free software under the GNU Affero General Public License v3.0 (see [`LICENSE`](LICENSE)).
Start with [`ARCHITECTURE.md`](ARCHITECTURE.md) for how the pieces fit together, and look for issues labelled
**good first issue**. Questions and ideas are welcome in Discussions.

## Sign off your commits (DCO)

Nimbus uses the [Developer Certificate of Origin](https://developercertificate.org/): a one-line promise that you wrote
the change (or have the right to submit it) under the project's licence. Add it with `git commit -s`, which appends
`Signed-off-by: Your Name <you@example.com>`. There's no form to sign and you keep the copyright to your work.

## Layout

| Folder | What | Build / run |
|---|---|---|
| `server/` | The web app in `server/static/` (plain HTML, CSS and JavaScript, no build step) and the older Python server, kept as a fallback | open the web app by running the Rust server |
| `server-rs/` | The server (Rust), the default everywhere; `server-rs/COMPAT.md` tracks parity with the older Python one | `cd server-rs && cargo run` |
| `app/` | Mac app (SwiftUI + libmpv) | `app/build.sh` (needs Xcode) |
| `android/` | Android phone, tablet, foldable and TV app (Kotlin, Compose, Media3) | `cd android && ./gradlew assembleDebug` |
| `desktop/` | Windows and Linux app (Tauri) | see `desktop/README.md` |

## Ground rules

- If you do touch the Python fallback, it must run on macOS's system Python 3.9 with LibreSSL (no `hashlib.scrypt`, no
  `ssl.minimum_version`). `server/tests/run_all.sh --shim` imitates it.
- **New server features go in Rust only.** The Python server is frozen as a fallback and a test oracle. Add a compat
  suite under `server-rs/compat/suites/` for what you change.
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
