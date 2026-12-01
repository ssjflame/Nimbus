# Connecting from anywhere (iroh), Android side

The app uses it: `app/src/main/java/app/nimbus/p2p/NimbusP2p.kt` (JNI wrapper) and
`app/src/main/java/app/nimbus/android/data/Anywhere.kt` (when to use it). After the home-network, direct-internet and
Tailscale addresses fail, the app opens a tunnel to the server's iroh id (`server.p2p` in `/api/auth/state`, or `n=` in
the pairing link) and talks to `http://127.0.0.1:<port>`; everything (API, images, video, subtitles) goes through it.
When the network changes it tries the real addresses again first.

The native library (`libnimbus_p2p.so`) is built by GitHub Actions (workflow **Build server-rs**, job **android-p2p**)
and published on the `ci/android-p2p` branch. `tools/fetch-p2p-libs.sh` copies it into `app/src/main/jniLibs/` (not in
git); the CI build and the Mac build loop run it before every build. More detail: `server-rs/P2P.md`.
