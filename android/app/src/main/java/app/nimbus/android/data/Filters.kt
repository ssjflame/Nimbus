package app.nimbus.android.data

import kotlinx.serialization.json.JsonObject

/**
 * The web's browse filters (server/static/filters.js + app.js's filter bar), for Home and the "View more" grids:
 * genres (include / exclude), sub-genres, age rating, year, length, language, country, status, score and franchise.
 * The query string is the same one the web sends to `/api/catalog/filter` and `/api/library/filter`
 * (server/API_NOTES.md "Filters"), so both cores answer it. Pure Kotlin: tested on the JVM.
 */
data class BrowseFilter(
    val type: String = "all",                 // all | movie | show
    val genres: List<String> = emptyList(),
    val exclude: List<String> = emptyList(),
    val subs: List<String> = emptyList(),
    val subsEx: List<String> = emptyList(),
    val certs: List<String> = emptyList(),
    val yFrom: String = "",
    val yTo: String = "",
    val runtime: String = "",
    val lang: String = "",
    val country: String = "",
    val score: Int = 0,
    val status: List<String> = emptyList(),
    val franchise: String = "",
    val franchiseName: String = "",
    val sort: String = "popular",              // popular | rated | new | az
) {
    /** Anything beyond the Shows / Films choice is set. */
    val active: Boolean get() = genres.isNotEmpty() || exclude.isNotEmpty() || subs.isNotEmpty() || subsEx.isNotEmpty() ||
        certs.isNotEmpty() || yFrom.isNotEmpty() || yTo.isNotEmpty() || runtime.isNotEmpty() || lang.isNotEmpty() ||
        country.isNotEmpty() || score > 0 || status.isNotEmpty() || franchise.isNotEmpty()

    /** How many filters are on (the number on the Filters button). */
    val count: Int get() = genres.size + exclude.size + subs.size + subsEx.size + certs.size +
        (if (yFrom.isNotEmpty() || yTo.isNotEmpty()) 1 else 0) + (if (runtime.isNotEmpty()) 1 else 0) +
        (if (lang.isNotEmpty()) 1 else 0) + (if (country.isNotEmpty()) 1 else 0) + (if (score > 0) 1 else 0) +
        status.size + (if (franchise.isNotEmpty()) 1 else 0)

    fun cleared() = BrowseFilter(type = type, sort = sort)

    /** Tap a genre once to include it, again to exclude it, a third time to clear it (the web's rule). */
    fun cycleGenre(g: String): BrowseFilter = when (g) {
        in genres -> copy(genres = genres - g, exclude = exclude + g)
        in exclude -> copy(exclude = exclude - g)
        else -> copy(genres = genres + g)
    }
    fun cycleSub(k: String): BrowseFilter = when (k) {
        in subs -> copy(subs = subs - k, subsEx = subsEx + k)
        in subsEx -> copy(subsEx = subsEx - k)
        else -> copy(subs = subs + k)
    }
    fun toggleCert(c: String) = copy(certs = if (c in certs) certs - c else certs + c)
    fun toggleStatus(s: String) = copy(status = if (s in status) status - s else status + s)
    /** "2010" → 2010–2019; "old" → up to 1969; picking the same decade again clears it. */
    fun toggleDecade(d: String): BrowseFilter {
        val (lo, hi) = decadeRange(d)
        return if (yFrom == lo && yTo == hi) copy(yFrom = "", yTo = "") else copy(yFrom = lo, yTo = hi)
    }
    fun decadeOn(d: String): Boolean = decadeRange(d).let { (lo, hi) -> yFrom == lo && yTo == hi }

    /** The extra parameters for `/api/catalog/filter` and `/api/library/filter` (no leading `&`, no type/sort/page). */
    fun params(): String {
        val p = ArrayList<String>()
        fun add(k: String, v: String) { if (v.isNotEmpty()) p.add("$k=${enc(v)}") }
        add("genres", genres.joinToString(","))
        add("exclude", exclude.joinToString(","))
        add("franchise", franchise)
        add("cert", certs.joinToString(","))
        add("sub", subs.joinToString(","))
        add("subExclude", subsEx.joinToString(","))
        add("from", yFrom); add("to", yTo)
        add("runtime", runtime); add("lang", lang); add("country", country)
        if (score > 0) add("score", score.toString())
        add("status", status.joinToString(","))
        return p.joinToString("&")
    }

    fun catalogPath(page: Int): String {
        val extra = params()
        return "/api/catalog/filter?type=${enc(type)}&sort=${enc(sort)}&page=$page" + (if (extra.isNotEmpty()) "&$extra" else "")
    }
    fun libraryPath(): String {
        val extra = params()
        return "/api/library/filter" + (if (extra.isNotEmpty()) "?$extra" else "")
    }

    /**
     * A lenient local check, for titles already on screen (a "View more" grid's row, the library before the server
     * has answered): only rejects on data the title actually carries, like the web's NimbusFilters.match.
     * Sub-genres, language and country need TMDB details, so they're left to the server.
     */
    fun matches(t: Title): Boolean {
        if (type == "movie" && t.isShow) return false
        if (type == "show" && !t.isShow) return false
        // TMDB names TV genres differently ("Action & Adventure", "Sci-Fi & Fantasy"): compare the parts, so "Action" matches both
        val has = genreParts(t.genres)
        if (genres.isNotEmpty() && t.genres.isNotEmpty() && genres.any { g -> genreParts(listOf(g)).none { it in has } }) return false
        if (exclude.isNotEmpty() && exclude.any { g -> genreParts(listOf(g)).any { it in has } }) return false
        if (certs.isNotEmpty()) { val c = normCert(t.ageRating); if (c.isNotEmpty() && c !in certs) return false }
        val y = t.year
        if (yFrom.isNotEmpty() && (y == null || y < (yFrom.toIntOrNull() ?: 0))) return false
        if (yTo.isNotEmpty() && (y == null || y > (yTo.toIntOrNull() ?: 9999))) return false
        if (runtime.isNotEmpty()) {
            val r = RUNTIMES.firstOrNull { it.key == runtime }
            if (r != null) {
                if (r.tv != t.isShow) return false          // a film length hides shows and vice versa
                val m = t.runtime ?: 0
                if (m > 0 && (m < r.lo || m > r.hi)) return false
            }
        }
        if (score > 0) { val s = t.rating ?: 0.0; if (s > 0 && s < score) return false }
        if (status.isNotEmpty()) {
            val upcoming = !t.available && !t.released
            val ok = status.any { s -> when (s) { "released" -> !upcoming; "upcoming" -> upcoming; "ongoing", "ended" -> t.isShow && !upcoming; else -> true } }
            if (!ok) return false
        }
        return true
    }

    companion object {
        /** Genre names as comparable parts: "Action & Adventure" → action, adventure; "Sci-Fi" → science fiction. */
        fun genreParts(gs: List<String>): Set<String> = gs.flatMap { it.split("&", "/", ",") }
            .map { it.trim().lowercase().let { g -> if (g == "sci-fi") "science fiction" else g } }.filter { it.isNotEmpty() }.toSet()
        val CERTS = listOf("U", "PG", "12", "15", "18")
        val DECADES = listOf("2020", "2010", "2000", "1990", "1980", "1970", "old")
        data class Runtime(val key: String, val label: String, val lo: Int, val hi: Int, val tv: Boolean)
        val RUNTIMES = listOf(
            Runtime("lt90", "Under 90 min", 0, 89, false), Runtime("90-120", "90–120 min", 90, 120, false),
            Runtime("120-150", "2–2½ hours", 120, 150, false), Runtime("gt150", "Over 2½ hours", 151, 9999, false),
            Runtime("lt30", "Under 30 min", 0, 29, true), Runtime("30-60", "30–60 min", 30, 60, true), Runtime("gt60", "Over an hour", 61, 9999, true),
        )
        val STATUSES = listOf("released" to "Released", "upcoming" to "Coming soon", "ongoing" to "Ongoing series", "ended" to "Ended series")
        val SCORES = listOf(0, 6, 7, 8)
        val SORTS = listOf("popular" to "Popular", "rated" to "Top rated", "new" to "Newest", "az" to "A–Z")

        fun decadeRange(d: String): Pair<String, String> = if (d == "old") "" to "1969" else d to ((d.toIntOrNull() ?: 0) + 9).toString()
        fun decadeLabel(d: String) = if (d == "old") "Older" else "${d}s"

        /** UK age ratings, as the web normalises them (12A → 12, PG-13 → 12, R → 15, TV-MA → 18…). */
        fun normCert(c0: String?): String {
            val c = (c0 ?: "").uppercase().trim()
            if (c.isEmpty()) return ""
            if (c == "12A") return "12"
            if (c in CERTS) return c
            return mapOf("G" to "U", "TV-Y" to "U", "TV-G" to "U", "TV-Y7" to "PG", "TV-PG" to "PG", "PG-13" to "12", "TV-14" to "12",
                "R" to "15", "NC-17" to "18", "TV-MA" to "18", "R18" to "18")[c] ?: ""
        }
    }
}

/** What `/api/genres` offers: the base genres plus sub-genres merged into one alphabetical list (like the web), and
 *  the languages / countries the server knows. Falls back to sensible lists when the server can't say. */
data class FilterOptions(
    val genres: List<GenreOption>,
    val languages: List<Pair<String, String>>,
    val countries: List<Pair<String, String>>,
) {
    data class GenreOption(val id: String, val name: String, val sub: Boolean)

    companion object {
        val BASE_GENRES = listOf("Action", "Adventure", "Animation", "Anime", "Comedy", "Crime", "Documentary", "Drama", "Family",
            "Fantasy", "History", "Horror", "Music", "Mystery", "Romance", "Science Fiction", "Thriller", "War", "Western")
        val LANGS = listOf("en" to "English", "ko" to "Korean", "ja" to "Japanese", "fr" to "French", "es" to "Spanish", "de" to "German",
            "it" to "Italian", "hi" to "Hindi", "zh" to "Chinese", "pt" to "Portuguese", "sv" to "Swedish", "da" to "Danish", "no" to "Norwegian", "tr" to "Turkish")
        val COUNTRIES = listOf("GB" to "UK", "US" to "USA", "KR" to "South Korea", "JP" to "Japan", "FR" to "France", "ES" to "Spain", "DE" to "Germany", "IN" to "India")
        val DEFAULT = FilterOptions(BASE_GENRES.map { GenreOption(it, it, false) }, LANGS, COUNTRIES)

        private fun slug(s: String) = s.lowercase().replace(Regex("[^a-z0-9]+"), "-").trim('-')

        fun from(o: JsonObject?): FilterOptions {
            if (o == null) return DEFAULT
            val base = o["genres"].arr().mapNotNull { it.str() }.ifEmpty { BASE_GENRES }
            val lower = base.map { it.lowercase() }.toSet()
            val out = base.map { GenreOption(it, it, false) }.toMutableList()
            for (x in o["subgenres"].arr()) {
                val name0 = x.str() ?: x.obj()?.let { it.s("name") ?: it.s("key") } ?: continue
                val key = x.obj()?.s("key") ?: slug(name0)
                val parts = name0.split(" / ").map { it.trim() }
                if (name0.lowercase() in lower || (parts.size == 1 && parts[0].lowercase() in lower)) continue     // e.g. Anime, War
                val name = if (parts.size > 1 && parts[0].lowercase() in lower) parts.drop(1).joinToString(" / ") else name0
                if (name.lowercase() in lower || out.any { it.name.equals(name, true) }) continue
                out.add(GenreOption(key, name, true))
            }
            val short = mapOf("United Kingdom" to "UK", "United States" to "USA")
            val langs = o["languages"].arr().mapNotNull { l -> l.obj()?.let { (it.s("code") ?: return@let null) to (it.s("name") ?: it.s("code")!!) } }
            val countries = o["countries"].arr().mapNotNull { c -> c.obj()?.let { (it.s("code") ?: return@let null) to (it.s("name")?.let { n -> short[n] ?: n } ?: it.s("code")!!) } }
            return FilterOptions(out.sortedBy { it.name.lowercase() }, langs.ifEmpty { LANGS }, countries.ifEmpty { COUNTRIES })
        }
    }
}
