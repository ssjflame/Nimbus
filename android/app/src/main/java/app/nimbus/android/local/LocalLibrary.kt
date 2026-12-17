// The phone's own library for standalone mode: walks the picked folders and builds the title data LocalServer serves.

package app.nimbus.android.local

import android.content.Context
import android.content.Intent
import android.net.Uri
import android.provider.DocumentsContract
import app.nimbus.android.data.arr
import app.nimbus.android.data.dbl
import app.nimbus.android.data.enc
import app.nimbus.android.data.int
import app.nimbus.android.data.obj
import app.nimbus.android.data.s
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import okhttp3.OkHttpClient
import okhttp3.Request
import java.io.File
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.TimeUnit

/**
 * "Nimbus on this phone": the phone is its own library. The user picks folders (Storage Access Framework), this scans
 * them, names things with NameParser, and — when the user has pasted a TMDB key — fills in artwork and descriptions.
 * Everything stays on the device. LocalServer serves the result with the same API a real Nimbus server has, so every
 * screen works unchanged; the embedded Rust core will later replace both classes behind that same loopback API.
 */
class LocalLibrary(private val ctx: Context) {
    private val dir = File(ctx.filesDir, "local").apply { mkdirs() }
    private val cfgFile = File(dir, "config.json")
    private val libFile = File(dir, "library.json")
    private val metaFile = File(dir, "meta.json")
    val avatarDir: File get() = File(dir, "avatars").apply { mkdirs() }
    val thumbDir: File get() = File(ctx.cacheDir, "local-thumbs").apply { mkdirs() }

    /** videoPath -> where the file really is. */
    val uris = ConcurrentHashMap<String, Uri>()
    @Volatile var titles: List<JsonObject> = emptyList()
        private set
    @Volatile var scanning = false
        private set
    @Volatile var lastScanCount = -1
        private set
    var onChange: (() -> Unit)? = null
    /** Library files kept somewhere else (Storage: moved to Google Drive and kept in the library): path, size, modified. */
    var remoteFiles: () -> List<Triple<String, Long, Long>> = { emptyList() }

    private var cfg: JsonObject = try { Json.parseToJsonElement(cfgFile.readText()).obj() ?: JsonObject(emptyMap()) } catch (e: Exception) { JsonObject(emptyMap()) }
    private val meta = ConcurrentHashMap<String, JsonObject>()
    private val http by lazy { OkHttpClient.Builder().connectTimeout(8, TimeUnit.SECONDS).readTimeout(20, TimeUnit.SECONDS).build() }

    init {
        try { Json.parseToJsonElement(metaFile.readText()).obj()?.forEach { (k, v) -> v.obj()?.let { meta[k] = it } } } catch (e: Exception) { }
        try {
            val saved = Json.parseToJsonElement(libFile.readText()).obj()
            saved?.get("uris").obj()?.forEach { (k, v) -> (v as? JsonPrimitive)?.content?.let { uris[k] = Uri.parse(it) } }
            titles = saved?.get("titles").arr().mapNotNull { it.obj() }
        } catch (e: Exception) { }
    }

    // ---- settings kept on the device
    @Synchronized private fun saveCfg(f: (MutableMap<String, kotlinx.serialization.json.JsonElement>) -> Unit) {
        val m = cfg.toMutableMap(); f(m); cfg = JsonObject(m)
        try { val tmp = File(cfgFile.path + ".tmp"); tmp.writeText(cfg.toString()); tmp.renameTo(cfgFile) } catch (e: Exception) { }
    }
    val configured: Boolean get() = folders.isNotEmpty() || cfg.s("token") != null
    val folders: List<Uri> get() = cfg["folders"].arr().mapNotNull { (it as? JsonPrimitive)?.content?.let(Uri::parse) }
    var tmdbKey: String
        get() = cfg.s("tmdbKey") ?: ""
        set(v) { saveCfg { it["tmdbKey"] = JsonPrimitive(v.trim()) } }
    /** The key lookups use: the one typed in here, else one a server shared with this person's devices (KeyVault). */
    val lookupKey: String get() = tmdbKey.ifEmpty { app.nimbus.android.data.KeyVault.get(ctx, "tmdb_api_key") }
    /** A random secret other apps on the phone don't know: the loopback server only answers requests that carry it. */
    val token: String get() = cfg.s("token") ?: java.util.UUID.randomUUID().toString().replace("-", "").also { t -> saveCfg { it["token"] = JsonPrimitive(t) } }
    var port: Int
        get() = cfg["port"].int() ?: 0
        set(v) { saveCfg { it["port"] = JsonPrimitive(v) } }
    var profiles: JsonArray
        get() = cfg["profiles"] as? JsonArray ?: JsonArray(emptyList())
        set(v) { saveCfg { it["profiles"] = v } }

    fun folderName(tree: Uri): String {
        val shown = try {
            val doc = DocumentsContract.buildDocumentUriUsingTree(tree, DocumentsContract.getTreeDocumentId(tree))
            ctx.contentResolver.query(doc, arrayOf(DocumentsContract.Document.COLUMN_DISPLAY_NAME), null, null, null)?.use { c -> if (c.moveToFirst()) c.getString(0) else null }
        } catch (e: Exception) { null }
        return shown?.ifBlank { null } ?: tree.lastPathSegment?.substringAfterLast(':')?.ifBlank { null } ?: "Folder"
    }

    fun addFolder(tree: Uri) {
        // write too when the picker allowed it, so Storage can copy into it and move files out of it
        try { ctx.contentResolver.takePersistableUriPermission(tree, Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_GRANT_WRITE_URI_PERMISSION) }
        catch (e: Exception) { try { ctx.contentResolver.takePersistableUriPermission(tree, Intent.FLAG_GRANT_READ_URI_PERMISSION) } catch (e2: Exception) { } }
        if (folders.none { it == tree }) saveCfg { it["folders"] = JsonArray((folders + tree).map { u -> JsonPrimitive(u.toString()) }) }
    }

    fun removeFolder(tree: Uri) {
        saveCfg { it["folders"] = JsonArray(folders.filter { u -> u != tree }.map { u -> JsonPrimitive(u.toString()) }) }
        try { ctx.contentResolver.releasePersistableUriPermission(tree, Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_GRANT_WRITE_URI_PERMISSION) }
        catch (e: Exception) { try { ctx.contentResolver.releasePersistableUriPermission(tree, Intent.FLAG_GRANT_READ_URI_PERMISSION) } catch (e2: Exception) { } }
    }

    // ---- scanning
    private data class Found(val path: String, val uri: Uri, val size: Long, val modified: Long, val parsed: NameParser.Parsed)

    private fun walk(tree: Uri, root: String, out: MutableList<Found>) {
        val cols = arrayOf(DocumentsContract.Document.COLUMN_DOCUMENT_ID, DocumentsContract.Document.COLUMN_DISPLAY_NAME, DocumentsContract.Document.COLUMN_MIME_TYPE, DocumentsContract.Document.COLUMN_SIZE, DocumentsContract.Document.COLUMN_LAST_MODIFIED)
        fun children(docId: String, rel: String, depth: Int) {
            if (depth > 7 || out.size > 20000) return
            val dirs = ArrayList<Pair<String, String>>()
            try {
                ctx.contentResolver.query(DocumentsContract.buildChildDocumentsUriUsingTree(tree, docId), cols, null, null, null)?.use { c ->
                    while (c.moveToNext()) {
                        val id = c.getString(0) ?: continue
                        val name = c.getString(1) ?: continue
                        if (name.startsWith(".")) continue
                        if (c.getString(2) == DocumentsContract.Document.MIME_TYPE_DIR) { dirs += id to name; continue }
                        val path = if (rel.isEmpty()) name else "$rel/$name"
                        val parsed = NameParser.parse(path) ?: continue
                        out += Found("$root/$path", DocumentsContract.buildDocumentUriUsingTree(tree, id), if (c.isNull(3)) 0L else c.getLong(3), if (c.isNull(4)) 0L else c.getLong(4), parsed)
                    }
                }
            } catch (e: Exception) { }
            dirs.forEach { (id, name) -> children(id, if (rel.isEmpty()) name else "$rel/$name", depth + 1) }
        }
        try { children(DocumentsContract.getTreeDocumentId(tree), "", 0) } catch (e: Exception) { }
    }

    /** Walks the chosen folders and rebuilds the library. Slow on big folders: call from a background thread. */
    @Synchronized fun scan() {
        scanning = true; onChange?.invoke()
        try {
            val found = ArrayList<Found>()
            val used = HashSet<String>()
            folders.forEach { tree ->
                var root = folderName(tree); var n = 2
                while (!used.add(root)) root = folderName(tree) + " " + n++
                walk(tree, root, found)
            }
            uris.clear(); found.forEach { uris[it.path] = it.uri }
            val here = found.mapTo(HashSet()) { it.path }
            try {
                remoteFiles().forEach { (path, size, modified) ->
                    if (path in here) return@forEach
                    val parsed = NameParser.parse(path.substringAfter('/', path)) ?: return@forEach
                    found += Found(path, Uri.EMPTY, size, modified, parsed)        // not in [uris]: it plays through LocalServer's /media
                }
            } catch (e: Exception) { }
            lastScanCount = found.size
            build(found)
            try {
                libFile.writeText(buildJsonObject {
                    put("titles", JsonArray(titles)); put("uris", JsonObject(uris.mapValues { JsonPrimitive(it.value.toString()) }))
                }.toString())
            } catch (e: Exception) { }
        } finally { scanning = false; onChange?.invoke() }
    }

    private fun thumb(path: String, w: Int) = "/api/thumb?v=${enc(path)}&w=$w"

    private fun build(found: List<Found>) {
        val out = ArrayList<JsonObject>()
        // films: one title per name + year; the biggest file wins when there are copies
        found.filter { !it.parsed.show }.groupBy { it.parsed.title.lowercase() to it.parsed.year }.values.forEach { copies ->
            val f = copies.maxByOrNull { it.size } ?: return@forEach
            val id = "movies/" + f.parsed.title + (f.parsed.year?.let { " ($it)" } ?: "")
            val m = meta[id]
            out += buildJsonObject {
                put("id", id); put("type", "movie"); put("title", m?.s("title") ?: f.parsed.title)
                (m?.get("year").int() ?: f.parsed.year)?.let { put("year", it) }
                put("description", m?.s("description") ?: ""); put("genres", m?.get("genres") ?: JsonArray(emptyList()))
                m?.s("poster")?.let { put("poster", it) }
                put("backdrop", m?.s("backdrop") ?: thumb(f.path, 1280))
                m?.get("tmdbId").int()?.let { put("tmdbId", it) }; m?.get("rating").dbl()?.let { put("rating", it) }; m?.get("runtime").int()?.let { put("runtime", it) }
                put("available", true); put("videoPath", f.path); put("added", f.modified / 1000)
            }
        }
        found.filter { it.parsed.show }.groupBy { it.parsed.title.lowercase() }.values.forEach { files ->
            val name = files.groupingBy { it.parsed.title }.eachCount().maxByOrNull { it.value }?.key ?: return@forEach
            val id = "shows/$name"
            val m = meta[id]
            val epMeta = m?.get("episodes").obj()
            val eps = files.groupBy { it.parsed.season to it.parsed.episode }.values.mapNotNull { c -> c.maxByOrNull { it.size } }
                .sortedWith(compareBy({ if (it.parsed.season == 0) 999 else it.parsed.season }, { it.parsed.episode }))
            out += buildJsonObject {
                put("id", id); put("type", "show"); put("title", m?.s("title") ?: name)
                m?.get("year").int()?.let { put("year", it) }
                put("description", m?.s("description") ?: ""); put("genres", m?.get("genres") ?: JsonArray(emptyList()))
                m?.s("poster")?.let { put("poster", it) }
                put("backdrop", m?.s("backdrop") ?: thumb(eps.first().path, 1280))
                m?.get("tmdbId").int()?.let { put("tmdbId", it) }; m?.get("rating").dbl()?.let { put("rating", it) }
                put("available", true); put("added", (files.maxOfOrNull { it.modified } ?: 0L) / 1000)
                put("episodes", buildJsonArray {
                    eps.forEach { e ->
                        val em = epMeta?.get("S%02dE%02d".format(e.parsed.season, e.parsed.episode)).obj()
                        add(buildJsonObject {
                            put("id", e.path); put("season", e.parsed.season); put("episode", e.parsed.episode)
                            put("title", em?.s("title") ?: e.parsed.episodeTitle.ifBlank { "Episode ${e.parsed.episode}" })
                            put("description", em?.s("description") ?: ""); put("thumb", em?.s("still") ?: thumb(e.path, 640))
                            em?.get("runtime").int()?.let { put("runtime", it) }
                            put("videoPath", e.path)
                        })
                    }
                })
            }
        }
        titles = out.sortedBy { it.s("title")?.lowercase() }
    }

    // ---- optional: artwork and descriptions straight from TMDB with the user's own key (nothing goes through anyone's server)
    private fun tmdb(path: String, query: String = ""): JsonObject? {
        val key = lookupKey.ifEmpty { return null }
        return try {
            // a server may hold TMDB's long "read access token" instead of the short key: that one goes in a header
            val rq = if (key.length > 40) Request.Builder().url("https://api.themoviedb.org/3$path?${query.removePrefix("&")}").header("Authorization", "Bearer $key")
                     else Request.Builder().url("https://api.themoviedb.org/3$path?api_key=${enc(key)}$query")
            http.newCall(rq.build()).execute().use { r ->
                if (r.code == 401) throw IllegalStateException("TMDB didn't accept that key")
                if (!r.isSuccessful) null else Json.parseToJsonElement(r.body?.string() ?: "").obj()
            }
        } catch (e: IllegalStateException) { throw e } catch (e: Exception) { null }
    }

    /** Checks a key the user typed. Returns an error to show, or null when TMDB accepts it. */
    fun checkKey(key: String): String? = try {
        http.newCall(Request.Builder().url("https://api.themoviedb.org/3/configuration?api_key=${enc(key.trim())}").build()).execute().use { r ->
            when { r.isSuccessful -> null; r.code == 401 -> "TMDB didn't accept that key. Copy the \"API Key\" (v3), not the long token."; else -> "TMDB answered with an error (${r.code}). Try again later." }
        }
    } catch (e: Exception) { "Couldn't reach TMDB. Check your connection." }

    private fun img(path: String?, size: String) = path?.takeIf { it.isNotBlank() }?.let { "https://image.tmdb.org/t/p/$size$it" }

    /** Looks up every title that has no details yet (a few a second), then rebuilds. Stops quietly without a key or a connection. */
    @Synchronized fun enrich() {
        if (lookupKey.isEmpty()) return
        var changed = 0
        try {
            for (t in titles) {
                val id = t.s("id") ?: continue
                if (meta.containsKey(id)) continue
                val show = t.s("type") == "show"
                val q = "&query=${enc(t.s("title") ?: continue)}" + (t["year"].int()?.let { if (show) "&first_air_date_year=$it" else "&year=$it" } ?: "")
                val hit = (tmdb(if (show) "/search/tv" else "/search/movie", q) ?: break)["results"].arr().firstOrNull().obj()
                if (hit == null) { meta[id] = JsonObject(emptyMap()); continue }     // remembered, so it isn't searched again every scan
                val tid = hit["id"].int() ?: continue
                val d = tmdb(if (show) "/tv/$tid" else "/movie/$tid", "&append_to_response=credits") ?: continue
                val date = d.s("release_date") ?: d.s("first_air_date") ?: ""
                val episodes = HashMap<String, JsonObject>()
                if (show) t["episodes"].arr().mapNotNull { it.obj()?.get("season").int() }.distinct().filter { it > 0 }.take(12).forEach { s ->
                    tmdb("/tv/$tid/season/$s")?.get("episodes").arr().forEach { e ->
                        val eo = e.obj() ?: return@forEach
                        episodes["S%02dE%02d".format(s, eo["episode_number"].int() ?: 0)] = buildJsonObject {
                            eo.s("name")?.let { put("title", it) }; put("description", eo.s("overview") ?: "")
                            img(eo.s("still_path"), "w780")?.let { put("still", it) }; eo["runtime"].int()?.let { put("runtime", it) }
                        }
                    }
                }
                meta[id] = buildJsonObject {
                    put("tmdbId", tid); put("title", d.s("title") ?: d.s("name") ?: t.s("title") ?: "")
                    date.take(4).toIntOrNull()?.let { put("year", it) }
                    put("description", d.s("overview") ?: "")
                    put("genres", JsonArray(d["genres"].arr().mapNotNull { g -> g.obj()?.s("name")?.let { JsonPrimitive(it) } }))
                    img(d.s("poster_path"), "w342")?.let { put("poster", it) }; img(d.s("backdrop_path"), "w780")?.let { put("backdrop", it) }
                    d["vote_average"].dbl()?.let { put("rating", Math.round(it * 10) / 10.0) }
                    (d["runtime"].int() ?: d["episode_run_time"].arr().firstOrNull().int())?.let { put("runtime", it) }
                    put("castNames", JsonArray(d["credits"].obj()?.get("cast").arr().take(8).mapNotNull { c -> c.obj()?.s("name")?.let { JsonPrimitive(it) } }))
                    put("directorNames", JsonArray((if (show) d["created_by"].arr() else d["credits"].obj()?.get("crew").arr().filter { c -> c.obj()?.s("job") == "Director" }).take(3).mapNotNull { c -> c.obj()?.s("name")?.let { JsonPrimitive(it) } }))
                    if (episodes.isNotEmpty()) put("episodes", JsonObject(episodes))
                }
                changed++
                if (changed % 8 == 0) { rebuildFromSaved(); onChange?.invoke() }
                Thread.sleep(120)
            }
        } catch (e: Exception) { }
        try { metaFile.writeText(JsonObject(meta.toMap()).toString()) } catch (e: Exception) { }
        if (changed > 0) { rebuildFromSaved(); onChange?.invoke() }
    }

    /** Applies fresh details to the titles we already have, without walking the folders again. */
    private fun rebuildFromSaved() {
        titles = titles.map { t ->
            val m = meta[t.s("id") ?: ""]?.takeIf { it.isNotEmpty() } ?: return@map t
            val epMeta = m["episodes"].obj()
            JsonObject(t.toMutableMap().apply {
                listOf("title", "year", "description", "genres", "poster", "backdrop", "tmdbId", "rating", "runtime").forEach { k -> m[k]?.let { v -> if (k != "runtime" || t["runtime"] == null) put(k, v) } }
                if (epMeta != null) put("episodes", JsonArray(t["episodes"].arr().map { e ->
                    val eo = e.obj() ?: return@map e
                    val em = epMeta["S%02dE%02d".format(eo["season"].int() ?: 0, eo["episode"].int() ?: 0)].obj() ?: return@map e
                    JsonObject(eo.toMutableMap().apply { em["title"]?.let { put("title", it) }; em["description"]?.let { put("description", it) }; em["still"]?.let { put("thumb", it) }; em["runtime"]?.let { put("runtime", it) } })
                }))
            })
        }
    }

    fun details(id: Int): JsonObject = meta.values.firstOrNull { it["tmdbId"].int() == id }?.let { m ->
        buildJsonObject {
            put("description", m.s("description") ?: ""); put("castNames", m["castNames"] ?: JsonArray(emptyList())); put("directorNames", m["directorNames"] ?: JsonArray(emptyList()))
            m["runtime"]?.let { put("runtime", it) }; put("recommendations", JsonArray(emptyList()))
        }
    } ?: JsonObject(emptyMap())

    fun forgetDetails() { meta.clear(); try { metaFile.delete() } catch (e: Exception) { } }
}
