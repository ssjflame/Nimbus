package app.nimbus.android

import app.nimbus.android.ui.main.UpdateCheck
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class UpdateCheckTest {
    @Test fun newerVersions() {
        assertTrue(UpdateCheck.isNewer("0.2.4", "0.2.3"))
        assertTrue(UpdateCheck.isNewer("0.10.0", "0.9.3"))
        assertTrue(UpdateCheck.isNewer("1.0", "0.9.9"))
        assertTrue(UpdateCheck.isNewer("v0.3.0", "0.2.9"))
    }
    @Test fun sameOrOlder() {
        assertFalse(UpdateCheck.isNewer("0.2.3", "0.2.3"))
        assertFalse(UpdateCheck.isNewer("0.2.3", "0.2.4"))
        assertFalse(UpdateCheck.isNewer("0.2.3", "0.2.3-beta"))
    }
}
