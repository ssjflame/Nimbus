// The list of servers this app is signed in to (ServerBook) and the relay of profile changes between them.

package app.nimbus.android.data

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import java.io.File

/**
 * One server this app is signed in to, with the profile last used there. The app talks to one server at a time
 * (the Session); the others wait here so switching is one tap and a profile can follow its owner between them.
 */
data class SavedServer(
    val key: String, val baseUrl: String, val token: String, val fingerprint: String?, val serverName: String?, val serverId: String?,
    val userName: String?, val role: String?, val urls: List<String>,
    val profileId: String?, val profileName: String?, val profileAvatar: String?, val profileKids: Boolean,
    val profileUuid: String?, val pColor: String?, val pFace: String?,
    /** Relay bookkeeping for the roaming profile: cursors per direction and the changes already carried across. */
    val cursors: Map<String, String> = emptyMap(), val relayed: List<String> = emptyList(),
    val p2pId: String? = null, val p2pRelay: String? = null, val secure: Boolean = false,
) {
    fun toJson(): JsonObject = buildJsonObject {
        put("key", key); put("baseUrl", baseUrl); put("token", token); put("fingerprint", fingerprint); put("serverName", serverName)
        put("serverId", serverId); put("userName", userName); put("role", role); put("urls", JsonArray(urls.map { JsonPrimitive(it) }))
        put("profileId", profileId); put("profileName", profileName); put("profileAvatar", profileAvatar); put("profileKids", profileKids)
        put("profileUuid", profileUuid); put("pColor", pColor); put("pFace", pFace)
        put("cursors", JsonObject(cursors.mapValues { JsonPrimitive(it.value) })); put("relayed", JsonArray(relayed.map { JsonPrimitive(it) }))
        put("p2pId", p2pId); put("p2pRelay", p2pRelay); put("secure", secure)
    }

    /** The session to switch to; device id and this device's own settings stay as they are. */
    fun toSession(now: Session): Session = now.copy(
        baseUrl = baseUrl, token = token, fingerprint = fingerprint, serverName = serverName, serverId = serverId, userName = userName, role = role,
        urls = urls, profileId = profileId, profileName = profileName, profileAvatar = profileAvatar, profileKids = profileKids,
        p2pId = p2pId, p2pRelay = p2pRelay, secure = secure,
        prefs = now.prefs + listOfNotNull(pColor?.let { "pColor" to it }, pFace?.let { "pFace" to it }),
    )

    companion object {
        fun keyOf(s: Session): String = s.serverId?.takeIf { it.isNotEmpty() } ?: (s.baseUrl ?: "")

        fun of(s: Session, uuid: String?, old: SavedServer?): SavedServer? {
            val token = s.token ?: return null
            if (s.standalone) return null       // "Nimbus on this phone" isn't a server to sign in to
            // never the tunnel's local address (its port changes): a real one, the tunnel is opened again when needed
            val base = s.baseUrl?.takeIf { s.p2pId == null || !Failover.isTunnel(it) } ?: Failover.keep(s.urls, s.p2pId).firstOrNull() ?: s.baseUrl ?: return null
            return SavedServer(
                keyOf(s), base, token, s.fingerprint, s.serverName, s.serverId, s.userName, s.role, s.urls,
                s.profileId, s.profileName, s.profileAvatar, s.profileKids,
                uuid ?: (if (old != null && old.profileId == s.profileId) old.profileUuid else null), s.prefs["pColor"], s.prefs["pFace"],
                old?.cursors ?: emptyMap(), old?.relayed ?: emptyList(), s.p2pId, s.p2pRelay, s.secure,
            )
        }

        fun from(o: JsonObject): SavedServer? {
            val base = o.s("baseUrl") ?: return null
            val token = o.s("token") ?: return null
            return SavedServer(
                o.s("key") ?: o.s("serverId") ?: base, base, token, o.s("fingerprint"), o.s("serverName"), o.s("serverId"), o.s("userName"), o.s("role"),
                o["urls"].arr().mapNotNull { it.str() }, o.s("profileId"), o.s("profileName"), o.s("profileAvatar"), o["profileKids"].bool(),
                o.s("profileUuid"), o.s("pColor"), o.s("pFace"),
                o["cursors"].obj()?.mapNotNull { (k, v) -> v.str()?.let { k to it } }?.toMap() ?: emptyMap(),
                o["relayed"].arr().mapNotNull { it.str() }, Failover.cleanId(o.s("p2pId")), o.s("p2pRelay"), o["secure"].bool(),
            )
        }
    }
}

/** The servers this app is signed in to, kept in a private file. `file` null = memory only (tests, the screen tour). */
class ServerBook(private val file: File?) {
    private var list: List<SavedServer> = load()

    /** Tokens are encrypted on disk ([Vault]); a file from before that is read as it is and written back sealed. */
    private fun load(): List<SavedServer> = try {
        val text = file?.takeIf { it.exists() }?.readText() ?: return emptyList()
        val raw = parse(text)
        val out = raw.mapNotNull { s -> Vault.open(s.token)?.let { s.copy(token = it) } }
        if (raw.any { !Vault.isSealed(it.token) }) { list = out; save() }
        out
    } catch (e: Exception) { emptyList() }

    private fun save() {
        val f = file ?: return
        try { val tmp = File(f.path + ".tmp"); tmp.writeText(dump(list.map { it.copy(token = Vault.seal(it.token) ?: it.token) })); tmp.renameTo(f) } catch (e: Exception) { }
    }

    @Synchronized fun all(): List<SavedServer> = list
    @Synchronized fun get(key: String): SavedServer? = list.firstOrNull { it.key == key }
    @Synchronized fun others(current: Session): List<SavedServer> = SavedServer.keyOf(current).let { k -> list.filter { it.key != k } }

    /** Keeps the signed-in server (and the profile in use on it) up to date in the book. */
    @Synchronized fun remember(s: Session, uuid: String? = null) {
        val key = SavedServer.keyOf(s)
        val now = SavedServer.of(s, uuid, list.firstOrNull { it.key == key }) ?: return
        if (list.firstOrNull { it.key == key } == now) return
        list = list.filter { it.key != key } + now
        save()
    }

    @Synchronized fun put(server: SavedServer) { list = list.filter { it.key != server.key } + server; save() }
    @Synchronized fun remove(key: String) { list = list.filter { it.key != key }; save() }

    companion object {
        fun parse(text: String): List<SavedServer> =
            (Http.json.parseToJsonElement(text).obj()?.get("servers") as? JsonArray)?.mapNotNull { it.obj()?.let(SavedServer::from) } ?: emptyList()
        fun dump(list: List<SavedServer>): String = buildJsonObject { put("servers", JsonArray(list.map { it.toJson() })) }.toString()
    }
}

/**
 * Carries the part of a profile that travels (ratings, lists, look) between two servers. Pure: given what one server
 * returned from a portable pull, it says what to push to the other and what to remember, so nothing bounces back and
 * forth for ever.
 */
object PortableRelay {
    const val MAX_REMEMBERED = 600

    private fun mark(c: JsonObject): String? {
        val k = c.s("k") ?: return null
        return k + "|" + (c["t"].long() ?: 0L) + (if (c["del"].bool()) "|x" else "")
    }

    /** `changes`: from a pull. `relayed`: marks of what this app already carried either way. -> (push body or null, new marks). */
    fun plan(changes: List<JsonElement>, relayed: List<String>, device: String, now: Long): Pair<JsonObject?, List<String>> {
        val seen = relayed.toHashSet()
        val out = ArrayList<JsonObject>()
        val marks = ArrayList<String>()
        for (e in changes) {
            val c = e.obj() ?: continue
            val m = mark(c) ?: continue
            if (!seen.add(m)) continue          // we carried this one over ourselves: it is only coming back
            marks.add(m)
            out.add(buildJsonObject {
                put("id", "relay-" + m.hashCode().toUInt().toString(16) + "-" + (c["t"].long() ?: 0L).toString(36))
                put("k", c.s("k"))
                put("t", c["t"].long() ?: now)
                if (c["del"].bool()) put("del", true) else put("v", c["v"] ?: kotlinx.serialization.json.JsonNull)
            })
        }
        if (out.isEmpty()) return null to relayed
        val body = buildJsonObject { put("device", device); put("clientTime", now); put("changes", JsonArray(out)) }
        return body to (relayed + marks).takeLast(MAX_REMEMBERED)
    }
}
