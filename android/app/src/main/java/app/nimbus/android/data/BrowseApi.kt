package app.nimbus.android.data

import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put

/* Browse filters, linked-device versions / hiding, recommendation settings and activity: the same endpoints the web
   uses (filters.js, linked.js, recs.js, parental.js), answered the same way by the Python and Rust servers. */

/** `/api/genres` (cached for the app's life once it answered). */
@Volatile private var optionsCache: FilterOptions? = null
suspend fun NimbusApi.filterOptions(): FilterOptions {
    optionsCache?.let { return it }
    return try { FilterOptions.from(get("/api/genres")).also { optionsCache = it } } catch (e: Exception) { FilterOptions.DEFAULT }
}

/** One page of the catalogue matching [f] → (titles, total pages). `error: "no_key"` (no TMDB key) reads as no pages. */
suspend fun NimbusApi.catalogFilterPage(f: BrowseFilter, page: Int): Pair<List<Title>, Int> {
    val o = get(f.catalogPath(page))
    if (o.s("error") != null) return emptyList<Title>() to 0
    return o["results"].arr().mapNotNull { it.obj()?.let(Title::from) } to (o["total_pages"].int() ?: 1)
}

/** The library titles matching [f] (ids), and how many are left out because their details aren't known yet. */
suspend fun NimbusApi.libraryFilterIds(f: BrowseFilter): Pair<Set<String>, Int> {
    val o = get(f.libraryPath())
    return o["ids"].arr().mapNotNull { it.str() }.toSet() to (o["pending"].int() ?: 0)
}

/** Franchises (film series and universes): the full list, then search. Each is (key, name). */
suspend fun NimbusApi.franchises(): List<Pair<String, String>> = try {
    get("/api/franchises")["franchises"].arr().mapNotNull { f -> f.obj()?.let { (it.s("key") ?: return@let null) to (it.s("name") ?: it.s("key")!!) } }
} catch (e: Exception) { emptyList() }
suspend fun NimbusApi.searchFranchises(q: String): List<Pair<String, String>> = try {
    get("/api/franchises/search?q=${enc(q)}")["results"].arr().mapNotNull { f -> f.obj()?.let { (it.s("key") ?: return@let null) to (it.s("name") ?: it.s("key")!!) } }
} catch (e: Exception) { emptyList() }

/** Library titles of [keys] that belong to franchise [key] (`movie:603` style), as the web's filteredGrid asks. */
suspend fun NimbusApi.franchiseMatch(key: String, ids: List<String>): Set<String> = try {
    if (ids.isEmpty()) emptySet() else get("/api/catalog/franchise-match?key=${enc(key)}&ids=${enc(ids.joinToString(","))}")["ids"].arr().mapNotNull { it.str() }.toSet()
} catch (e: Exception) { emptySet() }

/* ---- linked devices: hide a title from my library, and get it back (linked.js) */
suspend fun NimbusApi.hideLinked(id: String): JsonObject = post("/api/link/hide", buildJsonObject { put("id", id) })
suspend fun NimbusApi.hiddenLinked(): List<JsonObject> = get("/api/link/hidden")["mine"].arr().mapNotNull { it.obj() }
suspend fun NimbusApi.unhideLinked(entry: JsonObject?): JsonObject = post("/api/link/unhide", buildJsonObject {
    val peer = entry?.s("peer")
    if (entry == null) put("all", true)
    else if (peer != null) put("peer", peer)
    else put("id", entry.s("id") ?: "")
})

/* ---- recommendations (recs.js): the profile's taste summary and controls */
private fun withProfile(path: String, profile: String?) = if (profile == null) path else path + (if ('?' in path) "&" else "?") + "p=" + enc(profile)
suspend fun NimbusApi.recsProfile(profile: String?): JsonObject = get(withProfile("/api/recs/profile", profile))
suspend fun NimbusApi.recsSettings(profile: String?, patch: JsonObject): JsonObject = post(withProfile("/api/recs/settings", profile), patch)

/* ---- activity (owner / admins: themselves and the people below them) */
suspend fun NimbusApi.activity(query: String): JsonObject = get("/api/activity" + (if (query.isNotEmpty()) "?$query" else ""))
