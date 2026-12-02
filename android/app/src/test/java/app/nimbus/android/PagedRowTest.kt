package app.nimbus.android

import app.nimbus.android.data.ApiException
import app.nimbus.android.data.Row
import app.nimbus.android.data.Title
import app.nimbus.android.ui.main.PagedRow
import kotlinx.coroutines.test.runTest
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/** "View more" keeps loading pages: it stopped after the second one and showed the spinner forever. */
class PagedRowTest {
    private fun t(id: Int) = Title.from(JsonObject(mapOf("id" to JsonPrimitive("tmdb-$id"), "title" to JsonPrimitive("Film $id"), "type" to JsonPrimitive("movie"))))!!
    private fun page(n: Int, size: Int = 20) = (1..size).map { t((n - 1) * size + it) }
    private fun row() = Row("genre-movie-28", "Action", page(1).take(8), false)

    @Test fun keepsFetchingWhileTheEndIsStillNear() = runTest {
        // a wide grid: the end of the list stays "near" until 100 titles are loaded. One page (20) is not enough,
        // and nothing changes between pages that a change-only trigger could notice.
        val p = PagedRow(row()); val asked = ArrayList<Int>()
        p.fill({ p.items.size < 100 }, pause = 0) { _, n -> asked.add(n); page(n) to 10 }
        assertEquals(listOf(1, 2, 3, 4, 5), asked)
        assertEquals(100, p.items.size)
        assertEquals(100, p.items.map { it.id }.toSet().size)      // never the same title twice
        assertFalse(p.done); assertFalse(p.failed); assertFalse(p.loading)
    }

    @Test fun tenPagesInARowThenTheRowEnds() = runTest {
        val p = PagedRow(row())
        p.fill({ true }, pause = 0) { _, n -> page(n) to 10 }
        assertEquals(200, p.items.size); assertTrue(p.done)
    }

    @Test fun pagesOfTitlesWeAlreadyHaveDoNotStopIt() = runTest {
        // six pages that repeat page 1 (more than one call's four tries), then new titles
        val p = PagedRow(row())
        p.fill({ p.items.size < 60 }, pause = 0) { _, n -> (if (n <= 6) page(1) else page(n)) to 20 }
        assertTrue(p.items.size >= 60); assertFalse(p.failed)
    }

    @Test fun aFailedPageStopsWithTryAgainAndARetryCarriesOn() = runTest {
        val p = PagedRow(row()); var fail = true
        val fetch: suspend (String, Int) -> Pair<List<Title>, Int> = { _, n -> if (n == 2 && fail) throw java.io.IOException("timeout") else page(n) to 10 }
        p.fill({ p.items.size < 100 }, pause = 0, fetch = fetch)
        assertTrue(p.failed); assertEquals(20, p.items.size)       // what loaded stays on screen
        fail = false; p.more(fetch)                                 // "Try again"
        assertFalse(p.failed); assertEquals(40, p.items.size)
    }

    @Test fun aServerThatCannotPageThisRowEndsQuietly() = runTest {
        val p = PagedRow(row())
        p.fill({ true }, pause = 0) { _, _ -> throw ApiException(400, "Unknown row") }
        assertTrue(p.done); assertFalse(p.failed)
    }
}
