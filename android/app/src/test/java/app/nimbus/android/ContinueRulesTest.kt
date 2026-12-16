package app.nimbus.android

import app.nimbus.android.data.ContinueRules
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class ContinueRulesTest {
    private fun e(t: Double, at: Long, w: Double? = null, d: Double = 3000.0) = buildJsonObject {
        put("t", t); put("d", d); put("at", at); if (w != null) put("w", w)
    }

    @Test fun realPlayCounts() {
        assertEquals(60.0, ContinueRules.watchedDelta(e(100.0, 0), 160.0, 60_000), 0.001)
    }

    @Test fun seekingForwardDoesNotCount() {
        assertEquals(0.0, ContinueRules.watchedDelta(e(100.0, 0), 2000.0, 10_000), 0.001)
        assertEquals(0.0, ContinueRules.watchedDelta(e(500.0, 0), 100.0, 10_000), 0.001)
    }

    @Test fun accumulates() {
        assertEquals(1560.0, ContinueRules.watched(e(100.0, 0, w = 1500.0), 160.0, 3000.0, 60_000), 0.001)
        assertEquals(0.0, ContinueRules.watched(null, 160.0, 3000.0, 60_000), 0.001)
    }

    @Test fun halfRule() {
        assertFalse(ContinueRules.halfWatched(e(2500.0, 0, w = 60.0)))      // a minute: not yet
        assertTrue(ContinueRules.halfWatched(e(2500.0, 0, w = 200.0)))      // over two minutes really watched
        assertTrue(ContinueRules.halfWatched(e(1600.0, 0, w = 1501.0)))
        assertTrue(ContinueRules.halfWatched(e(1600.0, 0)))      // legacy entry without w
        assertFalse(ContinueRules.halfWatched(null))
    }

    @Test fun finishNeedsHalf() {
        assertFalse(ContinueRules.mayFinish(e(10.0, 0, w = 10.0), 10.0, 3000.0))
        assertTrue(ContinueRules.mayFinish(e(10.0, 0, w = 10.0), 1600.0, 3000.0))
        assertTrue(ContinueRules.mayFinish(e(10.0, 0), 0.0, 3000.0))
    }

    @Test fun hiddenSwitch() {
        assertEquals("pref/cwoff.t1", ContinueRules.hiddenKey("t1"))
        assertTrue(ContinueRules.hidden(JsonPrimitive("1")))
        assertFalse(ContinueRules.hidden(JsonPrimitive("")))
        assertFalse(ContinueRules.hidden(null))
    }
}
