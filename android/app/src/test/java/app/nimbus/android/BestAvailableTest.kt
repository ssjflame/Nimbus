package app.nimbus.android

import app.nimbus.android.data.obj
import app.nimbus.android.prowlarr.Release
import app.nimbus.android.prowlarr.ReleaseFilters
import app.nimbus.android.prowlarr.SeriesFilter
import app.nimbus.android.prowlarr.SeriesPreset
import app.nimbus.android.ui.main.pickThree
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** Filters as preferences: best available at or below the pick, presets, strict, and what goes to the server. */
class BestAvailableTest {
    private fun rels(vararg t: Pair<String, Int>): List<Release> =
        Release.list(Json.parseToJsonElement("""{"results":[${t.joinToString(",") { (n, s) -> """{"title":"$n","seeders":$s,"size":${if ("2160p" in n) 9_000_000_000L else 2_000_000_000L},"magnet":"magnet:?xt=urn:btih:ABC$s"}""" }}]}""").obj()!!)

    @Test fun getSheetPicksBestAvailable() {
        val list = rels("Show S02E01 720p HDTV" to 900, "Show S02E01 2160p WEB-DL" to 20, "Show S02E01 1080p WEB-DL" to 50)
        // nothing picked: the highest quality first, not the most seeded
        assertEquals("Show S02E01 2160p WEB-DL", pickThree(list).first().first.title)
        assertEquals("Best match for your filters", pickThree(list).first().second)
        // 1080p asked, it exists
        assertEquals("Show S02E01 1080p WEB-DL", pickThree(list, ReleaseFilters(resolution = "1080p")).first().first.title)
        // 1080p asked, only 720p and 4K exist: the next best below, flagged
        val no1080 = list.filter { "1080p" !in it.title }
        val first = pickThree(no1080, ReleaseFilters(resolution = "1080p")).first()
        assertEquals("Show S02E01 720p HDTV", first.first.title)
        assertTrue(first.second.startsWith("Closest to your filters (720p instead of 1080p"))
    }

    @Test fun seriesFilterPresetsAndStrict() {
        assertEquals(SeriesPreset.Best, SeriesFilter().preset)
        val save = SeriesFilter(mapOf("resolution" to "2160p / 4K", "pack" to "Season packs")).preset(SeriesPreset.Save)
        assertEquals(SeriesPreset.Save, save.preset)
        assertEquals("Season packs", save["pack"])  // presets keep the download mix
        val j = save.json()
        assertEquals(JsonPrimitive(true), j["smaller"]); assertEquals(JsonPrimitive(1.5), j["maxSize"]); assertEquals(JsonPrimitive("720p"), j["resolution"])
        // strict only for keys with a pick, sent as an array
        val s = SeriesFilter(mapOf("resolution" to "1080p")).strict("resolution", true).strict("source", true)
        assertEquals(setOf("resolution"), s.strict)
        assertEquals(JsonArray(listOf(JsonPrimitive("resolution"))), s.json()["strict"])
        assertNull(s.preset)
        // round trip through the server's echo
        val back = SeriesFilter.from(Json.parseToJsonElement("""{"resolution":"1080p","strict":["resolution"],"maxTotal":15,"smaller":false,"maxSize":1.5}""").obj())
        assertEquals(setOf("resolution"), back.strict); assertEquals("15", back["maxTotal"]); assertNull(back["smaller"]); assertEquals("1.5", back["maxSize"])
        assertEquals(SeriesPreset.Balanced, SeriesFilter(mapOf("resolution" to "1080p", "maxSize" to "4")).preset)
    }
}
