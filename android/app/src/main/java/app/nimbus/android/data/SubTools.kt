// Subtitle helpers: list, search, download, offset and auto-sync via /api/subs/*, and a small WebVTT parser.

package app.nimbus.android.data

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import okhttp3.Request
import java.io.File
import java.util.concurrent.TimeUnit

/**
 * A subtitle file kept next to a video, as the player knows it. [url] is what the player loads (a local, already
 * shifted copy when the file has a saved timing fix); [rawUrl] is the file as the server serves it, used when the
 * player draws the cues itself after a live timing change. [path] is the server's name for the file (null for the
 * copies saved with a download on this device).
 */
data class SubFile(val url: String, val rawUrl: String, val label: String, val lang: String?, val path: String?, val offset: Double)

/** One cue of a WebVTT file: times in ms, text with its line breaks and simple tags (<i>, <b>…) left in. */
data class VttCue(val startMs: Long, val endMs: Long, val text: String)

/** A subtitle found online (Find subtitles in the player's Subtitles menu). */
data class SubResult(val id: String, val provider: String, val lang: String, val language: String, val release: String,
                     val downloads: Long, val hashMatch: Boolean, val synced: Boolean, val hi: Boolean)

object Vtt {
    private val stamp = Regex("""(?:(\d{2,}):)?(\d{2}):(\d{2})[.,](\d{3})""")

    /** Parses WebVTT (or SRT, which differs only in its header and comma decimals) into cues, in file order. */
    fun parse(text: String): List<VttCue> {
        val out = ArrayList<VttCue>()
        val lines = text.replace("\r\n", "\n").replace('\r', '\n').split("\n")
        var i = 0
        while (i < lines.size) {
            val line = lines[i]
            if (line.contains("-->")) {
                val t = stamp.findAll(line).toList()
                if (t.size >= 2) {
                    fun ms(m: MatchResult) = (m.groupValues[1].toLongOrNull() ?: 0) * 3_600_000 + m.groupValues[2].toLong() * 60_000 + m.groupValues[3].toLong() * 1000 + m.groupValues[4].toLong()
                    val a = ms(t[0]); val b = ms(t[1])
                    val body = StringBuilder()
                    i++
                    while (i < lines.size && lines[i].isNotBlank()) {
                        if (lines[i].contains("-->") && stamp.findAll(lines[i]).count() >= 2) break   // a cue with no blank line before the next
                        if (body.isNotEmpty()) body.append('\n')
                        body.append(lines[i]); i++
                    }
                    if (b > a && body.isNotBlank()) out += VttCue(a, b, body.toString())
                    continue
                }
            }
            i++
        }
        return out
    }

    /** The cues showing at [atMs] when the file is moved by [offsetMs] (positive = later). */
    fun active(cues: List<VttCue>, atMs: Long, offsetMs: Long): List<VttCue> {
        val t = atMs - offsetMs
        return cues.filter { it.startMs <= t && t < it.endMs }
    }
}

/** Subtitle files next to a video with everything the player's timing controls need (see [subtitleFilesTimed]). */
suspend fun NimbusApi.subtitleFilesInfo(videoPath: String, cache: File): List<SubFile> = withContext(Dispatchers.IO) {
    get("/api/subs/list?video=${enc(videoPath)}")["subtitles"].arr().mapIndexedNotNull { i, e ->
        val o = e.obj() ?: return@mapIndexedNotNull null
        val raw = abs(o.s("url")) ?: return@mapIndexedNotNull null
        val label = o.s("label") ?: o.s("lang") ?: "Subtitles"
        val offset = o["offset"].dbl() ?: 0.0
        var url = raw
        if (kotlin.math.abs(offset) >= 0.02) try {
            fetchText(raw)?.let { text ->
                val dir = File(cache, "subs").apply { mkdirs() }
                val f = File(dir, "timed-" + Integer.toHexString(videoPath.hashCode()) + "-$i.vtt")
                f.writeText(SubShift.shiftVtt(text, offset))
                url = android.net.Uri.fromFile(f).toString()
            }
        } catch (_: Exception) { }
        SubFile(url, raw, label, o.s("lang"), o.s("path"), offset)
    }
}

/** A text file from the server (or a local file:// copy); null if it can't be had. */
suspend fun NimbusApi.fetchText(url: String): String? = withContext(Dispatchers.IO) {
    try {
        if (url.startsWith("file:")) File(android.net.Uri.parse(url).path ?: return@withContext null).readText()
        else client.newCall(Request.Builder().url(url).build()).execute().use { r -> if (r.isSuccessful) r.body?.string() else null }
    } catch (_: Exception) { null }
}

/** POST that may take a while (auto-sync listens to the audio first): the normal 40 s limit isn't enough. */
private suspend fun NimbusApi.slowPost(path: String, body: JsonObject, seconds: Long): JsonObject = withContext(Dispatchers.IO) {
    val slow = client.newBuilder().readTimeout(seconds, TimeUnit.SECONDS).callTimeout(seconds + 10, TimeUnit.SECONDS).build()
    try {
        slow.newCall(Request.Builder().url(baseUrl + path).post(Http.body(body)).build()).execute().use { res ->
            val text = res.body?.string() ?: ""
            val o = try { Http.json.parseToJsonElement(text).obj() } catch (_: Exception) { null }
            if (!res.isSuccessful) throw ApiException(res.code, o?.s("error") ?: when (res.code) {
                403 -> "You don't have permission to do that"
                404 -> "This server needs updating for that"
                429 -> "Too many subtitle fixes at once. Try again in a minute"
                else -> "The server answered with an error (${res.code})"
            })
            o ?: JsonObject(emptyMap())
        }
    } catch (e: ApiException) { throw e } catch (e: java.io.IOException) {
        throw ApiException(-1, "Can't reach the server")
    }
}

/** Saves a timing fix. The server keeps it for everyone only for people who may edit the library ("saved"). */
suspend fun NimbusApi.saveSubOffset(path: String, offset: Double): Boolean =
    post("/api/subs/offset", buildJsonObject { put("path", path); put("offset", offset) })["saved"].let { it == null || it.bool() }

/** Lines the subtitle up with the speech; the answer has `offset`, `applied`, `method`, `confidence` and the new file list. */
suspend fun NimbusApi.autoSyncSub(videoPath: String, path: String): JsonObject =
    slowPost("/api/subs/autosync", buildJsonObject { put("id", videoPath); put("track", path) }, 150)

suspend fun NimbusApi.searchSubs(videoPath: String, lang: String): List<SubResult> {
    val o = get("/api/subs/search?video=${enc(videoPath)}&langs=${enc(lang)}")
    val list = o["results"].arr().mapNotNull { e ->
        val r = e.obj() ?: return@mapNotNull null
        SubResult(r.s("id") ?: return@mapNotNull null, r.s("provider") ?: "", r.s("lang") ?: lang, r.s("language") ?: (r.s("lang") ?: lang),
            r.s("release") ?: "", r["downloads"].long() ?: 0, r["hashMatch"].bool(), r["synced"].bool(), r["hi"].bool())
    }
    if (list.isEmpty()) o.s("error")?.let { throw ApiException(200, it) }
    return list
}

/** Downloads a result next to the video; answers with `saved` (its path) and the new `subtitles` list. */
suspend fun NimbusApi.downloadSub(videoPath: String, r: SubResult): JsonObject =
    slowPost("/api/subs/download", buildJsonObject { put("video", videoPath); put("id", r.id); put("lang", r.lang); put("hashMatch", r.hashMatch) }, 90)

/** After a download the server may sync it in the background: `state` running / done / failed, plus `offset`. */
suspend fun NimbusApi.subSyncStatus(path: String): JsonObject = get("/api/subs/syncstatus?path=${enc(path)}")
