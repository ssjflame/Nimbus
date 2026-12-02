package app.nimbus.android

import app.nimbus.android.data.Title
import app.nimbus.android.data.UserLists
import app.nimbus.android.sync.MemoryPersistence
import app.nimbus.android.sync.SyncEngine
import kotlinx.coroutines.test.runTest
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** Named lists on top of the synced store: the "Save to…" picker and the My List page use only this. */
class UserListsTest {
    private fun title(id: String, tmdb: Int? = null, show: Boolean = false) = Title(
        id = id, type = if (show) "show" else "movie", tmdbId = tmdb, title = id, year = 2020, description = "", genres = emptyList(),
        poster = null, backdrop = null, card = null, logo = null, rating = null, ageRating = null, available = false, videoPath = null,
        runtime = null, released = true, recommended = false, reason = null, episodes = emptyList(),
    )

    private var clock = 1_000_000L
    private fun lists(eng: SyncEngine = SyncEngine(MemoryPersistence(), "phone")): Pair<UserLists, SyncEngine> = UserLists(eng, { clock++ }) to eng

    @Test fun myList_isThereBeforeTheFirstSync_andOldTogglesShow() {
        val (l, eng) = lists()
        assertEquals(listOf("mylist"), l.all().map { it.id })
        eng.set("item/mylist/lib1", buildJsonObject { put("added", 5) })      // how the app saved My List before lists existed
        assertEquals(listOf("lib1"), l.all().first().items.map { it.key })
        assertEquals(setOf("mylist"), l.listsWith(title("lib1")))
    }

    @Test fun add_goesToTheFront_onceOnly_underEitherKey() {
        val (l, eng) = lists()
        val a = title("lib1", 603); val b = title("tmdb:movie:604", 604)
        l.add("mylist", a); l.add("mylist", b); l.add("mylist", b)
        assertEquals(listOf("tmdb:movie:604", "lib1"), l.get("mylist")!!.items.map { it.key })
        assertNotNull("My List became a real list when it was first edited", eng.get("list/mylist"))
        // the same film, saved from the catalogue on another device, counts as in the list for the library copy
        eng.set("item/mylist/tmdb:movie:700", buildJsonObject { put("added", 1); put("pos", 9.0) })
        assertTrue(l.has(l.get("mylist")!!, title("lib7", 700)))
        l.remove("mylist", title("lib7", 700))
        assertFalse(l.has(l.get("mylist")!!, title("lib7", 700)))
    }

    @Test fun create_rename_flags_delete() {
        val (l, eng) = lists()
        assertNull("a list needs a name", l.create("   "))
        val id = l.create("MCU", "in order")!!
        val id2 = l.create("Watch soon")!!
        assertEquals(listOf("mylist", id, id2), l.all().map { it.id })
        l.update(id, title = "Marvel", showOnHome = true, prioList = true)
        val m = l.get(id)!!
        assertEquals("Marvel", m.title); assertEquals("in order", m.subtitle); assertTrue(m.showOnHome); assertTrue(m.prioList); assertFalse(m.noRecs)
        l.add(id, title("lib1")); l.add(id, title("lib2"))
        l.delete(id)
        assertEquals(listOf("mylist", id2), l.all().map { it.id })
        assertTrue("its titles went with it", eng.keys("item/$id/").isEmpty())
        l.delete("mylist")
        assertEquals("My List can't be deleted", "mylist", l.all().first().id)
    }

    @Test fun moveList_keepsMyListFirst() {
        val (l, _) = lists()
        val a = l.create("A")!!; val b = l.create("B")!!; val c = l.create("C")!!
        l.moveList(c, -1)
        assertEquals(listOf("mylist", a, c, b), l.all().map { it.id })
        l.moveList(a, -1)                                             // already first after My List: stays
        assertEquals(listOf("mylist", a, c, b), l.all().map { it.id })
        l.moveList(a, 1)
        assertEquals(listOf("mylist", c, a, b), l.all().map { it.id })
    }

    @Test fun move_changesOnlyThatTitle_andPriorityFirstKeepsTheRest() {
        val (l, eng) = lists()
        val id = l.create("Later")!!
        listOf("d", "c", "b", "a").forEach { l.add(id, title(it)) }
        assertEquals(listOf("a", "b", "c", "d"), l.get(id)!!.items.map { it.key })
        val before = l.get(id)!!.items.associate { it.key to it.pos }
        l.move(id, "d", 1)
        assertEquals(listOf("a", "d", "b", "c"), l.get(id)!!.items.map { it.key })
        assertEquals("only the moved title got a new position", listOf("a", "b", "c").map { before[it] }, listOf("a", "b", "c").map { k -> l.get(id)!!.items.first { it.key == k }.pos })
        l.move(id, "a", 3)
        assertEquals(listOf("d", "b", "c", "a"), l.get(id)!!.items.map { it.key })
        l.move(id, "c", 0)
        assertEquals(listOf("c", "d", "b", "a"), l.get(id)!!.items.map { it.key })
        l.setPrio(id, "b", true); l.setPrio(id, "a", true)
        l.sortPrio(id)
        assertEquals(listOf("b", "a", "c", "d"), l.get(id)!!.items.map { it.key })
        assertEquals(listOf(true, true, false, false), l.get(id)!!.items.map { it.prio })
    }

    @Test fun priorityLists_isOffUntilTurnedOn() {
        val (l, eng) = lists()
        assertFalse(l.priorityOn)
        l.priorityOn = true
        assertTrue(l.priorityOn)
        assertEquals(JsonPrimitive(true), eng.get("pref/priorityLists"))
    }

    @Test fun changes_survive_an_unreachable_server_and_reach_another_device() = runTest {
        val server = FakeServer()
        val (l, eng) = lists()
        server.down = true
        val id = l.create("Trip")!!
        l.add(id, title("lib1"))
        assertFalse(eng.sync(server))
        assertEquals("still there, still queued", listOf("lib1"), l.get(id)!!.items.map { it.key })
        assertTrue(eng.queue.isNotEmpty())
        server.down = false
        assertTrue(eng.sync(server))
        assertTrue(eng.queue.isEmpty())
        val tablet = SyncEngine(MemoryPersistence(), "tablet")
        tablet.sync(server)
        val there = UserLists(tablet)
        assertEquals("Trip", there.get(id)!!.title)
        assertEquals(listOf("lib1"), there.get(id)!!.items.map { it.key })
    }

    @Test fun catalogueKeys() {
        assertEquals(listOf("lib1", "tmdb:show:1399"), UserLists.keysOf(title("lib1", 1399, show = true)))
        assertEquals(listOf("tmdb:movie:603"), UserLists.keysOf(title("tmdb:movie:603", 603)))
        assertEquals("movie" to 603, UserLists.catalogRef("tmdb:movie:603"))
        assertNull(UserLists.catalogRef("lib1"))
    }
}
