package app.nimbus.android

import app.nimbus.android.sync.MemoryPersistence
import app.nimbus.android.sync.SyncEngine
import app.nimbus.android.sync.SyncTransport
import kotlinx.coroutines.test.runTest
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** A tiny stand-in for the server: newest-wins store with a sequence number as the cursor. */
class FakeServer : SyncTransport {
    val log = ArrayList<JsonObject>()
    val seen = HashSet<String>()
    var down = false
    var supersedeWith: JsonObject? = null
    var pushes = 0

    override suspend fun pull(since: String?): JsonObject {
        if (down) throw java.io.IOException("offline")
        val from = since?.toIntOrNull()
        return buildJsonObject {
            put("cursor", log.size.toString())
            put("changes", JsonArray(if (from == null) log.toList() else log.drop(from)))
            put("more", false)
            if (from == null) put("reset", true)
        }
    }

    override suspend fun push(body: JsonObject): JsonObject {
        if (down) throw java.io.IOException("offline")
        pushes++
        var applied = 0; var dup = 0
        val superseded = ArrayList<JsonObject>()
        (body["changes"] as JsonArray).forEach { e ->
            val c = e as JsonObject
            val id = (c["id"] as JsonPrimitive).content
            if (!seen.add(id)) { dup++; return@forEach }
            val s = supersedeWith
            if (s != null && s["k"] == c["k"]) { superseded.add(s); log.add(s); return@forEach }
            log.add(buildJsonObject { c.forEach { (k, v) -> if (k != "id") put(k, v) } }); applied++
        }
        return buildJsonObject { put("ok", true); put("applied", applied); put("duplicate", dup); put("superseded", JsonArray(superseded)); put("rejected", buildJsonArray { }) }
    }
}

class SyncEngineTest {
    private var clock = 1000L
    private fun engine(p: MemoryPersistence = MemoryPersistence(), dev: String = "a") = SyncEngine(p, dev) { clock++ }

    @Test fun localEditIsQueuedPushedAndSurvivesRestart() = runTest {
        val disk = MemoryPersistence(); val server = FakeServer()
        val e = engine(disk)
        e.set("rating/tmdb:movie:603", JsonPrimitive(9))
        assertEquals(1, e.queue.size)
        val again = engine(disk)                       // app restarted before syncing
        assertEquals(1, again.queue.size)
        assertEquals(JsonPrimitive(9), again.get("rating/tmdb:movie:603"))
        assertTrue(again.sync(server))
        assertEquals(0, again.queue.size)
        assertEquals(1, server.log.size)
    }

    @Test fun offlineKeepsQueueAndRetryDoesNotDuplicate() = runTest {
        val server = FakeServer(); val e = engine()
        e.set("pref/theme", JsonPrimitive("plum"))
        server.down = true
        assertFalse(e.sync(server))
        assertEquals(1, e.queue.size)
        server.down = false
        assertTrue(e.sync(server)); assertTrue(e.sync(server))
        assertEquals(1, server.log.size)
    }

    @Test fun twoDevicesConverge() = runTest {
        val server = FakeServer()
        val phone = engine(dev = "phone"); val tablet = engine(dev = "tablet")
        phone.set("item/mylist/tmdb:movie:1", buildJsonObject { put("added", 1) })
        tablet.set("item/mylist/tmdb:movie:2", buildJsonObject { put("added", 2) })
        phone.sync(server); tablet.sync(server); phone.sync(server)
        assertEquals(phone.keys("item/").toSet(), tablet.keys("item/").toSet())
        assertEquals(2, phone.keys("item/mylist/").size)
    }

    @Test fun deleteTravels() = runTest {
        val server = FakeServer(); val a = engine(dev = "a"); val b = engine(dev = "b")
        a.set("rating/x", JsonPrimitive(7)); a.sync(server); b.sync(server)
        assertEquals(JsonPrimitive(7), b.get("rating/x"))
        b.delete("rating/x"); b.sync(server); a.sync(server)
        assertNull(a.get("rating/x"))
    }

    @Test fun supersededValueReplacesLocal() = runTest {
        val server = FakeServer(); val e = engine()
        server.supersedeWith = buildJsonObject { put("k", "progress/v.mkv"); put("v", buildJsonObject { put("t", 900) }); put("t", 5) }
        e.set("progress/v.mkv", buildJsonObject { put("t", 100) })
        e.sync(server)
        assertEquals(buildJsonObject { put("t", 900) }, e.get("progress/v.mkv"))
        assertEquals(0, e.queue.size)
    }

    @Test fun newerLocalEditReplacesQueuedOne() {
        val e = engine()
        e.set("pref/a", JsonPrimitive(1)); e.set("pref/a", JsonPrimitive(2))
        assertEquals(1, e.queue.size)
        assertEquals(JsonPrimitive(2), e.queue[0].v)
    }

    @Test fun corruptFileStartsClean() {
        val disk = MemoryPersistence(); disk.text = "{not json"
        val e = engine(disk)
        assertEquals(0, e.values.size); assertNull(e.cursor)
    }

    @Test fun anUnsentSaveIsCountedUntilTheServerTakesIt() = runTest {
        val server = FakeServer(); val e = engine(MemoryPersistence())
        server.down = true
        e.set("list/a", JsonPrimitive(1))
        assertFalse(e.sync(server)); assertEquals(1, e.pendingCount())       // kept, so the app knows to try again
        server.down = false
        assertTrue(e.sync(server)); assertEquals(0, e.pendingCount())
    }

    @Test fun retriesStartAtThreeSecondsAndStopGrowingAtAMinute() {
        var d = 0L; val seen = ArrayList<Long>()
        repeat(7) { d = app.nimbus.android.sync.SyncRetry.next(d); seen.add(d) }
        assertEquals(listOf(3_000L, 6_000L, 12_000L, 24_000L, 48_000L, 60_000L, 60_000L), seen)
    }
}
