package app.nimbus.p2p

/**
 * Zero-setup remote access (iroh). The native half is server-rs/p2p-client, built for Android by the
 * "android-p2p" job of the "Build server-rs" workflow (artifact nimbus-p2p-android-jniLibs: copy its
 * arm64-v8a/ and x86_64/ folders into android/app/src/main/jniLibs/).
 *
 * Not wired into the app yet. To use it:
 *   1. copy this file to android/app/src/main/java/app/nimbus/p2p/NimbusP2p.kt (the JNI names are fixed to it)
 *   2. val port = NimbusP2p.start(server.p2p.id, server.p2p.relays.firstOrNull() ?: "")   // background thread
 *   3. if (port > 0) use "http://127.0.0.1:$port" as the server's base URL (same tokens, `?t=` for the player)
 * Try it after the home-network, public and Tailscale addresses. Call start() again when the network changes.
 */
object NimbusP2p {
    init {
        System.loadLibrary("nimbus_p2p")
    }

    /** Starts (or restarts) the tunnel to that server. Returns the local port, or -1 (see [status]). Blocks. */
    external fun start(serverId: String, relay: String): Int

    external fun stop()

    /** {"running":true,"port":…,"path":"direct"|"relay"|"connecting","rttMs":…} or {"running":false,"error":"…"} */
    external fun status(): String
}
