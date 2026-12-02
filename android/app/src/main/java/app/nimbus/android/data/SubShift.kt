package app.nimbus.android.data

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.Request
import java.io.File

/**
 * Subtitle timing. The server keeps a timing fix per subtitle file (`offset`, in seconds: set on the web with the
 * Timing control or found by auto-sync) and leaves applying it to the player. The web and Mac players shift the cues;
 * this does the same for the phone and TV, so a subtitle put right on one device is right on all of them.
 */
object SubShift {
    private val stamp = Regex("""(?:(\d{2,}):)?(\d{2}):(\d{2})[.,](\d{3})""")

    private fun fmt(ms: Long): String {
        val t = ms.coerceAtLeast(0)
        return "%02d:%02d:%02d.%03d".format(t / 3_600_000, t / 60_000 % 60, t / 1000 % 60, t % 1000)
    }

    /** Moves every cue of a WebVTT file by [seconds] (later when positive). Cues that would end before 0 are dropped. */
    fun shiftVtt(text: String, seconds: Double): String {
        val by = Math.round(seconds * 1000)
        if (by == 0L) return text
        val out = StringBuilder(text.length + 64)
        var skip = false                       // inside a cue that was dropped: its text lines go too
        for (line in text.replace("\r\n", "\n").split("\n")) {
            if (line.contains("-->")) {
                val times = stamp.findAll(line).toList()
                if (times.size >= 2) {
                    fun ms(m: MatchResult) = (m.groupValues[1].toLongOrNull() ?: 0) * 3_600_000 + m.groupValues[2].toLong() * 60_000 + m.groupValues[3].toLong() * 1000 + m.groupValues[4].toLong()
                    val a = ms(times[0]) + by; val b = ms(times[1]) + by
                    if (b <= 0) { skip = true; continue }
                    skip = false
                    out.append(fmt(a)).append(" --> ").append(fmt(b)).append(line.substring(times[1].range.last + 1)).append('\n')
                    continue
                }
            }
            if (line.isBlank()) skip = false
            if (!skip) out.append(line).append('\n')
        }
        return out.toString()
    }
}

/**
 * The subtitle files next to a video, as (url, label, language), with each file's saved timing fix already applied:
 * a file with a fix is fetched, shifted and handed to the player as a local copy in [cache]. If that can't be done
 * the file is used as it is, so subtitles never go missing because of it.
 */
suspend fun NimbusApi.subtitleFilesTimed(videoPath: String, cache: File): List<Triple<String, String, String?>> = withContext(Dispatchers.IO) {
    get("/api/subs/list?video=${enc(videoPath)}")["subtitles"].arr().mapIndexedNotNull { i, e ->
        val o = e.obj() ?: return@mapIndexedNotNull null
        val url = abs(o.s("url")) ?: return@mapIndexedNotNull null
        val label = o.s("label") ?: o.s("lang") ?: "Subtitles"
        val offset = o["offset"].dbl() ?: 0.0
        if (kotlin.math.abs(offset) < 0.02) return@mapIndexedNotNull Triple(url, label, o.s("lang"))
        val shifted = try {
            val text = client.newCall(Request.Builder().url(url).build()).execute().use { r -> if (r.isSuccessful) r.body?.string() else null }
            if (text == null) null else {
                val dir = File(cache, "subs").apply { mkdirs() }
                val f = File(dir, "timed-" + Integer.toHexString(videoPath.hashCode()) + "-$i.vtt")
                f.writeText(SubShift.shiftVtt(text, offset))
                android.net.Uri.fromFile(f).toString()
            }
        } catch (e: Exception) { null }
        Triple(shifted ?: url, label, o.s("lang"))
    }
}
