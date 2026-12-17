// Offline downloads: the DownloadStore (files plus a record of each) and the WorkManager worker that fetches them.

package app.nimbus.android.downloads

import android.app.NotificationChannel
import android.app.NotificationManager
import android.content.Context
import android.content.pm.ServiceInfo
import android.os.Build
import androidx.compose.runtime.mutableStateOf
import androidx.core.app.NotificationCompat
import androidx.work.Constraints
import androidx.work.CoroutineWorker
import androidx.work.ExistingWorkPolicy
import androidx.work.ForegroundInfo
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import androidx.work.workDataOf
import app.nimbus.android.NimbusApp
import app.nimbus.android.data.arr
import app.nimbus.android.data.bool
import app.nimbus.android.data.long
import app.nimbus.android.data.obj
import app.nimbus.android.data.s
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import okhttp3.Request
import java.io.File
import java.io.RandomAccessFile
import java.security.MessageDigest

/** One film or episode saved on this device. */
data class Download(
    val videoPath: String, val titleId: String, val title: String, val subtitle: String, val art: String?,
    val file: String, val bytes: Long, val total: Long, val done: Boolean, val error: String?, val paused: Boolean = false,
) {
    val fraction: Float get() = if (total > 0) (bytes.toFloat() / total).coerceIn(0f, 1f) else 0f
}

/** The list of downloads on this device (a small JSON file) + the files themselves. Device-only: never touches the server. */
class DownloadStore(private val ctx: Context) {
    private val index = File(ctx.filesDir, "downloads.json")
    val dir: File get() = (ctx.getExternalFilesDir(null) ?: ctx.filesDir).resolve("downloads").apply { mkdirs() }
    val items = mutableStateOf<List<Download>>(emptyList())

    init { load() }

    private fun load() {
        try {
            if (!index.exists()) return
            items.value = Json.parseToJsonElement(index.readText()).arr().mapNotNull { e ->
                val o = e.obj() ?: return@mapNotNull null
                val path = o.s("file") ?: return@mapNotNull null
                val f = File(path)
                Download(
                    videoPath = o.s("videoPath") ?: return@mapNotNull null, titleId = o.s("titleId") ?: "", title = o.s("title") ?: "",
                    subtitle = o.s("subtitle") ?: "", art = o.s("art"), file = path, bytes = if (f.exists()) f.length() else 0L,
                    total = o["total"].long() ?: 0L, done = o["done"].bool() && f.exists(), error = o.s("error"), paused = o["paused"].bool(),
                )
            }
        } catch (e: Exception) { }
    }

    @Synchronized private fun save(list: List<Download>) {
        items.value = list
        try {
            val tmp = File(index.path + ".tmp")
            tmp.writeText(buildJsonArray {
                list.forEach { d ->
                    add(buildJsonObject {
                        put("videoPath", d.videoPath); put("titleId", d.titleId); put("title", d.title); put("subtitle", d.subtitle)
                        d.art?.let { put("art", it) }; put("file", d.file); put("total", d.total); put("done", d.done); d.error?.let { put("error", it) }; if (d.paused) put("paused", true)
                    })
                }
            }.toString())
            tmp.renameTo(index)
        } catch (e: Exception) { }
    }

    fun get(videoPath: String): Download? = items.value.firstOrNull { it.videoPath == videoPath }
    fun localFile(videoPath: String): File? = get(videoPath)?.takeIf { it.done }?.let { File(it.file) }?.takeIf { it.exists() }

    /**
     * The finished download of this film / episode, even when the server's file has moved since it was downloaded
     * (Tidy, keep-best-copy, moving the library to Drive all change the path): then it is matched by title and, for
     * episodes, season + episode ("S1 E2 · …" as saved). Playing the copy on the phone means no buffering, which in
     * a watch party is what keeps skipping around smooth.
     */
    fun findLocal(videoPath: String, titleId: String?, season: Int?, episode: Int?): Download? {
        fun ok(d: Download) = d.done && File(d.file).exists()
        get(videoPath)?.takeIf(::ok)?.let { return it }
        if (titleId.isNullOrBlank()) return null
        val ep = Regex("""^S(\d+) E(\d+)\b""")
        return items.value.firstOrNull { d ->
            if (d.titleId != titleId || !ok(d)) return@firstOrNull false
            val m = ep.find(d.subtitle)
            if (season == null || episode == null) m == null
            else m != null && m.groupValues[1].toInt() == season && m.groupValues[2].toInt() == episode
        }
    }

    @Synchronized fun update(videoPath: String, f: (Download) -> Download) = save(items.value.map { if (it.videoPath == videoPath) f(it) else it })

    /** Subtitles saved with a download: (file, label, language). Lets an offline film keep its subtitles. */
    fun localSubs(videoPath: String): List<Triple<File, String, String?>> = try {
        val d = get(videoPath)
        val idx = d?.let { File(it.file + ".subs.json") }
        if (idx == null || !idx.exists()) emptyList() else Json.parseToJsonElement(idx.readText()).arr().mapNotNull { e ->
            val o = e.obj() ?: return@mapNotNull null
            val f = File(o.s("file") ?: return@mapNotNull null)
            if (f.exists()) Triple(f, o.s("label") ?: "Subtitles", o.s("lang")) else null
        }
    } catch (e: Exception) { emptyList() }

    private fun sidecars(file: String): List<File> = try {
        val f = File(file)
        f.parentFile?.listFiles { x -> x.name.startsWith(f.name + ".") }?.toList() ?: emptyList()
    } catch (e: Exception) { emptyList() }

    fun usedBytes(): Long = items.value.sumOf { it.bytes }
    fun freeBytes(): Long = try { dir.usableSpace } catch (e: Exception) { 0L }

    /** Queue a download; it resumes where it stopped if the app or the connection dies. */
    @Synchronized fun start(videoPath: String, titleId: String, title: String, subtitle: String, art: String?) {
        if (get(videoPath) == null) {
            val ext = videoPath.substringAfterLast('.', "mkv").take(5)
            val name = MessageDigest.getInstance("SHA-1").digest(videoPath.toByteArray()).joinToString("") { "%02x".format(it) }.take(24)
            save(items.value + Download(videoPath, titleId, title, subtitle, art, File(dir, "$name.$ext").path, 0, 0, false, null))
        } else update(videoPath) { it.copy(error = null, paused = false) }
        enqueue(videoPath)
    }

    private fun enqueue(videoPath: String) {
        WorkManager.getInstance(ctx).enqueueUniqueWork(
            "dl:$videoPath", ExistingWorkPolicy.KEEP,
            OneTimeWorkRequestBuilder<DownloadWorker>()
                .setInputData(workDataOf("videoPath" to videoPath))
                // "Download on Wi-Fi only" (Settings → Advanced): wait for an unmetered connection instead of using mobile data
                .setConstraints(Constraints.Builder().setRequiredNetworkType(if (wifiOnly()) NetworkType.UNMETERED else NetworkType.CONNECTED).build())
                .build(),
        )
    }

    private fun wifiOnly(): Boolean = try { (ctx.applicationContext as NimbusApp).session.current.flag("wifiOnly", true) } catch (e: Exception) { false }

    /** Stops a download where it is; the part already saved is kept, so Resume carries on from there. */
    @Synchronized fun pause(videoPath: String) {
        WorkManager.getInstance(ctx).cancelUniqueWork("dl:$videoPath")
        update(videoPath) { if (it.done) it else it.copy(paused = true, error = null) }
    }

    @Synchronized fun resume(videoPath: String) {
        val d = get(videoPath) ?: return
        if (d.done) return
        update(videoPath) { it.copy(paused = false, error = null) }
        enqueue(videoPath)
    }

    fun pauseAll() = items.value.filter { !it.done && !it.paused }.forEach { pause(it.videoPath) }
    fun resumeAll() = items.value.filter { !it.done && (it.paused || it.error != null) }.forEach { resume(it.videoPath) }

    /** Unfinished downloads, in the order they were added. */
    fun queue(): List<Download> = items.value.filter { !it.done }

    /** Moves an unfinished download one place up or down the list (the order they are shown and resumed in). */
    @Synchronized fun move(videoPath: String, up: Boolean) {
        val list = items.value.toMutableList()
        val i = list.indexOfFirst { it.videoPath == videoPath }
        val j = if (up) i - 1 else i + 1
        if (i < 0 || j < 0 || j >= list.size) return
        val x = list[i]; list[i] = list[j]; list[j] = x
        save(list)
    }

    /** Removes the local copies only. */
    @Synchronized fun delete(paths: Collection<String>) {
        paths.forEach { p ->
            WorkManager.getInstance(ctx).cancelUniqueWork("dl:$p")
            get(p)?.let { try { sidecars(it.file).forEach { s -> s.delete() }; File(it.file).delete() } catch (e: Exception) { } }
        }
        save(items.value.filter { it.videoPath !in paths })
    }
}

class DownloadWorker(ctx: Context, params: WorkerParameters) : CoroutineWorker(ctx, params) {
    override suspend fun doWork(): Result = withContext(Dispatchers.IO) {
        val app = applicationContext as NimbusApp
        val videoPath = inputData.getString("videoPath") ?: return@withContext Result.failure()
        val store = app.downloads
        val d = store.get(videoPath) ?: return@withContext Result.failure()
        if (d.paused || d.done) return@withContext Result.success()
        if (app.session.current.baseUrl == null) app.session.load()
        val api = app.api ?: return@withContext Result.retry()
        try { setForeground(info(d.title, 0)) } catch (e: Exception) { /* still runs, just without the notification */ }
        val file = File(d.file)
        try {
            var have = if (file.exists()) file.length() else 0L
            val req = Request.Builder().url(api.mediaUrl(videoPath, null)).header("X-Nimbus-Download", "1").apply { if (have > 0) header("Range", "bytes=$have-") }.build()
            api.client.newCall(req).execute().use { res ->
                if (res.code == 416) { store.update(videoPath) { it.copy(done = true, bytes = have, total = have) }; return@withContext Result.success() }
                if (res.code == 401 || res.code == 403) { store.update(videoPath) { it.copy(error = "Sign in again to finish this download") }; return@withContext Result.failure() }
                if (!res.isSuccessful) return@withContext Result.retry()
                if (res.code == 200) have = 0L          // the server ignored the range: start over
                val body = res.body ?: return@withContext Result.retry()
                val total = have + body.contentLength().coerceAtLeast(0)
                if (total - have > store.freeBytes() - 200_000_000L) {
                    store.update(videoPath) { it.copy(error = "Not enough free space on this device", total = total) }
                    return@withContext Result.failure()
                }
                RandomAccessFile(file, "rw").use { out ->
                    out.setLength(have); out.seek(have)
                    val buf = ByteArray(256 * 1024)
                    var last = 0L
                    body.byteStream().use { input ->
                        while (true) {
                            if (isStopped) return@withContext if (store.get(videoPath)?.paused == true) Result.success() else Result.retry()
                            val n = input.read(buf)
                            if (n < 0) break
                            out.write(buf, 0, n); have += n
                            val now = System.currentTimeMillis()
                            if (now - last > 1000) {
                                last = now
                                val h = have
                                store.update(videoPath) { it.copy(bytes = h, total = total) }
                                try { setForeground(info(d.title, if (total > 0) (h * 100 / total).toInt() else 0)) } catch (e: Exception) { }
                            }
                        }
                    }
                }
                val h = have
                store.update(videoPath) { it.copy(bytes = h, total = if (total > 0) total else h, done = total <= 0 || h >= total, error = null) }
            }
            saveSubtitles(app, videoPath, file)
            Result.success()
        } catch (e: Exception) {
            if (store.get(videoPath)?.paused == true) return@withContext Result.success()
            if (runAttemptCount > 30) { store.update(videoPath) { it.copy(error = "Download stopped. Tap to try again") }; Result.failure() } else Result.retry()
        }
    }

    /** Subtitle files that sit next to the video on the server come along, so the offline copy has them too. Best effort. */
    private suspend fun saveSubtitles(app: NimbusApp, videoPath: String, video: File) {
        try {
            val api = app.api ?: return
            val saved = api.subtitleFiles(videoPath).take(12).mapIndexedNotNull { i, (url, label, lang) ->
                val out = File(video.path + ".$i.vtt")
                api.client.newCall(Request.Builder().url(url).build()).execute().use { res ->
                    val bytes = res.body?.bytes()
                    if (!res.isSuccessful || bytes == null || bytes.size > 5_000_000) return@mapIndexedNotNull null
                    out.writeBytes(bytes)
                }
                Triple(out, label, lang)
            }
            File(video.path + ".subs.json").writeText(buildJsonArray {
                saved.forEach { (f, label, lang) -> add(buildJsonObject { put("file", f.path); put("label", label); lang?.let { put("lang", it) } }) }
            }.toString())
        } catch (e: Exception) { }
    }

    private fun info(title: String, pct: Int): ForegroundInfo {
        val nm = applicationContext.getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
        if (Build.VERSION.SDK_INT >= 26) nm.createNotificationChannel(NotificationChannel("downloads", "Downloads", NotificationManager.IMPORTANCE_LOW))
        val n = NotificationCompat.Builder(applicationContext, "downloads")
            .setSmallIcon(android.R.drawable.stat_sys_download).setContentTitle("Downloading $title")
            .setProgress(100, pct, pct == 0).setOngoing(true).setOnlyAlertOnce(true).build()
        val nid = 4100 + (getId().hashCode() and 0xfff)
        return if (Build.VERSION.SDK_INT >= 29) ForegroundInfo(nid, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC) else ForegroundInfo(nid, n)
    }
}
