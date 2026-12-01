package app.nimbus.android

import app.nimbus.android.local.NameParser
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class NameParserTest {
    private fun film(path: String, title: String, year: Int?) {
        val p = NameParser.parse(path) ?: throw AssertionError("$path not recognised")
        assertTrue("$path should be a film", !p.show); assertEquals(path, title, p.title); assertEquals(path, year, p.year)
    }
    private fun ep(path: String, show: String, s: Int, e: Int, epTitle: String? = null) {
        val p = NameParser.parse(path) ?: throw AssertionError("$path not recognised")
        assertTrue("$path should be an episode", p.show); assertEquals(path, show, p.title); assertEquals(path, s, p.season); assertEquals(path, e, p.episode)
        if (epTitle != null) assertEquals(path, epTitle, p.episodeTitle)
    }

    @Test fun films() {
        film("Dune (2021).mkv", "Dune", 2021)
        film("movies/Dune (2021)/Dune (2021).mkv", "Dune", 2021)
        film("The.Long.Orbit.2013.1080p.BluRay.x265-GRP.mkv", "The Long Orbit", 2013)
        film("Blade Runner 2049 (2017) [2160p HDR].mp4", "Blade Runner 2049", 2017)
        film("2001 A Space Odyssey (1968).mkv", "2001 A Space Odyssey", 1968)
        film("Kill Bill Vol. 1 (2003).mkv", "Kill Bill Vol. 1", 2003)
        film("Heat (1995)/heat.remux.mkv", "Heat", 1995)
        film("Some Home Video.mp4", "Some Home Video", null)
    }

    @Test fun episodes() {
        ep("Fool Night/Season 1/Fool Night S01E02.mkv", "Fool Night", 1, 2)
        ep("Fool.Night.S01E01.1080p.WEB.H264.mkv", "Fool Night", 1, 1, "")
        ep("shows/South Park/Season 10/South Park - S10E04 - Cartoon Wars (2).mkv", "South Park", 10, 4, "Cartoon Wars (2)")
        ep("Sherlock/Sherlock 1x03 The Great Game.mkv", "Sherlock", 1, 3, "The Great Game")
        ep("[Group] Frieren - 07 (1080p) [ABCD1234].mkv", "Frieren", 1, 7)
        ep("Dexter Resurrection (2025)/Season 1/03 - Backseat Driver.mkv", "Dexter Resurrection", 1, 3, "Backseat Driver")
        ep("Show/Specials/Show S00E01 Pilot.mkv", "Show", 0, 1)
        ep("Show.S02E05E06.720p.mkv", "Show", 2, 5)
        ep("Show/Season 2/Episode 9.mkv", "Show", 2, 9)
    }

    @Test fun ignored() {
        assertNull(NameParser.parse("notes.txt"))
        assertNull(NameParser.parse("Dune (2021)/sample.mkv"))
        assertNull(NameParser.parse("Dune (2021)/Dune.sample.mkv"))
    }
}
