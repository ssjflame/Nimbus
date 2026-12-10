package app.nimbus.android.player

import app.nimbus.android.ui.player.SkipOffer
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class SkipOfferTest {
    private val intro = 62.0 to 151.0

    @Test fun `skip intro shows a couple of seconds before the intro starts and goes away just before it ends`() {
        assertNull(SkipOffer.at(59.0, 2600.0, intro, null, null, true))
        assertEquals(SkipOffer(SkipOffer.INTRO, 151.0), SkipOffer.at(59.5, 2600.0, intro, null, null, true))
        assertEquals(SkipOffer.INTRO, SkipOffer.at(62.0, 2600.0, intro, null, null, false)?.kind)
        assertEquals(SkipOffer.INTRO, SkipOffer.at(150.0, 2600.0, intro, null, null, true)?.kind)
        assertNull(SkipOffer.at(150.3, 2600.0, intro, null, null, true))
    }

    @Test fun `an intro that starts at zero is offered from the first frame`() {
        assertEquals(SkipOffer.INTRO, SkipOffer.at(0.0, 2600.0, 0.0 to 45.0, null, null, true)?.kind)
    }

    @Test fun `a recap comes before the intro`() {
        assertEquals(SkipOffer(SkipOffer.RECAP, 58.0), SkipOffer.at(10.0, 2600.0, intro, 0.0 to 58.0, null, true))
        assertEquals(SkipOffer.INTRO, SkipOffer.at(61.2, 2600.0, intro, 0.0 to 58.0, null, true)?.kind)
    }

    @Test fun `next episode shows a few seconds before the credits marker`() {
        assertNull(SkipOffer.at(2495.9, 2600.0, intro, null, 2500.0, true))
        assertEquals(SkipOffer.NEXT, SkipOffer.at(2496.0, 2600.0, intro, null, 2500.0, true)?.kind)
        assertNull("nothing to go to", SkipOffer.at(2550.0, 2600.0, intro, null, 2500.0, false))
    }

    @Test fun `without a credits marker next episode shows for the last minute`() {
        assertNull(SkipOffer.at(2539.0, 2600.0, null, null, null, true))
        assertEquals(SkipOffer.NEXT, SkipOffer.at(2540.0, 2600.0, null, null, null, true)?.kind)
        assertNull("a short clip has no credits to guess", SkipOffer.at(100.0, 120.0, null, null, null, true))
        assertNull("length not known yet", SkipOffer.at(100.0, 0.0, null, null, null, true))
    }

    @Test fun `a broken range is ignored`() {
        assertNull(SkipOffer.at(5.0, 2600.0, 30.0 to 30.0, 40.0 to 10.0, null, false))
    }
}
