package app.nimbus.android

import app.nimbus.android.data.BrowseFilter
import app.nimbus.android.data.FilterOptions
import app.nimbus.android.data.Title
import app.nimbus.android.data.VideoVersion
import app.nimbus.android.ui.main.activityDay
import app.nimbus.android.ui.main.activityMillis
import app.nimbus.android.ui.main.toggleAudioLang
import app.nimbus.android.ui.main.versionLabel
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/** Browse filters, the Watching settings helpers and the title page's version label (Android parity with the web). */
class BrowseFilterTest {
    private fun title(id: String, show: Boolean = false, year: Int? = 2015, genres: List<String> = emptyList(), cert: String? = null,
                      rating: Double? = null, runtime: Int? = null, available: Boolean = true, released: Boolean = true) = Title(
        id = id, type = if (show) "show" else "movie", tmdbId = 1, title = id, year = year, description = "", genres = genres,
        poster = null, backdrop = null, card = null, logo = null, rating = rating, ageRating = cert, available = available, videoPath = null,
        runtime = runtime, released = released, recommended = false, reason = null, episodes = emptyList(),
    )

    @Test fun genres_cycleIncludeExcludeClear_likeTheWeb() {
        var f = BrowseFilter()
        f = f.cycleGenre("Horror"); assertEquals(listOf("Horror"), f.genres)
        f = f.cycleGenre("Horror"); assertEquals(emptyList<String>(), f.genres); assertEquals(listOf("Horror"), f.exclude)
        f = f.cycleGenre("Horror"); assertFalse(f.active)
        f = f.cycleSub("heist").cycleSub("heist"); assertEquals(listOf("heist"), f.subsEx)
    }

    @Test fun params_matchTheWebQuery() {
        val f = BrowseFilter(type = "movie", genres = listOf("Science Fiction"), certs = listOf("12", "15"), score = 7, runtime = "lt90",
            lang = "ja", status = listOf("released", "upcoming"), franchise = "mcu").toggleDecade("1990")
        val p = f.params()
        assertTrue(p, p.contains("genres=Science%20Fiction"))
        assertTrue(p, p.contains("cert=12%2C15"))
        assertTrue(p, p.contains("from=1990") && p.contains("to=1999"))
        assertTrue(p, p.contains("score=7") && p.contains("runtime=lt90") && p.contains("lang=ja") && p.contains("franchise=mcu"))
        assertTrue(p, p.contains("status=released%2Cupcoming"))
        assertTrue(f.catalogPath(3).startsWith("/api/catalog/filter?type=movie&sort=popular&page=3&"))
        assertTrue(f.libraryPath().startsWith("/api/library/filter?"))
        assertEquals("/api/library/filter", BrowseFilter().libraryPath())
        assertEquals(10, f.count)
    }

    @Test fun decades_toggleAndOlder() {
        val f = BrowseFilter().toggleDecade("old")
        assertEquals("" to "1969", f.yFrom to f.yTo)
        assertTrue(f.decadeOn("old"))
        assertFalse(f.toggleDecade("old").active)
    }

    @Test fun localMatch_tvGenreNames() {
        // TMDB TV genres are "Action & Adventure" / "Sci-Fi & Fantasy": the film-style names still match them
        assertTrue(BrowseFilter(genres = listOf("Action")).matches(title("a", show = true, genres = listOf("Action & Adventure", "Animation"))))
        assertTrue(BrowseFilter(genres = listOf("Science Fiction")).matches(title("b", show = true, genres = listOf("Sci-Fi & Fantasy"))))
        assertFalse(BrowseFilter(exclude = listOf("Fantasy")).matches(title("c", show = true, genres = listOf("Sci-Fi & Fantasy"))))
        assertFalse(BrowseFilter(genres = listOf("Horror")).matches(title("d", show = true, genres = listOf("Action & Adventure"))))
    }

    @Test fun localMatch_isLenient_onlyRejectsOnDataTheTitleHas() {
        val f = BrowseFilter(genres = listOf("Horror"), certs = listOf("15"))
        assertTrue(f.matches(title("a", genres = listOf("Horror", "Drama"), cert = "15")))
        assertTrue(f.matches(title("unknown")))                                     // no genres, no rating: kept
        assertFalse(f.matches(title("b", genres = listOf("Comedy"))))
        assertFalse(f.matches(title("c", genres = listOf("Horror"), cert = "PG")))
        assertTrue(BrowseFilter(certs = listOf("12")).matches(title("d", cert = "PG-13")))    // normalised like the web
        assertFalse(BrowseFilter(exclude = listOf("Horror")).matches(title("e", genres = listOf("horror"))))
        assertFalse(BrowseFilter(type = "show").matches(title("f")))
        assertFalse(BrowseFilter(runtime = "lt30").matches(title("g", runtime = 20)))       // an episode length hides films
        assertTrue(BrowseFilter(runtime = "lt90").matches(title("h", runtime = 85)))
        assertFalse(BrowseFilter(score = 8).matches(title("i", rating = 6.5)))
        assertFalse(BrowseFilter(status = listOf("upcoming")).matches(title("j")))
        assertTrue(BrowseFilter(status = listOf("upcoming")).matches(title("k", available = false, released = false)))
        assertFalse(BrowseFilter(yFrom = "2020").matches(title("l", year = 2015)))
    }

    @Test fun options_mergeSubGenresIntoOneAlphabeticalList() {
        val o = Json.parseToJsonElement("""{"genres":["Mystery","War","Comedy"],"subgenres":[{"key":"whodunit","name":"Mystery / Whodunit"},
            {"key":"war","name":"War"},{"key":"heist","name":"Heist"}],"languages":[{"code":"ja","name":"Japanese"}],
            "countries":[{"code":"GB","name":"United Kingdom"}]}""").jsonObject
        val f = FilterOptions.from(o)
        assertEquals(listOf("Comedy", "Heist", "Mystery", "War", "Whodunit"), f.genres.map { it.name })
        assertTrue(f.genres.first { it.name == "Whodunit" }.sub)
        assertEquals(listOf("ja" to "Japanese"), f.languages)
        assertEquals(listOf("GB" to "UK"), f.countries)
        assertEquals(FilterOptions.DEFAULT, FilterOptions.from(null))
    }

    @Test fun audioOrder_addsToTheEnd_andNeverEmpties() {
        assertEquals(listOf("orig", "jpn"), toggleAudioLang(listOf("orig"), "jpn"))
        assertEquals(listOf("jpn"), toggleAudioLang(listOf("orig", "jpn"), "orig"))
        assertEquals(listOf("jpn"), toggleAudioLang(listOf("jpn"), "jpn"))
    }

    @Test fun activityTimes_secondsOrMillis_andDays() {
        fun ev(t: String): JsonObject = Json.parseToJsonElement("""{"t":$t}""").jsonObject
        assertEquals(1_700_000_000_000L, activityMillis(ev("1700000000")))
        assertEquals(1_700_000_000_123L, activityMillis(ev("1700000000123")))
        val now = System.currentTimeMillis()
        assertEquals("Today", activityDay(now, now))
        assertEquals("Yesterday", activityDay(now - 86_400_000L, now))
    }

    @Test fun versionLabel_readsLikeTheWeb() {
        assertEquals("4K · Mac (this server) · 12 GB", versionLabel(VideoVersion("x", "a.mkv", true, device = "Mac", quality = "4K", size = 12_300_000_000L, here = true)))
        assertEquals("Original · NAS", versionLabel(VideoVersion("x", "b.mkv", true, device = "NAS")))
    }
}
