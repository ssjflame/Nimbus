package app.nimbus.android

import app.nimbus.android.data.SubShift
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/** The saved subtitle timing fix (server `offset`) is applied on the phone the way the web player's shiftCues does. */
class SubShiftTest {
    private val vtt = "WEBVTT\n\n1\n00:00:01.000 --> 00:00:02.500 line:85%\nHello\n\n00:01:10.250 --> 00:01:12.000\nTwo\nlines\n\n01:00:00.000 --> 01:00:01.000\nLate\n"

    @Test fun later() {
        val out = SubShift.shiftVtt(vtt, 1.5)
        assertTrue(out.startsWith("WEBVTT\n"))
        assertTrue(out.contains("00:00:02.500 --> 00:00:04.000 line:85%\nHello"))      // cue settings are kept
        assertTrue(out.contains("00:01:11.750 --> 00:01:13.500\nTwo\nlines"))
        assertTrue(out.contains("01:00:01.500 --> 01:00:02.500\nLate"))
    }

    @Test fun earlier_dropsCuesThatEndBeforeTheStart_andNeverGoesNegative() {
        val out = SubShift.shiftVtt(vtt, -3.0)
        assertFalse("a cue that would end before 0 goes, with its text", out.contains("Hello"))
        assertTrue(out.contains("00:01:07.250 --> 00:01:09.000\nTwo\nlines"))
        val half = SubShift.shiftVtt(vtt, -1.5)
        assertTrue(half.contains("00:00:00.000 --> 00:00:01.000 line:85%\nHello"))
    }

    @Test fun zero_isUntouched_andShortStampsWork() {
        assertEquals(vtt, SubShift.shiftVtt(vtt, 0.0))
        assertTrue(SubShift.shiftVtt("WEBVTT\n\n00:05.000 --> 00:06.000\nHi\n", 1.0).contains("00:00:06.000 --> 00:00:07.000\nHi"))
    }
}
