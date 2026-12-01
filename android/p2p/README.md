# Connecting from anywhere (iroh), Android side

`NimbusP2p.kt` is the Kotlin half of `server-rs/p2p-client`. It is **not part of the app build yet**: it sits here
so the app can adopt it in one step once the Rust server is in use (the Python server has no iroh endpoint).

The native library (`libnimbus_p2p.so`) is built by GitHub Actions: workflow **Build server-rs**, job
**android-p2p**, artifact **nimbus-p2p-android-jniLibs** (arm64-v8a for phones and TV boxes, x86_64 for emulators).

To switch it on in the app:

1. Put the artifact's `arm64-v8a/` and `x86_64/` folders in `android/app/src/main/jniLibs/`, and move
   `NimbusP2p.kt` to `android/app/src/main/java/app/nimbus/p2p/`.
2. After the other addresses fail, on a background thread:
   `val port = NimbusP2p.start(server.p2p.id, server.p2p.relays.firstOrNull() ?: "")`
3. If `port > 0`, use `http://127.0.0.1:$port` as the base URL (allow cleartext for `127.0.0.1` only).

The id and relay come from `server.p2p` in `/api/auth/state`, or from `n=` in the pairing link. More detail:
`server-rs/P2P.md`.
