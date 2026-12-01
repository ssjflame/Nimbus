package app.nimbus.android.data

import app.nimbus.p2p.NimbusP2p

/**
 * Which address to try when, for a signed-in server. Pure (unit-tested in FailoverTest).
 *
 * Order: the address in use, then the server's own list (home Wi-Fi, direct over the internet, Tailscale), and only
 * when none of those answers the zero-setup tunnel (iroh, see [Anywhere]). While on the tunnel the real addresses are
 * tried first every time, so coming home switches back to the home network.
 */
object Failover {
    /** The tunnel's local address (also what "Nimbus on this phone" uses, which never comes through here). */
    fun isTunnel(url: String?): Boolean = url != null && (url.startsWith("http://127.0.0.1:") || url.startsWith("http://localhost:"))

    /** Real addresses to try, best first. Only a server with a tunnel id (`p2pId`) has a tunnel address to skip:
     *  without one a loopback address is a real server on this device (tests, the emulator). */
    fun order(base: String?, urls: List<String>, p2pId: String?): List<String> {
        val tun = { u: String -> p2pId != null && isTunnel(u) }
        val real = urls.filter { it.startsWith("http") && !tun(it) }
        return if (base == null || tun(base)) real.distinct() else (listOf(base) + real).distinct()
    }

    /** The address list to keep: never the tunnel's (its port changes every time), at most 8. */
    fun keep(urls: List<String>, p2pId: String?): List<String> = urls.filter { p2pId == null || !isTunnel(it) }.distinct().take(8)

    /** A usable iroh id ("n=" in the pairing link, server.p2p.id in /api/auth/state). */
    fun cleanId(id: String?): String? = id?.trim()?.lowercase()?.takeIf { Regex("[0-9a-z]{16,128}").matches(it) }

    /** How the app is connected right now, in words for "Account & server". `path` from the tunnel's status;
     *  `p2pId` the server's tunnel id (a loopback address without one is a test or local server, not the tunnel). */
    fun describe(base: String?, fingerprint: String?, path: String?, p2pId: String?): String = when {
        p2pId != null && isTunnel(base) -> when (path) {
            "direct" -> "From anywhere · direct"
            "relay" -> "From anywhere · via a Nimbus relay"
            else -> "From anywhere · connecting"
        }
        fingerprint != null -> "Encrypted"
        else -> "Home network"
    }
}

/** The zero-setup tunnel to one server (one at a time). Blocking calls: use them off the main thread. */
object Anywhere {
    private val lock = Any()
    @Volatile private var serverId: String? = null
    @Volatile var base: String? = null
        private set

    val available: Boolean get() = NimbusP2p.available

    /** The tunnel's base URL for this server, starting it (or restarting it with `fresh`) when needed. Null if it can't. */
    fun open(id: String, relay: String?, fresh: Boolean = false): String? {
        if (!available) return null
        synchronized(lock) {
            val now = base
            if (!fresh && serverId == id && now != null && running()) return now
            val port = try { NimbusP2p.start(id, relay ?: "") } catch (t: Throwable) { -1 }
            if (port <= 0) { serverId = null; base = null; return null }
            serverId = id
            val b = "http://127.0.0.1:$port"
            base = b
            return b
        }
    }

    fun stop() {
        synchronized(lock) {
            if (base == null && serverId == null) return
            try { if (available) NimbusP2p.stop() } catch (t: Throwable) { }
            base = null; serverId = null
        }
    }

    private fun status(): kotlinx.serialization.json.JsonObject? =
        try { if (available) Http.json.parseToJsonElement(NimbusP2p.status()).obj() else null } catch (t: Throwable) { null }

    private fun running(): Boolean = status()?.get("running").bool()

    /** "direct", "relay" or "connecting" while the tunnel is up, else null. */
    fun path(): String? = status()?.takeIf { it["running"].bool() }?.s("path")

    /** The last error when it isn't running (shown to the owner when connecting from anywhere fails). */
    fun error(): String? = status()?.s("error")?.takeIf { it.isNotBlank() }
}
