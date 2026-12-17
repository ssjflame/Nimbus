// On-disk cache of the last Home rows and library, so Home can draw at launch before the server answers.

package app.nimbus.android.data

import android.content.Context
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonObject
import java.io.File
import java.security.MessageDigest

/**
 * The last library and Home rows this device saw, per server and profile, kept on disk so Home draws at once on the
 * next launch (then refreshes from the server). Like the web app's kept rows: never shown for longer than 3 days.
 */
object HomeCache {
    private const val MAX_AGE_MS = 3L * 24 * 3600 * 1000

    private fun file(ctx: Context, server: String, profile: String?, kind: String): File {
        val h = MessageDigest.getInstance("SHA-256").digest("$server|${profile ?: ""}|$kind".toByteArray())
            .take(8).joinToString("") { "%02x".format(it) }
        return File(File(ctx.filesDir, "homecache").apply { mkdirs() }, "$h.json")
    }

    fun save(ctx: Context, server: String, profile: String?, kind: String, o: JsonObject) {
        try {
            val f = file(ctx, server, profile, kind)
            val tmp = File(f.parentFile, f.name + ".tmp")
            tmp.writeText(o.toString())
            tmp.renameTo(f)
        } catch (_: Exception) {
        }
    }

    fun load(ctx: Context, server: String, profile: String?, kind: String): JsonObject? = try {
        val f = file(ctx, server, profile, kind)
        if (!f.exists() || System.currentTimeMillis() - f.lastModified() > MAX_AGE_MS) null
        else Http.json.parseToJsonElement(f.readText()).jsonObject
    } catch (_: Exception) {
        null
    }
}
