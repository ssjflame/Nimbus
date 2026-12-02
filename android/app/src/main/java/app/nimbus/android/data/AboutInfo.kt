package app.nimbus.android.data

import kotlinx.serialization.json.JsonObject

/** Settings → About: this app's version and what the connected server runs (release + Python or Rust core).
 *  Same wording and rules as the web's version.js. Nothing sensitive: no paths, no addresses. */
object AboutInfo {
    data class Lines(val app: String, val server: String?, val hint: String?)

    private fun parts(v: String?): List<Int>? {
        val m = Regex("^v?(\\d+)(?:\\.(\\d+))?(?:\\.(\\d+))?").find(v?.trim() ?: return null) ?: return null
        return (1..3).map { m.groupValues[it].toIntOrNull() ?: 0 }
    }

    /** -1: a is clearly older than b, 1: clearly newer, 0: close (same major.minor, within two patch releases) or unknown */
    fun gap(a: String?, b: String?): Int {
        val x = parts(a) ?: return 0; val y = parts(b) ?: return 0
        if (x[0] != y[0]) return if (x[0] < y[0]) -1 else 1
        if (x[1] != y[1]) return if (x[1] < y[1]) -1 else 1
        return if (kotlin.math.abs(x[2] - y[2]) <= 2) 0 else if (x[2] < y[2]) -1 else 1
    }

    /** [status] is the server's /api/status (null: not asked yet or unreachable); [standalone]: the phone is its own server. */
    fun describe(appVersion: String?, tv: Boolean, serverName: String?, status: JsonObject?, standalone: Boolean, pending: Boolean = false): Lines {
        val app = "Nimbus ${appVersion ?: ""} (${if (tv) "Android TV" else "Android"})".replace("  ", " ")
        if (standalone) return Lines(app, null, null)
        val name = serverName?.ifBlank { null } ?: "This server"
        if (status == null) return Lines(app, if (pending) null else "$name · can't be reached right now", null)
        val rel = status.s("release")
        // Rust is the default core; a Python server that reports "fallback" only runs because Rust couldn't start
        val fallback = if (status.s("server") != "rust") status.s("fallback")?.ifBlank { null } else null
        val core = if (status.s("server") == "rust") "Rust core" else if (fallback != null) "Python core (fallback: $fallback)" else "Python core"
        val relTxt = when { rel == "dev" -> "development build"; rel != null -> "Nimbus $rel"; else -> "an older Nimbus" }
        val dev = appVersion == null || appVersion.contains("dev")
        val g = if (dev) 0 else if (rel == null) -1 else if (rel == "dev") 0 else gap(rel, appVersion)
        val hint = when { g < 0 -> "Server is older — some features need an update."; g > 0 -> "This app is older than the server — update it to get everything."; else -> null }
        return Lines(app, "$name · $relTxt · $core", hint)
    }
}
