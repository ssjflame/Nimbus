// NimbusApi calls for managing the library: permissions, download requests, and the tidy/match review
// queue (/api/tidy/*, /api/requests/*). Used by LibraryManage.kt.

package app.nimbus.android.data

import android.content.ContentResolver
import android.net.Uri
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import okhttp3.MediaType
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.Request
import okhttp3.RequestBody
import okio.BufferedSink

/*
 * Running the library from a phone or tablet: the same endpoints the web's Library page uses, on both server cores.
 * The server checks every permission itself; [LibPerms] only decides which buttons to show.
 */

/** What this person may do to the library on this device (the server's effective permissions for this device). */
data class LibPerms(
    val editLibrary: Boolean = false, val upload: Boolean = false, val convert: Boolean = false,
    val delete: Boolean = false, val approve: Boolean = false, val download: Boolean = false,
) {
    val any get() = editLibrary || upload || convert || delete || approve

    companion object {
        /** Old servers send only a role: owners and admins could do everything. */
        fun from(state: JsonObject): LibPerms {
            val p = state["device"].obj()?.get("perms").obj() ?: state["user"].obj()?.get("perms").obj()
            if (p != null) return LibPerms(
                editLibrary = p["editLibrary"].bool() || p["canAddToServer"].bool(),
                upload = p["upload"].bool() || p["canAddToServer"].bool(),
                convert = p["convert"].bool(),
                delete = p["delete"].bool() || p["canDeleteFromServer"].bool(),
                approve = p["approveRequests"].bool() || p["canAddToServer"].bool(),
                download = p["download"].bool() || p["canAddToServer"].bool(),
            )
            val role = state["user"].obj()?.s("role")
            val all = role == "owner" || role == "admin" || role == "coowner"
            return LibPerms(all, all, all, all, all, all)
        }
    }
}

private val permCache = HashMap<String, Pair<Long, LibPerms>>()

/** Cached for a minute per server, so the title page and Settings don't ask on every open. */
suspend fun NimbusApi.libPerms(force: Boolean = false): LibPerms {
    val now = System.currentTimeMillis()
    if (!force) synchronized(permCache) { permCache[baseUrl]?.let { (at, v) -> if (now - at < 60_000) return v } }
    val v = try { LibPerms.from(authState()) } catch (e: ApiException) { if (e.code < 0) return permCache[baseUrl]?.second ?: LibPerms() else LibPerms() }
    synchronized(permCache) { permCache[baseUrl] = now to v }
    return v
}

// ---------------------------------------------------------------- requests (approvers)

/** One-click send of the release a requester attached. `vpn`: the server's VPN is off (offer "download anyway"). */
data class RequestDownload(val ok: Boolean, val message: String, val magnet: String? = null, val vpn: Boolean = false)

suspend fun NimbusApi.markRequestAvailable(id: String): JsonObject = post("/api/requests/" + enc(id), buildJsonObject { put("status", "available") })

suspend fun NimbusApi.requestDownload(id: String, anyway: Boolean = false): RequestDownload = try {
    val o = post("/api/requests/" + enc(id) + "/download", buildJsonObject { if (anyway) put("anyway", true) })
    val magnet = o.s("magnet")
    when {
        o["vpn"].bool() -> RequestDownload(false, o.s("error") ?: "The server's VPN isn't connected.", vpn = true)
        magnet != null -> RequestDownload(true, "Approved. Open the magnet link in a torrent app on this phone.", magnet = magnet)
        else -> RequestDownload(true, "Approved and sent to the server's torrent app")
    }
} catch (e: ApiException) {
    RequestDownload(false, if (e.code == 409 && e.message?.contains("VPN", true) == true) e.message ?: "" else e.message ?: "Couldn't send it", vpn = e.code == 409 && e.message?.contains("VPN", true) == true)
}

// ---------------------------------------------------------------- match & tidy

/** A TMDB match the server suggests (or found by search). */
data class MatchCandidate(val tmdbId: Int, val kind: String, val title: String, val year: Int?, val poster: String?, val score: Double?) {
    companion object {
        fun from(o: JsonObject): MatchCandidate? {
            val id = o["tmdb_id"].int() ?: o["tmdbId"].int() ?: return null
            return MatchCandidate(id, if (o.s("kind") == "show") "show" else "movie", o.s("title") ?: "?", o["year"].int(), o.s("poster"), o["score"].dbl())
        }
    }
}

/** A file (or group of files that are clearly one film / one show) waiting for "which one is this?". */
data class ReviewItem(val video: String, val name: String, val parsed: JsonObject?, val candidates: List<MatchCandidate>, val group: String?)

data class ReviewGroup(val key: String, val items: List<ReviewItem>) {
    val lead get() = items.firstOrNull { it.candidates.isNotEmpty() } ?: items.first()
    val episodes get() = lead.parsed?.s("kind") == "episode"
    val name get() = lead.parsed?.s("title") ?: lead.parsed?.s("hint") ?: ""
}

data class TidyJob(val status: String, val done: Int, val total: Int, val applied: Int, val review: Int)

data class TidyStatus(val job: TidyJob?, val review: List<ReviewItem>)

suspend fun NimbusApi.tidyStatus(): TidyStatus {
    val o = get("/api/tidy/status")
    val j = o["job"].obj()
    return TidyStatus(
        j?.let { TidyJob(it.s("status") ?: "idle", it["done"].int() ?: 0, it["total"].int() ?: 0, it["applied"].int() ?: 0, it["review"].int() ?: 0) },
        o["review"].arr().mapNotNull { r -> r.obj()?.let { x ->
            val v = x.s("video") ?: return@let null
            ReviewItem(v, x.s("name") ?: v.substringAfterLast('/'), x["parsed"].obj(), x["candidates"].arr().mapNotNull { c -> c.obj()?.let(MatchCandidate::from) }, x.s("group"))
        } },
    )
}

/** Files that are clearly one show / one film become one question, like the web's review popup. */
fun groupReview(items: List<ReviewItem>): List<ReviewGroup> {
    fun norm(s: String) = s.lowercase().replace("&", "and").replace(Regex("[’'`]"), "").replace(Regex("[^a-z0-9]+"), " ")
        .replace(Regex("\\b(the|a|an)\\b"), " ").trim().replace(Regex("\\s+"), " ")
    val map = LinkedHashMap<String, MutableList<ReviewItem>>()
    for (it in items) {
        val p = it.parsed
        val n = norm(p?.s("title") ?: p?.s("hint") ?: it.video.substringAfterLast('/'))
        val key = it.group ?: if (p?.s("kind") == "episode") "show|$n|${if (it.video.startsWith("@")) it.video.substringBefore('/') else ""}"
            else "movie|$n|${p?.get("year").int() ?: ""}|${it.video.substringBeforeLast('/', "")}"
        map.getOrPut(key) { mutableListOf() } += it
    }
    return map.map { (k, v) -> ReviewGroup(k, v.sortedWith(compareBy({ it.parsed?.get("season").int() ?: 0 }, { it.parsed?.get("episode").int() ?: 0 }, { it.video }))) }
}

suspend fun NimbusApi.tidySearch(q: String, kind: String): List<MatchCandidate> =
    get("/api/tidy/search?q=${enc(q)}&kind=${enc(kind)}")["results"].arr().mapNotNull { it.obj()?.let(MatchCandidate::from) }

/** Result of filing files: how many worked, the first error, and how many more the server matched by itself. */
data class TidyApplied(val ok: Int, val failed: Int, val error: String?, val autoCount: Int, val autoVideos: List<String>)

suspend fun NimbusApi.tidyApply(videos: List<Pair<String, JsonObject?>>, pick: MatchCandidate?): TidyApplied {
    val o = post("/api/tidy/apply", buildJsonObject {
        put("items", buildJsonArray {
            videos.forEach { (v, parsed) ->
                add(buildJsonObject {
                    put("video", v)
                    if (pick == null) put("action", "keep")
                    else { put("tmdb_id", pick.tmdbId); put("kind", pick.kind); put("title", pick.title); put("parsed", parsed ?: kotlinx.serialization.json.JsonNull) }
                })
            }
        })
    })
    val res = o["results"].arr().mapNotNull { it.obj() }
    val auto = o["auto"].obj()
    return TidyApplied(res.count { it["ok"].bool() }, res.count { !it["ok"].bool() }, res.firstOrNull { !it["ok"].bool() }?.s("error"),
        auto?.get("count").int() ?: 0, auto?.get("videos").arr().mapNotNull { it.str() })
}

suspend fun NimbusApi.tidyUndo(): JsonObject = post("/api/tidy/undo", JsonObject(emptyMap()))

/** Starts identifying (and tidying, where the folder allows it) these files; poll [tidyStatus] for the job. */
suspend fun NimbusApi.tidyStart(videos: List<String>): Boolean =
    post("/api/tidy", buildJsonObject { put("videos", JsonArray(videos.map { JsonPrimitive(it) })) })["job"] != null

/** Every video file of a library title (a show's episodes, or a film and its parts). */
fun Title.videoFiles(): List<String> = if (isShow) episodes.mapNotNull { it.videoPath }.distinct()
    else (if (parts.isNotEmpty()) parts else listOfNotNull(videoPath)).distinct()

// ---------------------------------------------------------------- edit a title

suspend fun NimbusApi.updateTitle(id: String, fields: JsonObject): JsonObject = post("/api/titles/update", buildJsonObject { put("id", id); put("fields", fields) })
suspend fun NimbusApi.refreshFromTmdb(id: String): JsonObject = post("/api/tmdb", buildJsonObject { put("id", id) })
suspend fun NimbusApi.episodesFromTmdb(id: String): JsonObject = post("/api/episodes/tmdb", buildJsonObject { put("id", id) })

data class EpisodeEdit(val videoPath: String, val season: Int, val episode: Int, val title: String, val description: String, val hidden: Boolean)

/** Saves changed episodes (numbers, names, hidden). Files are renamed only when `rename` (and the folder allows it). */
suspend fun NimbusApi.saveEpisodes(id: String, eps: List<EpisodeEdit>, rename: Boolean = false): Int = post("/api/episodes", buildJsonObject {
    put("id", id); put("rename", rename)
    put("episodes", buildJsonArray {
        eps.forEach { e -> add(buildJsonObject { put("videoPath", e.videoPath); put("season", e.season); put("episode", e.episode); put("title", e.title); put("description", e.description); put("hidden", e.hidden) }) }
    })
})["renamed"].int() ?: 0

// ---------------------------------------------------------------- delete (plan, then type to confirm)

/** A selection to delete: a whole title, or some of its episodes (by file). */
data class DeleteItem(val id: String, val episodes: List<String>? = null)

private fun deleteItems(items: List<DeleteItem>) = buildJsonArray {
    items.forEach { i -> add(buildJsonObject { put("id", i.id); i.episodes?.let { e -> put("episodes", JsonArray(e.map { JsonPrimitive(it) })) } }) }
}

suspend fun NimbusApi.deletePlan(items: List<DeleteItem>): JsonObject =
    post("/api/library/delete", buildJsonObject { put("scope", "server"); put("items", deleteItems(items)); put("dryRun", true) })

/** 409 with a fresh plan when the library changed since the plan was made: returned as-is (`changed` + `plan`). */
suspend fun NimbusApi.deleteRun(items: List<DeleteItem>, plan: JsonObject, typed: String): JsonObject = try {
    post("/api/library/delete", buildJsonObject {
        put("scope", "server"); put("items", deleteItems(items)); put("dryRun", false); put("confirm", typed); put("token", plan.s("token") ?: "")
    })
} catch (e: ApiException) {
    if (e.code == 403) throw ApiException(403, "Your account isn't allowed to delete from the server.") else throw e
}

// ---------------------------------------------------------------- convert / shrink queue

data class EncodePreset(val key: String, val name: String, val desc: String)

data class EncodeJob(
    val id: String, val video: String, val title: String, val file: String, val status: String, val reason: String?, val error: String?,
    val progress: Int, val eta: Int?, val original: Long?, val estimated: Long?, val final: Long?, val saved: Long?, val preset: String?,
) {
    val working get() = status in setOf("running", "verifying", "uploading", "replacing")

    companion object {
        fun from(o: JsonObject): EncodeJob? {
            val id = o.s("id") ?: return null
            val sz = o["sizes"].obj()
            val p = o["progress"].dbl() ?: 0.0
            return EncodeJob(id, o.s("video") ?: "", o.s("title") ?: o.s("file") ?: "", o.s("file") ?: "", o.s("state") ?: o.s("status") ?: "queued",
                o.s("reason"), o.s("error"), p.toInt().coerceIn(0, 100), o["eta"].int(),
                sz?.get("original").long(), sz?.get("estimated").long(), sz?.get("final").long(), o["saved"].long(), o.s("preset"))
        }
    }
}

data class EncodeQueue(val current: EncodeJob?, val queue: List<EncodeJob>, val history: List<EncodeJob>, val paused: Boolean, val mode: String) {
    val savedTotal get() = history.filter { it.status == "done" }.sumOf { it.saved ?: ((it.original ?: 0) - (it.final ?: it.original ?: 0)).coerceAtLeast(0) }

    companion object {
        fun from(o: JsonObject): EncodeQueue {
            val jobs = o["jobs"].arr().mapNotNull { it.obj()?.let(EncodeJob::from) }
            val cur = o["running"].obj()?.let(EncodeJob::from) ?: jobs.firstOrNull { it.working }
            return EncodeQueue(cur, jobs.filter { it.id != cur?.id }, o["history"].arr().mapNotNull { it.obj()?.let(EncodeJob::from) },
                o["paused"].bool(), o.s("mode") ?: "background")
        }
    }
}

/** Presets and whether encoding can run on the server at all (`reason` says why not). */
data class EncodeCaps(val available: Boolean, val reason: String?, val presets: List<EncodePreset>)

suspend fun NimbusApi.encodeCaps(): EncodeCaps {
    val o = get("/api/encode/caps")
    return EncodeCaps(o["available"].bool(), o.s("reason"), o["presets"].arr().mapNotNull { p -> p.obj()?.let { x ->
        val k = x.s("key") ?: return@let null
        if (k == "custom") null else EncodePreset(k, x.s("name") ?: k, x.s("desc") ?: "")
    } })
}

suspend fun NimbusApi.encodeQueue(): EncodeQueue = EncodeQueue.from(get("/api/encode/queue"))

/** pause / resume / cancel / remove (a job), pauseAll / resumeAll, mode (background / balanced / full). */
suspend fun NimbusApi.encodeControl(action: String, job: String? = null, mode: String? = null): JsonObject =
    post("/api/encode/control", buildJsonObject { put("action", action); job?.let { put("jobId", it) }; mode?.let { put("mode", it) } })

/** Queues files with a preset. Returns (added, skipped as "nothing to change"). */
suspend fun NimbusApi.encodeAdd(titleId: String, videos: List<String>, preset: String, mode: String? = null): Pair<Int, Int> {
    val o = post("/api/encode/queue", buildJsonObject {
        put("ids", JsonArray(videos.map { JsonPrimitive(it) })); put("titleId", titleId); put("preset", preset); put("settings", JsonObject(emptyMap()))
        mode?.let { put("mode", it) }
    })
    return o["jobs"].arr().size to o["skipped"].arr().size
}

// ---------------------------------------------------------------- upload

/** Makes a new film entry to upload a file into (the server files and names it after matching). Returns its id. */
suspend fun NimbusApi.createTitle(type: String, title: String, year: Int?): String =
    post("/api/titles", buildJsonObject { put("type", type); put("title", title); put("year", year?.toString() ?: ""); put("root", "main") }).s("id")
        ?: throw ApiException(500, "The server didn't make the title")

/** Streams one document into the library. The server needs the size up front (Content-Length). Returns the file's library path. */
suspend fun NimbusApi.uploadFile(cr: ContentResolver, uri: Uri, name: String, size: Long, params: Map<String, String>, onProgress: (Long) -> Unit): String =
    withContext(Dispatchers.IO) {
        if (size <= 0) throw ApiException(400, "Android didn't say how big that file is, so it can't be uploaded")
        val q = (params + ("name" to name)).entries.joinToString("&") { (k, v) -> enc(k) + "=" + enc(v) }
        val body = object : RequestBody() {
            override fun contentType(): MediaType = "application/octet-stream".toMediaType()
            override fun contentLength(): Long = size
            override fun writeTo(sink: BufferedSink) {
                val input = cr.openInputStream(uri) ?: throw java.io.IOException("Couldn't open the file")
                input.use { ins ->
                    val buf = ByteArray(256 * 1024)
                    var sent = 0L
                    while (true) {
                        val n = ins.read(buf)
                        if (n < 0) break
                        sink.write(buf, 0, n)
                        sent += n
                        onProgress(sent)
                    }
                }
            }
        }
        // no read timeout while the server writes a big file to its disk
        val c = client.newBuilder().writeTimeout(5, java.util.concurrent.TimeUnit.MINUTES).readTimeout(10, java.util.concurrent.TimeUnit.MINUTES).build()
        try {
            c.newCall(Request.Builder().url("$baseUrl/api/upload?$q").post(body).build()).execute().use { res ->
                val text = res.body?.string() ?: ""
                val o = try { Http.json.parseToJsonElement(text).obj() } catch (e: Exception) { null }
                if (!res.isSuccessful) throw ApiException(res.code, o?.s("error") ?: if (res.code == 403) "You don't have permission to upload to this server" else "Upload failed (${res.code})")
                o?.s("path") ?: throw ApiException(500, "The server didn't say where it saved the file")
            }
        } catch (e: ApiException) { throw e } catch (e: java.io.IOException) { throw ApiException(-1, "The upload was interrupted. Check the connection and try again") }
    }

/** Title and year from a file name ("Old.Movie.1999.1080p.mkv" -> "Old Movie", 1999), like the web's quick add. */
fun parseFileTitle(name: String): Pair<String, Int?> {
    var stem = name.substringBeforeLast('.')
    Regex("[sS]\\d{1,2}[eE]\\d{1,3}").find(stem)?.let { stem = stem.substring(0, it.range.first) }
    var year: Int? = null
    val ym = Regex("^(.*?)[\\s._(\\[-]+((?:19|20)\\d{2})(?:[)\\]\\s._-]|$)").find(stem)
    if (ym != null) { stem = ym.groupValues[1]; year = ym.groupValues[2].toInt() }
    else stem = stem.replace(Regex("\\b(1080p|720p|2160p|4k|bluray|web-?dl|webrip|x264|x265|hevc|hdr)\\b.*$", RegexOption.IGNORE_CASE), "")
    val title = stem.replace(Regex("[._]"), " ").replace(Regex("\\s+"), " ").replace(Regex("[\\s-]+$"), "").trim()
    return (title.ifBlank { name }) to year
}

fun libSizeText(n: Long?): String = when {
    n == null -> "—"
    n >= 1_000_000_000L -> "%.${if (n >= 10_000_000_000L) 1 else 2}f GB".format(n / 1e9)
    n >= 1_000_000L -> "${n / 1_000_000L} MB"
    n > 0 -> "${(n / 1000L).coerceAtLeast(1)} KB"
    else -> "0 MB"
}
