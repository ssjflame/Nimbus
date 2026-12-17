// The user's named lists (My List and others): state kept through SyncEngine so they sync with the web and Mac apps.

package app.nimbus.android.data

import app.nimbus.android.sync.SyncEngine
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import java.util.UUID

data class ListItem(val key: String, val added: Long, val prio: Boolean, val pos: Double)

data class UserList(
    val id: String, val title: String, val subtitle: String, val showOnHome: Boolean,
    val prioList: Boolean, val noRecs: Boolean, val order: Double, val items: List<ListItem>,
) {
    val isDefault get() = id == UserLists.DEFAULT
}

/**
 * Named lists ("My List", "MCU", "Watch soon"…) for the profile in use: the same lists the web's "+" picker and
 * My List page edit. They live in the synced store (`list/<id>` and `item/<id>/<title key>`, see "Sync for other
 * devices" in server/API_NOTES.md), so every change shows at once, is kept when the server can't be reached and is
 * sent again later. Pure Kotlin: tested on the JVM.
 */
class UserLists(private val sync: SyncEngine, private val now: () -> Long = System::currentTimeMillis) {
    companion object {
        const val DEFAULT = "mylist"
        const val MAX_LISTS = 50
        const val PRIO_PREF = "pref/priorityLists"

        /** The keys a title may be stored under: its own id and the catalogue id `tmdb:<movie|show>:<tmdb id>` (the web's catId). */
        fun keysOf(t: Title): List<String> = listOfNotNull(t.id, t.tmdbId?.let { "tmdb:${if (t.isShow) "show" else "movie"}:$it" }).distinct()

        /** `tmdb:movie:603` -> ("movie", 603); null for a library id. */
        fun catalogRef(key: String): Pair<String, Int>? {
            val p = key.split(":")
            return if (p.size == 3 && p[0] == "tmdb" && (p[1] == "movie" || p[1] == "show")) p[2].toIntOrNull()?.let { p[1] to it } else null
        }
    }

    private fun itemKey(list: String, key: String) = "item/$list/$key"

    /** Every list, My List first, then by their order. Titles inside a list are in the list's own order. */
    fun all(): List<UserList> {
        val items = HashMap<String, ArrayList<ListItem>>()
        for (k in sync.keys("item/")) {
            val rest = k.removePrefix("item/")
            val cut = rest.indexOf('/')
            if (cut <= 0 || cut == rest.length - 1) continue
            val v = sync.get(k) as? JsonObject
            items.getOrPut(rest.substring(0, cut)) { ArrayList() }.add(
                ListItem(rest.substring(cut + 1), v?.get("added").long() ?: 0L, v?.get("prio").bool(), v?.get("pos").dbl() ?: (-1e12 - (v?.get("added").long() ?: 0L))),
            )
        }
        val out = ArrayList<UserList>()
        for (k in sync.keys("list/")) {
            val id = k.removePrefix("list/")
            val v = sync.get(k) as? JsonObject ?: continue
            out.add(UserList(
                id, v.s("title") ?: (if (id == DEFAULT) "My List" else "Untitled list"), v.s("subtitle") ?: "", v["showOnHome"].bool(),
                v["prioList"].bool(), v["noRecs"].bool(), v["order"].dbl() ?: 1e9,
                items[id].orEmpty().sortedWith(compareBy<ListItem> { it.pos }.thenBy { it.key }),
            ))
        }
        // a device that has never synced (or "Nimbus on this phone") still has its My List
        if (out.none { it.isDefault }) out.add(UserList(DEFAULT, "My List", "", false, false, false, -1.0, items[DEFAULT].orEmpty().sortedWith(compareBy<ListItem> { it.pos }.thenBy { it.key })))
        return out.sortedWith(compareBy<UserList> { !it.isDefault }.thenBy { it.order }.thenBy { it.id })
    }

    fun get(id: String): UserList? = all().firstOrNull { it.id == id }

    /** The ids of the lists that hold this title (under any of its keys). */
    fun listsWith(t: Title): Set<String> {
        val ks = keysOf(t)
        return all().filter { l -> l.items.any { it.key in ks } }.map { it.id }.toSet()
    }

    fun has(list: UserList, t: Title): Boolean = keysOf(t).let { ks -> list.items.any { it.key in ks } }

    /** "Priority lists" (off unless the person turns it on): adding to a priority list asks "Is this a priority?". */
    var priorityOn: Boolean
        get() = sync.get(PRIO_PREF).bool()
        set(on) { sync.set(PRIO_PREF, JsonPrimitive(on)) }

    private fun meta(l: UserList): JsonElement = buildJsonObject {
        put("title", l.title); put("subtitle", l.subtitle); put("showOnHome", l.showOnHome); put("order", l.order)
        if (l.prioList) put("prioList", true)
        if (l.noRecs) put("noRecs", true)
    }

    private fun put(l: UserList) = sync.set("list/${l.id}", meta(l))

    /** Makes sure My List exists as a real list before it is edited (it is only implied until the first sync). */
    private fun real(id: String): UserList? {
        val l = get(id) ?: return null
        if (l.isDefault && sync.get("list/$DEFAULT") == null) put(l)
        return l
    }

    /** A new list (after the others). Returns its id, or null when the name is empty or there are 50 lists already. */
    fun create(title: String, subtitle: String = ""): String? {
        val name = title.trim().take(40)
        val lists = all()
        if (name.isEmpty() || lists.size >= MAX_LISTS) return null
        val id = "l" + UUID.randomUUID().toString().replace("-", "").take(10)
        put(UserList(id, name, subtitle.trim().take(80), false, false, false, (lists.maxOfOrNull { if (it.isDefault) 0.0 else it.order } ?: 0.0) + 1.0, emptyList()))
        return id
    }

    fun update(id: String, title: String? = null, subtitle: String? = null, showOnHome: Boolean? = null, prioList: Boolean? = null, noRecs: Boolean? = null) {
        val l = real(id) ?: return
        put(l.copy(
            title = title?.trim()?.take(40)?.ifEmpty { null } ?: l.title, subtitle = subtitle?.trim()?.take(80) ?: l.subtitle,
            showOnHome = showOnHome ?: l.showOnHome, prioList = prioList ?: l.prioList, noRecs = noRecs ?: l.noRecs,
        ))
    }

    /** Deletes a list and what was in it. My List can't be deleted. */
    fun delete(id: String) {
        val l = get(id) ?: return
        if (l.isDefault) return
        l.items.forEach { sync.delete(itemKey(id, it.key)) }
        sync.delete("list/$id")
    }

    /** Moves a list one place up (-1) or down (+1) among the lists after My List. */
    fun moveList(id: String, by: Int) {
        val rest = all().filter { !it.isDefault }
        val i = rest.indexOfFirst { it.id == id }
        val j = i + by
        if (i < 0 || j < 0 || j >= rest.size) return
        val ids = rest.map { it.id }.toMutableList()
        ids.add(j, ids.removeAt(i))
        ids.forEachIndexed { n, lid -> rest.first { it.id == lid }.let { if (it.order != n + 1.0) put(it.copy(order = n + 1.0)) } }
    }

    private fun write(list: String, key: String, added: Long, prio: Boolean, pos: Double) =
        sync.set(itemKey(list, key), buildJsonObject { put("added", added); put("pos", pos); if (prio) put("prio", true) })

    /** Adds a title at the front of a list (no-op when it is already there under any of its keys). */
    fun add(id: String, t: Title, prio: Boolean = false) {
        val l = real(id) ?: return
        if (has(l, t)) return
        write(id, t.id, now() / 1000, prio, (l.items.minOfOrNull { it.pos } ?: 1.0) - 1.0)
    }

    fun remove(id: String, t: Title) {
        val l = get(id) ?: return
        val ks = keysOf(t)
        l.items.filter { it.key in ks }.forEach { sync.delete(itemKey(id, it.key)) }
    }

    fun removeKey(id: String, key: String) = sync.delete(itemKey(id, key))

    /** Marks / unmarks a title as a priority in a list. */
    fun setPrio(id: String, key: String, on: Boolean) {
        val item = get(id)?.items?.firstOrNull { x -> x.key == key } ?: return
        if (item.prio != on) write(id, key, item.added, on, item.pos)
    }

    /** Moves a title to another place in its list (0 = front): only that title's position changes. */
    fun move(id: String, key: String, to: Int) {
        val items = get(id)?.items ?: return
        val from = items.indexOfFirst { it.key == key }
        if (from < 0) return
        val rest = items.filterIndexed { i, _ -> i != from }
        val at = to.coerceIn(0, rest.size)
        if (at == from) return
        val before = rest.getOrNull(at - 1)?.pos
        val after = rest.getOrNull(at)?.pos
        val pos = when {
            before == null && after == null -> 0.0
            before == null -> after!! - 1.0
            after == null -> before + 1.0
            else -> (before + after) / 2.0
        }
        if (before != null && after != null && (pos <= before || pos >= after)) {       // no room left between the two: number the list again
            val order = rest.toMutableList().apply { add(at, items[from]) }
            order.forEachIndexed { i, x -> if (x.pos != i.toDouble()) write(id, x.key, x.added, x.prio, i.toDouble()) }
        } else write(id, key, items[from].added, items[from].prio, pos)
    }

    /** Priority titles first; otherwise the order is kept. */
    fun sortPrio(id: String) {
        val items = get(id)?.items ?: return
        val order = items.filter { it.prio } + items.filter { !it.prio }
        if (order == items) return
        order.forEachIndexed { i, x -> if (x.pos != i.toDouble()) write(id, x.key, x.added, x.prio, i.toDouble()) }
    }
}
