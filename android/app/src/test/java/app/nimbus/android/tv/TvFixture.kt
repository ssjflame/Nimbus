package app.nimbus.android.tv

import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.LinearGradient
import android.graphics.Paint
import android.graphics.Shader
import android.graphics.drawable.BitmapDrawable
import android.os.Looper
import androidx.compose.runtime.Composable
import androidx.compose.ui.input.key.Key
import androidx.compose.ui.semantics.SemanticsNode
import androidx.compose.ui.semantics.SemanticsProperties
import androidx.compose.ui.semantics.getOrNull
import androidx.compose.ui.test.ExperimentalTestApi
import androidx.compose.ui.test.isFocused
import androidx.compose.ui.test.junit4.ComposeContentTestRule
import androidx.compose.ui.test.onLast
import androidx.compose.ui.test.onRoot
import androidx.compose.ui.test.performKeyInput
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.performTextInput
import androidx.compose.ui.test.pressKey
import androidx.test.core.app.ApplicationProvider
import app.nimbus.android.NimbusApp
import app.nimbus.android.data.Episode
import app.nimbus.android.data.Profile
import app.nimbus.android.data.Title
import app.nimbus.android.data.obj
import app.nimbus.android.ui.main.BrowseData
import app.nimbus.android.ui.player.PlayerActions
import app.nimbus.android.ui.player.PlayerUiState
import app.nimbus.android.ui.player.TrackOption
import app.nimbus.android.ui.theme.NimbusTheme
import app.nimbus.android.ui.tv.TvFocus
import app.nimbus.android.ui.tv.TvHost
import coil.Coil
import coil.ImageLoader
import coil.decode.DataSource
import coil.intercept.Interceptor
import coil.request.ImageResult
import coil.request.SuccessResult
import kotlinx.serialization.json.Json
import okhttp3.mockwebserver.Dispatcher
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okhttp3.mockwebserver.RecordedRequest
import org.robolectric.Shadows.shadowOf

/** The TV the tests run on: 1080p at xhdpi, which Android reports as 960 x 540 dp with the "television" UI mode. */
const val TV = "w960dp-h540dp-land-television-xhdpi-notouch-dpad"

/**
 * A TV is never in touch mode, which is what lets everything clickable take focus. This has to be set before the test's
 * window exists, so it is a rule that runs ahead of the Compose rule: `@get:Rule(order = 0) val noTouch = NoTouch()`.
 */
class NoTouch : org.junit.rules.ExternalResource() {
    override fun before() { androidx.test.platform.app.InstrumentationRegistry.getInstrumentation().setInTouchMode(false) }
    override fun after() { androidx.test.platform.app.InstrumentationRegistry.getInstrumentation().setInTouchMode(true) }
}

/**
 * A fake Nimbus server with invented titles and generated artwork, plus a remote control: [press] sends a key to whatever
 * has focus and [focused] says what has focus afterwards. Shared by the remote tests and the TV screenshots.
 */
@OptIn(ExperimentalTestApi::class)
class TvFixture(private val rule: ComposeContentTestRule) {
    val server = MockWebServer()
    val app get() = ApplicationProvider.getApplicationContext<NimbusApp>()
    var search = true        // false: searches find nothing

    val names = listOf("Glass Harbour", "The Long Orbit", "Paper Lanterns", "Northline", "Saltwater", "Quiet Engines", "Hollow Crown Road", "Ember & Ash",
        "Blue Hour", "Static Bloom", "Marrow", "The Last Ferry", "Kite Season", "Low Tide Club", "Verdigris", "Night Bus 43", "Foxglove", "Parallel Lines")

    fun title(i: Int, show: Boolean = i % 3 == 0, mine: Boolean = i % 2 == 0): String {
        val id = if (mine) (if (show) "shows/${names[i]}" else "movies/${names[i]}") else "tmdb:${if (show) "show" else "movie"}:${100 + i}"
        val eps = if (show && mine) (1..2).flatMap { s -> (1..6).map { e -> """{"id":"$id/S0${s}E0$e.mkv","season":$s,"episode":$e,"title":"Chapter $e","description":"Things get complicated when an old friend turns up with a plan.","runtime":${40 + e},"videoPath":"$id/S0${s}E0$e.mkv","thumb":"/img/still/$i-$e"}""" } }.joinToString(",") else ""
        return """{"id":"$id","type":"${if (show) "show" else "movie"}","tmdbId":${100 + i},"title":"${names[i]}","year":${2012 + i % 13},"description":"A small crew, one impossible job, and a city that never quite sleeps. Nothing goes to plan.","genres":["Drama","Thriller"],"poster":"/img/poster/$i","backdrop":"/img/backdrop/$i","rating":${6.1 + i % 4 * 0.7},"ageRating":"${listOf("12", "15", "PG", "18")[i % 4]}","available":$mine,"runtime":${95 + i},"released":true${if (!show && mine) ""","videoPath":"$id/film.mkv"""" else ""},"episodes":[$eps]}"""
    }
    private fun list(r: IntRange, f: (Int) -> String = { title(it) }) = r.joinToString(",") { f(it % names.size) }
    fun titles(r: IntRange, mine: Boolean? = null): List<Title> = r.mapNotNull { i ->
        Json.parseToJsonElement(if (mine == null) title(i % names.size) else title(i % names.size, mine = mine)).obj()?.let(Title::from)
    }
    fun data() = BrowseData().apply { library = titles(0..11, true); rows = emptyList() }
    val profiles = listOf("Capybara", "Mara", "Dad", "Ioana", "Guest", "Tudor", "Nan", "Kids", "Sam", "Bea").mapIndexed { i, n -> Profile("p$i", n, i, i, n == "Kids") }

    fun playerState() = PlayerUiState().apply {
        title = "Glass Harbour"; subtitle = "S1 E3  Chapter 3"; position = 754.0; duration = 2710.0; playing = true; hasNext = true
        audio = listOf(TrackOption("0:0", "English · 5.1", true), TrackOption("1:0", "Japanese · Stereo", false))
        subtitles = listOf(TrackOption("2:0", "English", true), TrackOption("3:0", "English · SDH", false), TrackOption("4:0", "Romanian", false))
        episodes = titles(0..0, true)[0].episodes; currentPath = episodes[2].videoPath ?: ""
    }
    /** Records what the player was asked to do. */
    class Actions : PlayerActions {
        val log = ArrayList<String>()
        override fun back() { log += "back" } ; override fun toggle() { log += "toggle" } ; override fun seekBy(seconds: Int) { log += "seekBy $seconds" } ; override fun seekTo(seconds: Double) { log += "seekTo" }
        override fun skip() { log += "skip" } ; override fun next() { log += "next" }
        override fun pickAudio(id: String) { log += "audio $id" } ; override fun pickSubtitle(id: String?) { log += "subtitle $id" } ; override fun setSubSize(v: String) { log += "subSize $v" } ; override fun setSubPos(v: String) { log += "subPos $v" }
        override fun setSpeed(v: Float) { log += "speed $v" } ; override fun setFill(v: Boolean) { log += "fill $v" } ; override fun setQuality(id: String) { log += "quality $id" }
        override fun brightness(delta: Float) = 0.5f ; override fun volume(delta: Float) = 0.5f
        override fun playEpisode(path: String) { log += "episode $path" } ; override fun downloadEpisode(e: Episode) { log += "download" }
    }

    fun start() {
        TvFocus.reset()
        server.dispatcher = object : Dispatcher() {
            override fun dispatch(request: RecordedRequest): MockResponse {
                val p = request.path ?: ""
                val body = when {
                    p.startsWith("/api/library") -> """{"titles":[${list(0..11) { title(it, mine = true) }}]}"""
                    p.startsWith("/api/catalog/rows") -> """{"rows":[{"key":"trending","title":"Trending Now","items":[${list(1..10)}]},{"key":"top10","title":"Top 10 Films Today","top10":true,"items":[${list(4..13)}]},{"key":"acclaimed","title":"Critically Acclaimed","items":[${list(6..15)}]},{"key":"scifi","title":"Sci-Fi & Fantasy","items":[${list(8..17)}]}]}"""
                    p.startsWith("/api/catalog/details") -> """{"description":"A small crew, one impossible job, and a city that never quite sleeps.","castNames":["Ada Voss","Idris Kane","Mei Tanaka","Sol Reyes"],"directorNames":["Lena Brandt"],"runtime":118,"recommendations":[${list(5..13) { title(it, mine = false) }}],"collection":{"name":"The Orbit Collection","index":2,"total":3,"prev":${title(3, show = false, mine = false)},"next":${title(7, show = false, mine = false)}}}"""
                    p.startsWith("/api/catalog/search") -> if (search) """{"results":[${list(2..9)}],"people":[{"id":1,"name":"Ada Voss","knownFor":"Glass Harbour"},{"id":2,"name":"Idris Kane","knownFor":"Northline"}]}""" else """{"results":[],"people":[]}"""
                    p.startsWith("/api/requests") -> """{"requests":[""" + (0 until 9).joinToString(",") { """{"tmdbId":${5 + it},"title":"${names[it + 5]}","year":${2015 + it},"status":"${listOf("approved", "pending", "available", "declined")[it % 4]}","poster":"/img/poster/${5 + it}"}""" } + "]}"
                    p.startsWith("/api/avatars") -> """{"categories":[],"avatars":[]}"""
                    p.startsWith("/api/profiles") -> """{"profiles":[{"id":"p1","name":"Capybara","color":3,"face":1,"kids":false,"avatar":""}]}"""
                    p.startsWith("/api/sync") -> """{"cursor":"1","changes":[],"more":false}"""
                    p.startsWith("/api/devices") -> """{"devices":[{"id":"a","name":"This TV","platform":"android","current":true},{"id":"b","name":"Jordan's MacBook Pro","platform":"mac"}]}"""
                    else -> "{}"
                }
                return MockResponse().setHeader("Content-Type", "application/json").setBody(body)
            }
        }
        server.start()
        Coil.setImageLoader(ImageLoader.Builder(app).components {
            add(Interceptor { chain ->
                val key = chain.request.data.toString()
                val wide = !key.contains("poster")
                val w = if (wide) 480 else 300; val h = if (wide) 270 else 450
                val bmp = Bitmap.createBitmap(w, h, Bitmap.Config.ARGB_8888)
                val hues = listOf(0xFF27496D, 0xFF5C3D8A, 0xFF8A3D5C, 0xFF1F6F6B, 0xFF8A5A2B, 0xFF3D5C8A, 0xFF6B2F4A, 0xFF2F6B45).map { it.toInt() }
                val k = Math.floorMod(key.hashCode(), hues.size)
                Canvas(bmp).drawRect(0f, 0f, w.toFloat(), h.toFloat(), Paint().apply { shader = LinearGradient(0f, 0f, w.toFloat(), h.toFloat(), hues[k], hues[(k + 3) % hues.size], Shader.TileMode.CLAMP) })
                SuccessResult(BitmapDrawable(app.resources, bmp), chain.request, DataSource.MEMORY) as ImageResult
            })
        }.build())
        app.session.update {
            it.copy(baseUrl = server.url("").toString().trimEnd('/'), token = "test", serverName = "Jordan's Mac", serverId = "srv", userName = "jordan", role = "owner",
                profileId = "p1", profileName = "Capybara", deviceId = "dev", gridColumns = 0, prefs = mapOf("reduceMotion" to "1"))
        }
    }
    fun stop() { try { server.shutdown() } catch (e: Exception) { }; TvFocus.reset() }

    /** Shows a screen the way the app does on a TV (inside [TvHost]) and waits for it to load. */
    fun show(content: @Composable () -> Unit) {
        rule.mainClock.autoAdvance = false
        rule.setContent { NimbusTheme { TvHost { content() } } }
        settle(12)
    }
    /** Lets fake network answers arrive, effects run and animations move on. `steps` x 250 ms of app time. */
    fun settle(steps: Int = 3) = repeat(steps) {
        rule.mainClock.advanceTimeBy(250)
        Thread.sleep(40)
        shadowOf(Looper.getMainLooper()).idle()
    }

    private fun focusedNodes(): List<SemanticsNode> = rule.onAllNodes(isFocused()).fetchSemanticsNodes()
    private fun describe(n: SemanticsNode): String {
        val c = n.config
        return c.getOrNull(SemanticsProperties.TestTag)
            ?: c.getOrNull(SemanticsProperties.Text)?.joinToString(" ") { it.text }?.takeIf { it.isNotBlank() }
            ?: c.getOrNull(SemanticsProperties.ContentDescription)?.joinToString(" ")?.takeIf { it.isNotBlank() }
            ?: "(unnamed)"
    }
    /** What has focus: its test tag, else its text, else its description. "(nothing)" means the remote would do nothing. */
    fun focused(): String = focusedNodes().lastOrNull()?.let(::describe) ?: "(nothing)"
    /** Where the focused element is on screen, in px (for overscan checks). */
    fun focusedBounds() = focusedNodes().last().boundsInRoot

    /** True when this text (or part of it) is on screen. */
    fun sees(text: String): Boolean = rule.onAllNodes(androidx.compose.ui.test.hasText(text, substring = true)).fetchSemanticsNodes().isNotEmpty()

    /** Every place focus stopped with part of it in the overscan margin (48dp at the sides, 27dp top and bottom; a card that grows when focused may reach 10dp into it). */
    val unsafe = ArrayList<String>()
    /** Every key press after which nothing had focus. */
    val lost = ArrayList<String>()
    private fun check(after: String) {
        val n = focusedNodes().lastOrNull()
        if (n == null) { lost += after; return }
        var top: SemanticsNode = n; while (true) { top = top.parent ?: break }
        if (top.size.width != 1920 || top.size.height != 1080) return      // a dialog: its own smaller window, centred by the system
        val b = n.boundsInRoot
        if (b.top >= 1080f) return      // a sheet still sliding up from below the screen
        // the side menu sits close to the left edge on purpose (Fire TV and modern TVs don't crop; Fire TV has its own screen
        // size setting): its icons only need to be fully on screen
        val left = if (describe(n).startsWith("rail:")) 16f else 76f
        if (b.left < left || b.right > 1920f - 76f || b.top < 34f || b.bottom > 1080f - 34f) unsafe += "${describe(n)} after $after at $b"
    }

    /** Presses a remote key on whatever has focus. */
    fun press(key: Key, times: Int = 1): String {
        repeat(times) {
            val target = if (focusedNodes().isEmpty()) rule.onRoot() else rule.onAllNodes(isFocused()).onLast()
            target.performKeyInput { pressKey(key) }
            settle(2)
            check(key.toString())
        }
        return focused()
    }
    /** Types on the TV's keyboard into the text box with this test tag. */
    fun type(tag: String, text: String) { rule.onNodeWithTag(tag).performTextInput(text); settle(6) }
    fun up(times: Int = 1) = press(Key.DirectionUp, times)
    fun down(times: Int = 1) = press(Key.DirectionDown, times)
    fun left(times: Int = 1) = press(Key.DirectionLeft, times)
    fun right(times: Int = 1) = press(Key.DirectionRight, times)
    fun ok() = press(Key.DirectionCenter)
    /** The remote's Back button (goes through the same back handlers as on a real device). */
    fun back(): String { rule.runOnUiThread { rule.activityBack() }; settle(3); check("Back"); return focused() }
}

private fun ComposeContentTestRule.activityBack() {
    val r = this as androidx.compose.ui.test.junit4.AndroidComposeTestRule<*, *>
    (r.activity as androidx.activity.ComponentActivity).onBackPressedDispatcher.onBackPressed()
}
