package app.nimbus.android

import app.nimbus.android.data.Vtt
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/** The cues Nimbus draws itself after a live timing change (Subtitles → Timing) or a download while playing. */
class VttTest {
    private val vtt = "WEBVTT\n\n1\n00:00:01.000 --> 00:00:02.500 line:85%\nHello\n\n00:01:10.250 --> 00:01:12.000\nTwo\n<i>lines</i>\n00:01:12.500 --> 00:01:13.000\nNo gap\n\n"
    private val srt = "1\r\n00:00:03,000 --> 00:00:04,000\r\nSRT line\r\n\r\n2\r\n00:00:05,000 --> 00:00:06,000\r\nNext\r\n"

    @Test fun parsesCues() {
        val c = Vtt.parse(vtt)
        assertEquals(3, c.size)
        assertEquals(1000L, c[0].startMs); assertEquals(2500L, c[0].endMs); assertEquals("Hello", c[0].text)
        assertEquals("Two\n<i>lines</i>", c[1].text)
        assertEquals(72_500L, c[2].startMs)      // a cue straight after another, with no blank line between
    }

    @Test fun parsesSrt() {
        val c = Vtt.parse(srt)
        assertEquals(2, c.size)
        assertEquals(3000L, c[0].startMs); assertEquals("SRT line", c[0].text)
    }

    @Test fun activeFollowsOffset() {
        val c = Vtt.parse(vtt)
        assertEquals(listOf("Hello"), Vtt.active(c, 1500, 0).map { it.text })
        assertTrue(Vtt.active(c, 1500, 1000).isEmpty())                       // moved 1 s later: not on screen yet at 1.5 s
        assertEquals(listOf("Hello"), Vtt.active(c, 2200, 1000).map { it.text })
        assertEquals(listOf("Hello"), Vtt.active(c, 500, -1000).map { it.text })   // moved earlier
        assertTrue(Vtt.active(c, 2500, 0).isEmpty())                          // end is exclusive
    }
}
