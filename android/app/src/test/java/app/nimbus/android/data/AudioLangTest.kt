package app.nimbus.android.data

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class AudioLangTest {
    private val tracks = listOf(
        AudioLang.Track("eng", "en", "English · 5.1"),
        AudioLang.Track("jpn-comm", "jpn", "Japanese · Stereo · Commentary"),
        AudioLang.Track("jpn", "ja-JP", "Japanese · 5.1"),
    )

    @Test fun normalises_codes_names_and_tags() {
        assertEquals("jpn", AudioLang.norm("ja"))
        assertEquals("jpn", AudioLang.norm("Japanese"))
        assertEquals("jpn", AudioLang.norm("ja-JP"))
        assertEquals("deu", AudioLang.norm("ger"))
        assertEquals("", AudioLang.norm("und"))
        assertEquals("", AudioLang.norm(null))
    }

    @Test fun original_language_first_by_default() {
        val langs = AudioLang.wanted(AudioLang.Prefs(), "Japanese", listOf("Drama"), "")
        assertEquals(listOf("jpn"), langs)
        assertEquals("jpn", AudioLang.pick(tracks, langs))      // skips the commentary track
    }

    @Test fun anime_keeps_japanese_even_with_english_first() {
        val p = AudioLang.Prefs(order = listOf("eng"))
        assertEquals("jpn", AudioLang.pick(tracks, AudioLang.wanted(p, "Japanese", listOf("Animation"), "")))
        assertEquals("eng", AudioLang.pick(tracks, AudioLang.wanted(p.copy(animeOriginal = false), "Japanese", listOf("Animation"), "")))
        assertEquals("jpn", AudioLang.pick(tracks, AudioLang.wanted(p, "Japanese", listOf("Drama"), "")))
        assertEquals(listOf("kor", "eng"), AudioLang.wanted(p, "Korean", listOf("Drama"), ""))
        assertEquals(listOf("jpn", "eng"), AudioLang.wanted(p, null, listOf("Anime"), ""))
    }

    @Test fun per_show_choice_wins() {
        val p = AudioLang.Prefs(order = listOf("orig"), perShow = mapOf("tv:1" to "eng"))
        assertEquals("eng", AudioLang.pick(tracks, AudioLang.wanted(p, "Japanese", emptyList(), "tv:1")))
        assertEquals("jpn", AudioLang.pick(tracks, AudioLang.wanted(p, "Japanese", emptyList(), "tv:2")))
    }

    @Test fun keeps_default_with_one_track_or_no_match() {
        assertNull(AudioLang.pick(tracks.take(1), listOf("jpn")))
        assertNull(AudioLang.pick(tracks, listOf("kor")))
    }

    @Test fun remembers_and_caps() {
        val m = AudioLang.remember(emptyMap(), "tv:5", "ja")
        assertEquals(mapOf("tv:5" to "jpn"), m)
        assertNull(AudioLang.remember(mapOf("tv:5" to "jpn"), "tv:5", "jpn"))
        assertNull(AudioLang.remember(emptyMap(), "", "jpn"))
        val big = (1..400).associate { "tv:$it" to "eng" }
        val after = AudioLang.remember(big, "tv:999", "jpn")!!
        assertEquals(400, after.size); assertFalse("tv:1" in after); assertTrue("tv:999" in after)
    }

    @Test fun foreign_audio_wants_subtitles() {
        val p = AudioLang.Prefs(subLang = "eng")
        assertTrue(AudioLang.wantsSubs(p, "jpn"))
        assertFalse(AudioLang.wantsSubs(p, "en"))
        assertFalse(AudioLang.wantsSubs(p, null))
        assertFalse(AudioLang.wantsSubs(p.copy(autoSubs = false), "jpn"))
    }
}
