package app.nimbus.android.data

import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put

/**
 * Disqus comments (the Rust core's comments.rs; the web's comments.js). The server says whether comments are on and
 * whether this profile may see them; this profile ("pref/commentsOff", synced with the web) and this device can
 * switch them off too. Thread ids are TMDB ids, so every Nimbus using the same Disqus site shares one conversation.
 */
data class CommentsConfig(
    val available: Boolean,
    val reason: String?,
    val shortname: String?,
    val canChange: Boolean,
    val enabled: Boolean,
    val hideRestricted: Boolean,
    /** the server has no comments endpoint (the Python fallback, or this phone as a server) */
    val unsupported: Boolean = false,
) {
    companion object {
        val UNSUPPORTED = CommentsConfig(false, "needs-rust", null, false, false, true, unsupported = true)
        fun from(o: JsonObject) = CommentsConfig(
            available = o["available"].bool(), reason = o.s("reason"), shortname = o.s("shortname"),
            canChange = o["canChange"].bool(), enabled = o["enabled"]?.let { it.bool() } ?: true,
            hideRestricted = o["hideRestricted"]?.let { it.bool() } ?: true,
        )
    }
}

data class CommentThread(val id: String, val url: String, val title: String)

object Comments {
    const val PROFILE_PREF = "pref/commentsOff"
    const val DEVICE_PREF = "commentsDeviceOff"
    private val SHORT = Regex("^[a-z0-9][a-z0-9-]{0,63}$")

    /** The title's thread, or one episode's when [season] and [episode] are given; null without a TMDB id. */
    fun thread(tmdbId: Int?, isShow: Boolean, title: String, year: Int? = null, season: Int? = null, episode: Int? = null, episodeTitle: String? = null): CommentThread? {
        val id = tmdbId?.takeIf { it > 0 } ?: return null
        val kind = if (isShow) "tv" else "movie"
        return if (isShow && season != null && episode != null)
            CommentThread("nimbus-tmdb-tv-$id-s${season}e$episode", "https://nimbus.invalid/t/tv/$id/s${season}e$episode",
                "$title · S$season:E$episode" + (episodeTitle?.takeIf { it.isNotBlank() }?.let { " “$it”" } ?: ""))
        else CommentThread("nimbus-tmdb-$kind-$id", "https://nimbus.invalid/t/$kind/$id", title + (year?.let { " ($it)" } ?: ""))
    }

    /** The "s=…&id=…&url=…&title=…" the embed page reads (each value URL-encoded, so only safe characters). */
    fun params(shortname: String, t: CommentThread): String? {
        if (!SHORT.matches(shortname)) return null
        return listOf("s" to shortname, "id" to t.id, "url" to t.url, "title" to t.title.take(200))
            .joinToString("&") { (k, v) -> k + "=" + enc(v) }
    }

    fun shortnameOk(s: String) = s.isEmpty() || SHORT.matches(s)
}

suspend fun NimbusApi.commentsConfig(profileId: String?): CommentsConfig = try {
    CommentsConfig.from(get("/api/comments" + (profileId?.let { "?p=" + enc(it) } ?: "")))
} catch (e: ApiException) {
    if (e.code == 404) CommentsConfig.UNSUPPORTED else throw e
}

suspend fun NimbusApi.setComments(shortname: String? = null, enabled: Boolean? = null, hideRestricted: Boolean? = null): CommentsConfig =
    CommentsConfig.from(post("/api/comments/config", buildJsonObject {
        shortname?.let { put("shortname", it) }; enabled?.let { put("enabled", it) }; hideRestricted?.let { put("hideRestricted", it) }
    }))

