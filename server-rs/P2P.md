# Zero-setup remote access (iroh)

Goal: scan the pairing QR once, then the app reaches the server from anywhere. No port forwarding, no VPN app.

## How it works

- The Rust server runs an [iroh](https://iroh.computer) endpoint. Its key lives in `DATA/p2p.key`, so the server's
  iroh id (its public key, 64 hex characters) never changes. Nothing else can answer for that id.
- A client connects to the id. iroh first goes through a **relay server**, then tries to punch a direct path
  between the two routers and switches to it when that works. Either way the traffic is end-to-end encrypted;
  a relay only sees who talks to whom, never the content.
- Every stream the client opens is piped to the server's normal HTTP API. Those requests are treated as
  **coming from the internet**: never "this computer", always behind the sign-in gate, same tokens as any device.
- It only runs once an owner account exists, and it is on by default from then on.

Relays: by default iroh's public relays (run by number 0, the makers of iroh). To use your own, put their addresses
in `config.json` (`"remote": {"p2pRelays": ["https://relay.example.com"]}`) or `POST /api/p2p/settings`, and
restart. `"remote": {"p2p": false}` or `NIMBUS_P2P=0` switches the feature off.

## Pairing with just a code (any network)

"Connect a device" makes a 9-digit code. The new device needs nothing else: no address, no QR, and it can be on
another Wi-Fi or on mobile data.

1. `POST /api/pair/start` stores the code as before and (`paircode.rs`) publishes a small signed record under a key
   derived from the code: `nimbus1:<server iroh id>` plus the relay. It goes to n0's pkarr relay
   (`https://dns.iroh.link/pkarr`), the same service iroh already uses to find the server by its id, and is served
   as DNS TXT under `_iroh.<key>.dns.iroh.link`. The answer gains `"anywhere": true`.
2. The new device derives the same key from the typed code (`nimbus_p2p::paircode`, also `nimbus-p2p-proxy
   --lookup <code>`, the C function `nimbus_p2p_lookup_code` and JNI `NimbusP2p.lookupCode`), reads the server id
   from the record, opens the tunnel to it and claims the code with `POST /api/pair/claim` as usual.
3. A used code's record is replaced with an empty one.

The key derivation is 50,000 rounds of SHA-256 over `nimbus-paircode-v1|<digits>`, so trying every code to find
the live ones isn't practical in the 5 minutes a code lasts. The record holds only the server's iroh id, which is
not a secret (it is in every pairing QR). Signing in still needs the code itself, which allows 5 wrong guesses.
`NIMBUS_PAIRCODE_PUBLISH=0` turns publishing off (the code then works only with the server's address).

## What the server exposes

| Where | What |
|---|---|
| `GET /api/auth/state` → `server.p2p` | `{id, relays: [url…], alpn: "nimbus/http/1"}` once the endpoint is up (absent otherwise) |
| pairing link from `POST /api/pair/start` | gains `&n=<id>`; the answer has `anywhere: true` when the code was published |
| `GET /api/p2p/status` (owner / this computer) | `{enabled, running, id, relays, customRelays, clients: [{id, since, path: "direct"\|"relay"\|"connecting", rttMs}]}` |
| `POST /api/p2p/settings` `{enabled?, relays?}` (owner, not through the tunnel) | saved to config.json; `restartNeeded: true` |

Only the Rust server has this. The Python server never sends `server.p2p`, so apps must treat it as optional.

## Client: the `nimbus-p2p` crate (`p2p-client/`)

It opens a listener on `127.0.0.1:<port>` and tunnels each TCP connection to the server. The app keeps using plain
HTTP against that local address: same API, same `Authorization: Bearer` token, Range requests for video.

- Rust: `nimbus_p2p::start(server_id, relay, port).await -> Proxy { port }`, `proxy.path().await`, `proxy.stop().await`
- C (`cdylib` / `staticlib`): `nimbus_p2p_start(id, relay, port) -> port or -1`, `nimbus_p2p_status()` (JSON),
  `nimbus_p2p_last_error()`, `nimbus_p2p_free(ptr)`, `nimbus_p2p_stop()`
- CLI for testing: `nimbus-p2p-proxy <server-id> [--relay URL] [--port N]`

`status` JSON: `{"running":true,"port":43121,"path":"direct","rttMs":12}` or `{"running":false,"error":"…"}`.

## Android integration (for the app in `../android`)

1. Build the library once per ABI with [cargo-ndk](https://github.com/bbqsrc/cargo-ndk):

       rustup target add aarch64-linux-android armv7-linux-androideabi x86_64-linux-android
       cargo install cargo-ndk
       cd server-rs/p2p-client
       cargo ndk -t arm64-v8a -t armeabi-v7a -t x86_64 -o ../../android/app/src/main/jniLibs build --release --features android

   That writes `libnimbus_p2p.so` under `android/app/src/main/jniLibs/<abi>/`. In CI: `actions/setup-java`,
   the runner's NDK (`ANDROID_NDK_HOME`), then the same commands before `./gradlew assembleDebug`.

2. Add this class (the JNI names are fixed to it):

   ```kotlin
   package app.nimbus.p2p

   object NimbusP2p {
       init { System.loadLibrary("nimbus_p2p") }
       /** Starts (or restarts) the tunnel. Returns the local port, or -1: see status(). Blocks; call off the main thread. */
       external fun start(serverId: String, relay: String): Int
       external fun stop()
       /** {"running":true,"port":…,"path":"direct"|"relay"|"connecting","rttMs":…} or {"running":false,"error":"…"} */
       external fun status(): String
   }
   ```

3. Connection order in the app: LAN address → direct/public address → Tailscale → **p2p**. For p2p, call
   `NimbusP2p.start(server.p2p.id, server.p2p.relays.firstOrNull() ?: "")` on a background thread and use
   `http://127.0.0.1:<port>` as the base URL. It is plain HTTP on loopback, so allow cleartext for `127.0.0.1`
   only (network security config). No certificate pinning is needed on this path: the id is the server's key.
4. Save `id` and the relay from the pairing link (`n=`) or from `server.p2p` after the first sign-in, so the app
   can reconnect away from home. Call `start` again after the network changes (Wi-Fi ↔ mobile); it replaces the
   old tunnel. Show `status().path` in Settings ("Direct" / "Relayed").
5. The player can use the same base URL; append the token as `?t=` exactly as on other paths.

CI also builds the library for Android (workflow "Build server-rs", job `android-p2p`, artifact
`nimbus-p2p-android-jniLibs`), and the Kotlin class above is in `android/p2p/NimbusP2p.kt` (not part of the app
build yet). A second CI run of the tunnel test blocks the client's UDP, so the connection can only go through a relay.

The pairing link is kept within what a QR code holds (331 bytes): when the addresses would make it too long,
the least useful ones are left out, and the id (`n=`) always stays.

Not done yet: an iOS/Swift wrapper (the C API is what it would use), and switching relays without a restart.
