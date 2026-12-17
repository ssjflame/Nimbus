// Models and NimbusApi calls for /api/storage/*: destinations, copy jobs and plans. Used by ui/storage/CloudStorage.kt.

package app.nimbus.android.data

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import okhttp3.Request

/*
 * Storage: copy or move films and shows to cloud storage, drives and other folders. The same calls work against a
 * computer server (rclone does the copying there) and against "Nimbus on this phone" (LocalStorage: Google Drive signed
 * in on the phone, folders and other apps through the Android picker). Shapes: API_NOTES.md, "Storage".
 */

data class StorageDest(
    val id: String, val kind: String, val provider: String, val name: String, val target: String,
    val detected: Boolean, val saved: Boolean, val subfolders: Boolean, val libraryRoot: String?, val canKeepInLibrary: Boolean,
    /** Phone only: handled on the phone itself (Google sign-in or the Android picker), not by a computer. */
    val native: Boolean = false, val writable: Boolean = true, val note: String? = null, val account: String? = null, val showInLibrary: Boolean = false,
) {
    val isLibrary get() = kind == "library"
    val isNativeDrive get() = native && provider == "drive" && !target.startsWith("content://") && id.startsWith("drive:")
}

data class StorageJob(
    val id: String, val title: String, val op: String, val destName: String, val state: String,
    val files: Int, val filesDone: Int, val bytes: Long, val bytesDone: Long, val speed: Long, val eta: Long?,
    val error: String?, val note: String?, val keepInLibrary: Boolean,
) {
    val active get() = state in setOf("queued", "running", "verifying", "waiting")
    val finished get() = state in setOf("done", "failed", "cancelled")
    val fraction get() = if (bytes > 0) (bytesDone.toFloat() / bytes).coerceIn(0f, 1f) else 0f
    /** What the person sees under the title: "Copying to Google Drive · 2.1 GB of 7.5 GB · 4 min left". */
    fun line(): String {
        val verb = if (op == "move") "Moving" else "Copying"
        return when (state) {
            "running" -> "$verb to $destName · ${storageSize(bytesDone)} of ${storageSize(bytes)}" + (eta?.let { " · ${etaText(it)} left" } ?: "")
            "verifying" -> "Checking the copy on $destName"
            "queued" -> note ?: "Waiting · $verb to $destName"
            "waiting" -> note ?: "Waiting · $verb to $destName"
            "paused" -> error ?: "Paused · ${storageSize(bytesDone)} of ${storageSize(bytes)}"
            "done" -> note ?: (if (op == "move") "Moved to $destName" else "Copied to $destName")
            "failed" -> error ?: "Didn't finish"
            "cancelled" -> "Cancelled"
            else -> state
        }
    }
}

data class StorageState(
    val available: Boolean, val destinations: List<StorageDest>, val running: StorageJob?, val queue: List<StorageJob>, val history: List<StorageJob>,
    val paused: Boolean, val bwlimit: String, val wifiOnly: Boolean?, val chargingOnly: Boolean?, val engineMissing: Boolean,
) {
    /** True when this is the phone's own server (it reports phone-only options). */
    val onPhone get() = wifiOnly != null
}

data class StoragePlanItem(val id: String, val title: String, val what: String, val files: Int, val bytes: Long)
data class StoragePlan(val titles: Int, val files: Int, val bytes: Long, val free: Long?, val fits: Boolean?, val canKeepInLibrary: Boolean, val where: String, val items: List<StoragePlanItem>, val note: String?)
data class StorageProvider(val id: String, val name: String, val oauth: Boolean, val native: Boolean, val picker: Boolean, val fields: List<StorageField>)
data class StorageField(val key: String, val label: String, val secret: Boolean, val optional: Boolean, val choices: List<String>)

fun storageSize(n: Long?): String = when {
    n == null -> "—"
    n >= 1_000_000_000_000L -> "%.1f TB".format(n / 1e12)
    n >= 10_000_000_000L -> "${n / 1_000_000_000L} GB"
    n >= 1_000_000_000L -> "%.1f GB".format(n / 1e9)
    n >= 1_000_000L -> "${n / 1_000_000L} MB"
    else -> "${(n / 1000L).coerceAtLeast(1)} KB"
}

fun etaText(s: Long): String = when {
    s < 60 -> "under a minute"
    s < 3600 -> "${(s + 59) / 60} min"
    else -> "${s / 3600} h ${(s % 3600) / 60} min"
}

internal fun parseStorageDest(o: JsonObject) = StorageDest(
    id = o.s("id") ?: "", kind = o.s("kind") ?: "folder", provider = o.s("provider") ?: "other", name = o.s("name") ?: "Storage", target = o.s("target") ?: "",
    detected = o["detected"].bool(), saved = o["saved"].bool(), subfolders = o["subfolders"].bool(), libraryRoot = o.s("libraryRoot"), canKeepInLibrary = o["canKeepInLibrary"].bool(),
    native = o["native"].bool(), writable = o["writable"]?.let { it.bool() } ?: true, note = o.s("note"), account = o.s("account"), showInLibrary = o["showInLibrary"].bool(),
)

internal fun parseStorageJob(o: JsonObject) = StorageJob(
    id = o.s("id") ?: "", title = o.s("title") ?: "", op = o.s("op") ?: "copy", destName = o["dest"].obj()?.s("name") ?: "", state = o.s("state") ?: "queued",
    files = o["files"].int() ?: 0, filesDone = o["filesDone"].int() ?: 0, bytes = o["bytes"].long() ?: 0L, bytesDone = o["bytesDone"].long() ?: 0L,
    speed = o["speed"].long() ?: 0L, eta = o["eta"].long(), error = o.s("error"), note = o.s("note"), keepInLibrary = o["keepInLibrary"].bool(),
)

internal fun parseStorageState(o: JsonObject): StorageState {
    val j = o["jobs"].obj()
    val phone = o["phone"].obj()
    return StorageState(
        available = o["available"]?.bool() ?: true, destinations = o["destinations"].arr().mapNotNull { it.obj()?.let(::parseStorageDest) },
        running = j?.get("running").obj()?.let(::parseStorageJob), queue = j?.get("queue").arr().mapNotNull { it.obj()?.let(::parseStorageJob) },
        history = j?.get("history").arr().mapNotNull { it.obj()?.let(::parseStorageJob) }, paused = j?.get("paused").bool() ?: false,
        bwlimit = o["settings"].obj()?.s("bwlimit") ?: "0", wifiOnly = phone?.let { it["wifiOnly"].bool() }, chargingOnly = phone?.let { it["chargingOnly"].bool() },
        engineMissing = o["available"]?.bool() == false,
    )
}

internal fun parseStoragePlan(o: JsonObject) = StoragePlan(
    titles = o["titles"].int() ?: 0, files = o["files"].int() ?: 0, bytes = o["bytes"].long() ?: 0L, free = o["free"].long(), fits = (o["fits"] as? JsonPrimitive)?.let { if (it.content == "null") null else it.bool() },
    canKeepInLibrary = o["canKeepInLibrary"].bool(), where = o.s("where") ?: "", note = o.s("note"),
    items = o["items"].arr().mapNotNull { it.obj() }.map { StoragePlanItem(it.s("id") ?: "", it.s("title") ?: "", it.s("what") ?: "", it["files"].int() ?: 0, it["bytes"].long() ?: 0L) },
)

private fun storageItems(items: List<DeleteItem>) = buildJsonArray {
    items.forEach { i -> add(buildJsonObject { put("id", i.id); i.episodes?.let { e -> put("episodes", JsonArray(e.map { JsonPrimitive(it) })) } }) }
}

suspend fun NimbusApi.storage(): StorageState = parseStorageState(get("/api/storage"))
suspend fun NimbusApi.storageSpace(id: String): Pair<Long?, Long?> = get("/api/storage/space?id=${enc(id)}").let { it["free"].long() to it["total"].long() }
suspend fun NimbusApi.storagePlan(items: List<DeleteItem>, dest: String, op: String): StoragePlan =
    parseStoragePlan(post("/api/storage/plan", buildJsonObject { put("items", storageItems(items)); put("dest", dest); put("op", op) }))
suspend fun NimbusApi.storageStart(items: List<DeleteItem>, dest: String, op: String, keep: Boolean): JsonObject =
    post("/api/storage/jobs", buildJsonObject { put("action", "add"); put("items", storageItems(items)); put("dest", dest); put("op", op); put("keepInLibrary", keep) })
suspend fun NimbusApi.storageJob(action: String, id: String? = null): JsonObject = post("/api/storage/jobs", buildJsonObject { put("action", action); id?.let { put("id", it) } })
suspend fun NimbusApi.storageSettings(body: JsonObject): JsonObject = post("/api/storage/settings", body)
suspend fun NimbusApi.storageDestination(body: JsonObject): List<StorageDest> = post("/api/storage/destination", body)["destinations"].arr().mapNotNull { it.obj()?.let(::parseStorageDest) }
suspend fun NimbusApi.storageConnect(body: JsonObject): JsonObject = post("/api/storage/connect", body)
suspend fun NimbusApi.storageConnectState(session: String): JsonObject = get("/api/storage/connect?session=${enc(session)}")

/** The provider list is a bare JSON array, which [NimbusApi.get] doesn't return. */
suspend fun NimbusApi.storageProviders(): List<StorageProvider> = withContext(Dispatchers.IO) {
    try {
        client.newCall(Request.Builder().url("$baseUrl/api/storage/providers").build()).execute().use { r ->
            if (!r.isSuccessful) return@withContext emptyList()
            (Http.json.parseToJsonElement(r.body?.string() ?: "[]") as? JsonArray ?: JsonArray(emptyList())).mapNotNull { it.obj() }.map { p ->
                StorageProvider(p.s("id") ?: "", p.s("name") ?: "", p["oauth"].bool(), p["native"].bool(), p["picker"].bool(),
                    p["fields"].arr().mapNotNull { it.obj() }.map { f -> StorageField(f.s("key") ?: "", f.s("label") ?: "", f["secret"].bool(), f["optional"].bool(), f["choices"].arr().mapNotNull { (it as? JsonPrimitive)?.content }) })
            }
        }
    } catch (e: Exception) { emptyList() }
}
