package app.nimbus.android.shots

import app.nimbus.android.ui.storage.StoragePage
import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.LinearGradient
import android.graphics.Paint
import android.graphics.Shader
import android.graphics.drawable.BitmapDrawable
import android.os.Looper
import androidx.compose.material3.windowsizeclass.ExperimentalMaterial3WindowSizeClassApi
import androidx.compose.material3.windowsizeclass.WindowSizeClass
import androidx.compose.runtime.Composable
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onRoot
import androidx.compose.ui.unit.DpSize
import androidx.compose.ui.unit.dp
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.background
import androidx.test.core.app.ApplicationProvider
import androidx.test.ext.junit.runners.AndroidJUnit4
import app.nimbus.android.NimbusApp
import app.nimbus.android.data.Episode
import app.nimbus.android.data.Profile
import app.nimbus.android.data.Title
import app.nimbus.android.data.obj
import app.nimbus.android.ui.main.BrowseData
import app.nimbus.android.ui.main.DetailScreen
import app.nimbus.android.ui.main.FilterSheetBody
import app.nimbus.android.ui.main.AudioLanguagePage
import app.nimbus.android.data.BrowseFilter
import app.nimbus.android.ui.main.ListsScreen
import app.nimbus.android.ui.main.MainShell
import app.nimbus.android.ui.main.NimbusBottomBar
import app.nimbus.android.ui.main.SettingsScreen
import app.nimbus.android.ui.main.Tab
import app.nimbus.android.ui.main.layoutFor
import app.nimbus.android.ui.onboarding.WelcomeScreen
import app.nimbus.android.ui.onboarding.WhoIsWatching
import app.nimbus.android.ui.theme.NimbusTheme
import app.nimbus.android.ui.player.PlayerActions
import app.nimbus.android.ui.player.PlayerOverlay
import app.nimbus.android.ui.player.PlayerUiState
import app.nimbus.android.data.QualityOption
import app.nimbus.android.data.VideoVersion
import app.nimbus.android.ui.main.NumberPad
import app.nimbus.android.ui.main.ProfileEditPreview
import app.nimbus.android.ui.onboarding.SetupLocal
import app.nimbus.android.ui.onboarding.Onboarding
import app.nimbus.android.ui.player.TrackOption
import coil.Coil
import coil.ImageLoader
import coil.decode.DataSource
import coil.intercept.Interceptor
import coil.request.ImageResult
import coil.request.SuccessResult
import com.github.takahirom.roborazzi.captureRoboImage
import kotlinx.serialization.json.Json
import okhttp3.mockwebserver.Dispatcher
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okhttp3.mockwebserver.RecordedRequest
import org.junit.After
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode

/**
 * Renders the real screens on the JVM and writes PNGs to build/outputs/roborazzi (CI uploads them).
 * TV screens are rendered by TvScreenshotTest (with the remote's focus showing).
 * A fake server answers the API with invented titles; artwork is generated gradients (no real posters).
 */
@RunWith(AndroidJUnit4::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(sdk = [34])
@OptIn(ExperimentalMaterial3WindowSizeClassApi::class)
class ScreenshotTest {
    @get:Rule val rule = createComposeRule()
    private val server = MockWebServer()
    private val app get() = ApplicationProvider.getApplicationContext<NimbusApp>()

    private val names = listOf("Glass Harbour", "The Long Orbit", "Paper Lanterns", "Northline", "Saltwater", "Quiet Engines", "Hollow Crown Road", "Ember & Ash",
        "Blue Hour", "Static Bloom", "Marrow", "The Last Ferry", "Kite Season", "Low Tide Club", "Verdigris", "Night Bus 43", "Foxglove", "Parallel Lines")

    private fun title(i: Int, show: Boolean = i % 3 == 0, mine: Boolean = i % 2 == 0): String {
        val id = if (mine) (if (show) "shows/${names[i]}" else "movies/${names[i]}") else "tmdb:${if (show) "show" else "movie"}:${100 + i}"
        val eps = if (show && mine) (1..6).joinToString(",") { e -> """{"id":"$id/S01E0$e.mkv","season":1,"episode":$e,"title":"Chapter $e","description":"Things get complicated when an old friend turns up with a plan.","runtime":${40 + e},"videoPath":"$id/S01E0$e.mkv","thumb":"/img/still/$i-$e"}""" } else ""
        return """{"id":"$id","type":"${if (show) "show" else "movie"}","tmdbId":${100 + i},"title":"${names[i]}","year":${2012 + i % 13},"description":"A small crew, one impossible job, and a city that never quite sleeps. Nothing goes to plan.","genres":["Drama","Thriller"],"poster":"/img/poster/$i","backdrop":"/img/backdrop/$i","rating":${6.1 + i % 4 * 0.7},"ageRating":"${listOf("12", "15", "PG", "18")[i % 4]}","available":$mine,"runtime":${95 + i},"released":true${if (!show && mine) ""","videoPath":"$id/film.mkv"""" else ""},"episodes":[$eps]}"""
    }
    private fun list(r: IntProgression, f: (Int) -> String = { title(it) }) = r.joinToString(",") { f(it % names.size) }

    @Before fun setUp() {
        server.dispatcher = object : Dispatcher() {
            override fun dispatch(request: RecordedRequest): MockResponse {
                val p = request.path ?: ""
                val body = when {
                    p.startsWith("/api/library") -> """{"titles":[${list(0..11) { title(it, mine = true) }}]}"""
                    p.startsWith("/api/catalog/rows") -> """{"rows":[{"key":"trending","title":"Trending Now","items":[${list(1..10)}]},{"key":"top10","title":"Top 10 Films Today","top10":true,"items":[${list(4..13)}]},{"key":"acclaimed","title":"Critically Acclaimed","items":[${list(6..15)}]},{"key":"scifi","title":"Sci-Fi & Fantasy","items":[${list(8..17)}]}]}"""
                    p.startsWith("/api/catalog/details") -> """{"description":"A small crew, one impossible job, and a city that never quite sleeps.","castNames":["Ada Voss","Idris Kane","Mei Tanaka","Sol Reyes"],"runtime":118,"recommendations":[${list(5..13) { title(it, mine = false) }}],"collection":{"name":"The Orbit Collection","index":2,"total":3,"prev":${title(3, show = false, mine = false)},"next":${title(7, show = false, mine = false)}}}"""
                    p.startsWith("/api/recs") -> when {
                        p.contains("exclude=") -> """{"items":[]}"""
                        p.contains("row=for-you") -> """{"row":"for-you","items":[${list(1..11 step 2) { title(it, mine = false).replaceFirst("{", """{"recommended":true,"reason":"Because you liked Glass Harbour",""") }},${list(13..17) { title(it, mine = false) }}]}"""
                        p.contains("row=trending") -> """{"row":"trending","items":[${list(0..10 step 2) { title(it, mine = false) }}]}"""
                        else -> """{"items":[]}"""
                    }
                    p.startsWith("/api/requests") -> """{"requests":[{"tmdbId":5,"title":"Quiet Engines","year":2021,"status":"approved","poster":"/img/poster/5"},{"tmdbId":9,"title":"Static Bloom","year":2024,"status":"pending","poster":"/img/poster/9"}]}"""
                    p.startsWith("/api/avatars") -> """{"categories":[{"id":"warm","name":"Warm"},{"id":"cool","name":"Cool"},{"id":"pink","name":"Pink & purple"},{"id":"green","name":"Green"}],"avatars":[""" +
                        (0 until 40).joinToString(",") { i -> """{"id":"c${i % 8}-f${i / 8}","cat":"${listOf("warm", "cool", "pink", "green")[i % 4]}","url":"/avatars/c${i % 8}-f${i / 8}.svg","color":${i % 8},"face":${i / 8}}""" } + "]}"
                    p.startsWith("/api/profiles") -> """{"profiles":[{"id":"p1","name":"Capybara","color":3,"face":1,"kids":false,"avatar":""}]}"""
                    p.startsWith("/api/sync") -> """{"cursor":"1","changes":[],"more":false}"""
                    p.startsWith("/api/devices") -> """{"devices":[{"id":"a","name":"This phone","platform":"android","current":true},{"id":"b","name":"Jordan's MacBook Pro","platform":"mac"}]}"""
                    p.startsWith("/api/storage/space") -> """{"free":1240000000000,"total":2000000000000}"""
                    p.startsWith("/api/storage") -> STORAGE_JSON
                    else -> "{}"
                }
                return MockResponse().setHeader("Content-Type", "application/json").setBody(body)
            }
        }
        server.start()
        // artwork: a gradient per url, so tiles look like posters without shipping or fetching any real images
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
                profileId = "p1", profileName = "Capybara", deviceId = "dev", prefs = mapOf("reduceMotion" to "1"))
        }
    }

    @After fun tearDown() { try { server.shutdown() } catch (e: Exception) { } }

    private fun shot(name: String, content: @Composable () -> Unit) {
        rule.mainClock.autoAdvance = false
        rule.setContent { NimbusTheme { content() } }
        repeat(12) {      // let fake network answers arrive and animations settle (stops short of 3.5 s, when the player hides its controls)
            rule.mainClock.advanceTimeBy(250)
            Thread.sleep(60)
            shadowOf(Looper.getMainLooper()).idle()
        }
        rule.onRoot().captureRoboImage("build/outputs/roborazzi/$name.png")
    }

    private fun titles(r: IntRange, mine: Boolean? = null): List<Title> = r.mapNotNull { i ->
        Json.parseToJsonElement(if (mine == null) title(i % names.size) else title(i % names.size, mine = mine)).obj()?.let(Title::from)
    }
    private fun data() = BrowseData().apply { library = titles(0..11, true); rows = emptyList() }
    private val phone = layoutFor(androidx.compose.material3.windowsizeclass.WindowWidthSizeClass.Compact, 0, true, false)
    private val profiles = listOf("Capybara", "Mara", "Dad", "Ioana", "Guest", "Tudor", "Nan", "Kids", "Sam", "Bea").mapIndexed { i, n -> Profile("p$i", n, i, i, n == "Kids") }

    @Test @Config(qualifiers = "w412dp-h915dp-420dpi") fun phone_01_welcome() = shot("phone_01_welcome") { WelcomeScreen { } }
    @Test @Config(qualifiers = "w412dp-h915dp-420dpi") fun phone_02_profiles() = shot("phone_02_profiles") { WhoIsWatching(profiles, null, { null }, { }, { }, { }) }
    @Test @Config(qualifiers = "w412dp-h915dp-420dpi") fun phone_03_home() = shot("phone_03_home") { MainShell(WindowSizeClass.calculateFromSize(DpSize(412.dp, 915.dp))) }
    @Test @Config(qualifiers = "w412dp-h915dp-420dpi") fun phone_04_film() = shot("phone_04_film") { DetailScreen(titles(1..1, true)[0], data(), phone) { } }
    @Test @Config(qualifiers = "w412dp-h915dp-420dpi") fun phone_05_show() = shot("phone_05_show") { DetailScreen(titles(0..0, true)[0], data(), phone) { } }
    @Test @Config(qualifiers = "w412dp-h915dp-420dpi") fun phone_06_request() = shot("phone_06_request") { DetailScreen(titles(15..15, false)[0], data(), phone) { } }
    @Test @Config(qualifiers = "w412dp-h915dp-420dpi") fun phone_07_you() = shot("phone_07_you") { SettingsScreen(data(), phone) { } }
    @Test @Config(qualifiers = "w412dp-h240dp-420dpi") fun phone_08_bars() = shot("phone_08_bottom_bars") {
        androidx.compose.foundation.layout.Column(horizontalAlignment = androidx.compose.ui.Alignment.CenterHorizontally) {
            NimbusBottomBar(Tab.Home) { }
            androidx.compose.foundation.layout.Spacer(androidx.compose.ui.Modifier.height(24.dp))
            NimbusBottomBar(Tab.Recommended) { }
        }
    }
    @Test @Config(qualifiers = "w412dp-h915dp-420dpi") fun phone_09_recommended() = shot("phone_09_recommended") { MainShell(WindowSizeClass.calculateFromSize(DpSize(412.dp, 915.dp)), Tab.Recommended) }
    @Test @Config(qualifiers = "w344dp-h882dp-420dpi") fun outer_recommended() = shot("stress_05_outer_recommended") { MainShell(WindowSizeClass.calculateFromSize(DpSize(344.dp, 882.dp)), Tab.Recommended) }
    private val playerState get() = PlayerUiState().apply {
        title = "Glass Harbour"; subtitle = "S1 E3  Chapter 3"; position = 754.0; duration = 2710.0; playing = true; hasNext = true; skipLabel = "Skip intro"
        audio = listOf(TrackOption("0:0", "English · 5.1", true), TrackOption("1:0", "Japanese · Stereo", false))
        subtitles = listOf(TrackOption("2:0", "English", true), TrackOption("3:0", "English · SDH", false), TrackOption("4:0", "Romanian", false))
    }
    private val noActions = object : PlayerActions {
        override fun back() {} ; override fun toggle() {} ; override fun seekBy(seconds: Int) {} ; override fun seekTo(seconds: Double) {} ; override fun skip() {} ; override fun next() {}
        override fun pickAudio(id: String) {} ; override fun pickSubtitle(id: String?) {} ; override fun setSubSize(v: String) {} ; override fun setSubPos(v: String) {}
        override fun setSpeed(v: Float) {} ; override fun setFill(v: Boolean) {} ; override fun setQuality(id: String) {}
        override fun brightness(delta: Float) = 0.5f ; override fun volume(delta: Float) = 0.5f
        override fun playEpisode(path: String) {} ; override fun downloadEpisode(e: Episode) {}
    }
    @Composable private fun FakeVideo(content: @Composable () -> Unit) = androidx.compose.foundation.layout.Box(
        androidx.compose.ui.Modifier.fillMaxSize().background(androidx.compose.ui.graphics.Brush.linearGradient(listOf(androidx.compose.ui.graphics.Color(0xFF27496D), androidx.compose.ui.graphics.Color(0xFF8A3D5C)))),
    ) { content() }
    @Test @Config(qualifiers = "w915dp-h412dp-land-420dpi") fun phone_09_player() = shot("phone_09_player") { FakeVideo { PlayerOverlay(playerState, noActions) } }
    @Test @Config(qualifiers = "w915dp-h412dp-land-420dpi") fun phone_10_player_episodes() = shot("phone_10_player_episodes") {
        FakeVideo { PlayerOverlay(playerState.apply { episodes = titles(0..0, true)[0].episodes; currentPath = episodes[2].videoPath ?: ""; sheet = "eps" }, noActions) }
    }
    @Test @Config(qualifiers = "w915dp-h412dp-land-420dpi") fun phone_11_player_subtitles() = shot("phone_11_player_subtitles") { FakeVideo { PlayerOverlay(playerState.apply { sheet = "subs" }, noActions) } }
    @Test @Config(qualifiers = "w1280dp-h800dp-land-240dpi") fun tablet_02_film() = shot("tablet_02_film") {
        DetailScreen(titles(1..1, true)[0], data(), layoutFor(androidx.compose.material3.windowsizeclass.WindowWidthSizeClass.Expanded, 0, true, false)) { }
    }
    @Test @Config(qualifiers = "w840dp-h900dp-420dpi") fun fold_03_details() = shot("fold_03_details_unfolded") {
        DetailScreen(titles(0..0, true)[0], data(), layoutFor(androidx.compose.material3.windowsizeclass.WindowWidthSizeClass.Medium, 0, true, false)) { }
    }

    @Test @Config(qualifiers = "w840dp-h900dp-420dpi") fun fold_01_home() = shot("fold_01_home_unfolded") { MainShell(WindowSizeClass.calculateFromSize(DpSize(840.dp, 900.dp))) }
    @Test @Config(qualifiers = "w840dp-h900dp-420dpi") fun fold_02_profiles() = shot("fold_02_profiles_unfolded") { WhoIsWatching(profiles, null, { null }, { }, { }, { }) }
    @Test @Config(qualifiers = "w1280dp-h800dp-land-240dpi") fun tablet_01_home() = shot("tablet_01_home") { MainShell(WindowSizeClass.calculateFromSize(DpSize(1280.dp, 800.dp))) }

    // ---- onboarding at three widths (small phone, large phone, unfolded): buttons and code boxes must look composed on all of them
    @Test @Config(qualifiers = "w360dp-h800dp-420dpi") fun phone_12_connect_small() = shot("phone_12_connect_360") { Onboarding(null, startAt = 1) { } }
    @Test @Config(qualifiers = "w412dp-h915dp-420dpi") fun phone_13_connect() = shot("phone_13_connect") { Onboarding(null, startAt = 1) { } }
    @Test @Config(qualifiers = "w412dp-h915dp-420dpi") fun phone_14_sign_in() = shot("phone_14_sign_in") { Onboarding(null, startAt = 2) { } }
    @Test @Config(qualifiers = "w840dp-h900dp-420dpi") fun fold_04_connect() = shot("fold_04_connect_unfolded") { Onboarding(null, startAt = 1) { } }
    @Test @Config(qualifiers = "w412dp-h915dp-420dpi") fun phone_16_edit_profile() = shot("phone_16_edit_profile") { ProfileEditPreview() }
    @Test @Config(qualifiers = "w915dp-h412dp-land-420dpi") fun phone_17_player_quality() = shot("phone_17_player_quality") {
        FakeVideo { PlayerOverlay(playerState.apply {
            qualities = listOf(QualityOption("original", "Original", "", true), QualityOption("1080p", "1080p", "6.2 Mbit/s", false), QualityOption("720p", "720p", "3.1 Mbit/s", false), QualityOption("480p", "480p", "1.3 Mbit/s", false), QualityOption("saver", "Data saver", "1.4 Mbit/s", false))
            qualityId = "auto"; sourceHeight = 2160; playingHeight = 720; currentPath = "a.mkv"; sheet = "more"
            versions = listOf(VideoVersion("4K · This Mac", "a.mkv", true), VideoVersion("1080p · Living-room NAS", "b.mkv", true))
        }, noActions) }
    }
    @Test @Config(qualifiers = "w412dp-h915dp-420dpi") fun phone_19_lists() {
        val ts = titles(0..7, true)
        app.lists!!.let { l ->
            ts.take(3).forEach { l.add("mylist", it) }
            l.priorityOn = true
            val id = l.create("Marvel in order", "MCU, by release")!!
            l.update(id, prioList = true, showOnHome = true)
            ts.drop(2).take(4).forEach { l.add(id, it) }
            l.setPrio(id, ts[3].id, true)
            l.create("Watch with Sam")
        }
        shot("phone_19_lists") { ListsScreen(data(), phone) { } }
    }
    // ---- browse filters, versions on the title page, Watching settings (Android parity)
    @Test @Config(qualifiers = "w412dp-h915dp-420dpi") fun phone_20_filters() = shot("phone_20_filters") {
        androidx.compose.foundation.layout.Box(androidx.compose.ui.Modifier.fillMaxSize().background(androidx.compose.ui.graphics.Color.Black)) { FilterSheetBody(BrowseFilter(genres = listOf("Comedy"), exclude = listOf("Horror"), certs = listOf("12"), score = 7).toggleDecade("2010"), catalogue = true, onChange = { }, onDismiss = { }, modifier = androidx.compose.ui.Modifier.fillMaxSize()) }
    }
    @Test @Config(qualifiers = "w412dp-h915dp-420dpi") fun phone_21_film_versions() = shot("phone_21_film_versions") {
        val t = titles(1..1, true)[0].copy(versions = listOf(
            VideoVersion("4K · This Mac", "a.mkv", true, device = "This Mac", quality = "4K", size = 48_000_000_000L, here = true, selected = true),
            VideoVersion("1080p · Living-room NAS", "b.mkv", true, device = "Living-room NAS", quality = "1080p", size = 9_800_000_000L)))
        DetailScreen(t, data(), phone) { }
    }
    @Test @Config(qualifiers = "w412dp-h915dp-420dpi") fun phone_22_audio_language() = shot("phone_22_audio_language") { AudioLanguagePage { } }
    @Test @Config(qualifiers = "w412dp-h915dp-420dpi") fun phone_23_storage() = shot("phone_23_storage") { StoragePage(onBack = { }) }
    @Test @Config(qualifiers = "w344dp-h882dp-420dpi") fun stress_06_outer_filters() = shot("stress_06_outer_filters") {
        FilterSheetBody(BrowseFilter(), catalogue = true, onChange = { }, onDismiss = { }, modifier = androidx.compose.ui.Modifier.fillMaxSize())
    }
    @Test @Config(qualifiers = "w412dp-h915dp-420dpi") fun phone_18_setup_local() = shot("phone_18_setup_on_this_device") { Onboarding(null, startAt = 3) { } }

    // ---- stress: the folded phone's narrow outer screen, large system text, long real-world names
    @Composable private fun BigText(scale: Float, content: @Composable () -> Unit) {
        val d = androidx.compose.ui.platform.LocalDensity.current
        androidx.compose.runtime.CompositionLocalProvider(androidx.compose.ui.platform.LocalDensity provides androidx.compose.ui.unit.Density(d.density, scale)) { content() }
    }
    private fun longTitle(): Title {
        val raw = title(0, show = true, mine = true).replace("\"title\":\"Glass Harbour\"", "\"title\":\"The Extraordinary Adventures of Adèle Blanc-Sec and the Mummies of Paris\"")
        return Title.from(Json.parseToJsonElement(raw).obj()!!)!!
    }
    @Test @Config(qualifiers = "w344dp-h882dp-420dpi") fun stress_01_outer_you_big_text() {
        app.session.update { it.copy(serverName = "Jordan-Alex's MacBook Pro (Living room)", userName = "jordan.alexander.reed") }
        shot("stress_01_outer_you_big_text") { BigText(1.5f) { SettingsScreen(data(), phone) { } } }
    }
    @Test @Config(qualifiers = "w344dp-h882dp-420dpi") fun stress_02_outer_home_big_text() = shot("stress_02_outer_home_big_text") {
        BigText(1.3f) { MainShell(WindowSizeClass.calculateFromSize(DpSize(344.dp, 882.dp))) }
    }
    @Test @Config(qualifiers = "w344dp-h882dp-420dpi") fun stress_03_outer_long_title() = shot("stress_03_outer_long_title") {
        BigText(1.3f) { DetailScreen(longTitle(), data(), phone) { } }
    }
    @Test @Config(qualifiers = "w882dp-h344dp-land-420dpi") fun stress_04_outer_player_series() = shot("stress_04_outer_player_series") {
        FakeVideo { PlayerOverlay(playerState.apply {
            title = "The Extraordinary Adventures of Adèle Blanc-Sec"; episodes = titles(0..0, true)[0].episodes; currentPath = episodes[2].videoPath ?: ""
            qualities = listOf(QualityOption("1080p", "1080p", "6.2 Mbit/s", false), QualityOption("720p", "720p", "3.1 Mbit/s", false)); qualityId = "auto"; sourceHeight = 720; playingHeight = 720
        }, noActions) }
    }
    @Test @Config(qualifiers = "w915dp-h412dp-land-420dpi") fun stress_05_player_series_labels() = shot("stress_05_player_series_labels") {
        FakeVideo { PlayerOverlay(playerState.apply { episodes = titles(0..0, true)[0].episodes; currentPath = episodes[2].videoPath ?: "" }, noActions) }
    }

}

/** Storage as a computer server answers it: two places, one copy running, one finished (shapes: API_NOTES.md "Storage"). */
private const val STORAGE_JSON = """{"available":true,"engine":{"rclone":true,"bundled":true},"destinations":[
 {"id":"lib:a","kind":"library","provider":"local","name":"Films","target":"/Users/jordan/Films","detected":false,"saved":true,"subfolders":false,"libraryRoot":"a","canKeepInLibrary":true},
 {"id":"rc:gdrive","kind":"cloud","provider":"drive","name":"Google Drive","target":"gdrive:Nimbus","detected":false,"saved":true,"subfolders":true,"libraryRoot":null,"canKeepInLibrary":false},
 {"id":"dir:x","kind":"folder","provider":"external","name":"Seagate","target":"/Volumes/Seagate","detected":true,"saved":false,"subfolders":true,"libraryRoot":null,"canKeepInLibrary":false}],
 "jobs":{"running":{"id":"j1","title":"Glass Harbour","op":"move","dest":{"id":"rc:gdrive","name":"Google Drive"},"state":"running","files":1,"filesDone":0,"bytes":7530000000,"bytesDone":2900000000,"speed":21000000,"eta":220,"created":1,"keepInLibrary":true},
 "queue":[{"id":"j2","title":"Quiet Engines · Season 2","op":"copy","dest":{"id":"rc:gdrive","name":"Google Drive"},"state":"queued","files":8,"filesDone":0,"bytes":12100000000,"bytesDone":0,"speed":0,"eta":null,"created":2,"keepInLibrary":false}],
 "history":[{"id":"j0","title":"Static Bloom","op":"copy","dest":{"id":"dir:x","name":"Seagate"},"state":"done","files":1,"filesDone":1,"bytes":4200000000,"bytesDone":4200000000,"speed":0,"eta":null,"created":0,"finished":5,"keepInLibrary":false}],"paused":false},
 "settings":{"bwlimit":"10M"}}"""
