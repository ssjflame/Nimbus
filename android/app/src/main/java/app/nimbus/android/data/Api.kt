// HTTP client for the Nimbus server: TLS pinning to the server's certificate fingerprint, plus NimbusApi
// with auth, profile and other basic /api/* calls. Other data/*.kt files add more calls as extensions.

package app.nimbus.android.data

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.coroutines.async
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.withPermit
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonPrimitive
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
    /** `secure`: true once this server has been reached over pinned https; from then on a plain-http request to it
     *  over a network is refused here too (the app never downgrades, whatever asked for the URL). */
    fun client(fingerprint: String?, serverHost: () -> String?, token: () -> String?, profile: () -> String? = { null }, connectSeconds: Long = 8, secure: () -> Boolean = { false }): OkHttpClient {
        val b = OkHttpClient.Builder()
            .connectTimeout(connectSeconds, TimeUnit.SECONDS).readTimeout(if (connectSeconds <= 3) 4 else 40, TimeUnit.SECONDS).writeTimeout(40, TimeUnit.SECONDS)
            .addInterceptor { chain ->
                val req = chain.request()
                if (!req.url.isHttps && req.url.host == serverHost() && secure() && !Failover.privateHttp(req.url.toString()))
                    throw java.io.IOException("Not sending this over an unencrypted connection")
                val t = token()
                if (t != null && req.url.host == serverHost() && req.header("Authorization") == null) {
                    val b2 = req.newBuilder().header("Authorization", "Bearer $t").header("X-Nimbus-Caps", "pins")
                    // parental limits are applied per profile on the server; say which profile is watching
                    profile()?.let { if (req.header("X-Nimbus-Profile") == null) b2.header("X-Nimbus-Profile", it) }
                    chain.proceed(b2.build())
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
                ConnHealth.ok(baseUrl)      // the server answered (even an error status means it's reachable)
                val text = res.body?.string() ?: ""
                val o = try { Http.json.parseToJsonElement(text).obj() } catch (e: Exception) { null }
                if (!res.isSuccessful) {
                    val msg = o?.s("error") ?: when (res.code) {
                        401 -> "Please sign in again"
                        403 -> "You don't have permission to do that"
                        429 -> "Too many tries. Wait a few minutes and try again"
                        else -> "The server answered with an error (${res.code})"
                    }
                    throw ApiException(res.code, msg, o?.s("twoFactor"), o?.get("restricted").bool())
                }
                o ?: JsonObject(emptyMap())
            }
        } catch (e: ApiException) {
            throw e
        } catch (e: javax.net.ssl.SSLException) {
            ConnHealth.fail(baseUrl)
            throw ApiException(-2, e.cause?.message ?: "Couldn't make a secure connection to the server")
        } catch (e: java.io.IOException) {
            if (e.message != "Canceled") ConnHealth.fail(baseUrl)      // a call we cancelled ourselves isn't a network problem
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
            server = s?.let { serverInfo(it) },
        )
    }

    private fun serverInfo(it: JsonObject) = ServerInfo(
        it.s("id") ?: "", it.s("name") ?: "Nimbus", PairLink.normalizeFingerprint(it.s("fingerprint")),
        it["urls"].arr().mapNotNull { u -> u.obj()?.s("url")?.trimEnd('/') },
        Failover.cleanId(it["p2p"].obj()?.s("id")), it["p2p"].obj()?.get("relays").arr().firstNotNullOfOrNull { r -> r.str()?.takeIf { x -> x.startsWith("https://") || Failover.privateHttp(x) } },   // a relay is https (plain only on this device)
    )

    /** The server's id, name, certificate fingerprint and every address it can be reached on (home Wi-Fi first). */
    suspend fun serverInfo(): ServerInfo? = authState()["server"].obj()?.let { serverInfo(it) }

    /** Unauthenticated reachability probe: the id of whatever Nimbus server answers at this address. */
    suspend fun ping(): String? = get("/api/ping").s("id")

    suspend fun claim(code: String, deviceName: String): AuthResult =
        auth(post("/api/pair/claim", buildJsonObject { put("code", code); put("deviceName", deviceName); put("platform", "android") }))

    /** `code`: the 6-digit two-factor code, or a recovery code ("xxxxx-xxxxx"), when the account asks for one. */
    suspend fun login(name: String, password: String, deviceName: String, code: String? = null): AuthResult =
        auth(post("/api/auth/login", buildJsonObject {
            put("name", name); put("password", password); put("deviceName", deviceName); put("platform", "android")
            val c = code?.trim().orEmpty()
            if (c.isNotEmpty()) { if (c.count { it.isDigit() } == 6 && c.all { it.isDigit() || it == ' ' }) put("code", c.filter { it.isDigit() }) else put("recovery", c) }
        }))

    suspend fun acceptInvite(code: String, password: String, deviceName: String): AuthResult =
        auth(post("/api/auth/invite/accept", buildJsonObject { put("code", code); put("password", password); put("deviceName", deviceName); put("platform", "android") }))

    suspend fun logout() { try { post("/api/auth/logout", JsonObject(emptyMap())) } catch (_: Exception) {} }

    // ---- browse
    suspend fun profiles(): List<Profile> = get("/api/profiles")["profiles"].arr().mapNotNull {
        val o = it.obj() ?: return@mapNotNull null
        Profile(o.s("id") ?: return@mapNotNull null, o.s("name") ?: "Profile", o["color"].int() ?: 0, o["face"].int() ?: 0, o["kids"].bool(), o.s("avatar"), o["pin"].bool() || o["locked"].bool())
    }

    suspend fun updateProfile(id: String, fields: JsonObject): JsonObject =
        post("/api/profiles", JsonObject(fields + mapOf("action" to kotlinx.serialization.json.JsonPrimitive("update"), "id" to kotlinx.serialization.json.JsonPrimitive(id))))
    /** `base64`: a square JPEG/PNG (the app crops to 512 px first). */
    suspend fun uploadAvatar(profileId: String, base64: String): JsonObject = post("/api/profiles/${enc(profileId)}/avatar", buildJsonObject { put("data", base64) })
    suspend fun removeAvatar(profileId: String): JsonObject = post("/api/profiles/${enc(profileId)}/avatar", buildJsonObject { put("remove", true) })

    // ---- parental controls (the server enforces them; the app only needs to lock / unlock the device to a profile)
    suspend fun parentalMe(profile: String?): JsonObject = get("/api/parental/me" + (if (profile != null) "?p=${enc(profile)}" else ""))
    suspend fun parentalEnter(profile: String, pin: String? = null): JsonObject = post("/api/parental/enter", buildJsonObject { put("profile", profile); if (pin != null) put("pin", pin) })
    suspend fun parentalLeave(pin: String?): JsonObject = post("/api/parental/leave", buildJsonObject { if (pin != null) put("pin", pin) })

    suspend fun createProfile(name: String): JsonObject = post("/api/profiles", buildJsonObject { put("action", "create"); put("name", name.take(20)); put("color", (0..5).random()) })

    private fun rows(o: JsonObject): List<Row> = o["rows"].arr().mapNotNull { r ->
        val ro = r.obj() ?: return@mapNotNull null
        val items = ro["items"].arr().mapNotNull { it.obj()?.let(Title::from) }
        if (items.isEmpty()) null else Row(
            key = ro.s("key") ?: ro.s("title") ?: "", title = ro.s("title") ?: "", items = items,
            top10 = ro["top10"].bool() || (ro.s("key") ?: "").startsWith("top10"),
        )
    }

    /** One page of a row's "View more" list (`/api/catalog/row`): the titles and how many pages there are. */
    suspend fun catalogRowPage(key: String, page: Int): Pair<List<Title>, Int> {
        val o = get("/api/catalog/row?key=${enc(key)}&page=$page")
        val items = (o["results"].arr().ifEmpty { o["items"].arr() }).mapNotNull { it.obj()?.let(Title::from) }
        // TMDB unreachable / erroring is answered as 200 {"error": ...} with no titles: that is "try again", not "the row ended"
        val err = o.s("error")
        if (err != null && items.isEmpty()) throw ApiException(if (err == "offline" || err.startsWith("TMDB")) 503 else 400, if (err == "offline") "Couldn't reach TMDB" else err)
        val total = o["total_pages"].int() ?: o["totalPages"].int() ?: page
        // "more": the Rust core keeps a row going past its own pages (related sources), so View more never ends
        return items to (if (o["more"].bool() && items.isNotEmpty()) maxOf(total, page + 1) else total)
    }

    /** Recommendations for a profile (`/api/recs`): `row` is "for-you", "trending", "popular" or a catalogue row key;
     *  `exclude` = ids already on screen, so asking again brings different titles (how the Recommended page keeps loading). */
    suspend fun recs(profile: String, row: String, count: Int = 30, exclude: Collection<String> = emptyList()): List<Title> {
        val ex = exclude.toList().takeLast(400).joinToString(",")
        val o = get("/api/recs?p=${enc(profile)}&row=${enc(row)}&count=${count.coerceIn(1, 40)}&n=${exclude.size}" + if (ex.isEmpty()) "" else "&exclude=${enc(ex)}")
        return o["items"].arr().mapNotNull { it.obj()?.let(Title::from) }
    }
    /** This server's API keys, when its owner lets this person's devices copy them (403 otherwise; see KeyVault). */
    suspend fun sharedKeys(): JsonObject = get("/api/keys")

    suspend fun catalogRows(page: String): List<Row> = rows(get("/api/catalog/rows?page=${enc(page)}"))
    suspend fun library(): List<Title> = libraryFrom(get("/api/library"))
    /** The same two answers as raw JSON (Home keeps them on disk to draw at once next launch: HomeCache). */
    suspend fun catalogRowsJson(page: String): JsonObject = get("/api/catalog/rows?page=${enc(page)}")
    suspend fun libraryJson(): JsonObject = get("/api/library")
    fun rowsFrom(o: JsonObject): List<Row> = rows(o)
    fun libraryFrom(o: JsonObject): List<Title> = o["titles"].arr().mapNotNull { it.obj()?.let(Title::from) }
    suspend fun search(q: String): List<Title> = get("/api/catalog/search?q=${enc(q)}")["results"].arr().mapNotNull { it.obj()?.let(Title::from) }
    /** People who match a search (only asked for when the People tab is open). */
    suspend fun searchPeople(q: String): List<Person> = get("/api/catalog/search?q=${enc(q)}&people=1")["people"].arr().mapNotNull {
        val o = it.obj() ?: return@mapNotNull null
        Person(o["id"].int() ?: return@mapNotNull null, o.s("name") ?: return@mapNotNull null, o.s("photo"), o.s("knownFor") ?: "")
    }
    /** Title details, kept for 10 minutes so reopening a title (or one prefetched on focus/press) draws at once.
     *  Two callers asking for the same title at the same time share one request. */
    suspend fun details(type: String, tmdbId: Int): JsonObject {
        val k = "$type:$tmdbId"
        detailsCache.fresh(k)?.let { return it }
        val d = synchronized(detailsInFlight) {
            detailsInFlight.getOrPut(k) { prefetchScope.async { get("/api/catalog/details?type=${enc(type)}&id=$tmdbId") } }
        }
        try { return d.await().also { detailsCache.put(k, it) } }
        finally { synchronized(detailsInFlight) { if (detailsInFlight[k] === d) detailsInFlight.remove(k) } }
    }
    /** Drop the cached details for one title (e.g. its season layout just changed) so the next open refetches. */
    fun forgetDetails(tmdbId: Int?) { val id = tmdbId ?: return; for (t in listOf("tv", "show", "movie")) detailsCache.take("$t:$id") }
    /** What `details` would return right now without waiting, if it's cached. */
    fun cachedDetails(type: String, tmdbId: Int?): JsonObject? = tmdbId?.let { detailsCache.fresh("$type:$it") }
    /** Fire-and-forget warm-up when a card is focused or pressed; at most two run at once and failures are ignored. */
    fun prefetchDetails(type: String, tmdbId: Int?) {
        val id = tmdbId ?: return
        if (detailsCache.fresh("$type:$id") != null) return
        prefetchScope.launch { prefetchGate.withPermit { try { details(type, id) } catch (_: Exception) {} } }
    }
    private val detailsCache = TtlCache<JsonObject>(64, 10 * 60_000L)
    private val detailsInFlight = HashMap<String, kotlinx.coroutines.Deferred<JsonObject>>()
    private val prefetchScope = kotlinx.coroutines.CoroutineScope(kotlinx.coroutines.SupervisorJob() + Dispatchers.IO)
    private val prefetchGate = kotlinx.coroutines.sync.Semaphore(2)
    /** Small per-server memo for answers that rarely change (e.g. whether Prowlarr search is allowed). */
    val memo = TtlCache<Any>(16, 5 * 60_000L)
    suspend fun state(profile: String): JsonObject = get("/api/state?p=${enc(profile)}")
    suspend fun listAction(profile: String, body: JsonObject): JsonObject = post("/api/lists?p=${enc(profile)}", body)
    suspend fun rate(profile: String, id: String, rating: Int?): JsonObject =
        post("/api/recs/rate?p=${enc(profile)}", buildJsonObject { put("id", id); if (rating == null) put("rating", null as String?) else put("rating", rating) })

    suspend fun person(id: Int): JsonObject = get("/api/catalog/person?id=$id")
    suspend fun missing(titleId: String): JsonObject = get("/api/shows/missing?id=${enc(titleId)}")
    suspend fun requests(): List<JsonObject> = get("/api/requests")["requests"].arr().mapNotNull { it.obj() }
    suspend fun request(tmdbId: Int, kind: String, targets: List<String>? = null): JsonObject = post("/api/requests", buildJsonObject {
        put("tmdbId", tmdbId); put("kind", kind)
        if (targets != null) put("targets", JsonArray(targets.map { JsonPrimitive(it) }))
    })
    /** Where this person can send a request: this server first ("local"), then linked servers that take requests. */
    suspend fun requestTargets(): List<JsonObject> = try { get("/api/requests/targets")["targets"].arr().mapNotNull { it.obj() } } catch (e: ApiException) { emptyList() }
    /** Take a request back on some servers (ids from the row's "targets"), or everywhere when [targets] is null. */
    suspend fun cancelRequest(id: String, targets: List<String>? = null): JsonObject {
        try {
            return post("/api/requests/${enc(id)}/cancel", buildJsonObject {
                if (targets == null) put("all", true) else put("targets", JsonArray(targets.map { JsonPrimitive(it) }))
            })
        } catch (e: ApiException) {
            // A server from before per-server cancel (v0.2.0 and older) has no /cancel: it read the call as an approval
            // ("Unknown status." / "Only people who can add…") or doesn't know it. There, withdrawing is a DELETE.
            if (!cancelMissing(e)) throw e
            if (targets != null && targets.any { it != "local" })
                throw ApiException(409, "This server needs updating to cancel on other servers. Update Nimbus on it, or cancel everywhere.")
            try { return delete("/api/requests/${enc(id)}") } catch (e2: ApiException) {
                throw ApiException(e2.code, "Couldn't cancel: ${e2.message}. Updating Nimbus on the server may fix this.")
            }
        }
    }
    private fun cancelMissing(e: ApiException): Boolean = e.code == 404 || e.code == 405 ||
        (e.code == 400 && (e.message ?: "").contains("Unknown status", ignoreCase = true)) ||
        (e.code == 403 && (e.message ?: "").contains("answer requests", ignoreCase = true))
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

    // ---- on-the-fly conversion (Quality menu)
    suspend fun qualities(videoPath: String): List<QualityOption> = qualityInfo(videoPath).second

    /** The source's height in pixels (0 = unknown) and the steps the server can convert to. */
    suspend fun qualityInfo(videoPath: String): Pair<Int, List<QualityOption>> {
        @Suppress("UNCHECKED_CAST") val kept = warmed.take("q:$videoPath") as? Pair<Int, List<QualityOption>>
        if (kept != null) return kept
        return qualityInfoNow(videoPath)
    }
    private suspend fun qualityInfoNow(videoPath: String): Pair<Int, List<QualityOption>> {
        val r = get("/api/stream/qualities?video=${enc(videoPath)}")
        return (r["height"].int() ?: 0) to r["options"].arr().mapNotNull {
            val o = it.obj() ?: return@mapNotNull null
            QualityOption(o.s("id") ?: return@mapNotNull null, o.s("label") ?: "", o.s("detail") ?: "", o["direct"].bool())
        }
    }

    /** `client`: a stable id for this player, so switching quality replaces the old stream instead of adding one. */
    suspend fun streamStart(videoPath: String, quality: String, startSeconds: Double, client: String, kbps: Int? = null,
                            direct: Boolean? = null, audio: Int? = null, burn: Int? = null): StreamStart {
        val o = post("/api/stream/start", buildJsonObject {
            put("video", videoPath); put("quality", quality); put("start", startSeconds); put("client", client)
            if (kbps != null) put("kbps", kbps)
            if (direct != null) put("direct", direct)       // true: this phone can play the file itself (Auto at home may then send it untouched)
            if (audio != null) put("audio", audio)
            if (burn != null) put("subs", buildJsonObject { put("burn", burn) })
        })
        fun tracks(k: String) = o[k].arr().mapNotNull { t -> val to = t.obj() ?: return@mapNotNull null
            ServerTrack(to["index"].int() ?: return@mapNotNull null, to.s("label") ?: "", to["selected"].bool(), to.s("lang")?.takeIf { it != "und" }) }
        return StreamStart(
            url = abs(o.s("url")) ?: throw ApiException(500, "The server didn't say where the stream is"),
            direct = o["direct"].bool(), session = o.s("session"), quality = o.s("quality") ?: quality, label = o.s("label") ?: quality, duration = o["duration"].dbl(),
            adaptive = o["adaptive"].bool(),
            renditions = o["renditions"].arr().mapNotNull { r -> val ro = r.obj() ?: return@mapNotNull null
                Rendition(ro.s("id") ?: return@mapNotNull null, ro.s("label") ?: "", ro["height"].int() ?: 0, ro["kbps"].int() ?: 0) },
            auto = o["auto"].bool(), audioTracks = tracks("audioTracks"), pictureSubs = tracks("pictureSubtitles"),
        )
    }
    suspend fun streamStop(session: String) { try { post("/api/stream/stop", buildJsonObject { put("session", session) }) } catch (_: Exception) {} }

    /** Where a profile's picture lives: "" = the classic colour + face tile (null here), "lib:<id>" = built-in, "up:<file>" = uploaded photo. */
    fun avatarUrl(avatar: String?): String? = when {
        avatar.isNullOrEmpty() -> null
        avatar.startsWith("lib:") -> "$baseUrl/avatars/${enc(avatar.removePrefix("lib:"))}.svg"
        avatar.startsWith("up:") -> "$baseUrl/api/avatars/u/${enc(avatar.removePrefix("up:"))}"
        avatar.startsWith("http://") || avatar.startsWith("https://") || avatar.startsWith("/") -> abs(avatar)
        else -> null
    }

    /** Subtitle files saved next to a video on the server: (absolute WebVTT url, label, language). */
    suspend fun subtitleFiles(videoPath: String): List<Triple<String, String, String?>> {
        @Suppress("UNCHECKED_CAST") val kept = warmed.take("s:$videoPath") as? List<Triple<String, String, String?>>
        if (kept != null) return kept
        return subtitleFilesNow(videoPath)
    }

    /**
     * Near the end of an episode: fetch what the next one asks for before it can start (its subtitle files, which Play
     * otherwise waits up to 1.5 s for, and its quality steps) and ask for its markers so the server has Skip intro worked
     * out by the time it plays. Each answer is used once, by the next start of that file, and only for three minutes.
     */
    fun warmPlay(videoPath: String) {
        if (warmed.fresh("w:$videoPath") != null) return
        warmed.put("w:$videoPath", true)
        prefetchScope.launch { try { warmed.put("s:$videoPath", subtitleFilesNow(videoPath)) } catch (_: Exception) {} }
        prefetchScope.launch { try { warmed.put("q:$videoPath", qualityInfoNow(videoPath)) } catch (_: Exception) {} }
        prefetchScope.launch { try { get("/api/markers?id=" + enc(videoPath)) } catch (_: Exception) {} }
    }
    private val warmed = TtlCache<Any>(12, 3 * 60_000L)

    private suspend fun subtitleFilesNow(videoPath: String): List<Triple<String, String, String?>> = get("/api/subs/list?video=${enc(videoPath)}")["subtitles"].arr().mapNotNull {
        val o = it.obj() ?: return@mapNotNull null
        Triple(abs(o.s("url")) ?: return@mapNotNull null, o.s("label") ?: o.s("lang") ?: "Subtitles", o.s("lang"))
    }

    /** Direct-play url for ExoPlayer; `?t=` because some players can't send headers on every range request. */
    fun mediaUrl(videoPath: String, token: String?): String =
        baseUrl + "/media/" + videoPath.split('/').joinToString("/") { enc(it) } + (if (token != null) "?t=${enc(token)}" else "")

    companion object {
        fun payload(e: JsonElement?): JsonObject = e.obj() ?: JsonObject(emptyMap())
    }
}

/** A tiny LRU with a time-to-live; thread-safe. */
class TtlCache<V>(private val max: Int, private val ttlMs: Long) {
    private val map = object : LinkedHashMap<String, Pair<Long, V>>(16, 0.75f, true) {
        override fun removeEldestEntry(eldest: MutableMap.MutableEntry<String, Pair<Long, V>>?) = size > max
    }
    @Synchronized fun fresh(k: String): V? = map[k]?.let { (at, v) -> if (System.currentTimeMillis() - at < ttlMs) v else { map.remove(k); null } }
    @Synchronized fun put(k: String, v: V) { map[k] = System.currentTimeMillis() to v }
    /** `fresh`, and forget it: for answers that should be used once. */
    @Synchronized fun take(k: String): V? = fresh(k)?.also { map.remove(k) }
    @Synchronized fun clear() = map.clear()
}
