package app.nimbus.android.local

/**
 * Works out what a video file is from its name and folders: a film ("Dune (2021).mkv") or an episode
 * ("Fool.Night.S01E02.1080p.WEB.mkv", "Season 2/03 - Title.mkv", "[Group] Show - 07 (1080p).mkv").
 * The essentials of the server's rules, in pure Kotlin so they're unit-tested on the JVM. The embedded Rust core
 * (server-rs built for Android) will replace this together with the rest of the local backend.
 */
object NameParser {
    val VIDEO = setOf("mkv", "mp4", "m4v", "avi", "mov", "webm", "ts", "mpg", "mpeg", "wmv", "m2ts")

    data class Parsed(val show: Boolean, val title: String, val year: Int?, val season: Int = 0, val episode: Int = 0, val episodeTitle: String = "")

    private val JUNK = Regex(
        """(?i)(^|[ ._\-(\[])(2160p|1080p|1080i|720p|576p|480p|4k|uhd|hdr10\+?|hdr|dv|dovi|dolby|bluray|blu-ray|brrip|bdrip|bdremux|remux|web-?dl|webrip|web|hdtv|dvdrip|dvd|x264|x265|h\.?264|h\.?265|hevc|avc|av1|aac|ac3|e-?ac-?3|ddp?\d?(\.\d)?|dts(-?hd)?|truehd|atmos|flac|10bit|8bit|proper|repack|extended|unrated|remastered|imax|multi|dual|nf|amzn|dsnp|hmax|atvp)($|[ ._\-)\]]).*$""",
    )
    private val SXXEYY = Regex("""(?i)(?:^|[ ._\-\[(])S(\d{1,2})[ ._\-]*E(\d{1,3})(?:[ ._\-]*E?\d{1,3})*""")
    private val NXNN = Regex("""(?i)(?:^|[ ._\-\[(])(\d{1,2})x(\d{2,3})(?=$|[ ._\-\])])""")
    private val SEASON_DIR = Regex("""(?i)^(?:season|series|staffel|s)[ ._\-]*(\d{1,2})$""")
    private val SPECIALS_DIR = Regex("""(?i)^(specials?|extras?|s00|season[ ._\-]*0+)$""")
    private val EP_WORD = Regex("""(?i)(?:^|[ ._\-])(?:episode|ep|e)[ ._\-]*(\d{1,3})(?=$|[ ._\-])""")
    private val LEADING_NUM = Regex("""^(\d{1,3})(?=$|[ ._\-])""")
    private val ANIME = Regex("""^\[[^\]]*]\s*(.+?)\s+-\s+(\d{1,3})(?:v\d)?(?=$|[ ._\-\[(])""")
    private val YEAR = Regex("""(?:^|[ ._\-(\[])((?:19|20)\d{2})(?=$|[ ._\-)\]])""")
    private val GENERIC_DIRS = setOf("movies", "films", "film", "movie", "shows", "tv", "tv shows", "series", "download", "downloads", "video", "videos", "media", "cinema", "anime", "new")

    /** "The.Long.Orbit" -> "The Long Orbit"; drops [groups], release tags and stray separators. */
    fun clean(raw: String): String {
        var s = raw.replace(Regex("""\[[^\]]*]"""), " ")
        s = JUNK.replace(s, " ")
        val dotted = !s.contains(' ')       // dots are word separators only in "Scene.Style.Names"; "Vol. 1 & 2" keeps its dot
        s = if (dotted) s.replace('.', ' ').replace('_', ' ') else s.replace('_', ' ')
        s = s.replace(Regex("""\(\s*\)"""), " ").replace(Regex("""\s+"""), " ").trim().trim('-', '.', ' ')
        return s
    }

    private fun yearIn(s: String): Pair<Int, IntRange>? = YEAR.findAll(s).lastOrNull()?.let { m -> m.groupValues[1].toInt() to m.groups[1]!!.range }

    private fun titleAndYear(raw: String): Pair<String, Int?> {
        val y = yearIn(raw)
        // a year at the very start is part of the name ("2001 A Space Odyssey"), not the release year
        if (y != null && y.second.first > 1) return clean(raw.substring(0, y.second.first).trimEnd('(', '[', ' ', '.', '-', '_')) to y.first
        return clean(raw) to null
    }

    /** `relPath`: folders and file name inside a library folder, '/' separated, e.g. "Fool Night/Season 1/Fool Night S01E02.mkv". */
    fun parse(relPath: String): Parsed? {
        val parts = relPath.split('/').filter { it.isNotBlank() }
        val file = parts.lastOrNull() ?: return null
        val ext = file.substringAfterLast('.', "").lowercase()
        if (ext !in VIDEO) return null
        val base = file.substringBeforeLast('.')
        if (Regex("""(?i)(^|[ ._\-])sample($|[ ._\-])""").containsMatchIn(base)) return null
        val dirs = parts.dropLast(1)
        val seasonDirIdx = dirs.indexOfLast { SEASON_DIR.matches(it.trim()) || SPECIALS_DIR.matches(it.trim()) }
        val seasonFromDir = if (seasonDirIdx >= 0) (SEASON_DIR.matchEntire(dirs[seasonDirIdx].trim())?.groupValues?.get(1)?.toInt() ?: 0) else null
        val showDir = (if (seasonDirIdx > 0) dirs[seasonDirIdx - 1] else if (seasonDirIdx < 0) dirs.lastOrNull() else null)?.takeIf { it.lowercase() !in GENERIC_DIRS }

        fun episode(season: Int, ep: Int, before: String, after: String): Parsed {
            val fromName = titleAndYear(before).first
            val title = (showDir?.let { titleAndYear(it).first }?.takeIf { it.isNotBlank() } ?: fromName).ifBlank { fromName }
            return Parsed(true, title.ifBlank { "Unknown show" }, null, season, ep, clean(after.trimStart(' ', '.', '-', '_')))
        }

        SXXEYY.find(base)?.let { m -> return episode(m.groupValues[1].toInt(), m.groupValues[2].toInt(), base.substring(0, m.range.first), base.substring(m.range.last + 1)) }
        NXNN.find(base)?.let { m -> return episode(m.groupValues[1].toInt(), m.groupValues[2].toInt(), base.substring(0, m.range.first), base.substring(m.range.last + 1)) }
        ANIME.find(base)?.let { m ->
            val t = showDir?.let { titleAndYear(it).first }?.takeIf { it.isNotBlank() } ?: clean(m.groupValues[1])
            return Parsed(true, t, null, seasonFromDir ?: 1, m.groupValues[2].toInt(), "")
        }
        if (seasonFromDir != null && showDir != null) {
            val m = EP_WORD.find(base) ?: LEADING_NUM.find(base)
            if (m != null) return Parsed(true, titleAndYear(showDir).first, null, seasonFromDir, m.groupValues[1].toInt(), clean(base.substring(m.range.last + 1).trimStart(' ', '.', '-', '_')))
        }
        // a film: prefer the file's own name; fall back to its folder when the file name has no year but the folder does
        val (t, y) = titleAndYear(base)
        val parent = dirs.lastOrNull()?.takeIf { it.lowercase() !in GENERIC_DIRS }
        if (y == null && parent != null) { val (pt, py) = titleAndYear(parent); if (py != null && pt.isNotBlank()) return Parsed(false, pt, py) }
        return Parsed(false, t.ifBlank { clean(base).ifBlank { base } }, y)
    }
}
