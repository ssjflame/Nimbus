package app.nimbus.android.data

/**
 * Preferred audio language, the same rules as the web's lang.js (synced profile prefs):
 *   audioLangOrder ["orig", "jpn", "eng"]  first language the file has wins ("orig" = the title's original language)
 *   animeOriginal  true                    Japanese and Korean titles prefer original audio even if English is higher
 *   perShowAudio   {"tv:123": "jpn"}       the language last picked for that show
 *   autoSubsForForeignAudio true           subtitles in your language when the audio isn't in it
 * Codes are ISO 639-2 ("jpn", "eng"), what media files carry; 2-letter codes and display names are mapped.
 */
object AudioLang {
    private val TWO_TO_THREE = mapOf(
        "en" to "eng", "ja" to "jpn", "ko" to "kor", "zh" to "zho", "fr" to "fra", "de" to "deu", "es" to "spa", "it" to "ita",
        "pt" to "por", "ru" to "rus", "hi" to "hin", "ar" to "ara", "nl" to "nld", "sv" to "swe", "no" to "nor", "nb" to "nor",
        "da" to "dan", "fi" to "fin", "pl" to "pol", "tr" to "tur", "th" to "tha", "id" to "ind", "vi" to "vie", "he" to "heb",
        "iw" to "heb", "in" to "ind", "el" to "ell", "cs" to "ces", "hu" to "hun", "ro" to "ron", "uk" to "ukr", "ta" to "tam",
        "te" to "tel", "ms" to "msa", "tl" to "tgl", "fa" to "fas", "bn" to "ben",
    )
    private val B_TO_T = mapOf("chi" to "zho", "fre" to "fra", "ger" to "deu", "dut" to "nld", "gre" to "ell", "cze" to "ces",
        "rum" to "ron", "per" to "fas", "may" to "msa")
    private val NAMES = mapOf(
        "eng" to "English", "jpn" to "Japanese", "kor" to "Korean", "zho" to "Chinese", "fra" to "French", "deu" to "German",
        "spa" to "Spanish", "ita" to "Italian", "por" to "Portuguese", "rus" to "Russian", "hin" to "Hindi", "ara" to "Arabic",
        "nld" to "Dutch", "swe" to "Swedish", "nor" to "Norwegian", "dan" to "Danish", "fin" to "Finnish", "pol" to "Polish",
        "tur" to "Turkish", "tha" to "Thai", "ind" to "Indonesian", "vie" to "Vietnamese", "heb" to "Hebrew", "ell" to "Greek",
        "ces" to "Czech", "hun" to "Hungarian", "ron" to "Romanian", "ukr" to "Ukrainian", "tam" to "Tamil", "tel" to "Telugu",
        "msa" to "Malay", "tgl" to "Tagalog", "fas" to "Persian", "ben" to "Bengali",
    )
    private val NAME_TO_CODE = NAMES.entries.associate { it.value.lowercase() to it.key }

    /** "ja", "jpn", "Japanese", "ja-JP" → "jpn"; unknown / undetermined → "". */
    fun norm(code: String?): String {
        var k = code?.trim()?.lowercase() ?: return ""
        if (k.isEmpty() || k in setOf("und", "unk", "mul", "zxx")) return ""
        if (k.length > 3 && (k[2] == '-' || k[2] == '_')) k = k.substring(0, 2)       // BCP-47 "ja-JP" from the player
        if (k.length == 2) return TWO_TO_THREE[k] ?: k
        B_TO_T[k]?.let { return it }
        NAME_TO_CODE[k]?.let { return it }
        return if (k.length == 3) k else NAME_TO_CODE[k.split(' ', '(').first()] ?: k
    }

    fun name(code: String?): String = NAMES[norm(code)] ?: code?.uppercase().orEmpty()

    data class Prefs(val order: List<String> = listOf("orig"), val animeOriginal: Boolean = true,
                     val perShow: Map<String, String> = emptyMap(), val autoSubs: Boolean = true, val subLang: String = "eng")

    /** "tv:<tmdb>" for shows (the web's key), else "" (films have no series memory). */
    fun showKey(isShow: Boolean, tmdbId: Int?, libId: String): String =
        if (!isShow) "" else if (tmdbId != null) "tv:$tmdbId" else "lib:$libId"

    /** Audio languages to try, in order, for a title with original language [origLang] (code or display name). */
    fun wanted(p: Prefs, origLang: String?, genres: List<String>, showKey: String): List<String> {
        val orig = norm(origLang).ifEmpty { if (genres.any { it.equals("anime", true) }) "jpn" else "" }
        val out = ArrayList<String>()
        fun push(c: String) { val n = if (c == "orig") orig else norm(c); if (n.isNotEmpty() && n !in out) out += n }
        if (showKey.isNotEmpty()) p.perShow[showKey]?.let { push(it) }
        if (p.animeOriginal && (orig == "jpn" || orig == "kor")) push("orig")
        p.order.forEach { push(it) }
        return out
    }

    data class Track<K>(val key: K, val lang: String?, val label: String)

    /** The best track for [langs] (commentary tracks only if nothing else matches), or null to keep the file's default. */
    fun <K> pick(tracks: List<Track<K>>, langs: List<String>): K? {
        if (tracks.size < 2) return null
        val comm = Regex("commentary|director", RegexOption.IGNORE_CASE)
        for (l in langs) {
            val hits = tracks.filter { norm(it.lang) == l }
            val best = hits.firstOrNull { !comm.containsMatchIn(it.label) } ?: hits.firstOrNull()
            if (best != null) return best.key
        }
        return null
    }

    /** Remember [lang] for this show (keeps the map to 400 shows, like the web). */
    fun remember(perShow: Map<String, String>, showKey: String, lang: String?): Map<String, String>? {
        val l = norm(lang)
        if (showKey.isEmpty() || l.isEmpty() || perShow[showKey] == l) return null
        val m = LinkedHashMap(perShow); m.remove(showKey); m[showKey] = l
        while (m.size > 400) m.remove(m.keys.first())
        return m
    }

    /** Should subtitles in your language come on for audio in [audioLang]? (false when unknown or already your language) */
    fun wantsSubs(p: Prefs, audioLang: String?): Boolean { val a = norm(audioLang); return p.autoSubs && a.isNotEmpty() && a != norm(p.subLang) }
}
