// Per-key sync of watch progress, prefs and lists with the server: local changes queue up, then merge by timestamp.

package app.nimbus.android.sync

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.put
import java.util.UUID

/** One queued local change, waiting to be pushed (kept across restarts, sent again safely: the id de-dupes). */
data class Change(val id: String, val k: String, val v: JsonElement?, val t: Long, val del: Boolean = false)

/** Where the synced copy lives. The app uses a JSON file; tests use memory. */
interface SyncPersistence {
    fun read(): String?
    fun write(text: String)
}

class MemoryPersistence : SyncPersistence {
    var text: String? = null
    override fun read() = text
    override fun write(text: String) { this.text = text }
}

/** The two server calls sync needs (see "Sync for other devices" in server/API_NOTES.md). */
interface SyncTransport {
    suspend fun pull(since: String?): JsonObject
    suspend fun push(body: JsonObject): JsonObject
}

/**
 * Offline-first copy of one profile's synced state (progress, ratings, lists, prefs):
 *   change locally -> update `values`, append to `queue`
 *   sync()         -> push the queue (apply what the server kept instead), then pull pages since our cursor.
 * Pure Kotlin (no Android), so the merge/queue logic is unit-tested on the JVM.
 */
class SyncEngine(private val store: SyncPersistence, private val deviceId: String, private val now: () -> Long = System::currentTimeMillis) {
    val values = LinkedHashMap<String, JsonElement>()
    val queue = ArrayList<Change>()
    var cursor: String? = null
        private set
    var onChange: (() -> Unit)? = null

    init { load() }

    private fun load() {
        val text = store.read() ?: return
        try {
            val o = Json.parseToJsonElement(text).jsonObject
            cursor = (o["cursor"] as? JsonPrimitive)?.takeIf { it.isString }?.content
            (o["values"] as? JsonObject)?.forEach { (k, v) -> values[k] = v }
            (o["queue"] as? JsonArray)?.forEach { e ->
                val c = e as? JsonObject ?: return@forEach
                queue.add(Change(
                    id = (c["id"] as JsonPrimitive).content, k = (c["k"] as JsonPrimitive).content, v = c["v"],
                    t = (c["t"] as JsonPrimitive).content.toLong(), del = (c["del"] as? JsonPrimitive)?.content == "true",
                ))
            }
        } catch (e: Exception) {
            values.clear(); queue.clear(); cursor = null     // unreadable file: start over, the server has the truth
        }
    }

    private fun save() {
        store.write(buildJsonObject {
            cursor?.let { put("cursor", it) }
            put("values", JsonObject(values))
            put("queue", buildJsonArray { queue.forEach { add(changeJson(it)) } })
        }.toString())
    }

    private fun changeJson(c: Change) = buildJsonObject {
        put("id", c.id); put("k", c.k); put("t", c.t)
        if (c.del) put("del", true) else put("v", c.v ?: JsonPrimitive(0))
    }

    @Synchronized fun get(key: String): JsonElement? = values[key]
    @Synchronized fun keys(prefix: String): List<String> = values.keys.filter { it.startsWith(prefix) }

    /** A local edit: visible immediately, pushed at the next sync. A newer edit of the same key replaces the queued one. */
    @Synchronized fun set(key: String, value: JsonElement) {
        values[key] = value
        queue.removeAll { it.k == key }
        queue.add(Change(UUID.randomUUID().toString(), key, value, now()))
        save(); onChange?.invoke()
    }

    @Synchronized fun delete(key: String) {
        values.remove(key)
        queue.removeAll { it.k == key }
        queue.add(Change(UUID.randomUUID().toString(), key, null, now(), del = true))
        save(); onChange?.invoke()
    }

    @Synchronized private fun applyRemote(o: JsonObject) {
        val k = (o["k"] as? JsonPrimitive)?.content ?: return
        if ((o["del"] as? JsonPrimitive)?.content == "true") values.remove(k) else o["v"]?.let { values[k] = it }
    }

    @Synchronized private fun pending(): List<Change> = queue.toList()
    /** Local edits the server hasn't taken yet. */
    @Synchronized fun pendingCount(): Int = queue.size

    /** Push then pull. Returns false (and keeps the queue) when the server couldn't be reached. */
    suspend fun sync(transport: SyncTransport): Boolean {
        try {
            val sending = pending()
            if (sending.isNotEmpty()) {
                val res = transport.push(buildJsonObject {
                    put("device", deviceId); put("clientTime", now())
                    put("changes", buildJsonArray { sending.forEach { add(changeJson(it)) } })
                })
                synchronized(this) {
                    // the server kept something else for these: take its value
                    listOf("superseded", "rejected").forEach { name ->
                        (res[name] as? JsonArray)?.forEach { e -> (e as? JsonObject)?.takeIf { it["v"] != null || it["del"] != null }?.let(::applyRemote) }
                    }
                    val sent = sending.map { it.id }.toSet()
                    queue.removeAll { it.id in sent }      // edits made while we were sending stay queued
                    save()
                }
            }
            var first = true
            while (true) {
                val page = transport.pull(cursor)
                synchronized(this) {
                    if (first && (page["reset"] as? JsonPrimitive)?.content == "true") {
                        val mine = queue.map { it.k }.toSet()
                        values.keys.retainAll(mine)        // keep only what we still have to push
                    }
                    val queued = queue.map { it.k }.toSet()
                    (page["changes"] as? JsonArray)?.forEach { e ->
                        val o = e as? JsonObject ?: return@forEach
                        val k = (o["k"] as? JsonPrimitive)?.content
                        if (k != null && k !in queued) applyRemote(o)   // an unpushed local edit wins until the server rules on it
                    }
                    (page["cursor"] as? JsonPrimitive)?.content?.let { cursor = it }
                    save()
                }
                first = false
                if ((page["more"] as? JsonPrimitive)?.content != "true") break
            }
            onChange?.invoke()
            return true
        } catch (e: Exception) {
            return false
        }
    }
}

/** How long to wait before sending unsent changes again: 3 s, then doubling, never more than a minute. */
object SyncRetry {
    fun next(previousMs: Long): Long = if (previousMs <= 0) 3_000L else (previousMs * 2).coerceAtMost(60_000L)
}
