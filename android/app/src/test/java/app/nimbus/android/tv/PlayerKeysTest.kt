package app.nimbus.android.tv

import app.nimbus.android.ui.tv.PlayerKeyAction
import app.nimbus.android.ui.tv.PlayerKeys
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Test

/** What every remote key does in the player, in every state: controls hidden / showing, a panel open, playing / paused, TV / phone. */
class PlayerKeysTest {
    private fun key(code: Int, down: Boolean = true, repeat: Int = 0, shown: Boolean = false, sheet: Boolean = false, playing: Boolean = true, tv: Boolean = true, step: Int = 10) =
        PlayerKeys.decide(code, down, repeat, shown, sheet, playing, tv, step)

    @Test fun keyCodesMatchAndroid() {
        // PlayerKeys carries plain numbers so it can be tested without Android; they must be the real key codes
        assertEquals(android.view.KeyEvent.KEYCODE_BACK, PlayerKeys.BACK)
        assertEquals(android.view.KeyEvent.KEYCODE_DPAD_UP, PlayerKeys.DPAD_UP)
        assertEquals(android.view.KeyEvent.KEYCODE_DPAD_DOWN, PlayerKeys.DPAD_DOWN)
        assertEquals(android.view.KeyEvent.KEYCODE_DPAD_LEFT, PlayerKeys.DPAD_LEFT)
        assertEquals(android.view.KeyEvent.KEYCODE_DPAD_RIGHT, PlayerKeys.DPAD_RIGHT)
        assertEquals(android.view.KeyEvent.KEYCODE_DPAD_CENTER, PlayerKeys.DPAD_CENTER)
        assertEquals(android.view.KeyEvent.KEYCODE_SPACE, PlayerKeys.SPACE)
        assertEquals(android.view.KeyEvent.KEYCODE_ENTER, PlayerKeys.ENTER)
        assertEquals(android.view.KeyEvent.KEYCODE_MENU, PlayerKeys.MENU)
        assertEquals(android.view.KeyEvent.KEYCODE_MEDIA_PLAY_PAUSE, PlayerKeys.MEDIA_PLAY_PAUSE)
        assertEquals(android.view.KeyEvent.KEYCODE_MEDIA_STOP, PlayerKeys.MEDIA_STOP)
        assertEquals(android.view.KeyEvent.KEYCODE_MEDIA_NEXT, PlayerKeys.MEDIA_NEXT)
        assertEquals(android.view.KeyEvent.KEYCODE_MEDIA_PREVIOUS, PlayerKeys.MEDIA_PREVIOUS)
        assertEquals(android.view.KeyEvent.KEYCODE_MEDIA_REWIND, PlayerKeys.MEDIA_REWIND)
        assertEquals(android.view.KeyEvent.KEYCODE_MEDIA_FAST_FORWARD, PlayerKeys.MEDIA_FAST_FORWARD)
        assertEquals(android.view.KeyEvent.KEYCODE_ESCAPE, PlayerKeys.ESCAPE)
        assertEquals(android.view.KeyEvent.KEYCODE_MEDIA_PLAY, PlayerKeys.MEDIA_PLAY)
        assertEquals(android.view.KeyEvent.KEYCODE_MEDIA_PAUSE, PlayerKeys.MEDIA_PAUSE)
        assertEquals(android.view.KeyEvent.KEYCODE_NUMPAD_ENTER, PlayerKeys.NUMPAD_ENTER)
        assertEquals(android.view.KeyEvent.KEYCODE_SETTINGS, PlayerKeys.SETTINGS)
        assertEquals(android.view.KeyEvent.KEYCODE_MEDIA_SKIP_FORWARD, PlayerKeys.MEDIA_SKIP_FORWARD)
        assertEquals(android.view.KeyEvent.KEYCODE_MEDIA_SKIP_BACKWARD, PlayerKeys.MEDIA_SKIP_BACKWARD)
    }

    @Test fun mediaKeysWorkInEveryState() {
        for (shown in listOf(false, true)) for (sheet in listOf(false, true)) for (playing in listOf(false, true)) {
            assertEquals(PlayerKeyAction.Toggle, key(PlayerKeys.MEDIA_PLAY_PAUSE, shown = shown, sheet = sheet, playing = playing)?.action)
            assertEquals(PlayerKeyAction.Play, key(PlayerKeys.MEDIA_PLAY, shown = shown, sheet = sheet, playing = playing)?.action)
            assertEquals(PlayerKeyAction.Pause, key(PlayerKeys.MEDIA_PAUSE, shown = shown, sheet = sheet, playing = playing)?.action)
            assertEquals(PlayerKeyAction.Exit, key(PlayerKeys.MEDIA_STOP, shown = shown, sheet = sheet, playing = playing)?.action)
            assertEquals(PlayerKeyAction.Next, key(PlayerKeys.MEDIA_NEXT, shown = shown, sheet = sheet, playing = playing)?.action)
            assertEquals(PlayerKeyAction.Restart, key(PlayerKeys.MEDIA_PREVIOUS, shown = shown, sheet = sheet, playing = playing)?.action)
            val ff = key(PlayerKeys.MEDIA_FAST_FORWARD, shown = shown, sheet = sheet, playing = playing)
            assertEquals(PlayerKeyAction.SeekBy, ff?.action); assertEquals(30, ff?.seconds)
            val rw = key(PlayerKeys.MEDIA_REWIND, shown = shown, sheet = sheet, playing = playing)
            assertEquals(PlayerKeyAction.SeekBy, rw?.action); assertEquals(-30, rw?.seconds)
        }
    }

    @Test fun holdingPlayPauseDoesNotFlicker() {
        assertNull(key(PlayerKeys.MEDIA_PLAY_PAUSE, repeat = 1)?.action)      // swallowed, but does nothing
        assertNotNull(key(PlayerKeys.MEDIA_PLAY_PAUSE, repeat = 1))
        assertNull(key(PlayerKeys.MEDIA_PLAY_PAUSE, down = false)?.action)    // key-up is swallowed too
        assertNotNull(key(PlayerKeys.MEDIA_PLAY_PAUSE, down = false))
    }

    @Test fun controlsHidden_dpadSeeksTogglesAndShows() {
        assertEquals(-10, key(PlayerKeys.DPAD_LEFT)?.seconds)
        assertEquals(10, key(PlayerKeys.DPAD_RIGHT)?.seconds)
        assertEquals(PlayerKeyAction.SeekBy, key(PlayerKeys.DPAD_RIGHT)?.action)
        assertEquals(30, key(PlayerKeys.DPAD_RIGHT, step = 30)?.seconds)
        assertEquals(PlayerKeyAction.ToggleShow, key(PlayerKeys.DPAD_CENTER)?.action)
        assertEquals(PlayerKeyAction.ToggleShow, key(PlayerKeys.ENTER)?.action)
        assertEquals(PlayerKeyAction.ShowControls, key(PlayerKeys.DPAD_UP)?.action)
        assertEquals(PlayerKeyAction.ShowControls, key(PlayerKeys.DPAD_DOWN)?.action)
        assertEquals(PlayerKeyAction.OpenSettings, key(PlayerKeys.MENU)?.action)
    }

    @Test fun holdingLeftOrRightScrubsFasterAndFaster() {
        val steps = (0..60).map { key(PlayerKeys.DPAD_RIGHT, repeat = it)!!.seconds }
        assertEquals(10, steps[0]); assertEquals(10, steps[5]); assertEquals(20, steps[6]); assertEquals(30, steps[12])
        assertEquals(60, steps[30]); assertEquals(60, steps[60])                           // capped at six times the step
        assertEquals(steps, steps.sorted())                                               // never slows down while held
        assertEquals(-60, key(PlayerKeys.DPAD_LEFT, repeat = 40)?.seconds)
    }

    @Test fun controlsShowing_dpadBelongsToTheFocusedButton() {
        for (code in listOf(PlayerKeys.DPAD_LEFT, PlayerKeys.DPAD_RIGHT, PlayerKeys.DPAD_UP, PlayerKeys.DPAD_DOWN, PlayerKeys.DPAD_CENTER, PlayerKeys.ENTER))
            assertNull("key $code must reach the focused control", key(code, shown = true))
    }

    @Test fun panelOpen_dpadBelongsToThePanel() {
        for (shown in listOf(false, true)) for (code in listOf(PlayerKeys.DPAD_LEFT, PlayerKeys.DPAD_RIGHT, PlayerKeys.DPAD_UP, PlayerKeys.DPAD_DOWN, PlayerKeys.DPAD_CENTER, PlayerKeys.MENU))
            assertNull(key(code, shown = shown, sheet = true))
    }

    @Test fun back_closesPanel_thenHidesControls_thenLeaves() {
        // 1. a panel is open: Back closes it (on release), whatever else is showing
        assertEquals(PlayerKeyAction.CloseSheet, key(PlayerKeys.BACK, down = false, shown = true, sheet = true)?.action)
        assertNull(key(PlayerKeys.BACK, down = true, shown = true, sheet = true)?.action)
        assertNotNull(key(PlayerKeys.BACK, down = true, shown = true, sheet = true))       // the press is swallowed so nothing else reacts
        // 2. controls showing while playing on a TV: Back hides them
        assertEquals(PlayerKeyAction.HideControls, key(PlayerKeys.BACK, down = false, shown = true, playing = true, tv = true)?.action)
        // 3. otherwise Back is the activity's: leave the player
        assertNull(key(PlayerKeys.BACK, down = false, shown = false))
        assertNull(key(PlayerKeys.BACK, down = true, shown = false))
        assertNull(key(PlayerKeys.BACK, down = false, shown = true, playing = false))      // paused: don't make the user press Back twice
        assertNull(key(PlayerKeys.BACK, down = false, shown = true, playing = true, tv = false))   // phones keep their one-press Back
        assertEquals(PlayerKeyAction.CloseSheet, key(PlayerKeys.ESCAPE, down = false, sheet = true)?.action)
    }

    @Test fun backNeverGetsStuck() {
        // from any state, pressing Back at most three times leaves the player
        for (shown0 in listOf(false, true)) for (sheet0 in listOf(false, true)) for (playing in listOf(false, true)) for (tv in listOf(false, true)) {
            var shown = shown0; var sheet = sheet0; var left = false
            repeat(3) {
                if (left) return@repeat
                when (key(PlayerKeys.BACK, down = false, shown = shown, sheet = sheet, playing = playing, tv = tv)?.action) {
                    PlayerKeyAction.CloseSheet -> sheet = false
                    PlayerKeyAction.HideControls -> shown = false
                    null -> left = true
                    else -> throw AssertionError("Back did something unexpected")
                }
            }
            assertEquals("shown=$shown0 sheet=$sheet0 playing=$playing tv=$tv", true, left)
        }
    }

    @Test fun okPressesSkipIntroWhenItIsTheOnlyThingOnScreen() {
        assertEquals(PlayerKeyAction.Skip, PlayerKeys.decide(PlayerKeys.DPAD_CENTER, true, 0, shown = false, sheetOpen = false, playing = true, tv = true, seekStep = 10, skipOffered = true)?.action)
        // with the controls up, OK belongs to whichever button has focus (Skip intro can be reached with the D-pad)
        assertNull(PlayerKeys.decide(PlayerKeys.DPAD_CENTER, true, 0, shown = true, sheetOpen = false, playing = true, tv = true, seekStep = 10, skipOffered = true))
        // the Play/Pause key still plays and pauses
        assertEquals(PlayerKeyAction.Toggle, PlayerKeys.decide(PlayerKeys.MEDIA_PLAY_PAUSE, true, 0, shown = false, sheetOpen = false, playing = true, tv = true, seekStep = 10, skipOffered = true)?.action)
    }

    @Test fun otherKeysAreLeftAlone() {
        for (code in listOf(android.view.KeyEvent.KEYCODE_VOLUME_UP, android.view.KeyEvent.KEYCODE_VOLUME_DOWN, android.view.KeyEvent.KEYCODE_VOLUME_MUTE, android.view.KeyEvent.KEYCODE_HOME, android.view.KeyEvent.KEYCODE_A))
            for (shown in listOf(false, true)) assertNull(key(code, shown = shown))
    }
}
