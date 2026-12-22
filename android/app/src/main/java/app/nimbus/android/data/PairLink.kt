package app.nimbus.android.data

import java.net.URLDecoder

/** A scanned `nimbus://pair?u=<urls,csv>&c=<code>&s=<serverId>&f=<sha256 fingerprint>&n=<iroh id>` link. */
data class PairLink(val urls: List<String>, val code: String, val serverId: String?, val fingerprint: String?, val p2pId: String? = null) {
    companion object {
        fun parse(text: String): PairLink? {
            val t = text.trim()
            if (!t.startsWith("nimbus://pair", ignoreCase = true)) return null
            val q = t.substringAfter('?', "")
            if (q.isEmpty()) return null
            val params = q.split('&').mapNotNull {
                val i = it.indexOf('=')
                if (i <= 0) null else it.substring(0, i) to URLDecoder.decode(it.substring(i + 1), "UTF-8")
            }.toMap()
            val code = normalizeCode(params["c"] ?: return null) ?: return null
            val urls = (params["u"] ?: "").split(',').map { it.trim().trimEnd('/') }
                .filter { it.startsWith("http://") || it.startsWith("https://") }
            val p2p = Failover.cleanId(params["n"])
            if (urls.isEmpty() && p2p == null) return null
            return PairLink(urls, code, params["s"]?.takeIf { it.isNotBlank() }, normalizeFingerprint(params["f"]), p2p)
        }

        /** "482 913 705" -> "482913705"; null unless nine digits (or six: servers that haven't been updated). */
        fun normalizeCode(raw: String): String? = raw.filter { it in '0'..'9' }.takeIf { it.length == 9 || it.length == 6 }

        fun normalizeFingerprint(raw: String?): String? =
            raw?.filter { it.isLetterOrDigit() }?.lowercase()?.takeIf { it.length == 64 && it.all { c -> c in "0123456789abcdef" } }

        /** What the user typed in "server address": add http:// and the default port when missing. */
        fun normalizeAddress(raw: String): String? {
            var t = raw.trim().trimEnd('/')
            if (t.isEmpty() || t.any { it.isWhitespace() }) return null
            if (!t.startsWith("http://") && !t.startsWith("https://")) t = "http://$t"
            val hostPort = t.substringAfter("://")
            if (hostPort.isEmpty()) return null
            val hasPort = if (hostPort.startsWith("[")) hostPort.substringAfter("]").startsWith(":") else hostPort.contains(':')
            if (!hasPort && !hostPort.contains('/')) t += if (t.startsWith("https://")) ":8443" else ":8080"
            return t
        }
    }
}
