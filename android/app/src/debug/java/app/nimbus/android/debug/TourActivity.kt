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
import androidx.compose.foundation.layout.statusBarsPadding
import app.nimbus.android.ui.main.MoreGrid
import app.nimbus.android.ui.main.PagedRow
import app.nimbus.android.data.Row as MediaRowT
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
import app.nimbus.android.data.VideoVersion
import app.nimbus.android.data.Title
import app.nimbus.android.data.obj
import androidx.compose.foundation.layout.systemBarsPadding
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import app.nimbus.android.prowlarr.AiredEpisode
import app.nimbus.android.prowlarr.ProwlarrActions
import app.nimbus.android.prowlarr.ProwlarrContent
import app.nimbus.android.prowlarr.ProwlarrUi
import app.nimbus.android.prowlarr.Release
import app.nimbus.android.prowlarr.SaveTarget
import app.nimbus.android.prowlarr.SaveTargets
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
            it.copy(baseUrl = "http://127.0.0.1:${server.listeningPort}", token = "tour", serverName = "Jordan's Mac", serverId = "tour", userName = "jordan", role = "owner",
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
        sourceHeight = 2160; playingHeight = 2160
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

    private fun prowlarr() = ProwlarrUi(titles(1..1, show = false)[0], false).apply {
        results = listOf(
            Release("The.Long.Orbit.2025.2160p.WEB-DL.DV.HDR10+.DDP5.1.Atmos.H265-NMB", "Indexer One", "torrent", 21_400_000_000L, 412, 4, "2026-11-20", null, "magnet:?xt=urn:btih:abc123", null, null),
            Release("The Long Orbit 2025 1080p BluRay REMUX AVC DTS-HD MA 5.1-FRAME", "Indexer Two", "torrent", 31_000_000_000L, 188, 4, "2026-11-21", null, null, "g1", null),
            Release("The.Long.Orbit.2025.1080p.WEB-DL.DDP5.1.H.264-NMB", "Indexer One", "torrent", 6_200_000_000L, 951, 4, "2026-11-22", null, "magnet:?xt=urn:btih:abc124", null, null),
            Release("The Long Orbit (2025) 720p WEBRip x265 AAC", "Indexer Three", "torrent", 1_400_000_000L, 77, 4, "2026-11-23", null, "magnet:?xt=urn:btih:abc125", null, null),
        )
        targets = SaveTargets(listOf(SaveTarget("local", "Jordan's MacBook Pro", true, 182_000_000_000L), SaveTarget("d2", "Living-room NAS", false, 3_400_000_000_000L)), "local")
    }
    private val noFind = object : ProwlarrActions {
        override fun close() { finish() }
        override fun search() {} ; override fun loadEpisodes() {} ; override fun searchEpisode(e: AiredEpisode) {} ; override fun loadComplete() {}
        override fun pick(r: Release) {} ; override fun send(target: SaveTarget, r: Release, anyway: Boolean) {} ; override fun connectVpnAndSend(target: SaveTarget, r: Release) {}
        override fun openOnPhone(r: Release) {} ; override fun openVpnSettings() {} ; override fun request() {}
    }
    /** In the same full-screen dialog window the real screen uses, so the bars and insets behave as they do for real. */
    @Composable
    private fun Find(ui: ProwlarrUi) = Dialog(onDismissRequest = { finish() }, properties = DialogProperties(usePlatformDefaultWidth = false)) {
        ProwlarrContent(ui, noFind, Modifier.systemBarsPadding())
    }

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
            "more" -> Box(Modifier.statusBarsPadding()) { MoreGrid(remember { PagedRow(MediaRowT("gems", "Hidden Gems", titles(10..19), false)) }, layout) { } }
            "recommended" -> MainShell(size, Tab.Recommended)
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
            "player_audio" -> FakeVideo { PlayerOverlay(playerState().apply { sheet = "audio" }, noActions) }
            "player_quality" -> FakeVideo { PlayerOverlay(playerState().apply {
                qualityId = "auto"; playingHeight = 720; currentPath = "a.mkv"; sheet = "more"
                versions = listOf(VideoVersion("4K · This Mac", "a.mkv", true), VideoVersion("1080p · Living-room NAS", "b.mkv", true))
            }, noActions) }
            "player_converting" -> FakeVideo { PlayerOverlay(playerState().apply { qualityId = "1080p"; converting = true }, noActions) }
            "find" -> Find(prowlarr())
            "find_save" -> Find(prowlarr().apply { picking = results?.get(0); phoneVpn = false })
            "find_save_many" -> Find(prowlarr().apply {
                picking = results?.get(0)
                targets = SaveTargets(targets!!.targets + (1..6).map { SaveTarget("x$it", "Office PC $it", false, 90_000_000_000L * it) }, "local")
            })
            "find_filters" -> Find(prowlarr().apply { moreFilters = true })
            else -> MainShell(size)
        }
    }
}
