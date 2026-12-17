// Release model: parses a search result's name into tags (resolution, source, HDR...), plus sorting and filters.

package app.nimbus.android.prowlarr

import app.nimbus.android.data.arr
import app.nimbus.android.data.bool
import app.nimbus.android.data.int
import app.nimbus.android.data.long
import app.nimbus.android.data.obj
import app.nimbus.android.data.s
import kotlinx.serialization.json.JsonObject

/** What a release name says about itself (the server sends names only; the tags are read here, like the web page does). */
data class ReleaseTags(val resolution: String?, val source: String?, val hdr: List<String>, val codec: String?, val audio: List<String>) {
    /** Small badges for the result row, most useful first. */
    val badges: List<String> get() = listOfNotNull(resolution, source) + hdr + listOfNotNull(codec) + audio.take(2)

    companion object {
        private fun has(n: String, vararg words: String) = words.any { w -> Regex("(^|[^a-z0-9])" + w + "([^a-z0-9]|$)").containsMatchIn(n) }

        fun parse(name: String): ReleaseTags {
            val n = name.lowercase()
            val resolution = when {
                has(n, "2160p", "4k", "uhd") -> "4K"
                has(n, "1080p", "1080i") -> "1080p"
                has(n, "720p") -> "720p"
                has(n, "480p", "576p", "sd") -> "SD"
                else -> null
            }
            val source = when {
                has(n, "remux", "bdremux") -> "Remux"
                has(n, "blu[-. ]?ray", "bdrip", "brrip", "bd") -> "BluRay"
                has(n, "web[-. ]?dl") -> "WEB-DL"
                has(n, "web[-. ]?rip") -> "WEBRip"
                has(n, "web") -> "WEB"
                has(n, "hdtv") -> "HDTV"
                has(n, "dvd", "dvdrip") -> "DVD"
                has(n, "cam", "hdcam", "telesync", "ts") -> "CAM"
                else -> null
            }
            val hdr = buildList {
                if (has(n, "dv", "dovi", "dolby.?vision")) add("DV")
                if (has(n, "hdr10\\+", "hdr10plus")) add("HDR10+") else if (has(n, "hdr", "hdr10")) add("HDR")
            }
            val codec = when {
                has(n, "av1") -> "AV1"
                has(n, "hevc", "x265", "h.?265") -> "HEVC"
                has(n, "x264", "h.?264", "avc") -> "H.264"
                else -> null
            }
            val audio = buildList {
                if (has(n, "atmos")) add("Atmos")
                if (has(n, "truehd")) add("TrueHD")
                if (has(n, "dts[-. ]?hd", "dts[-. ]?x", "dts[-. ]?hd[-. ]?ma")) add("DTS-HD") else if (has(n, "dts")) add("DTS")
                if (has(n, "ddp", "dd\\+", "ddp5.?1", "ddp7.?1", "eac3", "e-ac-?3")) add("DD+") else if (has(n, "dd5.?1", "ac3", "dd")) add("DD")
                if (has(n, "flac")) add("FLAC")
                if (has(n, "aac")) add("AAC")
            }
            return ReleaseTags(resolution, source, hdr, codec, audio)
        }
    }
}

/** One Prowlarr result. `grab` is the server's opaque id for a .torrent file; `magnet` a magnet link; either lets it be downloaded. */
data class Release(
    val title: String, val indexer: String, val protocol: String?, val size: Long?, val seeders: Int?, val leechers: Int?,
    val date: String?, val details: String?, val magnet: String?, val grab: String?, val chip: String? = null, val match: String? = null,
    /** The Rust core's parse of the name (`tags`, see API_NOTES "Prowlarr release filters"); null on the Python core. */
    val serverTags: JsonObject? = null,
) {
    val tags: ReleaseTags by lazy { ReleaseTags.parse(title) }
    /** What one download of a series covers: "Complete series", "Season pack", "Single episodes" or "" (can't tell / not a series). */
    val pack: String by lazy { serverTags?.s("pack") ?: packOf(title) }
    val canDownload: Boolean get() = !magnet.isNullOrEmpty() || !grab.isNullOrEmpty()

    companion object {
        fun from(o: JsonObject): Release? {
            val title = o.s("title") ?: return null
            return Release(
                title = title, indexer = o.s("indexer") ?: "", protocol = o.s("protocol"), size = o["size"].long(), seeders = o["seeders"].int(),
                leechers = o["leechers"].int(), date = o.s("date"), details = o.s("details"), magnet = o.s("magnet"), grab = o.s("grab"),
                chip = o.s("chip"), match = o.s("match"), serverTags = o["tags"].obj(),
            )
        }

        fun list(o: JsonObject, key: String = "results"): List<Release> = o[key].arr().mapNotNull { it.obj()?.let(::from) }
    }
}

/** A group in "Complete seasons": what the releases in it cover. */
data class ReleaseGroup(val key: String, val label: String, val full: Boolean, val results: List<Release>) {
    companion object {
        fun list(o: JsonObject): List<ReleaseGroup> = o["groups"].arr().mapNotNull { g ->
            val go = g.obj() ?: return@mapNotNull null
            ReleaseGroup(go.s("key") ?: return@mapNotNull null, go.s("label") ?: "", go["full"].bool(), Release.list(go))
        }
    }
}

/** An aired episode (missing from the server, or every episode for a show that isn't on it). */
data class AiredEpisode(val season: Int, val episode: Int, val title: String, val airDate: String?, val isNew: Boolean) {
    val key: String get() = "s${season}e$episode"
    val code: String get() = "S%02dE%02d".format(season, episode)

    companion object {
        fun list(o: JsonObject): List<AiredEpisode> = o["missing"].arr().mapNotNull { m ->
            val mo = m.obj() ?: return@mapNotNull null
            AiredEpisode(mo["season"].int() ?: return@mapNotNull null, mo["episode"].int() ?: return@mapNotNull null, mo.s("title") ?: "", mo.s("airDate"), mo["new"].bool())
        }
    }
}

private val COMPLETE_RX = Regex("""\b(?:complete[ ._-]?series|the[ ._-]?complete|all[ ._-]?seasons|S\d{1,3}[ ._-]*(?:-|to)[ ._-]*S\d{1,3}|seasons?[ ._-]*\d{1,3}[ ._-]*(?:-|to)[ ._-]*\d{1,3})\b""", RegexOption.IGNORE_CASE)
private val EP_RX = Regex("""\bS\d{1,3}[ ._-]?E\d{1,4}\b|\b\d{1,2}x\d{2,3}\b""", RegexOption.IGNORE_CASE)
private val SEASON_RX = Regex("""\bS\d{1,3}\b|\bseason[ ._-]?\d{1,3}\b""", RegexOption.IGNORE_CASE)
private val COMPLETE_WORD = Regex("""\bcomplete\b""", RegexOption.IGNORE_CASE)

/** The same rule as the web app and the Rust core (src/reltags.rs), for rows from a Python core that sends names only. */
fun packOf(name: String): String {
    val t = name.replace('_', '.')
    return when {
        COMPLETE_RX.containsMatchIn(t) -> "Complete series"
        EP_RX.containsMatchIn(t) -> "Single episodes"
        SEASON_RX.containsMatchIn(t) -> "Season pack"
        COMPLETE_WORD.containsMatchIn(t) -> "Complete series"
        else -> ""
    }
}

enum class ReleaseSort(val label: String) { Best("Best match"), Seeders("Most seeders"), Largest("Largest"), Smallest("Smallest"), Newest("Newest") }

/** The filter chips over a result list. `null` = Any. */
data class ReleaseFilters(
    val resolution: String? = null, val source: String? = null, val hdr: String? = null, val audio: String? = null,
    val sort: ReleaseSort = ReleaseSort.Best, val minSeeders: Int = 0, val maxGb: Int = 0, val indexer: String? = null,
    /** Series only: "Season pack", "Single episodes" or "Complete series". */
    val pack: String? = null, val codec: String? = null,
    /** Quality filters are preferences (best available at or below what you picked); the keys here must match exactly. */
    val strict: Set<String> = emptySet(),
) {
    /** Ranks per quality key, smaller = better, or null when a strict filter rules the release out. Nothing picked = best first. */
    fun quality(t: ReleaseTags): List<Int>? = RankKeys.map { k -> rank(k, t) ?: return null }

    fun rank(key: String, t: ReleaseTags): Int? {
        val want = when (key) { "resolution" -> resolution; "source" -> source; "hdr" -> hdr; "audio" -> audio; else -> codec }
        val have: List<String> = when (key) {
            "resolution" -> listOfNotNull(t.resolution); "source" -> listOfNotNull(t.source)
            "hdr" -> t.hdr.ifEmpty { listOf("SDR") }; "audio" -> t.audio; else -> listOfNotNull(t.codec)
        }
        val order = Order[key].orEmpty()
        val n = order.size
        val best = have.map { order.indexOf(it) }.filter { it >= 0 }.minOrNull() ?: n
        if (want == null) return if (n > 0) best else 0
        if (want in have || (key == "hdr" && want == "HDR" && have.any { it != "SDR" })) return 0
        if (key in strict) return null
        // another HDR flavour (DV for HDR10+, say) still counts as HDR; a remux is a Blu-ray
        if (key == "hdr" && want != "SDR" && have.any { it != "SDR" }) return 0
        if (key == "source" && want == "BluRay" && "Remux" in have) return 0
        if (n == 0) return 1
        val p = order.indexOf(want).coerceAtLeast(0)
        return if (best > p) best - p else n + 1 + (p - best)
    }

    /** Whether any quality filter is picked (then rows show "Best match" or why they're only an alternative). */
    val picked: Boolean get() = resolution != null || source != null || hdr != null || audio != null || codec != null

    /** One rank per quality filter that's picked (0 = matches); orders results before the chosen sort. */
    fun matchOf(t: ReleaseTags): List<Int> = RankKeys.filter { want(it) != null }.map { rank(it, t) ?: 0 }

    /** Why a release isn't an exact match, e.g. "1080p instead of 4K", "WEB-DL instead of BluRay". */
    fun missOf(t: ReleaseTags): List<String> = RankKeys.filter { want(it) != null && (rank(it, t) ?: 0) > 0 }.map { k ->
        val have = when (k) { "resolution" -> listOfNotNull(t.resolution); "source" -> listOfNotNull(t.source); "hdr" -> t.hdr.ifEmpty { listOf("SDR") }; "audio" -> t.audio; else -> listOfNotNull(t.codec) }
        val order = Order[k].orEmpty()
        val got = have.minByOrNull { order.indexOf(it).let { i -> if (i < 0) 99 else i } } ?: "unknown $k"
        "$got instead of ${want(k)}"
    }

    private fun want(key: String): String? = when (key) { "resolution" -> resolution; "source" -> source; "hdr" -> hdr; "audio" -> audio; else -> codec }

    /** The picture filters this release falls short of (shown as a "Next best" badge). */
    fun shortOf(t: ReleaseTags): List<String> = listOf("resolution", "source", "hdr").filter { k -> (rank(k, t) ?: 0) in 1..Order.getValue(k).size && when (k) { "resolution" -> resolution; "source" -> source; else -> hdr } != null }

    /** Which preset these filters are, if any. */
    val preset: ReleasePreset? get() = ReleasePreset.values().firstOrNull { it.apply(ReleaseFilters(sort = sort, minSeeders = minSeeders, indexer = indexer, pack = pack)) == copy(strict = strictSet) }

    /** How many of the "More filters" are set (shown on the button). */
    val moreCount: Int get() = (if (minSeeders > 0) 1 else 0) + (if (maxGb > 0) 1 else 0) + (if (indexer != null) 1 else 0) + (if (codec != null) 1 else 0) + (if (strictSet.isNotEmpty()) 1 else 0)
    /** The "must match exactly" keys that still have something picked. */
    val strictSet: Set<String> get() = strict.filter { k -> when (k) { "resolution" -> resolution; "source" -> source; "hdr" -> hdr; "audio" -> audio; else -> codec } != null }.toSet()
    val any: Boolean get() = resolution != null || source != null || hdr != null || audio != null || pack != null || moreCount > 0

    /** Saved per profile on this device (the indexer isn't: it depends on what's on screen). */
    fun encode(): String = listOf("resolution" to resolution, "source" to source, "hdr" to hdr, "audio" to audio, "pack" to pack, "codec" to codec,
        "sort" to sort.name, "minSeeders" to minSeeders.takeIf { it > 0 }?.toString(), "maxGb" to maxGb.takeIf { it > 0 }?.toString(), "strict" to strictSet.sorted().joinToString(",").ifEmpty { null })
        .filter { it.second != null }.joinToString(";") { it.first + "=" + it.second!!.replace(";", "") }

    fun apply(list: List<Release>): List<Release> {
        val kept = list.filter { r ->
            quality(r.tags) != null &&
                (minSeeders <= 0 || (r.seeders ?: 0) >= minSeeders) &&
                (maxGb <= 0 || (r.size ?: 0L) <= maxGb * 1_000_000_000L) &&
                (indexer == null || r.indexer == indexer) &&
                (pack == null || r.pack == pack)
        }
        // closeness to what's picked always comes first; the chosen sort only orders equally close releases
        val m = kept.associateWith { matchOf(it.tags) }
        val q = kept.associateWith { quality(it.tags)!! }
        fun cmp(a: List<Int>, b: List<Int>) = a.zip(b).firstOrNull { it.first != it.second }?.let { it.first - it.second } ?: 0
        val within: Comparator<Release> = when (sort) {
            ReleaseSort.Best -> Comparator { a, b -> cmp(q.getValue(a), q.getValue(b)).takeIf { it != 0 } ?: ((b.seeders ?: -1) - (a.seeders ?: -1)) }
            ReleaseSort.Seeders -> compareByDescending { it.seeders ?: -1 }
            ReleaseSort.Largest -> compareByDescending { it.size ?: -1L }
            ReleaseSort.Smallest -> compareBy { it.size ?: Long.MAX_VALUE }
            ReleaseSort.Newest -> compareByDescending { it.date ?: "" }
        }
        return kept.sortedWith(Comparator<Release> { a, b -> cmp(m.getValue(a), m.getValue(b)) }.then(within))
    }

    companion object {
        fun decode(s: String?): ReleaseFilters {
            if (s.isNullOrBlank()) return ReleaseFilters()
            val m = s.split(';').mapNotNull { kv -> kv.indexOf('=').takeIf { it > 0 }?.let { kv.substring(0, it) to kv.substring(it + 1) } }.toMap()
            fun pick(k: String, allowed: List<String>) = m[k]?.takeIf { it in allowed }
            return ReleaseFilters(
                resolution = pick("resolution", Resolutions), source = pick("source", Sources), hdr = pick("hdr", Hdrs), audio = pick("audio", Audios),
                pack = pick("pack", Packs), codec = pick("codec", Codecs), sort = ReleaseSort.values().firstOrNull { it.name == m["sort"] } ?: ReleaseSort.Best,
                minSeeders = m["minSeeders"]?.toIntOrNull() ?: 0, maxGb = m["maxGb"]?.toIntOrNull() ?: 0,
                strict = m["strict"].orEmpty().split(',').filter { it in RankKeys }.toSet(),
            )
        }
        val Packs = listOf("Season pack", "Single episodes", "Complete series")
        val Codecs = listOf("HEVC", "AV1", "H.264")
        val Resolutions = listOf("4K", "1080p", "720p", "SD")
        val Sources = listOf("Remux", "BluRay", "WEB-DL", "WEBRip", "HDTV")
        val Hdrs = listOf("HDR", "DV", "SDR")
        val Audios = listOf("Atmos", "TrueHD", "DTS-HD", "DD+", "AAC")
        val RankKeys = listOf("resolution", "source", "hdr", "audio", "codec")
        /** Best first, so "nothing picked" means the highest quality there is. */
        val Order = mapOf(
            "resolution" to Resolutions,
            "source" to listOf("Remux", "BluRay", "WEB-DL", "WEBRip", "WEB", "HDTV", "DVD", "CAM"),
            "hdr" to listOf("DV", "HDR10+", "HDR", "SDR"),
            "audio" to listOf("Atmos", "TrueHD", "DTS-HD", "DTS", "DD+", "DD", "FLAC", "AAC"),
        )
    }
}

/** Quick choices over the filter bar, the same three as the web app. */
enum class ReleasePreset(val label: String, val hint: String) {
    Best("Best quality", "The highest quality there is"),
    Balanced("Balanced", "1080p, up to 4 GB a file"),
    Save("Save space", "720p, small HEVC files");

    /** These filters with the preset's quality choices (keeps sort, seeders, indexer and pack). */
    fun apply(f: ReleaseFilters): ReleaseFilters {
        val base = f.copy(resolution = null, source = null, hdr = null, audio = null, codec = null, maxGb = 0, strict = emptySet())
        return when (this) {
            Best -> base
            Balanced -> base.copy(resolution = "1080p", maxGb = 4)
            Save -> base.copy(resolution = "720p", codec = "HEVC", maxGb = 2)
        }
    }
}

fun sizeText(n: Long?): String = when {
    n == null || n <= 0 -> "—"
    n >= 1_000_000_000_000L -> "%.1f TB".format(n / 1e12)
    n >= 1_000_000_000L -> "%.1f GB".format(n / 1e9)
    else -> "${n / 1_000_000} MB"
}

/** Only well-formed BitTorrent magnet links are ever handed to another app. */
fun isMagnet(s: String?): Boolean = s != null && Regex("^magnet:\\?xt=urn:bt(ih|mh):[A-Za-z0-9]+(&.*)?$").matches(s)
