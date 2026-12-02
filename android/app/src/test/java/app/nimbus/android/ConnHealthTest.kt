package app.nimbus.android

import app.nimbus.android.data.ConnHealth
import app.nimbus.android.data.ConnHealth.Status
import org.junit.Assert.assertEquals
import org.junit.Before
import org.junit.Test

/** "Can't reach <server>" only when the address in use really stops answering, never from one stray failure. */
class ConnHealthTest {
    private val home = "https://192.168.1.20:8443"

    @Before fun setUp() { ConnHealth.mediaFlowing = false; ConnHealth.setActive(null); ConnHealth.setActive(home) }

    @Test fun oneFailureIsOnlyReconnecting() {
        ConnHealth.fail(home, 1_000)
        assertEquals(Status.Reconnecting, ConnHealth.status.value)
    }

    @Test fun manyQuickFailuresAreNotDownYet() {
        repeat(5) { ConnHealth.fail(home, 1_000L + it * 500) }
        assertEquals(Status.Reconnecting, ConnHealth.status.value)
    }

    @Test fun downAfterThreeFailuresOverTenSeconds() {
        ConnHealth.fail(home, 0); ConnHealth.fail(home, 5_000); ConnHealth.fail(home, 10_000)
        assertEquals(Status.Down, ConnHealth.status.value)
    }

    @Test fun anyAnswerClearsAtOnce() {
        ConnHealth.fail(home, 0); ConnHealth.fail(home, 5_000); ConnHealth.fail(home, 10_000)
        ConnHealth.ok(home)
        assertEquals(Status.Ok, ConnHealth.status.value)
        ConnHealth.fail(home, 11_000)       // counting starts again
        assertEquals(Status.Reconnecting, ConnHealth.status.value)
    }

    @Test fun failuresOnAnotherAddressAreIgnored() {
        repeat(6) { ConnHealth.fail("http://192.168.1.20:8080", it * 5_000L) }      // old plain-http address
        repeat(6) { ConnHealth.fail("http://10.0.0.5:8080", it * 5_000L) }          // home address probed on mobile data
        assertEquals(Status.Ok, ConnHealth.status.value)
    }

    @Test fun switchingAddressStartsClean() {
        ConnHealth.fail(home, 0); ConnHealth.fail(home, 5_000); ConnHealth.fail(home, 10_000)
        ConnHealth.setActive("http://127.0.0.1:41234")       // moved to the tunnel
        assertEquals(Status.Ok, ConnHealth.status.value)
    }

    @Test fun neverDownWhileVideoIsFlowing() {
        ConnHealth.mediaFlowing = true
        repeat(6) { ConnHealth.fail(home, it * 5_000L) }
        assertEquals(Status.Ok, ConnHealth.status.value)
    }
}
