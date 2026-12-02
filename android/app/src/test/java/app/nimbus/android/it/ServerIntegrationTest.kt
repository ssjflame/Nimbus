package app.nimbus.android.it

import app.nimbus.android.data.ApiException
import app.nimbus.android.data.Http
import app.nimbus.android.data.NimbusApi
import app.nimbus.android.data.PairLink
import app.nimbus.android.data.arr
import app.nimbus.android.data.bool
import app.nimbus.android.data.dbl
import app.nimbus.android.data.int
import app.nimbus.android.data.obj
import app.nimbus.android.data.s
import app.nimbus.android.sync.SyncEngine
import app.nimbus.android.sync.SyncPersistence
import app.nimbus.android.sync.SyncTransport
import kotlinx.coroutines.runBlocking
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import okhttp3.OkHttpClient
import okhttp3.Request
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Assume
import org.junit.BeforeClass
import org.junit.FixMethodOrder
import org.junit.Test
import org.junit.runners.MethodSorters
import java.util.concurrent.TimeUnit
import javax.crypto.Mac
import javax.crypto.spec.SecretKeySpec

/**
 * Talks to a REAL Nimbus server (the Python one from this repo, accounts on) with the app's own API layer, so a field
 * the server renames or shapes differently fails here instead of on someone's phone.
 *
 * CI starts the server and sets NIMBUS_IT_URL (see build-android.yml); without it the tests are skipped.
 * The server trusts loopback callers as the owner, so "this phone" is simulated with a LAN Host header: every call
 * through `phone` is gated exactly like a call from another device on the Wi-Fi.
 */
@FixMethodOrder(MethodSorters.NAME_ASCENDING)
class ServerIntegrationTest {
    companion object {
        private val base: String? = System.getenv("NIMBUS_IT_URL")?.trimEnd('/')
        private const val OWNER = "jordan"
        private const val PASSWORD = "correct horse 42"
        private var token: String? = null
        private var profile: String = ""
        private lateinit var local: NimbusApi      // the server's own computer (loopback = owner, no sign-in)
        private lateinit var phone: NimbusApi      // another device: needs the token

        private fun lanClient(tok: () -> String?): OkHttpClient {
            val port = base!!.substringAfterLast(':')
            return OkHttpClient.Builder().connectTimeout(5, TimeUnit.SECONDS).readTimeout(30, TimeUnit.SECONDS)
                .addInterceptor { c ->
                    val b = c.request().newBuilder().header("Host", "192.168.1.50:$port")
                    tok()?.let { if (c.request().header("Authorization") == null) b.header("Authorization", "Bearer $it") }
                    c.proceed(b.build())
                }.build()
        }

        @BeforeClass @JvmStatic
        fun connect() {
            Assume.assumeTrue("NIMBUS_IT_URL not set: integration tests skipped", !base.isNullOrEmpty())
            local = NimbusApi(base!!, OkHttpClient.Builder().readTimeout(30, TimeUnit.SECONDS).build())
            phone = NimbusApi(base!!, lanClient { token })
            runBlocking {
                val st = local.authState()
                if (!st["setup"].bool()) local.post("/api/auth/setup", buildJsonObject { put("name", OWNER); put("password", PASSWORD); put("serverName", "CI server") })
            }
        }

        // ---- RFC 6238 so the two-factor flow can be driven for real
        private fun base32(s: String): ByteArray {
            val abc = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567"
            var bits = 0; var value = 0
            val out = ArrayList<Byte>()
            for (ch in s.uppercase()) {
                val i = abc.indexOf(ch); if (i < 0) continue
                value = (value shl 5) or i; bits += 5
                if (bits >= 8) { out.add(((value shr (bits - 8)) and 0xFF).toByte()); bits -= 8 }
            }
            return out.toByteArray()
        }
        fun totp(secret: String, at: Long = System.currentTimeMillis() / 1000): String {
            val counter = at / 30
            val msg = ByteArray(8) { i -> ((counter shr (8 * (7 - i))) and 0xFF).toByte() }
            val mac = Mac.getInstance("HmacSHA1").apply { init(SecretKeySpec(base32(secret), "HmacSHA1")) }.doFinal(msg)
            val off = mac.last().toInt() and 0x0F
            val bin = ((mac[off].toInt() and 0x7F) shl 24) or ((mac[off + 1].toInt() and 0xFF) shl 16) or ((mac[off + 2].toInt() and 0xFF) shl 8) or (mac[off + 3].toInt() and 0xFF)
            return "%06d".format(bin % 1_000_000)
        }
    }

    @Test fun t01_ping_and_state_need_no_sign_in(): Unit = runBlocking<Unit> {
        val anon = NimbusApi(base!!, lanClient { null })
        val id = anon.ping()
        assertFalse("ping gives the server id", id.isNullOrEmpty())
        val info = anon.serverInfo()
        assertEquals(id, info?.id)
        try { anon.profiles(); throw AssertionError("profiles answered without a token") } catch (e: ApiException) { assertEquals(401, e.code) }
    }

    @Test fun t02_pair_with_the_six_digit_code(): Unit = runBlocking<Unit> {
        val start = local.post("/api/pair/start", JsonObject(emptyMap()))
        val code = PairLink.normalizeCode(start.s("code") ?: "")
        assertNotNull("the server shows a 6-digit code: ${start.s("code")}", code)
        val link = PairLink.parse(start.s("qr") ?: "")
        assertNotNull("the QR text parses as a pairing link: ${start.s("qr")}", link)
        assertEquals(code, link!!.code)
        try { phone.claim("000000", "Pixel"); throw AssertionError("a wrong code was accepted") } catch (e: ApiException) { assertTrue("wrong code is refused with a readable message", e.code in 400..429 && !e.message.isNullOrBlank()) }
        val r = phone.claim(code!!, "Pixel 9")
        assertEquals(OWNER, r.userName); assertEquals("owner", r.role)
        assertFalse(r.server?.id.isNullOrEmpty())
        token = r.token
        val devices = phone.get("/api/devices")["devices"].arr().mapNotNull { it.obj() }
        assertTrue("this phone is in the device list as the current device", devices.any { it.s("name") == "Pixel 9" && it["current"].bool() && it.s("platform") == "android" })
    }

    @Test fun t03_password_sign_in(): Unit = runBlocking<Unit> {
        try { phone.login(OWNER, "wrong password", "Pixel"); throw AssertionError("wrong password accepted") } catch (e: ApiException) { assertEquals(401, e.code); assertEquals(null, e.twoFactor) }
        val r = NimbusApi(base!!, lanClient { null }).login(OWNER, PASSWORD, "Second phone")
        assertTrue(r.token.length > 20)
    }

    @Test fun t04_profiles_and_avatars(): Unit = runBlocking<Unit> {
        var list = phone.profiles()
        if (list.isEmpty()) { phone.createProfile("Jordan"); list = phone.profiles() }
        assertTrue("a profile exists after create", list.isNotEmpty())
        profile = list[0].id
        val lib = phone.avatars()
        assertTrue("the avatar library has plenty of tiles: ${lib.size}", lib.size >= 48)
        // every tile is reachable with the phone's token
        phone.client.newCall(Request.Builder().url(lib[0].second).build()).execute().use { assertEquals(200, it.code); assertTrue((it.header("Content-Type") ?: "").contains("svg")) }
        val pick = lib.last().first
        phone.updateProfile(profile, buildJsonObject { put("avatar", "lib:$pick") })
        val after = phone.profiles().first { it.id == profile }
        assertEquals("lib:$pick", after.avatar)
        assertEquals("${base}/avatars/$pick.svg", phone.avatarUrl(after.avatar))
        // a tiny real PNG as a custom photo (64x64, one colour)
        val png = java.io.ByteArrayOutputStream().also { out ->
            fun chunk(type: String, data: ByteArray) {
                val crc = java.util.zip.CRC32().apply { update(type.toByteArray()); update(data) }.value
                out.write(java.nio.ByteBuffer.allocate(4).putInt(data.size).array()); out.write(type.toByteArray()); out.write(data); out.write(java.nio.ByteBuffer.allocate(4).putInt(crc.toInt()).array())
            }
            out.write(byteArrayOf(0x89.toByte(), 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A))
            chunk("IHDR", java.nio.ByteBuffer.allocate(13).putInt(64).putInt(64).put(8.toByte()).put(2.toByte()).put(0.toByte()).put(0.toByte()).put(0.toByte()).array())
            val raw = ByteArray(64 * (1 + 64 * 3)) { i -> if (i % (1 + 64 * 3) == 0) 0.toByte() else 0x66.toByte() }
            val z = java.io.ByteArrayOutputStream(); java.util.zip.DeflaterOutputStream(z).use { it.write(raw) }
            chunk("IDAT", z.toByteArray()); chunk("IEND", ByteArray(0))
        }.toByteArray()
        phone.uploadAvatar(profile, java.util.Base64.getEncoder().encodeToString(png))
        val up = phone.profiles().first { it.id == profile }
        assertTrue("an uploaded photo is stored as up:<file>: ${up.avatar}", up.avatar?.startsWith("up:") == true)
        phone.client.newCall(Request.Builder().url(phone.avatarUrl(up.avatar)!!).build()).execute().use { assertEquals(200, it.code) }
        phone.removeAvatar(profile)
        assertTrue(phone.profiles().first { it.id == profile }.avatar.isNullOrEmpty())
    }

    @Test fun t05_library_titles_parse(): Unit = runBlocking<Unit> {
        val lib = phone.library()
        assertTrue("the CI library has a film and a show: ${lib.map { it.title }}", lib.any { !it.isShow } && lib.any { it.isShow })
        val film = lib.first { !it.isShow }
        assertTrue(film.available); assertNotNull(film.videoPath); assertTrue(film.title.isNotBlank())
        val show = lib.first { it.isShow }
        assertTrue("episodes carry season, number and a file: ${show.episodes}", show.episodes.size >= 2 && show.episodes.all { it.videoPath != null && it.season >= 1 && it.episode >= 1 })
        // catalogue rows answer even with no TMDB key (offline: an empty list, never an error)
        phone.catalogRows("home")
        assertTrue(phone.search("zzzz-no-such-title").isEmpty())
        phone.searchPeople("nobody")      // must not throw
    }

    @Test fun t06_stream_with_the_token(): Unit = runBlocking<Unit> {
        val film = phone.library().first { !it.isShow }
        val url = phone.mediaUrl(film.videoPath!!, token)
        val bare = OkHttpClient.Builder().addInterceptor { c -> c.proceed(c.request().newBuilder().header("Host", "192.168.1.50:" + base!!.substringAfterLast(':')).build()) }.build()
        bare.newCall(Request.Builder().url(url).header("Range", "bytes=0-99").build()).execute().use { assertEquals("?t= is enough for a ranged read", 206, it.code); assertEquals(100, it.body!!.bytes().size) }
        bare.newCall(Request.Builder().url(url.substringBefore("?t=")).header("Range", "bytes=0-99").build()).execute().use { assertEquals("no token, no film", 401, it.code) }
        val q = phone.qualities(film.videoPath!!)
        assertTrue("Original is always offered and marked direct: $q", q.any { it.id == "original" && it.direct })
        // markers and play info are what the player asks for next
        phone.get("/api/markers?id=" + app.nimbus.android.data.enc(film.videoPath!!))
    }

    @Test fun t07_sync_round_trip(): Unit = runBlocking<Unit> {
        val film = phone.library().first { !it.isShow }
        var saved: String? = null
        val eng = SyncEngine(object : SyncPersistence { override fun read() = saved; override fun write(text: String) { saved = text } }, "android-it")
        val transport = object : SyncTransport {
            override suspend fun pull(since: String?) = phone.syncPull(profile, since)
            override suspend fun push(body: JsonObject) = phone.syncPush(profile, body)
        }
        eng.sync(transport)
        eng.set("progress/${film.videoPath}", buildJsonObject { put("t", 321.0); put("d", 5400.0); put("at", System.currentTimeMillis()); put("title", film.id) })
        eng.set("rating/${film.id}", JsonPrimitive(9))
        eng.set("item/mylist/${film.id}", buildJsonObject { put("added", System.currentTimeMillis() / 1000) })
        eng.sync(transport)
        val st = phone.state(profile)
        assertEquals("progress reached the server", 321.0, st["progress"].obj()?.get(film.videoPath!!).obj()?.get("t").dbl() ?: -1.0, 0.01)
        assertEquals("rating reached the server", 9, st["ratings"].obj()?.get(film.id).int())
        assertTrue("My List reached the server: ${st["lists"]}", st["lists"].arr().any { l -> l.obj()?.s("id") == "mylist" && l.obj()!!["items"].arr().any { it.obj()?.s("key") == film.id } })
        // a second device pulls the same thing
        var saved2: String? = null
        val other = SyncEngine(object : SyncPersistence { override fun read() = saved2; override fun write(text: String) { saved2 = text } }, "android-it-2")
        other.sync(transport)
        assertEquals(9, other.get("rating/${film.id}").int())
        assertEquals(321.0, other.get("progress/${film.videoPath}").obj()?.get("t").dbl() ?: -1.0, 0.01)
        assertTrue(other.keys("item/mylist/").contains("item/mylist/${film.id}"))
    }

    @Test fun t07b_named_lists_round_trip(): Unit = runBlocking<Unit> {
        val films = phone.library().filter { !it.isShow }.take(2)
        var saved: String? = null
        val eng = SyncEngine(object : SyncPersistence { override fun read() = saved; override fun write(text: String) { saved = text } }, "android-it-lists")
        val transport = object : SyncTransport {
            override suspend fun pull(since: String?) = phone.syncPull(profile, since)
            override suspend fun push(body: JsonObject) = phone.syncPush(profile, body)
        }
        eng.sync(transport)
        val lists = app.nimbus.android.data.UserLists(eng)
        val id = lists.create("Phone list", "made on the phone")!!
        films.forEach { lists.add(id, it) }
        lists.update(id, showOnHome = true)
        lists.setPrio(id, films.first().id, true)
        assertTrue(eng.sync(transport))
        val l = phone.state(profile)["lists"].arr().mapNotNull { it.obj() }.firstOrNull { it.s("id") == id }
        assertTrue("the list reached the server: ${phone.state(profile)["lists"]}", l != null)
        assertEquals("Phone list", l!!.s("title")); assertEquals("made on the phone", l.s("subtitle")); assertTrue(l["showOnHome"].bool())
        assertEquals("newest first, as on the phone", films.reversed().map { it.id }, l["items"].arr().mapNotNull { it.obj()?.s("key") })
        assertTrue("priority kept", l["items"].arr().any { it.obj()?.s("key") == films.first().id && it.obj()!!["prio"].bool() })
        // the web's own endpoint sees the same list, and what it changes comes back to the phone
        phone.listAction(profile, buildJsonObject { put("action", "update"); put("id", id); put("title", "Renamed on the web") })
        eng.sync(transport)
        assertEquals("Renamed on the web", lists.get(id)!!.title)
        lists.delete(id)
        assertTrue(eng.sync(transport))
        assertTrue("deleted on the server too", phone.state(profile)["lists"].arr().none { it.obj()?.s("id") == id })
    }

    @Test fun t08_requests(): Unit = runBlocking<Unit> {
        val mine = try { phone.requests() } catch (e: ApiException) { Assume.assumeTrue("requests not on this server yet (${e.code})", false); emptyList() }
        assertTrue(mine.isEmpty() || mine[0].s("status") != null)
    }

    @Test fun t09_parental_lock_fields(): Unit = runBlocking<Unit> {
        val me = phone.parentalMe(profile)
        assertTrue("parental/me lists this account's profiles", me["profiles"].arr().any { it.obj()?.s("id") == profile })
        assertTrue(me.containsKey("locked") && me.containsKey("lockedHasPin") && me.containsKey("restricted"))
    }

    @Test fun t10_two_factor_sign_in(): Unit = runBlocking<Unit> {
        val begin = phone.post("/api/auth/2fa/begin", buildJsonObject { put("password", PASSWORD) })
        val secret = begin.s("secret") ?: throw AssertionError("2fa/begin has no secret: $begin")
        val on = phone.post("/api/auth/2fa/enable", buildJsonObject { put("code", totp(secret)) })
        val recovery = on["recoveryCodes"].arr().mapNotNull { (it as? JsonPrimitive)?.content }
        assertEquals(10, recovery.size)
        val fresh = NimbusApi(base!!, lanClient { null })
        try { fresh.login(OWNER, PASSWORD, "Tablet"); throw AssertionError("signed in without the code") } catch (e: ApiException) { assertEquals(401, e.code); assertEquals("required", e.twoFactor) }
        Thread.sleep(1100)
        val nextStep = System.currentTimeMillis() / 1000 + 30       // the code used to enable can't be replayed: use the next 30-second step
        assertTrue(fresh.login(OWNER, PASSWORD, "Tablet", totp(secret, nextStep)).token.isNotEmpty())
        assertTrue("a recovery code works in place of the 6 digits", fresh.login(OWNER, PASSWORD, "Tablet 2", recovery[0]).token.isNotEmpty())
        phone.post("/api/auth/2fa/disable", buildJsonObject { put("password", PASSWORD) })
        assertTrue(fresh.login(OWNER, PASSWORD, "Tablet 3").token.isNotEmpty())
    }
}
