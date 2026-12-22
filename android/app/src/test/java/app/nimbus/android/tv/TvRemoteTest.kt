package app.nimbus.android.tv

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.material3.windowsizeclass.ExperimentalMaterial3WindowSizeClassApi
import androidx.compose.material3.windowsizeclass.WindowSizeClass
import androidx.compose.material3.windowsizeclass.WindowWidthSizeClass
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.unit.DpSize
import androidx.compose.ui.unit.dp
import androidx.test.ext.junit.runners.AndroidJUnit4
import app.nimbus.android.data.Profile
import app.nimbus.android.ui.main.DetailScreen
import app.nimbus.android.ui.main.MainShell
import app.nimbus.android.ui.main.PinDialog
import app.nimbus.android.ui.main.Tab
import app.nimbus.android.ui.main.layoutFor
import app.nimbus.android.ui.onboarding.Onboarding
import app.nimbus.android.ui.onboarding.WelcomeScreen
import app.nimbus.android.ui.onboarding.WhoIsWatching
import app.nimbus.android.ui.player.PlayerOverlay
import app.nimbus.android.ui.player.PlayerUiState
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode

/**
 * Every screen, driven the way a TV remote drives it: D-pad, OK and Back only. Each test builds the real screen at
 * 1080p TV size, presses keys, and checks what has focus after each press.
 *
 * Checked on every screen, after every single key press (see [done]):
 *  - something has focus (a remote can do nothing when focus is lost);
 *  - what has focus is clear of the overscan margin at the edges of the picture.
 */
@RunWith(AndroidJUnit4::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(sdk = [34], qualifiers = TV)
@OptIn(ExperimentalMaterial3WindowSizeClassApi::class)
class TvRemoteTest {
    @get:Rule(order = 0) val noTouch = NoTouch()
    @get:Rule(order = 1) val rule = createComposeRule()
    private val tv by lazy { TvFixture(rule) }
    @Before fun setUp() = tv.start()
    @After fun tearDown() = tv.stop()

    private val size = WindowSizeClass.calculateFromSize(DpSize(960.dp, 540.dp))
    private val layout get() = layoutFor(WindowWidthSizeClass.Expanded, 0, true, true)
    private val browse = setOf("Play", "Shows", "Films", "On my server")
    private val rail = listOf("rail:Home", "rail:Search", "rail:Lists", "rail:Settings")

    /** The checks every test ends with. */
    private fun done() {
        assertEquals("focus was lost after these key presses", emptyList<String>(), tv.lost)
        assertEquals("focus stopped inside the overscan margin", emptyList<String>(), tv.unsafe)
    }
    private fun at(expected: String, actual: String = tv.focused()) = assertEquals(expected, actual)
    @Composable private fun Player(ui: PlayerUiState, act: TvFixture.Actions) = Box(Modifier.fillMaxSize().background(Color.DarkGray)) { PlayerOverlay(ui, act) }

    // ---------------------------------------------------------------- first run

    @Test fun welcome() {
        var connect = 0
        tv.show { WelcomeScreen { connect++ } }
        at("Set up Nimbus on this device")
        at("Connect to a device", tv.down())
        at("Connect to a device", tv.down())                    // the bottom: stays put
        at("Set up Nimbus on this device", tv.up())
        at("Set up Nimbus on this device", tv.up())
        at("Set up Nimbus on this device", tv.left()); at("Set up Nimbus on this device", tv.right())
        tv.down(); tv.ok(); assertEquals(1, connect)
        done()
    }

    @Test fun connect_typeTheCodeOnTheNumberPad() {
        tv.show { Onboarding(null, startAt = 1) { } }
        at("1")                                                 // focus starts on the number pad, not on a hidden text box
        at("2", tv.right()); at("3", tv.right()); at("3", tv.right())
        at("6", tv.down()); at("9", tv.down())
        at("0", tv.down())                                      // OK is greyed out until nine digits are in, so Down from 9 lands on 0
        at("⌫", tv.left()); at("7", tv.up()); at("4", tv.up()); at("1", tv.up())
        repeat(9) { tv.ok() }                                   // 1 1 1 1 1 1 1 1 1
        tv.down(3); at("0", tv.right()); at("OK", tv.right())   // …and now OK can be reached
        tv.ok()
        assertTrue("the nine digits were submitted", tv.sees("No server found on this Wi-Fi"))
        at("Server address (e.g. 192.168.1.20)", tv.down())
        at("Connect", tv.down())
        at("Sign in with a name and password instead", tv.down())
        at("Sign in with a name and password instead", tv.down())
        at("Connect", tv.up()); at("Server address (e.g. 192.168.1.20)", tv.up())   // a text box never traps the D-pad
        tv.down(2); tv.ok()
        at("Server address")                                    // the Sign in step, focus on its first box
        at("1", tv.back())                                      // Back: Connect again
        at("Set up Nimbus on this device", tv.back())           // Back: Welcome
        done()
    }

    @Test fun connect_deleteKeyRemovesADigit() {
        tv.show { Onboarding(null, startAt = 1) { } }
        repeat(9) { tv.ok() }
        tv.down(3); at("⌫"); tv.ok()                            // eight digits left: OK is greyed out again
        at("0", tv.right()); at("0", tv.right()); at("8", tv.up())
        done()
    }

    @Test fun signIn() {
        tv.show { Onboarding(null, startAt = 2) { } }
        at("Server address"); at("Name", tv.down()); at("Password", tv.down()); at("Sign in", tv.down())
        at("I have an invite code", tv.down()); at("I have an invite code", tv.down())
        tv.ok(); at("I already have an account")                // the same link, now offering the way back
        assertTrue(tv.sees("Invite code"))
        at("Join", tv.up()); at("Choose a password", tv.up()); at("Invite code", tv.up()); at("Server address", tv.up()); at("Server address", tv.up())
        tv.down(3); tv.ok()
        assertTrue("pressing Join with empty boxes says so", tv.sees("Fill in every box") || tv.sees("Type the server's address"))
        done()
    }

    @Test fun setUpOnThisDevice() {
        tv.show { Onboarding(null, startAt = 3) { } }
        at("Choose a folder"); at("TMDB key (optional)", tv.down())
        at("TMDB key (optional)", tv.down())                    // Start watching is greyed out until a folder is chosen
        at("Choose a folder", tv.up())
        at("Set up Nimbus on this device", tv.back())
        done()
    }

    @Test fun whoIsWatching() {
        var picked: Profile? = null; var signedOut = 0
        tv.show { WhoIsWatching(tv.profiles, null, { null }, { picked = it }, { }, { signedOut++ }) }
        at("Capybara")
        at("Mara", tv.right()); at("Dad", tv.right()); at("Ioana", tv.right()); at("Ioana", tv.right())      // four to a row
        at("kids Kids", tv.down()); at("Bea", tv.down()); at("Sign out", tv.down()); at("Sign out", tv.down())
        at("Bea", tv.up()); at("Sam", tv.left())
        tv.ok(); assertEquals("Sam", picked?.name)
        tv.down(); tv.ok(); assertEquals(1, signedOut)
        done()
    }

    @Test fun pinPad() {
        var pin: String? = null; var cancelled = 0
        tv.show { PinDialog("Enter the PIN", "Enter it to switch to Mara.", null, false, { pin = it }, { cancelled++ }) }
        at("1"); tv.ok()
        at("2", tv.right()); tv.ok(); at("3", tv.right()); tv.ok(); at("6", tv.down()); tv.ok()
        at("9", tv.down()); at("OK", tv.down())                 // four digits in: OK can be reached
        at("0", tv.left()); at("⌫", tv.left()); tv.ok()         // delete one: 1 2 3
        at("7", tv.up()); tv.ok()                               // 1 2 3 7
        tv.down(); tv.right(2); at("OK"); tv.ok()
        assertEquals("1237", pin)
        at("Cancel", tv.right()); tv.ok(); assertEquals(1, cancelled)
        done()
    }

    // ---------------------------------------------------------------- Home

    @Test fun home_startsOnPlay_railAndBack() {
        tv.show { MainShell(size) }
        at("Play")
        at("rail:Home", tv.left())                              // the rail, on the page you're on (not whichever icon is level with Play)
        at("rail:Search", tv.down()); at("rail:Lists", tv.down()); at("rail:Settings", tv.down()); at("rail:Settings", tv.down())
        assertFalse("Downloads is left out on a TV that doesn't keep downloads", tv.sees("Downloads"))
        tv.up(3); at("rail:Home"); at("rail:Home", tv.up())
        at("Play", tv.right()); at("My List", tv.right())
        tv.left(); at("Films", tv.down()); at("Shows", tv.left())
        at("rail:Home", tv.left())                              // Left from the left edge of the page always reaches the rail
        tv.down(3); tv.ok()                                     // open You from the rail: focus stays on the rail
        at("rail:Settings")
        at("My ratings", tv.right()); at("rail:Settings", tv.left())
        tv.back()                                               // Back from another page: Home
        assertTrue(tv.sees("Recently Added"))
        at("rail:Home", tv.focused())
        done()
    }

    @Test fun home_openATitle_backReturnsToTheSameCard() {
        tv.show { MainShell(size) }
        tv.down(2); at("The Last Ferry"); at("Marrow", tv.right()); at("Static Bloom", tv.right())
        tv.ok(); at("Play S1 E1")                               // the title opens with focus on its main button
        tv.down(2); tv.right()
        at("Static Bloom", tv.back())                           // …and Back lands on the card it was opened from
        tv.ok(); at("Play S1 E1")
        repeat(12) { tv.down() }                                // down to More like this
        val similar = tv.focused(); tv.ok()
        assertTrue("a title opened from a title starts on its own main button", tv.focused().let { it.startsWith("Play") || it.startsWith("Request") || it == "Resume" })
        tv.back(); at("Play S1 E1")                             // Back: the first title again
        at("Static Bloom", tv.back())                           // Back: Home, same card
        assertNotEquals("(nothing)", similar)
        done()
    }

    @Test fun home_viewMore_andBack() {
        tv.show { MainShell(size) }
        tv.down(2); at("The Last Ferry")
        var n = 0; while (tv.focused() != "View more" && n++ < 14) tv.right()
        at("View more"); tv.ok()
        at("The Last Ferry")                                    // the full grid, focus on its first card
        at("Marrow", tv.right()); tv.down()
        at("View more", tv.back())                              // Back: Home, on the link that opened the grid
        done()
    }

    @Test fun home_topToBottomAndBack_noTraps() {
        tv.show { MainShell(size) }
        val seen = LinkedHashSet<String>()
        repeat(30) { seen += tv.down() }
        assertTrue("Down reaches the rows below the hero", seen.size >= 5)
        val bottom = tv.focused(); at(bottom, tv.down())        // the last row: stays put
        var n = 0; while (tv.focused() !in browse && n++ < 60) tv.up()
        assertTrue("Up gets all the way back to the top", tv.focused() in browse)
        n = 0; while (tv.focused() != "Play" && n++ < 6) { tv.up(); tv.left() }
        at("Play")
        assertTrue("with Play in focus, Home is scrolled back to its top", tv.sees("Drama"))
        done()
    }

    @Test fun home_rowsRememberWhereYouWere() {
        tv.show { MainShell(size) }
        tv.down(4); val row = tv.focused()
        tv.right(2); val card = tv.focused(); assertNotEquals(row, card)
        tv.down(); tv.up()
        at(card)                                                // back in the row: the card you left, not the nearest one
        done()
    }

    // ---------------------------------------------------------------- Search, My List

    @Test fun search() {
        tv.show { MainShell(size, Tab.Search) }
        at("rail:Search")
        at("search", tv.right())                                // into the page: the search box first
        at("search", tv.up())
        at("Films & shows", tv.down()); at("People", tv.right()); at("People", tv.right()); at("Films & shows", tv.left())
        at("rail:Search", tv.left()); at("search", tv.right())
        tv.type("search", "har")                                // typed on the TV's keyboard
        at("Films & shows", tv.down())
        val first = tv.down(); assertTrue("Down from the chips reaches the results", first != "Films & shows" && first != "People")
        val second = tv.right(); assertNotEquals(first, second)
        tv.ok(); assertTrue(tv.focused().let { it.startsWith("Play") || it.startsWith("Request") })
        at(second, tv.back())                                   // Back from the title: the same result
        var n = 0; while (tv.focused() != "search" && n++ < 6) tv.up()
        at("search")                                            // …and Up gets back to the box to change the search
        tv.down(); tv.right(); tv.ok()                          // People
        assertTrue(tv.down().startsWith("Ada Voss"))
        done()
    }

    @Test fun myList_empty_focusStaysOnTheRail() {
        tv.show { MainShell(size, Tab.Lists) }
        at("rail:Lists"); at("rail:Lists", tv.right()); at("rail:Settings", tv.down()); at("rail:Lists", tv.up())
        done()
    }

    // ---------------------------------------------------------------- Details

    @Test fun film() {
        tv.show { DetailScreen(tv.titles(1..1, true)[0], tv.data(), layout) { } }
        at("Play"); at("Play", tv.up()); at("Play", tv.left())
        assertFalse("no Download button on a TV that doesn't keep downloads", tv.sees("Download"))
        at("Rate", tv.down()); at("My List", tv.left()); at("Rate", tv.right())
        tv.ok(); tv.settle(4)
        at("7")                                                 // the rating sheet opens with focus in the middle of the scale
        at("6", tv.left()); at("1", tv.up()); at("6", tv.down())
        tv.ok(); tv.settle(4)
        at("6 / 10")                                            // rated; focus is back on the button that opened the sheet
        at("PREVIOUS Northline 2015", tv.down()); at("NEXT Ember & Ash 2019", tv.right())
        val a = tv.down(); assertFalse("Down from the collection reaches More like this", a.startsWith("NEXT") || a.startsWith("PREVIOUS"))
        val b = tv.down(); assertNotEquals(a, b); at(b, tv.down())            // two rows of More like this, then the bottom
        var n = 0; while (tv.focused() != "Play" && n++ < 12) tv.up()
        at("Play")
        done()
    }

    @Test fun show_seasonsAndEpisodes() {
        tv.show { DetailScreen(tv.titles(0..0, true)[0], tv.data(), layout) { } }
        at("Play S1 E1"); at("Rate", tv.down())
        assertTrue(tv.down().startsWith("Season")); tv.left(); at("Season 1"); at("Season 2", tv.right())
        tv.ok()                                                 // pick season 2: focus stays on the tab
        at("Season 2")
        assertTrue(tv.down().startsWith("1. Chapter 1")); assertTrue(tv.down().startsWith("2. Chapter 2"))
        repeat(4) { tv.down() }; assertTrue(tv.focused().startsWith("6. Chapter 6"))
        val below = tv.down(); assertFalse("Down from the last episode moves on down the page", below.startsWith("6. Chapter 6"))
        repeat(8) { tv.down() }
        var n = 0; while (tv.focused() != "Play S1 E1" && n++ < 20) tv.up()
        at("Play S1 E1")
        done()
    }

    @Test fun titleThatIsNotOnTheServer_request() {
        tv.show { DetailScreen(tv.titles(15..15, false)[0], tv.data(), layout) { } }
        at("Request this title"); tv.ok()
        assertTrue(tv.sees("Requested"))
        assertNotEquals("the button greys out once pressed; focus moves on rather than vanishing", "(nothing)", tv.focused())
        tv.down(4); tv.up(6)
        done()
    }

    // ---------------------------------------------------------------- You

    @Test fun you_pagesOpenAndBackReturnsToTheRow() {
        tv.show { MainShell(size, Tab.Settings) }
        // the same groups as Settings on the web: You · Playback · Watching · Appearance · People & devices · Downloads
        at("rail:Settings"); at("My ratings", tv.right())
        at("Requests", tv.down()); at("Account & server Home network", tv.down())
        at("Sign-in security Two-factor sign-in, recent sign-ins", tv.down())
        at("Playback & subtitles Quality, upscaling and subtitle style on this device", tv.down())
        at("Audio language Which language plays first, for your profile", tv.down())
        at("Recommendations Allowed rows per movie/show, wild cards, genres to skip", tv.down())
        at("Hidden from my library Titles from linked devices you hid", tv.down())
        at("Activity What people watched, downloaded, added and asked for", tv.down())
        at("Appearance", tv.down()); at("Devices Connect a device with a code, or sign one out", tv.down())
        at("Servers Which server this device uses: switch, add or remove", tv.down())
        at("People Invite someone, roles and what each person may do", tv.down()); at("All devices Limits and profiles for each device", tv.down())
        at("Parental controls Age limits, blocked titles and PINs for each profile", tv.down())
        at("Remote access Watch away from home: works anywhere, how the server is reached", tv.down())
        at("Combine libraries Pool several Nimbus servers into one library", tv.down())
        at("Add one of my profiles to this device", tv.down())
        at("Downloads Wi-Fi only, storage on this device", tv.down()); at("Prowlarr & VPN Search connection, indexers, VPN", tv.down())
        at("Show 3 choices before downloading When you press Get on an episode or season. Off: Nimbus picks the best match and goes straight to “Download … to …?”", tv.down())
        at("Server status Release, core, what it can do, who's connected", tv.down())
        at("Backups Export or restore profiles, progress and settings", tv.down()); at("Backups Export or restore profiles, progress and settings", tv.down())
        tv.up(13); at("Appearance"); tv.ok()
        at("Nimbus")                                            // Appearance: focus on the first colour
        at("Navy", tv.down()); at("Graphite", tv.right()); tv.ok()
        assertEquals("graphite", tv.app.session.current.pref("bg", "navy"))
        at("Appearance", tv.back())                             // Back: the row that was opened, not the top of the page
        tv.up(4); at("Playback & subtitles Quality, upscaling and subtitle style on this device", tv.up()); tv.ok()
        at("Skip intros automatically Otherwise a Skip intro button appears."); tv.ok()      // one press flips the switch
        assertTrue(tv.app.session.current.flag("autoSkipIntro", false))
        repeat(24) { tv.down() }
        at("Reset this device's settings Appearance, playback and subtitles go back to how they started")   // the D-pad reaches the very bottom of a long page
        at("Playback & subtitles Quality, upscaling and subtitle style on this device", tv.back())
        tv.down(6); at("Devices Connect a device with a code, or sign one out"); tv.ok()
        assertTrue(tv.focused() in setOf("Remove", "Connect a device"))
        at("Devices Connect a device with a code, or sign one out", tv.back())
        tv.up(8); at("Account & server Home network"); tv.ok()      // Devices → Appearance → the Watching rows → Audio language → Playback → Sign-in security → Account
        at("Sign out of this device"); at("Delete my account", tv.down())
        at("Account & server Home network", tv.back())
        done()
    }

    @Test fun you_profileButtons_requests() {
        tv.show { MainShell(size, Tab.Settings) }
        tv.right(); at("Edit profile", tv.up()); at("Watch party", tv.right()); at("Switch profile", tv.left(2)); at("Edit profile", tv.right())   // three buttons: Up lands on the middle one
        tv.ok(); tv.settle(4)
        assertTrue("Edit profile opens with focus inside it", tv.focused() !in rail && tv.focused() != "(nothing)")
        at("Edit profile", tv.back())
        tv.down(2); at("Requests"); tv.ok(); tv.settle(4)
        assertTrue("a page of things to read can still be scrolled with the D-pad", tv.focused() !in rail)
        repeat(10) { tv.down() }
        assertTrue(tv.sees(tv.names[13]))                       // the ninth request, far below the first screenful
        at("Requests", tv.back())
        done()
    }

    // ---------------------------------------------------------------- Player

    @Test fun player_controls() {
        val ui = tv.playerState().apply { playing = false }; val act = TvFixture.Actions()
        tv.show { Player(ui, act) }
        at("Play"); at("Play", tv.left()); at("Play", tv.down())                    // bottom left: the start of the line
        at("Back 10 seconds", tv.right()); at("Forward 10 seconds", tv.right())
        tv.ok(); tv.left(); tv.ok(); tv.left(); tv.ok()
        assertEquals(listOf("seekBy 10", "seekBy -10", "toggle"), act.log); act.log.clear()
        at("seek", tv.up())                                     // the seek bar: Left and Right skip
        tv.right(); tv.right(); tv.left()
        assertEquals(listOf("seekBy 10", "seekBy 10", "seekBy -10"), act.log); act.log.clear()
        at("Play", tv.down())                                   // Down from the bar always lands on Play/Pause
        tv.right(2)
        at("Fit", tv.right()); at("Quality", tv.right()); at("Subtitles", tv.right()); at("Audio", tv.right())
        at("Episodes", tv.right()); at("Next episode", tv.right()); at("Next episode", tv.right())      // series: Next episode ends the line, Episodes just before it
        tv.ok(); assertEquals(listOf("next"), act.log); act.log.clear()
        tv.left(5); at("Fit"); tv.ok(); assertEquals(listOf("fill true"), act.log); act.log.clear()
        at("seek", tv.up()); at("Back", tv.up()); at("Back", tv.up())
        tv.ok(); assertEquals(listOf("back"), act.log)
        at("seek", tv.down())
        done()
    }

    @Test fun player_menus() {
        val ui = tv.playerState().apply { playing = false }; val act = TvFixture.Actions()
        tv.show { Player(ui, act) }
        tv.right(5); at("Subtitles"); tv.ok()
        assertEquals("subs", ui.sheet)
        at("Off")                                               // focus moves into the menu
        at("English", tv.down()); at("English · SDH", tv.down()); tv.ok()
        assertEquals(listOf("subtitle 3:0"), act.log); act.log.clear()
        at("English · SDH", tv.right()); at("English · SDH", tv.left())             // the D-pad can't leave the menu
        tv.up(5); at("Off")
        repeat(8) { tv.down() }; assertTrue("Size and Position can be reached", tv.focused() in setOf("Low", "Normal", "High"))
        ui.sheet = ""; tv.settle(3)                             // Back (PlayerKeys closes the menu)
        at("Subtitles")                                         // focus returns to the button the menu belongs to

        at("Audio", tv.right()); tv.ok()
        at("English · 5.1"); at("Japanese · Stereo", tv.down()); tv.ok()
        assertEquals(listOf("audio 1:0"), act.log); act.log.clear()
        ui.sheet = ""; tv.settle(3); at("Audio")

        tv.right(); at("Episodes"); tv.ok()
        assertTrue("the Episodes panel opens on the episode that is playing", tv.focused().startsWith("Chapter 3"))
        assertTrue(tv.up().startsWith("Chapter 2")); assertTrue(tv.up().startsWith("Chapter 1")); at("Season 1", tv.up())
        tv.down(2); assertTrue(tv.focused().startsWith("Chapter 2")); tv.ok()
        assertEquals(1, act.log.count { it.startsWith("episode ") })
        assertEquals("", ui.sheet); at("Episodes")              // picking an episode closes the panel

        ui.sheet = "more"; tv.settle(3)                         // the remote's Menu key opens Quality
        at("Original file"); tv.down()
        ui.sheet = ""; tv.settle(3); at("Quality")
        done()
    }

    @Test fun player_controlsStayUpWhileYouMoveAround_thenFade() {
        val ui = tv.playerState(); val act = TvFixture.Actions()        // playing
        tv.show { Player(ui, act) }
        at("Pause")
        repeat(8) { tv.down(); tv.up() }                        // eight seconds of pressing keys
        assertTrue("the controls stay up while the remote is in use", ui.shown)
        done()
        tv.settle(20)                                           // five seconds of nothing
        assertFalse("…and fade away when it isn't", ui.shown)
        ui.shown = true; tv.settle(3)                           // Up / Down / OK bring them back (PlayerKeys)
        at("Pause")
    }

    @Test fun player_skipIntro() {
        val ui = tv.playerState().apply { skipLabel = "Skip intro"; shown = false }; val act = TvFixture.Actions()
        tv.show { Player(ui, act) }
        at("Skip intro")                                        // with the controls hidden, the offer is what has focus
        tv.ok(); assertEquals(listOf("skip"), act.log)
        ui.shown = true; tv.settle(3)
        at("Pause"); at("seek", tv.up())
        at("Skip intro", tv.up())                               // with the controls up it is Up, Up from Play/Pause
        tv.ok(); assertEquals(listOf("skip", "skip"), act.log)
        at("seek", tv.down())
        done()
    }
}
