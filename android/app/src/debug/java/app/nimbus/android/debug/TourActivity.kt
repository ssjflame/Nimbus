package app.nimbus.android.debug

import android.content.Intent
import android.content.pm.ActivityInfo
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.material3.windowsizeclass.ExperimentalMaterial3WindowSizeClassApi
import androidx.compose.material3.windowsizeclass.WindowSizeClass
import androidx.compose.material3.windowsizeclass.calculateWindowSizeClass
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import app.nimbus.android.NimbusApp
import app.nimbus.android.data.Episode
import app.nimbus.android.data.Profile
import app.nimbus.android.data.QualityOption
import app.nimbus.android.data.Title
import app.nimbus.android.data.obj
import app.nimbus.android.ui.main.BrowseData
import app.nimbus.android.ui.main.DetailScreen
import app.nimbus.android.ui.main.MainShell
import app.nimbus.android.ui.main.ProfileEditPreview
import app.nimbus.android.ui.main.Tab
import app.nimbus.android.ui.main.layoutFor
import app.nimbus.android.ui.onboarding.Onboarding
import app.nimbus.android.ui.onboarding.WhoIsWatching
import app.nimbus.android.ui.player.PlayerActions
import app.nimbus.android.ui.player.PlayerOverlay
import app.nimbus.android.ui.player.PlayerUiState
import app.nimbus.android.ui.player.TrackOption
import app.nimbus.android.ui.theme.NimbusTheme
import kotlinx.serialization.json.Json

/**
 * Debug builds only. One screen per launch, chosen with `-es screen <name>`, drawn with invented data from [FakeServer].
 * It lives in the `:tour` process, whose session is never saved, so the real sign-in on this device is untouched.
 */
class TourActivity : ComponentActivity() {
    private var screen by mutableStateOf("home")

    @OptIn(ExperimentalMaterial3WindowSizeClassApi::class)
    override fun onCreate(savedInstanceState: Bundle?) {
        enableEdgeToEdge()
        super.onCreate(savedInstanceState)
        val app = application as NimbusApp
        if (!app.isTour) { finish(); return }
        val server = FakeServer.ensure()
        app.session.update {
            it.copy(baseUrl = "http://127.0.0.1:${server.listeningPort}", token = "tour", serverName = "Albert's Mac", serverId = "tour", userName = "albert", role = "owner",
                profileId = "p1", profileName = "Capybara", deviceId = "tour-device")
        }
        show(intent)
        setContent {
            NimbusTheme {
                val size = calculateWindowSizeClass(this)
                key(screen) { Screen(screen, size) }
            }
        }
    }

    override fun onNewIntent(intent: Intent) { super.onNewIntent(intent); setIntent(intent); show(intent) }

    private fun show(intent: Intent?) {
        screen = intent?.getStringExtra("screen") ?: "home"
        requestedOrientation = if (screen.startsWith("player")) ActivityInfo.SCREEN_ORIENTATION_SENSOR_LANDSCAPE else ActivityInfo.SCREEN_ORIENTATION_UNSPECIFIED
    }

    private fun titles(r: IntRange, show: Boolean? = null, mine: Boolean = true): List<Title> = r.mapNotNull { i ->
        Json.parseToJsonElement(if (show == null) FakeServer.title(i, mine = mine) else FakeServer.title(i, show = show, mine = mine)).obj()?.let(Title::from)
    }

    private val profiles = listOf("Capybara", "Mara", "Dad", "Ioana", "Guest", "Tudor", "Nan", "Kids", "Sam", "Bea").mapIndexed { i, n -> Profile("p$i", n, i, i, n == "Kids") }

    private fun playerState() = PlayerUiState().apply {
        title = "Glass Harbour"; subtitle = "S1 E3  Chapter 3"; position = 754.0; duration = 2710.0; playing = true; hasNext = true; skipLabel = "Skip intro"
        audio = listOf(TrackOption("0:0", "English · 5.1", true), TrackOption("1:0", "Japanese · Stereo", false))
        subtitles = listOf(TrackOption("2:0", "English", true), TrackOption("3:0", "English · SDH", false), TrackOption("4:0", "Romanian", false))
        qualities = listOf(QualityOption("original", "Original", "", true), QualityOption("1080p", "1080p", "6.2 Mbit/s", false), QualityOption("720p", "720p", "3.1 Mbit/s", false),
            QualityOption("480p", "480p", "1.3 Mbit/s", false), QualityOption("saver", "Data saver", "1.4 Mbit/s", false))
    }

    private val noActions = object : PlayerActions {
        override fun back() { finish() }
        override fun toggle() {}
        override fun seekBy(seconds: Int) {}
        override fun seekTo(seconds: Double) {}
        override fun skip() {}
        override fun next() {}
        override fun pickAudio(id: String) {}
        override fun pickSubtitle(id: String?) {}
        override fun setSubSize(v: String) {}
        override fun setSubPos(v: String) {}
        override fun setSpeed(v: Float) {}
        override fun setFill(v: Boolean) {}
        override fun setQuality(id: String) {}
        override fun brightness(delta: Float) = 0.5f
        override fun volume(delta: Float) = 0.5f
        override fun playEpisode(path: String) {}
        override fun downloadEpisode(e: Episode) {}
    }

    @Composable
    private fun FakeVideo(content: @Composable () -> Unit) =
        Box(Modifier.fillMaxSize().background(Brush.linearGradient(listOf(Color(0xFF27496D), Color(0xFF8A3D5C))))) { content() }

    @OptIn(ExperimentalMaterial3WindowSizeClassApi::class)
    @Composable
    private fun Screen(name: String, size: WindowSizeClass) {
        val layout = layoutFor(size.widthSizeClass, 0, true, false)
        val data = remember { BrowseData().apply { library = titles(0..11); rows = emptyList() } }
        when (name) {
            "welcome" -> Onboarding(null, startAt = 0) { }
            "connect" -> Onboarding(null, startAt = 1) { }
            "signin" -> Onboarding(null, startAt = 2) { }
            "setup" -> Onboarding(null, startAt = 3) { }
            "profiles" -> WhoIsWatching(profiles, null, { null }, { }, { }, { })
            "editprofile" -> ProfileEditPreview()
            "search" -> MainShell(size, Tab.Search)
            "lists" -> MainShell(size, Tab.Lists)
            "downloads" -> MainShell(size, Tab.Downloads)
            "you" -> MainShell(size, Tab.Settings)
            "film" -> DetailScreen(titles(1..1, show = false)[0], data, layout) { finish() }
            "show" -> DetailScreen(titles(0..0, show = true)[0], data, layout) { finish() }
            "request" -> DetailScreen(titles(15..15, show = false, mine = false)[0], data, layout) { finish() }
            "player" -> FakeVideo { PlayerOverlay(playerState(), noActions) }
            "player_eps" -> FakeVideo { PlayerOverlay(playerState().apply { episodes = titles(0..0, show = true)[0].episodes; currentPath = episodes[2].videoPath ?: ""; sheet = "eps" }, noActions) }
            "player_subs" -> FakeVideo { PlayerOverlay(playerState().apply { sheet = "subs" }, noActions) }
            "player_quality" -> FakeVideo { PlayerOverlay(playerState().apply { qualityId = "720p"; sheet = "more" }, noActions) }
            else -> MainShell(size)
        }
    }
}
