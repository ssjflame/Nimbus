package app.nimbus.android.data

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import java.net.URLEncoder
import java.security.MessageDigest
import java.security.cert.CertificateException
import java.security.cert.X509Certificate
import java.util.concurrent.TimeUnit
import javax.net.ssl.SSLContext
import javax.net.ssl.TrustManager
import javax.net.ssl.X509TrustManager

/** Trusts exactly one self-signed certificate: the one whose SHA-256 the pairing QR / server told us about. */
class PinnedTrust(private val fingerprint: String) : X509TrustManager {
    override fun checkClientTrusted(chain: Array<out X509Certificate>?, authType: String?) = throw CertificateException("no client certs")
    override fun checkServerTrusted(chain: Array<out X509Certificate>?, authType: String?) {
        val leaf = chain?.firstOrNull() ?: throw CertificateException("no certificate")
        val got = MessageDigest.getInstance("SHA-256").digest(leaf.encoded).joinToString("") { "%02x".format(it) }
        if (!got.equals(fingerprint, ignoreCase = true)) throw CertificateException("This isn't the server you paired with")
    }
    override fun getAcceptedIssuers(): Array<X509Certificate> = emptyArray()
}

object Http {
    val json = Json { ignoreUnknownKeys = true; isLenient = true }
    private val JSON_TYPE = "application/json".toMediaType()

    /** `tokenFor`: the bearer token is only ever attached to requests for the server's own host. */
    fun client(fingerprint: String?, serverHost: () -> String?, token: () -> String?): OkHttpClient {
        val b = OkHttpClient.Builder()
            .connectTimeout(8, TimeUnit.SECONDS).readTimeout(40, TimeUnit.SECONDS).writeTimeout(40, TimeUnit.SECONDS)
            .addInterceptor { chain ->
                val req = chain.request()
                val t = token()
                if (t != null && req.url.host == serverHost() && req.header("Authorization") == null) {
                    chain.proceed(req.newBuilder().header("Authorization", "Bearer $t").build())
                } else chain.proceed(req)
            }
        if (fingerprint != null) {
            val tm = PinnedTrust(fingerprint)
            val ctx = SSLContext.getInstance("TLS")
            ctx.init(null, arrayOf<TrustManager>(tm), null)
            b.sslSocketFactory(ctx.socketFactory, tm)
            // the certificate itself is pinned, so its name doesn't have to match the address we reached it on
            b.hostnameVerifier { host, _ -> host == serverHost() }
        }
        return b.build()
    }

    fun body(o: JsonObject) = o.toString().toRequestBody(JSON_TYPE)
}

fun enc(s: String): String = URLEncoder.encode(s, "UTF-8").replace("+", "%20")

/** Talks to one Nimbus server. All calls are suspend + IO-dispatched and throw ApiException with a readable message. */
class NimbusApi(val baseUrl: String, val client: OkHttpClient) {
    val host: String? = baseUrl.toHttpUrlOrNull()?.host

    private suspend fun call(req: Request): JsonObject = withContext(Dispatchers.IO) {
        try {
            client.newCall(req).execute().use { res ->
                val text = res.body?.string() ?: ""
                val o = try { Http.json.parseToJsonElement(text).obj() } catch (e: Exception) { null }
                if (!res.isSuccessful) {
                    val msg = o?.s("error") ?: when (res.code) {
                        401 -> "Please sign in again"
                        403 -> "You don't have permission to do that"
                        429 -> "Too many tries. Wait a few minutes and try again"
                        else -> "The server answered with an error (${res.code})"
                    }
                    throw ApiException(res.code, msg)
                }
                o ?: JsonObject(emptyMap())
            }
        } catch (e: ApiException) {
            throw e
        } catch (e: javax.net.ssl.SSLException) {
            throw ApiException(-2, e.cause?.message ?: "Couldn't make a secure connection to the server")
        } catch (e: java.io.IOException) {
            throw ApiException(-1, "Can't reach the server. Check that it's on and you're on the same network")
        }
    }

    suspend fun get(path: String): JsonObject = call(Request.Builder().url(baseUrl + path).build())
    suspend fun post(path: String, body: JsonObject): JsonObject =
        call(Request.Builder().url(baseUrl + path).post(Http.body(body)).build())

    /** Relative image/media paths become absolute; absolute (TMDB) urls pass through. */
    fun abs(u: String?): String? = when {
        u.isNullOrEmpty() -> null
        u.startsWith("http://") || u.startsWith("https://") -> u
        u.startsWith("/") -> baseUrl + u
        else -> "$baseUrl/$u"
    }

    // ---- auth / pairing
    suspend fun authState(): JsonObject = get("/api/auth/state")

    private fun auth(o: JsonObject): AuthResult {
        val u = o["user"].obj()
        val s = o["server"].obj()
        return AuthResult(
            token = o.s("token") ?: throw ApiException(500, "The server didn't send a sign-in token"),
            userName = u?.s("name") ?: "", role = u?.s("role") ?: "member",
            server = s?.let { ServerInfo(it.s("id") ?: "", it.s("name") ?: "Nimbus", PairLink.normalizeFingerprint(it.s("fingerprint"))) },
        )
    }

    suspend fun claim(code: String, deviceName: String): AuthResult =
        auth(post("/api/pair/claim", buildJsonObject { put("code", code); put("deviceName", deviceName); put("platform", "android") }))

    suspend fun login(name: String, password: String, deviceName: String): AuthResult =
        auth(post("/api/auth/login", buildJsonObject { put("name", name); put("password", password); put("deviceName", deviceName); put("platform", "android") }))

    suspend fun acceptInvite(code: String, password: String, deviceName: String): AuthResult =
        auth(post("/api/auth/invite/accept", buildJsonObject { put("code", code); put("password", password); put("deviceName", deviceName); put("platform", "android") }))

    suspend fun logout() { try { post("/api/auth/logout", JsonObject(emptyMap())) } catch (_: Exception) {} }

    // ---- browse
    suspend fun profiles(): List<Profile> = get("/api/profiles")["profiles"].arr().mapNotNull {
        val o = it.obj() ?: return@mapNotNull null
        Profile(o.s("id") ?: return@mapNotNull null, o.s("name") ?: "Profile", o["color"].int() ?: 0, o["face"].int() ?: 0, o["kids"].bool(), o.s("avatar"), o["pin"].bool() || o["locked"].bool())
    }

    suspend fun createProfile(name: String): JsonObject = post("/api/profiles", buildJsonObject { put("action", "create"); put("name", name.take(20)); put("color", (0..5).random()) })

    private fun rows(o: JsonObject): List<Row> = o["rows"].arr().mapNotNull { r ->
        val ro = r.obj() ?: return@mapNotNull null
        val items = ro["items"].arr().mapNotNull { it.obj()?.let(Title::from) }
        if (items.isEmpty()) null else Row(
            key = ro.s("key") ?: ro.s("title") ?: "", title = ro.s("title") ?: "", items = items,
            top10 = ro["top10"].bool() || (ro.s("key") ?: "").startsWith("top10"),
        )
    }

    suspend fun catalogRows(page: String): List<Row> = rows(get("/api/catalog/rows?page=${enc(page)}"))
    suspend fun library(): List<Title> = get("/api/library")["titles"].arr().mapNotNull { it.obj()?.let(Title::from) }
    suspend fun search(q: String): List<Title> = get("/api/catalog/search?q=${enc(q)}")["results"].arr().mapNotNull { it.obj()?.let(Title::from) }
    suspend fun details(type: String, tmdbId: Int): JsonObject = get("/api/catalog/details?type=${enc(type)}&id=$tmdbId")
    suspend fun state(profile: String): JsonObject = get("/api/state?p=${enc(profile)}")
    suspend fun listAction(profile: String, body: JsonObject): JsonObject = post("/api/lists?p=${enc(profile)}", body)
    suspend fun rate(profile: String, id: String, rating: Int?): JsonObject =
        post("/api/recs/rate?p=${enc(profile)}", buildJsonObject { put("id", id); if (rating == null) put("rating", null as String?) else put("rating", rating) })

    suspend fun person(id: Int): JsonObject = get("/api/catalog/person?id=$id")
    suspend fun missing(titleId: String): JsonObject = get("/api/shows/missing?id=${enc(titleId)}")
    suspend fun requests(): List<JsonObject> = get("/api/requests")["requests"].arr().mapNotNull { it.obj() }
    suspend fun request(tmdbId: Int, kind: String): JsonObject = post("/api/requests", buildJsonObject { put("tmdbId", tmdbId); put("kind", kind) })
    suspend fun delete(path: String): JsonObject = call(Request.Builder().url(baseUrl + path).delete().build())
    suspend fun deleteWithBody(path: String, body: JsonObject): JsonObject = call(Request.Builder().url(baseUrl + path).delete(Http.body(body)).build())
    /** Built-in avatar artwork: id -> absolute url (empty when the server has no avatar library yet). */
    suspend fun avatars(): List<Pair<String, String>> = try {
        get("/api/avatars")["avatars"].arr().mapNotNull { a -> val o = a.obj() ?: return@mapNotNull null; (o.s("id") ?: return@mapNotNull null) to (abs(o.s("url")) ?: return@mapNotNull null) }
    } catch (e: Exception) { emptyList() }

    // ---- sync
    suspend fun syncPull(profile: String, since: String?): JsonObject =
        get("/api/sync?p=${enc(profile)}" + (if (since != null) "&since=${enc(since)}" else "") + "&limit=1000")
    suspend fun syncPush(profile: String, body: JsonObject): JsonObject = post("/api/sync?p=${enc(profile)}", body)

    /** Direct-play url for ExoPlayer; `?t=` because some players can't send headers on every range request. */
    fun mediaUrl(videoPath: String, token: String?): String =
        baseUrl + "/media/" + videoPath.split('/').joinToString("/") { enc(it) } + (if (token != null) "?t=${enc(token)}" else "")

    companion object {
        fun payload(e: JsonElement?): JsonObject = e.obj() ?: JsonObject(emptyMap())
    }
}
