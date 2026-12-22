package app.nimbus.p2p

/**
 * Zero-setup remote access (iroh): the Kotlin half of server-rs/p2p-client. The native library (libnimbus_p2p.so)
 * is built by CI and fetched into jniLibs by tools/fetch-p2p-libs.sh; without it [available] is false and the app
 * simply has no "connect from anywhere" fallback. The JNI names are fixed to this package and class.
 */
object NimbusP2p {
    val available: Boolean by lazy {
        try { System.loadLibrary("nimbus_p2p"); true } catch (t: Throwable) { false }
    }

    /** Starts (or restarts) the tunnel to that server. Returns the local port, or -1 (see [status]). Blocks. */
    @JvmStatic external fun start(serverId: String, relay: String): Int

    @JvmStatic external fun stop()

    /** The server behind a 9-digit pairing code: {"id":"…","relay":"…"|null} or {"error":"…"}. Blocks (up to ~15 s). */
    @JvmStatic external fun lookupCode(code: String): String

    /** {"running":true,"port":…,"path":"direct"|"relay"|"connecting","rttMs":…} or {"running":false,"error":"…"} */
    @JvmStatic external fun status(): String
}
