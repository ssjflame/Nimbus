// The TV layout: the left navigation rail, focus handling between rail and pages, and remote-key actions for the player.

@file:OptIn(ExperimentalFoundationApi::class, ExperimentalComposeUiApi::class)

package app.nimbus.android.ui.tv

import app.nimbus.android.ui.main.LiveState
import androidx.activity.compose.BackHandler
import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.focusGroup
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.interaction.collectIsFocusedAsState
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.ui.focus.onFocusChanged
import kotlinx.coroutines.launch
import androidx.compose.runtime.setValue
import androidx.compose.runtime.withFrameNanos
import androidx.compose.ui.Alignment
import androidx.compose.ui.ExperimentalComposeUiApi
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusProperties
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import app.nimbus.android.ui.Wordmark
import app.nimbus.android.ui.app
import app.nimbus.android.ui.main.KidsBubble
import app.nimbus.android.ui.main.Tab
import app.nimbus.android.ui.theme.Nimbus

/**
 * The TV layout of the main screens: an icon rail on the left, the current page beside it, and an opened title drawn over
 * the page. The page underneath stays alive (see [keepAlive]), so Back from a title lands on the same card, same scroll.
 */
@Composable
fun TvShell(tab: Tab, onTab: (Tab) -> Unit, detailKey: String?, onBack: () -> Unit, content: @Composable (Modifier) -> Unit, detail: @Composable () -> Unit) {
    val app = app()
    // a TV box that doesn't keep downloads has no use for the Downloads page
    val tabs = Tab.entries.filter { it != Tab.Recommended && (it != Tab.Downloads || app.canDownloadHere) && (it != Tab.Live || LiveState.available) }
    remember { TvFocus.autoHome = true; 0 }      // the first time Home shows, focus starts on its Play button
    // the card a title was opened from gets focus back when the title (and any titles opened from it) is closed
    val was = remember { booleanArrayOf(false) }
    var returnTo by remember { mutableStateOf<Any?>(null) }
    LaunchedEffect(detailKey) {
        if (detailKey != null && !was[0]) returnTo = TvFocus.mark()
        if (detailKey == null && was[0]) { repeat(2) { withFrameNanos { } }; TvFocus.restoreTo(returnTo); returnTo = null }
        was[0] = detailKey != null
    }
    Row(Modifier.fillMaxSize().background(Nimbus.Bg)) {
        TvRail(tab, tabs, onTab)
        Box(Modifier.weight(1f).fillMaxHeight()) {
            Box(Modifier.fillMaxSize().keepAlive(detailKey == null)) { content(Modifier) }
            if (detailKey != null) Box(Modifier.fillMaxSize().background(Nimbus.Bg)) {
                BackHandler { onBack() }      // composed after the page, so Back closes the title before anything on the page under it
                detail()
            }
        }
    }
}

/**
 * The rail. Up and Down move between pages, OK opens one, Right goes into the page. Coming back to the rail from the page
 * always lands on the page you're on, not on whichever icon happens to be level with the card you left.
 */
@Composable
fun TvRail(tab: Tab, tabs: List<Tab>, onTab: (Tab) -> Unit) {
    val requesters = remember { Tab.entries.associateWith { FocusRequester() } }
    val scope = rememberCoroutineScope()
    val had = remember { booleanArrayOf(false) }
    // the page changed while focus is on the rail (Back from another page returns to Home): focus follows to that page's icon
    LaunchedEffect(tab) { if (had[0]) { withFrameNanos { }; TvFocus.request(TvFocus.rail) } }
    Column(
        Modifier.width(132.dp).fillMaxHeight().background(Nimbus.Bg).padding(start = TvSafe.Horizontal, top = TvSafe.Vertical, bottom = TvSafe.Vertical)
            // however focus got here (the D-pad lands on whichever icon is level with what you left), it moves to the current page's icon
            .onFocusChanged { st -> if (st.hasFocus && !had[0]) scope.launch { TvFocus.request(TvFocus.rail) }; had[0] = st.hasFocus }
            .focusProperties { enter = { requesters[tab] ?: FocusRequester.Default } }.focusGroup(),
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        Wordmark(15); KidsBubble(Modifier.padding(top = 4.dp)); Spacer(Modifier.height(18.dp))
        tabs.forEach { t ->
            val sel = tab == t
            val src = remember { MutableInteractionSource() }
            val focused by src.collectIsFocusedAsState()
            Column(
                Modifier.padding(vertical = 3.dp).size(76.dp, 58.dp).clip(RoundedCornerShape(14.dp))
                    .background(if (focused) Color.White else if (sel) Color(0x1FFFFFFF) else Color.Transparent)
                    .focusRequester(requesters.getValue(t)).then(if (sel) Modifier.focusRequester(TvFocus.rail) else Modifier).testTag("rail:${t.name}")
                    .clickable(interactionSource = src, indication = null) { onTab(t) },
                horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.Center,
            ) {
                val c = if (focused) Color(0xFF0F1218) else if (sel) Color.White else Nimbus.Dim
                Icon(if (sel) t.icon else t.outline, null, tint = c, modifier = Modifier.size(24.dp))
                Text(t.label, color = c, fontSize = 11.sp, maxLines = 1, modifier = Modifier.padding(top = 3.dp))
            }
        }
    }
}

/** What a remote key does in the player. Kept free of Android classes so it can be tested exhaustively. */
enum class PlayerKeyAction { Toggle, ToggleShow, Skip, Play, Pause, SeekBy, ShowControls, HideControls, CloseSheet, Next, Restart, Exit, OpenSettings }

/** `seconds` is only meaningful for [PlayerKeyAction.SeekBy]. */
data class PlayerKeyResult(val action: PlayerKeyAction?, val seconds: Int = 0)

object PlayerKeys {
    // android.view.KeyEvent key codes (plain numbers, so this file has no Android dependency in tests)
    const val BACK = 4; const val DPAD_UP = 19; const val DPAD_DOWN = 20; const val DPAD_LEFT = 21; const val DPAD_RIGHT = 22; const val DPAD_CENTER = 23
    const val SPACE = 62; const val ENTER = 66; const val MENU = 82; const val MEDIA_PLAY_PAUSE = 85; const val MEDIA_STOP = 86; const val MEDIA_NEXT = 87
    const val MEDIA_PREVIOUS = 88; const val MEDIA_REWIND = 89; const val MEDIA_FAST_FORWARD = 90; const val ESCAPE = 111; const val MEDIA_PLAY = 126
    const val MEDIA_PAUSE = 127; const val NUMPAD_ENTER = 160; const val MEDIA_SKIP_FORWARD = 272; const val MEDIA_SKIP_BACKWARD = 273; const val SETTINGS = 176

    /**
     * Decides what a key press does. Returns null when the key isn't the player's business (the focused control gets it:
     * that is how the D-pad moves between the on-screen buttons while they show).
     *
     *  - Play/Pause, Play, Pause, Stop, Fast-forward, Rewind, Next, Previous always work, whatever is on screen.
     *  - Controls hidden: Left/Right seek (the longer the key is held, the bigger the steps), OK toggles and shows the
     *    controls (or presses Skip intro / Next episode while that button is offered), Up/Down show them, Menu opens Quality.
     *  - Back: closes an open panel; else, on a TV, hides the controls while playing; else leaves the player.
     */
    fun decide(keyCode: Int, down: Boolean, repeat: Int, shown: Boolean, sheetOpen: Boolean, playing: Boolean, tv: Boolean, seekStep: Int, skipOffered: Boolean = false): PlayerKeyResult? {
        fun on(a: PlayerKeyAction, s: Int = 0) = PlayerKeyResult(if (down) a else null, s)             // act on key-down, swallow the key-up
        fun once(a: PlayerKeyAction) = PlayerKeyResult(if (down && repeat == 0) a else null)           // holding the key doesn't repeat it
        fun release(a: PlayerKeyAction) = PlayerKeyResult(if (!down) a else null)                      // Back acts on release, like the system
        when (keyCode) {
            MEDIA_PLAY_PAUSE, SPACE -> return once(PlayerKeyAction.Toggle)
            MEDIA_PLAY -> return once(PlayerKeyAction.Play)
            MEDIA_PAUSE -> return once(PlayerKeyAction.Pause)
            MEDIA_STOP -> return once(PlayerKeyAction.Exit)
            MEDIA_FAST_FORWARD, MEDIA_SKIP_FORWARD -> return on(PlayerKeyAction.SeekBy, 30)
            MEDIA_REWIND, MEDIA_SKIP_BACKWARD -> return on(PlayerKeyAction.SeekBy, -30)
            MEDIA_NEXT -> return once(PlayerKeyAction.Next)
            MEDIA_PREVIOUS -> return once(PlayerKeyAction.Restart)
            BACK, ESCAPE -> {
                if (sheetOpen) return release(PlayerKeyAction.CloseSheet)
                if (shown && playing && tv) return release(PlayerKeyAction.HideControls)
                return null     // the activity's own Back: leave the player
            }
            MENU, SETTINGS -> if (!sheetOpen) return once(PlayerKeyAction.OpenSettings)
        }
        if (!shown && !sheetOpen) when (keyCode) {
            DPAD_LEFT, DPAD_RIGHT -> {
                val step = seekStep * (1 + repeat / 6).coerceAtMost(6)
                return on(PlayerKeyAction.SeekBy, if (keyCode == DPAD_LEFT) -step else step)
            }
            DPAD_CENTER, ENTER, NUMPAD_ENTER -> return once(if (skipOffered) PlayerKeyAction.Skip else PlayerKeyAction.ToggleShow)
            DPAD_UP, DPAD_DOWN -> return on(PlayerKeyAction.ShowControls)
        }
        return null
    }
}
