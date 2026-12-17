// Plain data classes (Title, Episode, Row, Profile, ServerInfo) and the JsonElement helpers used to read
// the server's JSON leniently.

package app.nimbus.android.data

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.doubleOrNull
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.longOrNull

/* The server's JSON is loosely typed (a year can be a number or a string, ratings can be null), so we read it
   by hand with forgiving helpers instead of strict generated serializers. */

fun JsonElement?.obj(): JsonObject? = this as? JsonObject
fun JsonElement?.arr(): JsonArray = this as? JsonArray ?: JsonArray(emptyList())
fun JsonElement?.str(): String? = (this as? JsonPrimitive)?.takeIf { it !is JsonNull }?.content?.takeIf { it.isNotEmpty() }
fun JsonElement?.int(): Int? = (this as? JsonPrimitive)?.let { it.intOrNull ?: it.doubleOrNull?.toInt() ?: it.content.toIntOrNull() }
fun JsonElement?.long(): Long? = (this as? JsonPrimitive)?.let { it.longOrNull ?: it.doubleOrNull?.toLong() }
fun JsonElement?.dbl(): Double? = (this as? JsonPrimitive)?.let { it.doubleOrNull ?: it.content.toDoubleOrNull() }
fun JsonElement?.bool(): Boolean = (this as? JsonPrimitive)?.let { it.booleanOrNull ?: (it.content == "true") } ?: false
fun JsonObject.s(k: String): String? = this[k].str()

/** Search folding, like the web's foldText: "amelie" finds "Amélie", "dont look up" finds "Don't Look Up",
 *  "spider man" finds "Spider-Man". */
fun foldText(s: String?): String = java.text.Normalizer.normalize(s ?: "", java.text.Normalizer.Form.NFD)
    .replace(Regex("\\p{M}+"), "").lowercase().replace(Regex("[\u2019'`]"), "")
    .replace(Regex("[^\\p{L}\\p{N}]+"), " ").trim()

data class Episode(
    val id: String, val season: Int, val episode: Int, val title: String, val description: String,
    val thumb: String?, val videoPath: String?, val runtime: Int?,
    /** A double episode (S01E16-E17) also covers episode+1..episodeEnd. */
    val episodeEnd: Int? = null,
) {
    /** A second copy of the same episode, or one this double episode already covers. */
    fun covers(o: Episode): Boolean = o.season == season && o.episode >= episode && o.episode <= (episodeEnd ?: episode)
}

data class Title(
    val id: String, val type: String, val tmdbId: Int?, val title: String, val year: Int?,
    val description: String, val genres: List<String>, val poster: String?, val backdrop: String?,
    val card: String?, val logo: String?, val rating: Double?, val ageRating: String?,
    val available: Boolean, val videoPath: String?, val runtime: Int?, val released: Boolean,
    val recommended: Boolean, val reason: String?, val episodes: List<Episode>,
    /** The same film on several devices / in several qualities (server `versions`); empty or one = nothing to choose. */
    val versions: List<VideoVersion> = emptyList(),
    /** Logo to draw over [card] (server `cardLogo`: the card is a clean backdrop / frame), and whether the card needs the title written on it. */
    val cardLogo: String? = null,
    val cardNeedsTitle: Boolean = false,
    /** A film split into parts (CD1, CD2, ...): every part's file, in order; empty for one file. */
    val parts: List<String> = emptyList(),
    /** The linked devices that have this title (server `servers`): name and whether it's reachable. */
    val servers: List<Pair<String, Boolean>> = emptyList(),
    val originalLanguage: String? = null,
) {
    val isShow get() = type == "show"

    /** What plays after [path]: the following episodes (skipping a second copy of the same episode and the
     *  ones a double episode covers) or the remaining parts of a split film. */
    fun queueAfter(path: String): List<String> {
        if (!isShow) return parts.indexOf(path).let { i -> if (i >= 0) parts.drop(i + 1) else emptyList() }
        val eps = episodes.filter { it.videoPath != null }
        val i = eps.indexOfFirst { it.videoPath == path }
        if (i < 0) return emptyList()
        var prev = eps[i]
        val out = arrayListOf<String>()
        for (e in eps.drop(i + 1)) {
            if (prev.covers(e)) continue
            out.add(e.videoPath!!); prev = e
        }
        return out
    }
    val wide: String? get() = card ?: backdrop ?: poster

    companion object {
        fun from(o: JsonObject): Title? {
            val id = o.s("id") ?: return null
            return Title(
                id = id,
                type = if (o.s("type") == "show" || o.s("type") == "tv") "show" else "movie",
                tmdbId = o["tmdbId"].int(),
                title = o.s("title") ?: "",
                year = o["year"].int(),
                description = o.s("description") ?: "",
                genres = o["genres"].arr().mapNotNull { it.str() },
                originalLanguage = o.s("originalLanguage") ?: o.s("original_language"),
                poster = o.s("poster") ?: o.s("tmdbPoster"),
                backdrop = o.s("backdropClean") ?: o.s("backdrop"),
                card = o.s("cardImage"),
                logo = o.s("cardLogo") ?: o.s("logo") ?: o.s("tmdbLogo"),
                rating = o["rating"].dbl(),
                ageRating = o.s("ageRating") ?: o["ageRating"].obj()?.s("cert"),   // the server sends {cert, system}
                available = o["available"].bool(),
                videoPath = o.s("videoPath"),
                runtime = o["runtime"].int(),
                released = o["released"]?.bool() ?: true,
                recommended = o["recommended"].bool(),
                reason = o.s("reason"),
                episodes = o["episodes"].arr().mapNotNull { e ->
                    val eo = e.obj() ?: return@mapNotNull null
                    Episode(
                        id = eo.s("id") ?: eo.s("videoPath") ?: "${eo["season"].int()}x${eo["episode"].int()}",
                        season = eo["season"].int() ?: 1, episode = eo["episode"].int() ?: 0,
                        title = eo.s("title") ?: "", description = eo.s("description") ?: "",
                        thumb = eo.s("thumb") ?: eo.s("still"), videoPath = eo.s("videoPath"), runtime = eo["runtime"].int(),
                        episodeEnd = eo["episodeEnd"].int(),
                    )
                },
                cardLogo = o.s("cardLogo")?.takeIf { o.s("cardImageKind") != "text" && o.s("cardImage") != null },
                cardNeedsTitle = o["cardNeedsTitle"].bool(),
                versions = o["versions"].arr().mapNotNull { v ->
                    val vo = v.obj() ?: return@mapNotNull null
                    val path = vo.s("videoPath") ?: vo.s("video") ?: return@mapNotNull null
                    VideoVersion(vo.s("label") ?: vo.s("quality") ?: vo.s("name") ?: path, path, vo["online"]?.bool() ?: true,
                        device = vo.s("name"), quality = vo.s("quality"), size = vo["size"].long(), here = vo["here"].bool(), selected = vo["selected"].bool())
                },
                servers = o["servers"].arr().mapNotNull { v -> v.obj()?.let { (it.s("name") ?: return@let null) to (it["online"]?.bool() ?: true) } },
                parts = o["parts"].arr().mapNotNull { it.obj()?.s("videoPath") }.takeIf { it.size > 1 && it.first() == o.s("videoPath") } ?: emptyList(),
            )
        }
    }
}

data class Row(val key: String, val title: String, val items: List<Title>, val top10: Boolean)

data class Profile(val id: String, val name: String, val color: Int, val face: Int, val kids: Boolean, val avatar: String? = null, val locked: Boolean = false)

/** `p2pId` / `p2pRelay`: the zero-setup tunnel to this server (iroh), when it offers one. */
data class ServerInfo(val id: String, val name: String, val fingerprint: String?, val urls: List<String> = emptyList(),
                      val p2pId: String? = null, val p2pRelay: String? = null)

data class AuthResult(val token: String, val userName: String, val role: String, val server: ServerInfo?)

/** `twoFactor`: "required" (send the 6-digit code with the password) or "setup-required" (the owner demands two-factor first). */
class ApiException(val code: Int, message: String, val twoFactor: String? = null, val restricted: Boolean = false) : Exception(message)

/** One copy of a film: `label` like "4K · Living-room NAS". */
data class VideoVersion(
    val label: String, val videoPath: String, val online: Boolean,
    /** Which device has this copy (server `name`), its quality ("4K", "1080p"), size in bytes, and whether it's on this server. */
    val device: String? = null, val quality: String? = null, val size: Long? = null, val here: Boolean = false, val selected: Boolean = false,
)

data class QualityOption(val id: String, val label: String, val detail: String, val direct: Boolean)

/** What /api/stream/start answered: `direct` = the file itself, otherwise an HLS playlist the server converts on the fly. */
data class StreamStart(val url: String, val direct: Boolean, val session: String?, val quality: String, val label: String, val duration: Double?,
                       val adaptive: Boolean = false, val renditions: List<Rendition> = emptyList(),
                       /** Auto at home playing the file untouched (sent `direct:true`): move to the ladder if it stalls. */
                       val auto: Boolean = false,
                       /** Converted streams only: the file's sound tracks and picture subtitles (PGS / VobSub), changed by starting again. */
                       val audioTracks: List<ServerTrack> = emptyList(), val pictureSubs: List<ServerTrack> = emptyList())

/** A sound track or picture subtitle the server can put into a converted stream (`index` = its position in the file). */
data class ServerTrack(val index: Int, val label: String, val selected: Boolean, val lang: String? = null)

/** One step of the server's Auto ladder (all cut at the same keyframes, so the player can move between them mid-film). */
data class Rendition(val id: String, val label: String, val height: Int, val kbps: Int)

data class Person(val id: Int, val name: String, val photo: String?, val knownFor: String)
