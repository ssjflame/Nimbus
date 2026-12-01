package app.nimbus.android.shots

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.material3.windowsizeclass.ExperimentalMaterial3WindowSizeClassApi
import androidx.compose.material3.windowsizeclass.WindowSizeClass
import androidx.compose.material3.windowsizeclass.WindowWidthSizeClass
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.test.isRoot
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onLast
import androidx.compose.ui.unit.DpSize
import androidx.compose.ui.unit.dp
import androidx.test.ext.junit.runners.AndroidJUnit4
import app.nimbus.android.tv.TV
import app.nimbus.android.tv.TvFixture
import app.nimbus.android.ui.main.DetailScreen
import app.nimbus.android.ui.main.MainShell
import app.nimbus.android.ui.main.PinDialog
import app.nimbus.android.ui.main.Tab
import app.nimbus.android.ui.main.layoutFor
import app.nimbus.android.ui.onboarding.Onboarding
import app.nimbus.android.ui.onboarding.WelcomeScreen
import app.nimbus.android.ui.onboarding.WhoIsWatching
import app.nimbus.android.ui.player.PlayerOverlay
import com.github.takahirom.roborazzi.captureRoboImage
import org.junit.After
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode

/**
 * The TV screens as a 1080p set shows them, each after a few presses on the remote so the focus ring is in the picture.
 * Fake titles, generated artwork. PNGs land in build/outputs/roborazzi/tv_*.png.
 */
@RunWith(AndroidJUnit4::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(sdk = [34], qualifiers = TV)
@OptIn(ExperimentalMaterial3WindowSizeClassApi::class)
class TvScreenshotTest {
    @get:Rule(order = 0) val noTouch = app.nimbus.android.tv.NoTouch()
    @get:Rule(order = 1) val rule = createComposeRule()
    private val tv by lazy { TvFixture(rule) }
    @Before fun setUp() = tv.start()
    @After fun tearDown() = tv.stop()

    private val size = WindowSizeClass.calculateFromSize(DpSize(960.dp, 540.dp))
    private val layout get() = layoutFor(WindowWidthSizeClass.Expanded, 0, true, true)
    private fun snap(name: String) = rule.onAllNodes(isRoot()).onLast().captureRoboImage("build/outputs/roborazzi/$name.png")
    @Composable private fun FakeVideo(content: @Composable () -> Unit) =
        Box(Modifier.fillMaxSize().background(Brush.linearGradient(listOf(Color(0xFF27496D), Color(0xFF8A3D5C))))) { content() }
    private fun paused() = tv.playerState().apply { playing = false }      // paused, so the controls stay up for the picture

    @Test fun tv_01_home() { tv.show { MainShell(size) }; snap("tv_01_home") }
    @Test fun tv_02_home_row() { tv.show { MainShell(size) }; tv.down(3); tv.right(2); snap("tv_02_home_row") }
    @Test fun tv_03_home_rail() { tv.show { MainShell(size) }; tv.left(); tv.down(); snap("tv_03_home_rail") }
    @Test fun tv_04_view_more() { tv.show { MainShell(size) }; tv.down(3); tv.up(); tv.right(12); tv.ok(); tv.right(); snap("tv_04_view_more") }
    @Test fun tv_05_film() { tv.show { DetailScreen(tv.titles(1..1, true)[0], tv.data(), layout) { } }; snap("tv_05_film") }
    @Test fun tv_06_film_more_like_this() { tv.show { DetailScreen(tv.titles(1..1, true)[0], tv.data(), layout) { } }; tv.down(4); tv.right(); snap("tv_06_film_more_like_this") }
    @Test fun tv_07_show_episodes() { tv.show { DetailScreen(tv.titles(0..0, true)[0], tv.data(), layout) { } }; tv.down(4); snap("tv_07_show_episodes") }
    @Test fun tv_08_request() { tv.show { DetailScreen(tv.titles(15..15, false)[0], tv.data(), layout) { } }; snap("tv_08_request") }
    @Test fun tv_09_player() { val ui = paused(); tv.show { FakeVideo { PlayerOverlay(ui, TvFixture.Actions()) } }; snap("tv_09_player") }
    @Test fun tv_10_player_seek() { val ui = paused(); tv.show { FakeVideo { PlayerOverlay(ui, TvFixture.Actions()) } }; tv.up(); snap("tv_10_player_seek") }
    @Test fun tv_10b_player_bar() { val ui = paused(); tv.show { FakeVideo { PlayerOverlay(ui, TvFixture.Actions()) } }; tv.right(6); snap("tv_10b_player_bar") }
    @Test fun tv_11_player_subtitles() { val ui = paused(); tv.show { FakeVideo { PlayerOverlay(ui, TvFixture.Actions()) } }; ui.sheet = "subs"; tv.settle(4); tv.down(); snap("tv_11_player_subtitles") }
    @Test fun tv_12_player_episodes() { val ui = paused(); tv.show { FakeVideo { PlayerOverlay(ui, TvFixture.Actions()) } }; ui.sheet = "eps"; tv.settle(4); snap("tv_12_player_episodes") }
    @Test fun tv_13_player_skip_intro() { val ui = tv.playerState().apply { skipLabel = "Skip intro"; shown = false }; tv.show { FakeVideo { PlayerOverlay(ui, TvFixture.Actions()) } }; snap("tv_13_player_skip_intro") }
    @Test fun tv_14_search() { tv.show { MainShell(size, Tab.Search) }; tv.right(); tv.type("search", "har"); tv.down(2); tv.right(); snap("tv_14_search") }
    @Test fun tv_15_you() { tv.show { MainShell(size, Tab.Settings) }; tv.right(); tv.down(2); snap("tv_15_you") }
    @Test fun tv_16_appearance() { tv.show { MainShell(size, Tab.Settings) }; tv.right(); tv.down(2); tv.ok(); tv.right(); snap("tv_16_appearance") }
    @Test fun tv_17_welcome() { tv.show { WelcomeScreen { } }; snap("tv_17_welcome") }
    @Test fun tv_18_connect() { tv.show { Onboarding(null, startAt = 1) { } }; tv.ok(); tv.right(); tv.ok(); tv.right(); tv.ok(); snap("tv_18_connect") }
    @Test fun tv_19_sign_in() { tv.show { Onboarding(null, startAt = 2) { } }; snap("tv_19_sign_in") }
    @Test fun tv_20_profiles() { tv.show { WhoIsWatching(tv.profiles, null, { null }, { }, { }, { }) }; tv.right(); snap("tv_20_profiles") }
    @Test fun tv_21_pin() { tv.show { PinDialog("Enter the PIN", "This device is locked to a profile with a PIN. Enter it to switch to Mara.", null, false, { }, { }) }; tv.ok(); tv.right(); tv.ok(); snap("tv_21_pin") }
    @Test fun tv_22_setup_on_this_device() { tv.show { Onboarding(null, startAt = 3) { } }; snap("tv_22_setup_on_this_device") }
}
