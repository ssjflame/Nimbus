package app.nimbus.android.local

import android.content.Context
import android.graphics.Bitmap
import android.media.MediaMetadataRetriever
import app.nimbus.android.data.arr
import app.nimbus.android.data.bool
import app.nimbus.android.data.foldText
import app.nimbus.android.data.int
import app.nimbus.android.data.obj
import app.nimbus.android.data.s
import fi.iki.elonen.NanoHTTPD
import fi.iki.elonen.NanoHTTPD.IHTTPSession
import fi.iki.elonen.NanoHTTPD.Method
import fi.iki.elonen.NanoHTTPD.Response
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import java.io.File
import java.io.FileInputStream
import java.security.MessageDigest

/**
 * The phone as its own Nimbus server: answers the same API the real server does, on 127.0.0.1 only, for the part of it
 * this app uses. Every screen, the image loader and the player therefore work exactly as they do against a computer.
 * This loopback API is the seam for the embedded Rust core (server-rs built for Android): it will listen here instead,
 * and bring linking, sharing and the full catalogue with it.
 */
class LocalServer(private val ctx: Context, private val lib: LocalLibrary, port: Int) : NanoHTTPD("127.0.0.1", port) {
    val serverId: String get() = "local-" + lib.token.take(12)

    private fun json(o: JsonElement, status: Response.Status = Response.Status.OK): Response = newFixedLengthResponse(status, "application/json; charset=utf-8", o.toString())
    private fun error(status: Response.Status, msg: String): Response = json(buildJsonObject { put("error", msg) }, status)
    private fun ok() = json(buildJsonObject { put("ok", true) })

    override fun serve(session: IHTTPSession): Response = try { route(session) } catch (e: Exception) { error(Response.Status.INTERNAL_ERROR, "Something went wrong on this phone: ${e.message ?: e.javaClass.simpleName}") }

    private fun route(s: IHTTPSession): Response {
        val path = s.uri ?: "/"
        fun q(k: String): String? = s.parameters[k]?.firstOrNull()
        if (path == "/api/ping") return json(buildJsonObject { put("id", serverId) })
        // other apps on the phone can reach 127.0.0.1 too, so everything else needs the secret this app generated
        val auth = s.headers["authorization"]?.removePrefix("Bearer ")?.trim() ?: q("t")
        val signedIn = auth != null && MessageDigest.isEqual(auth.toByteArray(), lib.token.toByteArray())
        if (path == "/api/auth/state") return json(buildJsonObject {
            put("setup", true); put("signedIn", signedIn); put("local", true)
            put("server", buildJsonObject { put("id", serverId); put("name", "This phone"); put("version", 1); put("standalone", true) })
        })
        if (!signedIn) return error(Response.Status.UNAUTHORIZED, "Not allowed")
        val post = s.method == Method.POST
        val body: JsonObject by lazy {
            if (!post) JsonObject(emptyMap()) else try {
                val files = HashMap<String, String>(); s.parseBody(files)
                Json.parseToJsonElement(files["postData"] ?: "{}").obj() ?: JsonObject(emptyMap())
            } catch (e: Exception) { JsonObject(emptyMap()) }
        }
        return when {
            path == "/api/profiles" -> if (post) profilesPost(body) else json(buildJsonObject { put("profiles", lib.profiles) })
            path.startsWith("/api/profiles/") && path.endsWith("/avatar") -> avatarPost(path.removePrefix("/api/profiles/").removeSuffix("/avatar"), body, s.method == Method.DELETE)
            path.startsWith("/api/avatars/u/") -> file(File(lib.avatarDir, File(path).name), "image/jpeg")
            path == "/api/avatars" -> json(buildJsonObject { put("categories", JsonArray(emptyList())); put("avatars", JsonArray(emptyList())) })
            path == "/api/library" -> json(buildJsonObject { put("titles", JsonArray(lib.titles)); put("scanning", lib.scanning) })
            path == "/api/catalog/rows" -> json(buildJsonObject { put("rows", rows()) })
            path == "/api/catalog/search" -> {
                val needle = (q("q") ?: "").trim().lowercase()
                json(buildJsonObject {
                    put("results", JsonArray(if (needle.isEmpty()) emptyList() else lib.titles.filter { foldText(it.s("title")).contains(foldText(needle)) }.take(60)))
                    put("people", JsonArray(emptyList()))
                })
            }
            path == "/api/catalog/details" -> json(lib.details(q("id")?.toIntOrNull() ?: -1))
            path == "/api/thumb" -> thumb(q("v") ?: "", q("w")?.toIntOrNull() ?: 640)
            path == "/api/stream/qualities" -> json(buildJsonObject {
                put("canConvert", false)
                put("options", buildJsonArray { add(buildJsonObject { put("id", "original"); put("label", "Original"); put("detail", ""); put("direct", true) }) })
            })
            path == "/api/markers" -> json(buildJsonObject { put("intro", null as String?); put("credits", null as String?) })
            path == "/api/subs/list" -> json(buildJsonObject { put("subtitles", JsonArray(emptyList())) })
            path == "/api/shows/missing" -> json(JsonObject(emptyMap()))
            path == "/api/parental/me" -> json(buildJsonObject { put("restricted", false); put("locked", null as String?); put("lockedHasPin", false); put("profiles", JsonArray(emptyList())) })
            path == "/api/parental/enter" || path == "/api/parental/leave" -> json(buildJsonObject { put("ok", true); put("locked", null as String?) })
            path == "/api/devices" -> json(buildJsonObject { put("devices", JsonArray(emptyList())) })
            path == "/api/auth/logout" -> ok()
            else -> error(Response.Status.NOT_FOUND, "Not available on this phone")
        }
    }

    private fun file(f: File, mime: String): Response =
        if (!f.isFile) error(Response.Status.NOT_FOUND, "Not found")
        else newFixedLengthResponse(Response.Status.OK, mime, FileInputStream(f), f.length()).apply { addHeader("Cache-Control", "max-age=31536000") }

    // ---- profiles (same shapes as the server: {action: create|update|delete, id, name, color, face, kids, avatar})
    @Synchronized private fun profilesPost(b: JsonObject): Response {
        val list = lib.profiles.mapNotNull { it.obj() }.toMutableList()
        val name = (b.s("name") ?: "").trim().take(20)
        when (b.s("action")) {
            "create" -> {
                if (list.size >= 10) return error(Response.Status.BAD_REQUEST, "You can have up to 10 profiles")
                if (name.isEmpty()) return error(Response.Status.BAD_REQUEST, "Give the profile a name")
                list += buildJsonObject {
                    put("id", "p" + (System.currentTimeMillis() % 1_000_000_000L)); put("name", name)
                    put("color", (b["color"].int() ?: 0).mod(8)); put("face", (b["face"].int() ?: 0).mod(6)); put("kids", b["kids"].bool()); put("avatar", "")
                }
            }
            "update" -> {
                val i = list.indexOfFirst { it.s("id") == b.s("id") }
                if (i < 0) return error(Response.Status.NOT_FOUND, "That profile doesn't exist any more")
                val old = list[i]
                list[i] = JsonObject(old.toMutableMap().apply {
                    if (name.isNotEmpty()) put("name", JsonPrimitive(name))
                    put("color", JsonPrimitive((b["color"].int() ?: old["color"].int() ?: 0).mod(8))); put("face", JsonPrimitive((b["face"].int() ?: old["face"].int() ?: 0).mod(6)))
                    put("kids", JsonPrimitive(b["kids"].bool()))
                    // only "" (back to the drawn face) can be set here: this phone has no avatar library, photos go through the upload
                    if (b.containsKey("avatar") && (b.s("avatar") ?: "").isEmpty()) put("avatar", JsonPrimitive(""))
                })
            }
            "delete" -> list.removeAll { it.s("id") == b.s("id") }
            else -> return error(Response.Status.BAD_REQUEST, "Unknown action")
        }
        lib.profiles = JsonArray(list)
        return json(buildJsonObject { put("ok", true); put("profiles", lib.profiles) })
    }

    @Synchronized private fun avatarPost(pid: String, b: JsonObject, delete: Boolean): Response {
        val list = lib.profiles.mapNotNull { it.obj() }.toMutableList()
        val i = list.indexOfFirst { it.s("id") == pid }
        if (i < 0) return error(Response.Status.NOT_FOUND, "That profile doesn't exist any more")
        var ref = ""
        if (!delete && !b["remove"].bool()) {
            val bytes = try { android.util.Base64.decode((b.s("data") ?: "").substringAfter("base64,"), android.util.Base64.DEFAULT) } catch (e: Exception) { ByteArray(0) }
            val jpeg = bytes.size > 3 && bytes[0] == 0xFF.toByte() && bytes[1] == 0xD8.toByte()
            val png = bytes.size > 8 && bytes[0] == 0x89.toByte() && bytes[1] == 0x50.toByte()
            if ((!jpeg && !png) || bytes.size > 2_000_000) return error(Response.Status.BAD_REQUEST, "That picture can't be used. Choose a JPEG or PNG under 2 MB.")
            val name = MessageDigest.getInstance("SHA-1").digest(bytes).joinToString("") { "%02x".format(it) }.take(20) + if (png) ".png" else ".jpg"
            File(lib.avatarDir, name).writeBytes(bytes)
            ref = "up:$name"
        }
        list[i] = JsonObject(list[i].toMutableMap().apply { put("avatar", JsonPrimitive(ref)) })
        lib.profiles = JsonArray(list)
        val used = list.mapNotNull { it.s("avatar")?.removePrefix("up:") }.toSet()
        lib.avatarDir.listFiles()?.forEach { if (it.name !in used) it.delete() }
        return json(buildJsonObject { put("profile", list[i]); put("profiles", lib.profiles) })
    }

    /** With details from TMDB the library is grouped by genre; without, Home shows Continue Watching and Recently Added on its own. */
    private fun rows(): JsonArray = buildJsonArray {
        val byGenre = LinkedHashMap<String, MutableList<JsonObject>>()
        lib.titles.forEach { t -> t["genres"].arr().mapNotNull { (it as? JsonPrimitive)?.content }.take(2).forEach { g -> byGenre.getOrPut(g) { ArrayList() } += t } }
        byGenre.entries.filter { it.value.size >= 3 }.sortedByDescending { it.value.size }.take(8).forEach { (g, items) ->
            add(buildJsonObject { put("key", "genre:$g"); put("title", g); put("items", JsonArray(items.take(30))) })
        }
    }

    /** A frame from the video as its artwork (made once, then kept), so films look like films even without TMDB. */
    private fun thumb(videoPath: String, width: Int): Response {
        val uri = lib.uris[videoPath] ?: return error(Response.Status.NOT_FOUND, "Not found")
        val w = if (width > 800) 960 else 480
        val out = File(lib.thumbDir, MessageDigest.getInstance("SHA-1").digest(videoPath.toByteArray()).joinToString("") { "%02x".format(it) }.take(24) + "-$w.jpg")
        if (!out.isFile || out.length() == 0L) synchronized(this) {
            if (!out.isFile || out.length() == 0L) {
                val r = MediaMetadataRetriever()
                try {
                    r.setDataSource(ctx, uri)
                    val ms = r.extractMetadata(MediaMetadataRetriever.METADATA_KEY_DURATION)?.toLongOrNull() ?: 0L
                    val at = (if (ms > 0) ms / 8 else 60_000L) * 1000
                    val frame = (if (android.os.Build.VERSION.SDK_INT >= 27) r.getScaledFrameAtTime(at, MediaMetadataRetriever.OPTION_CLOSEST_SYNC, w, w * 9 / 16) else r.getFrameAtTime(at, MediaMetadataRetriever.OPTION_CLOSEST_SYNC))
                        ?: return error(Response.Status.NOT_FOUND, "No picture")
                    out.outputStream().use { frame.compress(Bitmap.CompressFormat.JPEG, 82, it) }
                } catch (e: Exception) { return error(Response.Status.NOT_FOUND, "No picture") } finally { try { r.release() } catch (e: Exception) { } }
            }
        }
        return file(out, "image/jpeg")
    }
}
