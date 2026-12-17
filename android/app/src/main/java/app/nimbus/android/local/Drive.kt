// Google Drive client for the phone's own Storage feature: Google sign-in for a token, then Drive's REST API over OkHttp.

package app.nimbus.android.local

import android.app.PendingIntent
import android.content.Context
import app.nimbus.android.data.arr
import app.nimbus.android.data.obj
import app.nimbus.android.data.s
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody
import okhttp3.RequestBody.Companion.toRequestBody
import okio.BufferedSink
import java.io.IOException
import java.io.InputStream
import java.net.URLEncoder
import java.util.concurrent.TimeUnit

/**
 * Google Drive straight from the phone: Google's own sign-in sheet (Identity AuthorizationClient) gives a short-lived
 * access token, and everything else is Drive's plain REST API over OkHttp. No rclone, no computer, no client secret in
 * the app: Google matches the app by its package name and signing certificate, which the owner registers once in the
 * Google Cloud console (docs/android-google-drive.md). Until that's done, sign-in fails with "developer error" and the
 * Storage page says how to set it up.
 *
 * Scope: full Drive, so files put in Nimbus/movies and Nimbus/shows by a computer (rclone) can be seen and played too;
 * "drive.file" would only see what this app uploaded.
 */
class Drive(private val ctx: Context) {
    companion object {
        const val SCOPE = "https://www.googleapis.com/auth/drive"
        private const val API = "https://www.googleapis.com/drive/v3"
        private const val UPLOAD = "https://www.googleapis.com/upload/drive/v3"
        const val FOLDER = "application/vnd.google-apps.folder"
        /** Upload pieces: Drive wants multiples of 256 KiB; 8 MiB balances progress updates against requests. */
        const val CHUNK = 32 * 256 * 1024

        /** The end of what Drive has from a resumable upload's "Range: bytes=0-N" header, or -1 for nothing yet. */
        fun rangeEnd(header: String?): Long = header?.substringAfter("bytes=", "")?.substringAfter('-', "")?.trim()?.toLongOrNull() ?: -1L

        fun q(s: String): String = s.replace("\\", "\\\\").replace("'", "\\'")
    }

    class NeedsSignIn(val intent: PendingIntent?) : Exception("Sign in to Google Drive again")
    class NotSetUp(msg: String) : Exception(msg)
    class DriveError(val code: Int, msg: String) : IOException(msg)

    data class FileInfo(val id: String, val name: String, val mime: String, val size: Long, val md5: String?, val modified: String?) {
        val folder get() = mime == FOLDER
    }

    val http: OkHttpClient by lazy { OkHttpClient.Builder().connectTimeout(15, TimeUnit.SECONDS).readTimeout(60, TimeUnit.SECONDS).writeTimeout(120, TimeUnit.SECONDS).build() }

    @Volatile private var token: String? = null
    @Volatile private var tokenAt = 0L
    @Volatile var account: String? = null
        private set

    /**
     * Asks Google for a token. Already allowed: answers silently (fine from a background job). Not yet: throws
     * [NeedsSignIn] with the sheet to show, which only the app's screens can do.
     */
    fun authorize(force: Boolean = false): String {
        if (!force && token != null && System.currentTimeMillis() - tokenAt < 40 * 60_000L) return token!!
        val req = com.google.android.gms.auth.api.identity.AuthorizationRequest.builder()
            .setRequestedScopes(listOf(com.google.android.gms.common.api.Scope(SCOPE))).build()
        val result = try {
            com.google.android.gms.tasks.Tasks.await(com.google.android.gms.auth.api.identity.Identity.getAuthorizationClient(ctx).authorize(req), 30, TimeUnit.SECONDS)
        } catch (e: java.util.concurrent.ExecutionException) {
            val api = e.cause as? com.google.android.gms.common.api.ApiException
            if (api?.statusCode == com.google.android.gms.common.api.CommonStatusCodes.DEVELOPER_ERROR)
                throw NotSetUp("Google sign-in isn't set up for this copy of Nimbus yet. See \"Set up Google Drive\" below.")
            throw IOException(e.cause?.message ?: "Couldn't reach Google")
        } catch (e: Exception) {
            if (e is IOException) throw e
            throw IOException(e.message ?: "Couldn't reach Google")
        }
        if (result.hasResolution()) throw NeedsSignIn(result.pendingIntent)
        val t = result.accessToken ?: throw NeedsSignIn(null)
        token = t; tokenAt = System.currentTimeMillis()
        return t
    }

    /** After Google's sheet comes back: keeps the token it handed over. */
    fun accept(data: android.content.Intent?): Boolean = try {
        val r = com.google.android.gms.auth.api.identity.Identity.getAuthorizationClient(ctx).getAuthorizationResultFromIntent(data)
        r.accessToken?.let { token = it; tokenAt = System.currentTimeMillis(); true } ?: false
    } catch (e: Exception) { false }

    fun forget() { token = null; tokenAt = 0L; account = null }

    private fun call(build: Request.Builder, retried: Boolean = false): okhttp3.Response {
        val res = http.newCall(build.header("Authorization", "Bearer ${authorize()}").build()).execute()
        if (res.code == 401 && !retried) { res.close(); token = null; return call(build, true) }
        return res
    }

    private fun json(build: Request.Builder): JsonObject = call(build).use { r ->
        val text = r.body?.string() ?: ""
        if (!r.isSuccessful) throw DriveError(r.code, errorText(r.code, text))
        try { Json.parseToJsonElement(text).obj() ?: JsonObject(emptyMap()) } catch (e: Exception) { JsonObject(emptyMap()) }
    }

    private fun errorText(code: Int, body: String): String {
        val reason = try { Json.parseToJsonElement(body).obj()?.get("error").obj()?.s("message") } catch (e: Exception) { null }
        return when (code) {
            403 -> if (reason?.contains("quota", true) == true || reason?.contains("storage", true) == true) "Google Drive is full" else (reason ?: "Google Drive refused that")
            404 -> "That file isn't on Google Drive any more"
            else -> reason ?: "Google Drive answered with an error ($code)"
        }
    }

    private fun enc(s: String) = URLEncoder.encode(s, "UTF-8")
    private val FIELDS = "id,name,mimeType,size,md5Checksum,modifiedTime"
    private fun info(o: JsonObject) = FileInfo(o.s("id") ?: "", o.s("name") ?: "", o.s("mimeType") ?: "", o.s("size")?.toLongOrNull() ?: 0L, o.s("md5Checksum"), o.s("modifiedTime"))

    /** Who's signed in and how much room is left. */
    fun about(): Triple<String?, Long?, Long?> {
        val o = json(Request.Builder().url("$API/about?fields=user(emailAddress),storageQuota(limit,usage)"))
        account = o["user"].obj()?.s("emailAddress")
        val q = o["storageQuota"].obj()
        val limit = q?.s("limit")?.toLongOrNull(); val usage = q?.s("usage")?.toLongOrNull()
        return Triple(account, if (limit != null && usage != null) (limit - usage).coerceAtLeast(0) else null, limit)
    }

    fun children(folderId: String): List<FileInfo> {
        val out = ArrayList<FileInfo>()
        var page: String? = null
        do {
            val o = json(Request.Builder().url("$API/files?q=${enc("'${q(folderId)}' in parents and trashed=false")}&fields=${enc("nextPageToken,files($FIELDS)")}&pageSize=1000" +
                (page?.let { "&pageToken=${enc(it)}" } ?: "")))
            o["files"].arr().mapNotNullTo(out) { it.obj()?.let(::info) }
            page = o.s("nextPageToken")
        } while (page != null)
        return out
    }

    fun get(id: String): FileInfo = info(json(Request.Builder().url("$API/files/${enc(id)}?fields=${enc(FIELDS)}")))

    /** The folder at [path] ("Nimbus/movies/Dune (2021)") under My Drive, made where missing. Returns its id. */
    fun folder(path: String, create: Boolean = true): String? {
        var parent = "root"
        for (part in path.split('/').filter { it.isNotBlank() }) {
            val found = json(Request.Builder().url("$API/files?q=${enc("'${q(parent)}' in parents and name='${q(part)}' and mimeType='$FOLDER' and trashed=false")}&fields=files(id)&pageSize=1"))["files"].arr().firstOrNull().obj()?.s("id")
            parent = found ?: if (!create) return null else json(Request.Builder().url("$API/files?fields=id").post(
                buildJsonObject { put("name", part); put("mimeType", FOLDER); put("parents", buildJsonArray { add(kotlinx.serialization.json.JsonPrimitive(parent)) }) }.toString().toRequestBody("application/json".toMediaType()))).s("id") ?: throw DriveError(500, "Couldn't make the folder $part on Google Drive")
        }
        return parent
    }

    fun find(folderId: String, name: String): FileInfo? =
        json(Request.Builder().url("$API/files?q=${enc("'${q(folderId)}' in parents and name='${q(name)}' and trashed=false")}&fields=${enc("files($FIELDS)")}&pageSize=1"))["files"].arr().firstOrNull().obj()?.let(::info)

    /** Starts a resumable upload; the returned address is where the pieces go (valid for a week, so a paused job resumes). */
    fun startUpload(folderId: String, name: String, size: Long, mime: String): String {
        val meta = buildJsonObject { put("name", name); put("parents", buildJsonArray { add(kotlinx.serialization.json.JsonPrimitive(folderId)) }) }.toString()
        call(Request.Builder().url("$UPLOAD/files?uploadType=resumable&fields=${enc(FIELDS)}").header("X-Upload-Content-Type", mime).header("X-Upload-Content-Length", size.toString())
            .post(meta.toRequestBody("application/json; charset=UTF-8".toMediaType()))).use { r ->
            if (!r.isSuccessful) throw DriveError(r.code, errorText(r.code, r.body?.string() ?: ""))
            return r.header("Location") ?: throw DriveError(500, "Google Drive didn't start the upload")
        }
    }

    /** How many bytes of a resumable upload Drive already has; [FileInfo] instead when it's complete; null when the session expired. */
    fun uploaded(session: String, size: Long): Pair<Long, FileInfo?>? {
        call(Request.Builder().url(session).put(ByteArray(0).toRequestBody(null)).header("Content-Range", "bytes */$size")).use { r ->
            return when (r.code) {
                200, 201 -> size to (try { Json.parseToJsonElement(r.body?.string() ?: "").obj()?.let(::info) } catch (e: Exception) { null })
                308 -> (rangeEnd(r.header("Range")) + 1) to null
                404, 410 -> null
                else -> throw DriveError(r.code, errorText(r.code, r.body?.string() ?: ""))
            }
        }
    }

    /** Sends [len] bytes starting at [from]. Returns how much Drive now has, or the finished file. */
    fun sendPiece(session: String, from: Long, len: Int, size: Long, input: InputStream, onBytes: (Int) -> Unit): Pair<Long, FileInfo?> {
        val body = object : RequestBody() {
            override fun contentType() = null
            override fun contentLength() = len.toLong()
            override fun writeTo(sink: BufferedSink) {
                val buf = ByteArray(256 * 1024); var left = len
                while (left > 0) {
                    val n = input.read(buf, 0, minOf(buf.size, left)); if (n < 0) throw IOException("The file got shorter while it was being copied")
                    sink.write(buf, 0, n); left -= n; onBytes(n)
                }
            }
        }
        val end = from + len - 1
        call(Request.Builder().url(session).put(body).header("Content-Range", if (len == 0) "bytes */$size" else "bytes $from-$end/$size")).use { r ->
            return when (r.code) {
                200, 201 -> size to (try { Json.parseToJsonElement(r.body?.string() ?: "").obj()?.let(::info) } catch (e: Exception) { null })
                308 -> (rangeEnd(r.header("Range")) + 1) to null
                else -> throw DriveError(r.code, errorText(r.code, r.body?.string() ?: ""))
            }
        }
    }

    /** Reads a file from [from] (Range). The caller closes the response. */
    fun open(id: String, from: Long = 0, to: Long? = null): okhttp3.Response {
        val r = call(Request.Builder().url("$API/files/${enc(id)}?alt=media").apply { if (from > 0 || to != null) header("Range", "bytes=$from-${to ?: ""}") })
        if (!r.isSuccessful) { val t = r.body?.string() ?: ""; r.close(); throw DriveError(r.code, errorText(r.code, t)) }
        return r
    }

    fun trash(id: String) { json(Request.Builder().url("$API/files/${enc(id)}?fields=id").patch("{\"trashed\":true}".toRequestBody("application/json".toMediaType()))) }
}
