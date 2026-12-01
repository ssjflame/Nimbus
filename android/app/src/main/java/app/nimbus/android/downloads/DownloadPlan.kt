package app.nimbus.android.downloads

import app.nimbus.android.data.NimbusApi
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.Request

/** One film or episode the person is about to download. */
/** `subtitle` is what the Downloads page shows under the title ("S1 E3 · Chapter 3", or the year for a film). */
data class DownloadItem(val videoPath: String, val label: String, val detail: String = "", val subtitle: String = label)

/** What the confirmation sheet says before anything starts. Pure, so it can be tested without a phone. */
data class DownloadPlan(val headline: String, val sizeLine: String, val warning: String?, val blocked: Boolean, val button: String) {
    companion object {
        private fun gb(n: Long): String = when {
            n >= 100_000_000_000L -> "${n / 1_000_000_000L} GB"
            n >= 1_000_000_000L -> "%.1f GB".format(n / 1e9)
            else -> "${(n / 1_000_000L).coerceAtLeast(1)} MB"
        }

        /**
         * @param count how many are ticked; @param total how many could be
         * @param bytes size of the ticked ones that is known so far; @param unknown how many sizes are still being worked out (or couldn't be)
         * @param metered on mobile data (or another connection that counts data); @param wifiOnly the "Download on Wi-Fi only" setting
         */
        fun of(title: String, show: Boolean, count: Int, total: Int, bytes: Long, unknown: Int, sizing: Boolean, free: Long, metered: Boolean, wifiOnly: Boolean): DownloadPlan {
            val what = when {
                !show -> title
                count == 1 -> "1 episode of $title"
                count == total && total > 1 -> "all $count episodes of $title"
                else -> "$count episodes of $title"
            }
            val headline = if (count == 0) "Pick what to download" else "Download $what?"
            val size = when {
                count == 0 -> ""
                sizing && bytes == 0L -> "Working out the size…"
                unknown > 0 && bytes == 0L -> "Size unknown"
                unknown > 0 -> "At least ${gb(bytes)}"
                else -> gb(bytes)
            }
            val sizeLine = listOf(size, "${gb(free)} free on this device").filter { it.isNotEmpty() }.joinToString("  ·  ")
            val wontFit = count > 0 && bytes > 0 && bytes > free - 500_000_000L
            val warning = when {
                wontFit && total > 1 -> "There isn't enough room on this device. Untick some, or free up space first."
                wontFit -> "There isn't enough room on this device. Free up space first."
                count > 0 && metered && wifiOnly -> "You're on mobile data. This will wait and start by itself on Wi-Fi."
                count > 0 && metered -> "You're on mobile data, and this will use ${if (bytes > 0) gb(bytes) else "a lot"} of it."
                count > 0 && bytes > 0 && free - bytes < 5_000_000_000L -> "This will leave less than 5 GB free on this device."
                else -> null
            }
            return DownloadPlan(headline, sizeLine, warning, blocked = count == 0 || wontFit, button = if (count > 1) "Download $count" else "Download")
        }
    }
}

/** How big a file is on the server (a HEAD request; every signed-in person may ask). null = couldn't tell. */
suspend fun NimbusApi.mediaSize(videoPath: String): Long? = withContext(Dispatchers.IO) {
    try {
        client.newCall(Request.Builder().url(mediaUrl(videoPath, null)).head().build()).execute().use { res ->
            if (res.isSuccessful) res.header("Content-Length")?.toLongOrNull()?.takeIf { it > 0 } else null
        }
    } catch (e: Exception) { null }
}
