// Storage (copy/move to cloud or picked folders) for standalone mode. Answers the /api/storage shapes
// a computer server does, backed by WorkManager jobs on the phone.

package app.nimbus.android.local

import android.app.NotificationChannel
import android.app.NotificationManager
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.net.Uri
import android.os.Build
import android.provider.DocumentsContract
import androidx.core.app.NotificationCompat
import androidx.work.Constraints
import androidx.work.CoroutineWorker
import androidx.work.ExistingWorkPolicy
import androidx.work.ForegroundInfo
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import app.nimbus.android.data.arr
import app.nimbus.android.data.bool
import app.nimbus.android.data.long
import app.nimbus.android.data.obj
import app.nimbus.android.data.s
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import java.io.File
import java.io.IOException
import java.io.InputStream
import java.security.MessageDigest

/**
 * Storage for "Nimbus on this phone": copy or move films and shows between the phone's library folders, Google Drive
 * (signed in on the phone, no computer needed) and any folder the Android picker can reach (SD card, USB drive, or a
 * cloud app that offers its files to the picker). Answers the same /api/storage shapes a computer server does
 * (API_NOTES.md, "Storage"), so one Storage screen works against both.
 *
 * Moves never lose anything: every file is copied, checked (Drive: its MD5 against ours; folders: the size), and only
 * then are the originals removed. Jobs run in WorkManager with a progress notification, survive the app being closed or
 * the phone restarting, and resume where they stopped (Drive uploads resume mid-file).
 */
class LocalStorage(private val ctx: Context, private val lib: LocalLibrary) {
    val drive = Drive(ctx)
    private val file = File(File(ctx.filesDir, "local").apply { mkdirs() }, "storage.json")
    private var st: JsonObject = try { Json.parseToJsonElement(file.readText()).obj() ?: JsonObject(emptyMap()) } catch (e: Exception) { JsonObject(emptyMap()) }

    class Problem(val status: Int, msg: String) : Exception(msg)

    // ---------------------------------------------------------------- saved state
    @Synchronized private fun edit(f: (MutableMap<String, JsonElement>) -> Unit) {
        val m = st.toMutableMap(); f(m); st = JsonObject(m)
        try { val tmp = File(file.path + ".tmp"); tmp.writeText(st.toString()); tmp.renameTo(file) } catch (e: Exception) { }
    }
    private val saved: List<JsonObject> get() = st["destinations"].arr().mapNotNull { it.obj() }
    private val jobs: List<JsonObject> get() = st["jobs"].arr().mapNotNull { it.obj() }
    val wifiOnly: Boolean get() = st["settings"].obj()?.get("wifiOnly").bool()
    val chargingOnly: Boolean get() = st["settings"].obj()?.get("chargingOnly").bool()
    val queuePaused: Boolean get() = st["paused"].bool()

    /** Files kept in the library from somewhere else (after "Move … and keep it in my library", or a Drive folder shown in the library). */
    data class Remote(val path: String, val dest: String, val id: String, val size: Long, val mime: String, val modified: Long)
    val remotes: List<Remote> get() = st["remote"].obj()?.mapNotNull { (p, v) -> v.obj()?.let { o -> Remote(p, o.s("dest") ?: "", o.s("id") ?: return@let null, o["size"].long() ?: 0L, o.s("mime") ?: "video/x-matroska", o["modified"].long() ?: 0L) } } ?: emptyList()
    fun remote(path: String): Remote? = remotes.firstOrNull { it.path == path }
    private fun putRemote(r: Remote?, path: String) = edit { m ->
        val all = (m["remote"].obj() ?: JsonObject(emptyMap())).toMutableMap()
        if (r == null) all.remove(path) else all[path] = buildJsonObject { put("dest", r.dest); put("id", r.id); put("size", r.size); put("mime", r.mime); put("modified", r.modified) }
        m["remote"] = JsonObject(all)
    }

    // ---------------------------------------------------------------- destinations
    private fun hash(s: String) = MessageDigest.getInstance("SHA-1").digest(s.toByteArray()).joinToString("") { "%02x".format(it) }.take(10)
    private fun writable(tree: Uri) = ctx.contentResolver.persistedUriPermissions.any { it.uri == tree && it.isWritePermission }

    /** Library folders first (files written there show up in the library), then saved places. */
    fun destinations(): List<JsonObject> {
        val out = ArrayList<JsonObject>()
        lib.folders.forEach { tree ->
            val name = lib.folderName(tree)
            out += buildJsonObject {
                put("id", "lib:" + hash(tree.toString())); put("kind", "library"); put("provider", "local"); put("name", name); put("target", name)
                put("detected", false); put("saved", true); put("subfolders", false); put("libraryRoot", name); put("canKeepInLibrary", true)
                put("writable", writable(tree))
                if (!writable(tree)) put("note", "Nimbus can only read this folder. Remove it and add it again in Library on this device to allow copying into it.")
            }
        }
        saved.forEach { d ->
            out += buildJsonObject {
                d.forEach { (k, v) -> if (k != "tree") put(k, v) }
                put("detected", false); put("saved", true); put("canKeepInLibrary", d["showInLibrary"].bool() || d.s("provider") == "drive")
                put("libraryRoot", if (d["showInLibrary"].bool()) d.s("name") else null)
            }
        }
        return out
    }

    private fun dest(id: String): JsonObject = (saved.firstOrNull { it.s("id") == id }
        ?: lib.folders.firstOrNull { "lib:" + hash(it.toString()) == id }?.let { t -> buildJsonObject { put("id", id); put("kind", "library"); put("provider", "local"); put("name", lib.folderName(t)); put("tree", t.toString()); put("subfolders", false) } })
        ?: throw Problem(404, "That place isn't set up any more")

    fun addDrive(name: String = "Google Drive", base: String = "Nimbus"): JsonObject {
        val (account, _, _) = drive.about()
        val id = "drive:" + hash(account ?: "me")
        edit { m -> m["destinations"] = JsonArray(saved.filter { it.s("id") != id } + buildJsonObject {
            put("id", id); put("kind", "cloud"); put("provider", "drive"); put("native", true); put("name", name)
            put("account", account); put("target", "$base (${account ?: "Google Drive"})"); put("base", base.trim('/').ifEmpty { "Nimbus" }); put("subfolders", true); put("showInLibrary", false)
        }) }
        return dest(id)
    }

    fun addFolder(tree: Uri, name: String?, subfolders: Boolean): JsonObject {
        try { ctx.contentResolver.takePersistableUriPermission(tree, Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_GRANT_WRITE_URI_PERMISSION) } catch (e: Exception) { }
        val id = "saf:" + hash(tree.toString())
        val shown = lib.folderName(tree)
        val provider = when {
            tree.authority == "com.android.externalstorage.documents" -> if (DocumentsContract.getTreeDocumentId(tree).startsWith("primary:")) "local" else "external"
            tree.authority?.contains("google.android.apps.docs") == true -> "drive"
            tree.authority?.contains("onedrive") == true -> "onedrive"
            tree.authority?.contains("dropbox") == true -> "dropbox"
            else -> "other"
        }
        edit { m -> m["destinations"] = JsonArray(saved.filter { it.s("id") != id } + buildJsonObject {
            put("id", id); put("kind", if (provider == "local" || provider == "external") "folder" else "cloud"); put("provider", provider); put("native", true)
            put("name", name?.ifBlank { null } ?: shown); put("target", shown); put("tree", tree.toString()); put("subfolders", subfolders); put("showInLibrary", false)
        }) }
        return dest(id)
    }

    @Synchronized fun updateDest(id: String, b: JsonObject) {
        if (id.startsWith("lib:")) throw Problem(400, "Library folders are changed in Library on this device")
        edit { m -> m["destinations"] = JsonArray(saved.map { d ->
            if (d.s("id") != id) d else JsonObject(d.toMutableMap().apply {
                b.s("name")?.trim()?.takeIf { it.isNotEmpty() }?.let { put("name", JsonPrimitive(it.take(40))) }
                if (b.containsKey("subfolders")) put("subfolders", JsonPrimitive(b["subfolders"].bool()))
                if (b.containsKey("showInLibrary")) put("showInLibrary", JsonPrimitive(b["showInLibrary"].bool()))
                if (b.containsKey("libraryRoot")) put("showInLibrary", JsonPrimitive(b["libraryRoot"] !is JsonNull && b["libraryRoot"] != null))
                b.s("base")?.trim('/')?.takeIf { it.isNotEmpty() }?.let { put("base", JsonPrimitive(it)) }
            })
        }) }
    }

    @Synchronized fun removeDest(id: String) {
        if (jobs.any { it["dest"].obj()?.s("id") == id && it.s("state") in ACTIVE }) throw Problem(409, "Something is still being copied there. Cancel it first.")
        val d = saved.firstOrNull { it.s("id") == id } ?: return
        if (remotes.any { it.dest == id && !it.path.startsWith(SHOWN) }) throw Problem(409, "Some titles in your library play from here. Bring them back first, or they'd disappear from the library.")
        edit { m -> m["destinations"] = JsonArray(saved.filter { it.s("id") != id }) }
        remotes.filter { it.dest == id }.forEach { putRemote(null, it.path) }
        d.s("tree")?.let { t -> try { ctx.contentResolver.releasePersistableUriPermission(Uri.parse(t), Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_GRANT_WRITE_URI_PERMISSION) } catch (e: Exception) { } }
        if (d.s("provider") == "drive") drive.forget()
    }

    fun space(id: String): Pair<Long?, Long?> {
        val d = dest(id)
        return try {
            if (d.s("provider") == "drive" && d["native"].bool() && d.s("tree") == null) drive.about().let { it.second to it.third }
            else d.s("tree")?.let { treeSpace(Uri.parse(it)) } ?: (null to null)
        } catch (e: Exception) { null to null }
    }

    private fun treeSpace(tree: Uri): Pair<Long?, Long?> = try {
        val rootId = DocumentsContract.getTreeDocumentId(tree).substringBefore(':') + if (tree.authority == "com.android.externalstorage.documents") "" else ""
        ctx.contentResolver.query(DocumentsContract.buildRootsUri(tree.authority), arrayOf(DocumentsContract.Root.COLUMN_ROOT_ID, DocumentsContract.Root.COLUMN_AVAILABLE_BYTES, "capacity_bytes"), null, null, null)?.use { c ->
            var best: Pair<Long?, Long?> = null to null
            while (c.moveToNext()) {
                val rid = c.getString(0) ?: continue
                if (rid == rootId || best.first == null) best = (if (c.isNull(1)) null else c.getLong(1)) to (try { if (c.isNull(2)) null else c.getLong(2) } catch (e: Exception) { null })
            }
            best
        } ?: (null to null)
    } catch (e: Exception) { null to null }

    // ---------------------------------------------------------------- files of a title
    data class Src(val path: String, val size: Long, val mime: String, val uri: Uri?, val driveId: String?, val remoteDest: String?) {
        val name get() = path.substringAfterLast('/')
    }

    private fun mimeOf(name: String) = when (name.substringAfterLast('.').lowercase()) {
        "mp4", "m4v" -> "video/mp4"; "mkv" -> "video/x-matroska"; "webm" -> "video/webm"; "avi" -> "video/x-msvideo"; "mov" -> "video/quicktime"; "ts" -> "video/mp2t"
        "srt" -> "application/x-subrip"; "vtt" -> "text/vtt"; "ass", "ssa" -> "text/x-ssa"; else -> "application/octet-stream"
    }

    private fun sizeOf(uri: Uri): Long = try {
        ctx.contentResolver.query(uri, arrayOf(DocumentsContract.Document.COLUMN_SIZE), null, null, null)?.use { c -> if (c.moveToFirst() && !c.isNull(0)) c.getLong(0) else 0L } ?: 0L
    } catch (e: Exception) { 0L }

    private fun srcOf(path: String): Src? {
        lib.uris[path]?.let { u -> return Src(path, sizeOf(u), mimeOf(path), u, null, null) }
        remote(path)?.let { r ->
            val d = saved.firstOrNull { it.s("id") == r.dest }
            return if (d?.s("tree") != null) Src(path, r.size, r.mime, Uri.parse(r.id), null, r.dest) else Src(path, r.size, r.mime, null, r.id, r.dest)
        }
        return null
    }

    /** Items as /api/library/delete takes them: [{id, episodes?:[videoPath]}] → the files and what they are. */
    private fun filesOf(items: JsonArray): List<Triple<JsonObject, String, List<Src>>> = items.mapNotNull { it.obj() }.mapNotNull { item ->
        val t = lib.titles.firstOrNull { it.s("id") == item.s("id") } ?: return@mapNotNull null
        val want = item["episodes"].arr().mapNotNull { (it as? JsonPrimitive)?.content }.toSet()
        val paths = if (t.s("type") == "show") t["episodes"].arr().mapNotNull { it.obj()?.s("videoPath") }.filter { want.isEmpty() || it in want } else listOfNotNull(t.s("videoPath"))
        val what = if (t.s("type") == "show") (if (want.isEmpty()) "Whole show" else "${paths.size} episode" + (if (paths.size == 1) "" else "s")) else "Film"
        Triple(t, what, paths.distinct().mapNotNull(::srcOf))
    }


    fun plan(b: JsonObject): JsonObject {
        val d = dest(b.s("dest") ?: throw Problem(400, "Choose where to copy to"))
        val op = if (b.s("op") == "move") "move" else "copy"
        val groups = filesOf(b["items"].arr())
        if (groups.isEmpty()) throw Problem(400, "Nothing to copy: those titles have no files on this phone")
        val bytes = groups.sumOf { g -> g.third.sumOf { it.size } }
        val (free, _) = space(d.s("id")!!)
        val base = d.s("base")?.let { "$it/" } ?: ""
        val sub = d["subfolders"].bool()
        return buildJsonObject {
            put("titles", groups.size); put("files", groups.sumOf { it.third.size }); put("bytes", bytes)
            put("free", free); put("fits", free?.let { bytes <= it - 50_000_000L })
            put("canKeepInLibrary", op == "move" && d.s("kind") != "library")
            put("op", op)
            put("items", buildJsonArray { groups.forEach { (t, what, files) -> add(buildJsonObject {
                put("id", t.s("id")); put("title", t.s("title")); put("what", what); put("label", "${t.s("title")} · $what"); put("files", files.size); put("bytes", files.sumOf { it.size })
            }) } })
            put("where", d.s("name") + if (sub || base.isNotEmpty()) " › " + base.trimEnd('/') + (if (sub) (if (base.isNotEmpty()) "/" else "") + (if (groups.all { it.first.s("type") == "show" }) "shows" else if (groups.none { it.first.s("type") == "show" }) "movies" else "movies, shows") else "") else "")
            if (op == "move" && groups.any { g -> g.third.any { it.uri != null && it.remoteDest == null } } && lib.folders.none { writable(it) })
                put("note", "Nimbus can only read your library folders, so the originals would stay. Add them again in Library on this device to allow moving.")
        }
    }

    // ---------------------------------------------------------------- jobs
    companion object {
        /** Where a file goes inside the destination: films/shows subfolders (if the place uses them), then the path below the library folder. */
        fun relFor(srcPath: String, show: Boolean, subfolders: Boolean): String {
            val below = srcPath.substringAfter('/', srcPath)
            return (if (subfolders) (if (show) "shows/" else "movies/") else "") + below
        }
        val ACTIVE = setOf("queued", "running", "verifying", "waiting")
        const val SHOWN = "shown:"
        const val WORK = "nimbus-storage"
    }

    fun jobsJson(): JsonObject {
        val all = jobs.map { j -> JsonObject(j.filterKeys { it != "tasks" }) }
        return buildJsonObject {
            put("running", all.firstOrNull { it.s("state") == "running" || it.s("state") == "verifying" } ?: JsonNull)
            put("queue", JsonArray(all.filter { it.s("state") in setOf("queued", "paused", "waiting") }))
            put("history", JsonArray(all.filter { it.s("state") in setOf("done", "failed", "cancelled") }.sortedByDescending { it["finished"].long() ?: 0L }.take(40)))
            put("paused", queuePaused)
        }
    }

    @Synchronized fun addJobs(b: JsonObject): List<String> {
        val d = dest(b.s("dest") ?: throw Problem(400, "Choose where to copy to"))
        val op = if (b.s("op") == "move") "move" else "copy"
        val keep = b["keepInLibrary"].bool() && op == "move" && d.s("kind") != "library"
        val sub = d["subfolders"].bool()
        val ids = ArrayList<String>()
        val made = filesOf(b["items"].arr()).mapNotNull { (t, what, files) ->
            if (files.isEmpty()) return@mapNotNull null
            val show = t.s("type") == "show"
            val id = "j" + System.currentTimeMillis().toString(36) + ids.size
            ids += id
            buildJsonObject {
                put("id", id); put("title", t.s("title") + if (show && what != "Whole show") " · $what" else ""); put("titleId", t.s("id")); put("op", op)
                put("dest", buildJsonObject { put("id", d.s("id")); put("name", d.s("name")) })
                put("state", "queued"); put("files", files.size); put("filesDone", 0); put("bytes", files.sumOf { it.size }); put("bytesDone", 0L)
                put("speed", 0L); put("eta", JsonNull); put("created", System.currentTimeMillis() / 1000); put("keepInLibrary", keep)
                put("tasks", buildJsonArray { files.forEach { f -> add(buildJsonObject {
                    put("path", f.path); put("size", f.size); put("mime", f.mime); put("rel", relFor(f.path, show, sub))
                    f.uri?.let { put("uri", it.toString()) }; f.driveId?.let { put("driveId", it) }; f.remoteDest?.let { put("from", it) }
                    put("done", false)
                }) } })
            }
        }
        if (made.isEmpty()) throw Problem(400, "Nothing to copy: those titles have no files on this phone")
        edit { m -> m["jobs"] = JsonArray(jobs + made) }
        kick()
        return ids
    }

    @Synchronized fun jobAction(b: JsonObject) {
        val action = b.s("action") ?: ""
        val id = b.s("id")
        fun set(state: String, extra: (MutableMap<String, JsonElement>) -> Unit = {}) = edit { m -> m["jobs"] = JsonArray(jobs.map { j -> if (j.s("id") != id) j else JsonObject(j.toMutableMap().apply { put("state", JsonPrimitive(state)); extra(this) }) }) }
        when (action) {
            "pause" -> set("paused")
            "resume" -> set("queued") { it.remove("error") }
            "retry" -> set("queued") { it.remove("error"); it.remove("finished") }
            "cancel" -> set("cancelled") { it["finished"] = JsonPrimitive(System.currentTimeMillis() / 1000); it["note"] = JsonPrimitive("Cancelled. Files already copied there were left in place; the originals weren't touched.") }
            "remove" -> edit { m -> m["jobs"] = JsonArray(jobs.filter { it.s("id") != id || it.s("state") in ACTIVE }) }
            "pauseAll" -> edit { m -> m["paused"] = JsonPrimitive(true) }
            "resumeAll" -> edit { m -> m["paused"] = JsonPrimitive(false) }
            "clearHistory" -> edit { m -> m["jobs"] = JsonArray(jobs.filter { it.s("state") !in setOf("done", "failed", "cancelled") }) }
            else -> throw Problem(400, "Unknown action")
        }
        kick()
    }

    fun settings(b: JsonObject) {
        edit { m -> m["settings"] = buildJsonObject {
            put("wifiOnly", if (b.containsKey("wifiOnly")) b["wifiOnly"].bool() else wifiOnly)
            put("chargingOnly", if (b.containsKey("chargingOnly")) b["chargingOnly"].bool() else chargingOnly)
        } }
        kick(replace = true)
    }

    /** Starts (or restarts, after a settings change) the background worker that runs the queue. */
    fun kick(replace: Boolean = false) {
        if (jobs.none { it.s("state") in ACTIVE } || queuePaused) return
        val c = Constraints.Builder().setRequiredNetworkType(if (wifiOnly) NetworkType.UNMETERED else NetworkType.CONNECTED).setRequiresCharging(chargingOnly).build()
        val req = OneTimeWorkRequestBuilder<StorageWorker>().setConstraints(c).build()
        try { WorkManager.getInstance(ctx).enqueueUniqueWork(WORK, if (replace) ExistingWorkPolicy.REPLACE else ExistingWorkPolicy.KEEP, req) } catch (e: Exception) { }
        val waitingFor = when { wifiOnly && chargingOnly -> "Wi-Fi and charging"; wifiOnly -> "Wi-Fi"; chargingOnly -> "charging"; else -> null }
        if (waitingFor != null) edit { m -> m["jobs"] = JsonArray(jobs.map { j -> if (j.s("state") == "queued") JsonObject(j.toMutableMap().apply { put("note", JsonPrimitive("Starts on $waitingFor")) }) else j }) }
    }

    // ---------------------------------------------------------------- running a job (called by StorageWorker)
    internal fun job(id: String): JsonObject? = jobs.firstOrNull { it.s("id") == id }
    internal fun nextJob(): JsonObject? = if (queuePaused) null else jobs.firstOrNull { it.s("state") == "running" || it.s("state") == "verifying" } ?: jobs.firstOrNull { it.s("state") == "queued" }

    @Synchronized internal fun update(id: String, f: (MutableMap<String, JsonElement>) -> Unit) {
        edit { m -> m["jobs"] = JsonArray(jobs.map { j -> if (j.s("id") != id) j else JsonObject(j.toMutableMap().apply(f)) }) }
    }

    @Synchronized internal fun updateTask(id: String, i: Int, f: (MutableMap<String, JsonElement>) -> Unit) = update(id) { j ->
        val tasks = j["tasks"].arr().toMutableList()
        tasks.getOrNull(i)?.obj()?.let { tasks[i] = JsonObject(it.toMutableMap().apply(f)) }
        j["tasks"] = JsonArray(tasks)
    }

    /** True while the job should keep going (not paused or cancelled meanwhile). */
    internal fun live(id: String) = job(id)?.s("state").let { it == "running" || it == "verifying" } && !queuePaused

    private fun treeFolder(tree: Uri, rel: String, create: Boolean): Uri? {
        var doc = DocumentsContract.buildDocumentUriUsingTree(tree, DocumentsContract.getTreeDocumentId(tree))
        for (part in rel.split('/').dropLast(1).filter { it.isNotBlank() }) {
            doc = child(tree, doc, part)?.takeIf { it.second }?.first
                ?: (if (!create) return null else DocumentsContract.createDocument(ctx.contentResolver, doc, DocumentsContract.Document.MIME_TYPE_DIR, part) ?: throw IOException("Couldn't make the folder $part"))
        }
        return doc
    }

    /** A child of a folder document by name → (uri, isFolder). */
    private fun child(tree: Uri, parent: Uri, name: String): Pair<Uri, Boolean>? {
        val q = DocumentsContract.buildChildDocumentsUriUsingTree(tree, DocumentsContract.getDocumentId(parent))
        ctx.contentResolver.query(q, arrayOf(DocumentsContract.Document.COLUMN_DOCUMENT_ID, DocumentsContract.Document.COLUMN_DISPLAY_NAME, DocumentsContract.Document.COLUMN_MIME_TYPE), null, null, null)?.use { c ->
            while (c.moveToNext()) if (c.getString(1) == name) return DocumentsContract.buildDocumentUriUsingTree(tree, c.getString(0)) to (c.getString(2) == DocumentsContract.Document.MIME_TYPE_DIR)
        }
        return null
    }

    private fun openSrc(t: JsonObject, from: Long): InputStream {
        t.s("driveId")?.let { id -> return drive.open(id, from).body?.byteStream() ?: throw IOException("Google Drive sent nothing") }
        val u = Uri.parse(t.s("uri") ?: throw IOException("The file isn't on this phone any more"))
        val s = ctx.contentResolver.openInputStream(u) ?: throw IOException("Couldn't open ${t.s("path")}")
        var left = from
        while (left > 0) { val n = s.skip(left); if (n <= 0) { s.close(); throw IOException("Couldn't continue reading the file") }; left -= n }
        return s
    }

    /** MD5 of the first [len] bytes of a source (to continue a hash after resuming mid-file). */
    private fun md5Prefix(t: JsonObject, len: Long, md: MessageDigest) {
        if (len <= 0) return
        openSrc(t, 0).use { s ->
            val buf = ByteArray(256 * 1024); var left = len
            while (left > 0) { val n = s.read(buf, 0, minOf(buf.size.toLong(), left).toInt()); if (n < 0) break; md.update(buf, 0, n); left -= n }
        }
    }

    private fun hex(b: ByteArray) = b.joinToString("") { "%02x".format(it) }

    /**
     * Copies one file. Returns where it ended up (Drive id or document uri). Progress goes through [onBytes].
     * Throws on failure; the job keeps what's needed to resume.
     */
    internal fun copyOne(jobId: String, i: Int, t: JsonObject, d: JsonObject, onBytes: (Long) -> Unit): String {
        val size = t["size"].long() ?: 0L
        val rel = t.s("rel") ?: t.s("path")!!.substringAfterLast('/')
        val name = rel.substringAfterLast('/')
        val tree = d.s("tree")
        if (tree == null && d.s("provider") == "drive") {
            // ---- to Google Drive: a resumable upload, checked against Drive's own MD5
            val base = d.s("base") ?: "Nimbus"
            val folder = drive.folder("$base/" + rel.substringBeforeLast('/', ""))!!
            drive.find(folder, name)?.let { existing -> if (existing.size == size && size > 0) return existing.id }      // already there from an earlier try
            var session: String? = t.s("session")
            var have = 0L
            if (session != null) {
                val r = drive.uploaded(session, size)
                if (r == null) session = null
                else { val fin = r.second; if (fin != null) return fin.id; have = r.first }
            }
            val sess: String = session ?: drive.startUpload(folder, name, size, t.s("mime") ?: "application/octet-stream").also { ns -> updateTask(jobId, i) { it["session"] = JsonPrimitive(ns) } }
            val md = MessageDigest.getInstance("MD5")
            md5Prefix(t, have, md)
            onBytes(have)
            var result: Drive.FileInfo? = null
            openSrc(t, have).use { input ->
                val hashing = java.security.DigestInputStream(input, md)
                while (result == null) {
                    if (!live(jobId)) throw Stopped()
                    val len = minOf(Drive.CHUNK.toLong(), size - have).toInt()
                    val (now, done) = drive.sendPiece(sess, have, len, size, hashing) { n -> onBytes(n.toLong()) }
                    if (now < have + len && done == null) throw IOException("Google Drive lost part of the upload; it will start that part again")
                    have = now; result = done
                    if (done == null && len == 0) throw IOException("Google Drive didn't finish the upload")
                }
            }
            update(jobId) { it["state"] = JsonPrimitive("verifying") }
            val got = result!!.let { if (it.md5 == null) drive.get(it.id) else it }
            if (got.size != size) throw IOException("The copy on Google Drive is a different size; it will be copied again")
            if (got.md5 != null && got.md5 != hex(md.digest())) { try { drive.trash(got.id) } catch (e: Exception) { }; updateTask(jobId, i) { it.remove("session") }; throw IOException("The copy on Google Drive didn't match; it will be copied again") }
            update(jobId) { it["state"] = JsonPrimitive("running") }
            return got.id
        }
        // ---- to a folder (library folder, SD card, USB drive, or a cloud app through the Android picker)
        val treeUri = Uri.parse(tree ?: throw IOException("That place isn't set up any more"))
        val folder = treeFolder(treeUri, rel, create = true)!!
        var out = child(treeUri, folder, name)?.first
        var have = out?.let { sizeOf(it) } ?: 0L
        if (out != null && have == size && size > 0 && t["driveId"] == null) return out.toString()
        val md = MessageDigest.getInstance("MD5")
        var stream: java.io.OutputStream? = null
        if (out != null && have > 0 && have < size) stream = try { ctx.contentResolver.openOutputStream(out!!, "wa") } catch (e: Exception) { null }
        if (stream == null) {
            have = 0L
            if (out == null) out = DocumentsContract.createDocument(ctx.contentResolver, folder, t.s("mime") ?: "application/octet-stream", name) ?: throw IOException("Couldn't make $name there")
            stream = ctx.contentResolver.openOutputStream(out!!, "wt") ?: throw IOException("Couldn't write $name there")
        }
        if (t["driveId"] != null) md5Prefix(t, have, md)
        onBytes(have)
        stream!!.use { o ->
            openSrc(t, have).use { input ->
                val buf = ByteArray(512 * 1024)
                while (true) {
                    if (!live(jobId)) throw Stopped()
                    val n = input.read(buf); if (n < 0) break
                    o.write(buf, 0, n); md.update(buf, 0, n); have += n; onBytes(n.toLong())
                }
            }
        }
        update(jobId) { it["state"] = JsonPrimitive("verifying") }
        val written = sizeOf(out!!)
        if (written != 0L && written != size) throw IOException("The copy is a different size; it will be copied again")
        t.s("driveId")?.let { id -> val expect = try { drive.get(id).md5 } catch (e: Exception) { null }; if (expect != null && have == size && expect != hex(md.digest())) throw IOException("The downloaded copy didn't match Google Drive; it will be copied again") }
        update(jobId) { it["state"] = JsonPrimitive("running") }
        return out.toString()
    }

    // Thrown mid-copy when the job is no longer live (paused or cancelled). The worker catches it and just moves on.
    class Stopped : Exception("stopped")

    /** After every file of a move is checked: remove the originals, and keep the title in the library if asked. */
    internal fun finish(j: JsonObject, d: JsonObject): String? {
        val id = j.s("id")!!
        var kept = 0; var stayed = 0
        j["tasks"].arr().mapNotNull { it.obj() }.forEach { t ->
            val path = t.s("path") ?: return@forEach
            val out = t.s("out") ?: return@forEach
            val toDrive = d.s("tree") == null && d.s("provider") == "drive"
            if (j.s("op") == "move") {
                val removed = try {
                    t.s("driveId")?.let { drive.trash(it); true } ?: t.s("uri")?.let { DocumentsContract.deleteDocument(ctx.contentResolver, Uri.parse(it)) } ?: false
                } catch (e: Exception) { false }
                if (!removed) stayed++
                if (removed && t.s("from") != null) putRemote(null, path)        // it came back from somewhere: no longer played from there
                if (removed && j["keepInLibrary"].bool()) {
                    putRemote(Remote(path, d.s("id")!!, out, t["size"].long() ?: 0L, t.s("mime") ?: "video/x-matroska", System.currentTimeMillis()), path); kept++
                }
            }
            if (!toDrive && d.s("kind") == "library") putRemote(null, path)
        }
        return when {
            stayed > 0 -> "Copied. Nimbus may only read the original folder, so $stayed original file${if (stayed == 1) " was" else "s were"} kept. Add the folder again in Library on this device to allow moving."
            kept > 0 -> "Still in your library: it plays from ${d.s("name")}."
            else -> null
        }.also { update(id) { m -> it?.let { m["note"] = JsonPrimitive(it) } } }
    }

    internal fun destOf(j: JsonObject): JsonObject = dest(j["dest"].obj()?.s("id") ?: "")

    // ---------------------------------------------------------------- Drive titles shown in the library
    /** For a Drive place with "show in my library": every video under its movies/ and shows/ folders, as library files. */
    fun refreshShown() {
        val shown = saved.filter { it.s("provider") == "drive" && it.s("tree") == null && it["showInLibrary"].bool() }
        remotes.filter { it.path.startsWith(SHOWN) }.forEach { putRemote(null, it.path) }
        shown.forEach { d ->
            try {
                val base = d.s("base") ?: "Nimbus"
                val root = drive.folder(base, create = false) ?: return@forEach
                fun walk(id: String, rel: String, depth: Int) {
                    if (depth > 6) return
                    drive.children(id).forEach { f ->
                        val p = if (rel.isEmpty()) f.name else "$rel/${f.name}"
                        if (f.folder) walk(f.id, p, depth + 1)
                        else if (NameParser.parse(p) != null) putRemote(Remote("$SHOWN${d.s("name")}/$p", d.s("id")!!, f.id, f.size, f.mime, 0L), "$SHOWN${d.s("name")}/$p")
                    }
                }
                walk(root, "", 0)
            } catch (e: Exception) { }
        }
    }

    /** Library files that live somewhere else: what LocalLibrary adds to its scan. */
    fun libraryFiles(): List<Remote> = remotes.map { if (it.path.startsWith(SHOWN)) it.copy(path = it.path.removePrefix(SHOWN)) else it }
    fun remoteFor(libraryPath: String): Remote? = remote(libraryPath) ?: remote(SHOWN + libraryPath)

    // ---------------------------------------------------------------- the API (same shapes as a computer server)
    // Answers the /api/storage/* paths locally, so the Storage screens work the same on the phone as on a computer server.
    fun handle(path: String, post: Boolean, q: (String) -> String?, b: JsonObject): JsonElement = when (path) {
        "/api/storage" -> buildJsonObject {
            put("available", true)
            put("destinations", JsonArray(destinations())); put("jobs", jobsJson())
            put("settings", buildJsonObject { put("bwlimit", "0") })
            put("phone", buildJsonObject { put("wifiOnly", wifiOnly); put("chargingOnly", chargingOnly) })
        }
        "/api/storage/space" -> space(q("id") ?: "").let { (f, t) -> buildJsonObject { put("free", f); put("total", t) } }
        "/api/storage/browse" -> browse(q("id") ?: "", q("path") ?: "")
        "/api/storage/providers" -> buildJsonArray {
            add(buildJsonObject { put("id", "drive"); put("name", "Google Drive"); put("oauth", true); put("native", true) })
            add(buildJsonObject { put("id", "folder"); put("name", "A folder, SD card or USB drive"); put("oauth", false); put("native", true); put("picker", true) })
            add(buildJsonObject { put("id", "other"); put("name", "Another cloud app (OneDrive, Dropbox, Nextcloud…)"); put("oauth", false); put("native", true); put("picker", true) })
        }
        "/api/storage/connect" -> buildJsonObject { put("done", false); put("native", true) }
        "/api/storage/destination" -> {
            if (!post) throw Problem(405, "Use POST")
            when (b.s("action")) {
                "add" -> when {
                    b.s("provider") == "drive" -> addDrive(b.s("name") ?: "Google Drive", b.s("target") ?: b.s("base") ?: "Nimbus")
                    b.s("tree") != null || b.s("target")?.startsWith("content://") == true -> addFolder(Uri.parse(b.s("tree") ?: b.s("target")!!), b.s("name"), b["subfolders"].bool())
                    else -> throw Problem(400, "Pick a folder with the Android picker")
                }
                "update" -> updateDest(b.s("id") ?: "", b)
                "remove" -> removeDest(b.s("id") ?: "")
                else -> throw Problem(400, "Unknown action")
            }
            if (b.containsKey("showInLibrary") || b.containsKey("libraryRoot")) Thread { refreshShown(); (ctx.applicationContext as app.nimbus.android.NimbusApp).rescanLocal() }.start()
            buildJsonObject { put("ok", true); put("destinations", JsonArray(destinations())) }
        }
        "/api/storage/plan" -> plan(b)
        "/api/storage/jobs" -> {
            if (!post) jobsJson()
            else if (b.s("action") == "add") addJobs(b).let { ids -> buildJsonObject { put("ok", true); put("jobs", JsonArray(ids.map { JsonPrimitive(it) })); put("queue", jobsJson()) } }
            else { jobAction(b); buildJsonObject { put("ok", true); put("queue", jobsJson()) } }
        }
        "/api/storage/settings" -> { settings(b); buildJsonObject { put("ok", true) } }
        else -> throw Problem(404, "Not available on this phone")
    }

    private fun browse(id: String, rel: String): JsonObject {
        val d = dest(id)
        val folders: List<Pair<String, String>> = if (d.s("tree") == null && d.s("provider") == "drive") {
            val fid = drive.folder(rel, create = false) ?: return buildJsonObject { put("path", rel); put("folders", JsonArray(emptyList())) }
            drive.children(fid).filter { it.folder }.map { it.name to (if (rel.isEmpty()) it.name else "$rel/${it.name}") }
        } else {
            val tree = Uri.parse(d.s("tree") ?: return buildJsonObject { put("path", rel); put("folders", JsonArray(emptyList())) })
            val folder = treeFolder(tree, "$rel/x", create = false) ?: return buildJsonObject { put("path", rel); put("folders", JsonArray(emptyList())) }
            val q = DocumentsContract.buildChildDocumentsUriUsingTree(tree, DocumentsContract.getDocumentId(folder))
            val out = ArrayList<Pair<String, String>>()
            ctx.contentResolver.query(q, arrayOf(DocumentsContract.Document.COLUMN_DISPLAY_NAME, DocumentsContract.Document.COLUMN_MIME_TYPE), null, null, null)?.use { c ->
                while (c.moveToNext()) if (c.getString(1) == DocumentsContract.Document.MIME_TYPE_DIR) { val n = c.getString(0) ?: continue; out += n to (if (rel.isEmpty()) n else "$rel/$n") }
            }
            out
        }
        return buildJsonObject { put("path", rel); put("folders", buildJsonArray { folders.sortedBy { it.first.lowercase() }.forEach { (n, p) -> add(buildJsonObject { put("name", n); put("path", p) }) } }) }
    }
}

/** Runs the Storage queue one job at a time, in the background, with a progress notification. */
class StorageWorker(ctx: Context, params: WorkerParameters) : CoroutineWorker(ctx, params) {
    override suspend fun doWork(): Result = withContext(Dispatchers.IO) {
        val app = applicationContext as app.nimbus.android.NimbusApp
        val s = app.storage
        while (true) {
            if (isStopped) return@withContext Result.success()
            val j = s.nextJob() ?: break
            val id = j.s("id")!!
            val d = try { s.destOf(j) } catch (e: Exception) { s.update(id) { it["state"] = JsonPrimitive("failed"); it["error"] = JsonPrimitive(e.message ?: "That place isn't set up any more"); it["finished"] = JsonPrimitive(System.currentTimeMillis() / 1000) }; continue }
            s.update(id) { it["state"] = JsonPrimitive("running"); it.remove("note"); if (it["started"] == null) it["started"] = JsonPrimitive(System.currentTimeMillis() / 1000) }
            val total = j["bytes"].long() ?: 0L
            var done = j["tasks"].arr().mapNotNull { it.obj() }.filter { it["done"].bool() }.sumOf { it["size"].long() ?: 0L }
            var lastSave = 0L; var windowAt = System.currentTimeMillis(); var windowBytes = done
            val title = j.s("title") ?: "a title"
            val verb = if (j.s("op") == "move") "Moving" else "Copying"
            try { setForeground(info("$verb $title to ${d.s("name")}", 0)) } catch (e: Exception) { }
            try {
                j["tasks"].arr().forEachIndexed { i, te ->
                    val t = s.job(id)?.get("tasks").arr().getOrNull(i).obj() ?: te.obj() ?: return@forEachIndexed
                    if (t["done"].bool()) return@forEachIndexed
                    val out = s.copyOne(id, i, t, d) { n ->
                        done += n
                        val now = System.currentTimeMillis()
                        if (now - lastSave > 1000) {
                            val speed = if (now > windowAt) (done - windowBytes) * 1000 / (now - windowAt) else 0L
                            if (now - windowAt > 5000) { windowAt = now; windowBytes = done }
                            lastSave = now
                            val dn = done
                            s.update(id) { m -> m["bytesDone"] = JsonPrimitive(dn); m["speed"] = JsonPrimitive(speed); m["eta"] = if (speed > 0) JsonPrimitive((total - dn) / speed) else JsonNull }
                            try { setForegroundAsync(info("$verb $title to ${d.s("name")}", if (total > 0) (dn * 100 / total).toInt() else 0)) } catch (e: Exception) { }
                        }
                    }
                    s.updateTask(id, i) { m -> m["done"] = JsonPrimitive(true); m["out"] = JsonPrimitive(out); m.remove("session") }
                    val dn = done
                    s.update(id) { m -> m["filesDone"] = JsonPrimitive((m["filesDone"].long() ?: 0L) + 1); m["bytesDone"] = JsonPrimitive(dn) }
                }
                val note = s.finish(s.job(id)!!, d)
                s.update(id) { m -> m["state"] = JsonPrimitive("done"); m["finished"] = JsonPrimitive(System.currentTimeMillis() / 1000); m["bytesDone"] = JsonPrimitive(total); m["eta"] = JsonNull; m["speed"] = JsonPrimitive(0) }
                app.rescanLocal()
                notifyDone(if (j.s("op") == "move") "Moved $title to ${d.s("name")}" else "Copied $title to ${d.s("name")}", note)
            } catch (e: LocalStorage.Stopped) {
                // paused or cancelled from the Storage page; the next loop picks up whatever is queued next
            } catch (e: Drive.NeedsSignIn) {
                s.update(id) { m -> m["state"] = JsonPrimitive("paused"); m["error"] = JsonPrimitive("Sign in to Google Drive again in Storage, then tap Resume") }
                notifyDone("Couldn't finish $title", "Sign in to Google Drive again in Nimbus → Storage")
            } catch (e: Exception) {
                val tries = (s.job(id)?.get("tries").long() ?: 0L) + 1
                if (tries < 5 && e is IOException) {
                    s.update(id) { m -> m["tries"] = JsonPrimitive(tries); m["note"] = JsonPrimitive("Trying again: ${e.message}") }
                    return@withContext Result.retry()
                }
                s.update(id) { m -> m["state"] = JsonPrimitive("failed"); m["error"] = JsonPrimitive(e.message ?: "Copying stopped"); m["finished"] = JsonPrimitive(System.currentTimeMillis() / 1000) }
                notifyDone("Couldn't copy $title", e.message)
            }
        }
        Result.success()
    }

    private fun channel(nm: NotificationManager) { if (Build.VERSION.SDK_INT >= 26) nm.createNotificationChannel(NotificationChannel("storage", "Copying and moving", NotificationManager.IMPORTANCE_LOW)) }

    private fun info(text: String, pct: Int): ForegroundInfo {
        val nm = applicationContext.getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
        channel(nm)
        val n = NotificationCompat.Builder(applicationContext, "storage").setSmallIcon(android.R.drawable.stat_sys_upload).setContentTitle(text)
            .setProgress(100, pct, pct == 0).setOngoing(true).setOnlyAlertOnce(true).build()
        return if (Build.VERSION.SDK_INT >= 29) ForegroundInfo(7300, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC) else ForegroundInfo(7300, n)
    }

    private fun notifyDone(title: String, text: String?) = try {
        val nm = applicationContext.getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
        channel(nm)
        nm.notify(7301 + (title.hashCode() and 0xff), NotificationCompat.Builder(applicationContext, "storage").setSmallIcon(android.R.drawable.stat_sys_upload_done)
            .setContentTitle(title).apply { text?.let { setContentText(it).setStyle(NotificationCompat.BigTextStyle().bigText(it)) } }.setAutoCancel(true).build())
    } catch (e: Exception) { }
}
