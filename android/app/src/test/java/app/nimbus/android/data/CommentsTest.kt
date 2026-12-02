package app.nimbus.android.data

import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class CommentsTest {
    @Test fun threadsMatchTheWeb() {
        val film = Comments.thread(603, false, "The Matrix", 1999)!!
        assertEquals("nimbus-tmdb-movie-603", film.id)
        assertEquals("https://nimbus.invalid/t/movie/603", film.url)
        assertEquals("The Matrix (1999)", film.title)
        val show = Comments.thread(1399, true, "Game of Thrones", 2011)!!
        assertEquals("nimbus-tmdb-tv-1399", show.id)
        val ep = Comments.thread(1399, true, "Game of Thrones", null, 1, 9, "Baelor")!!
        assertEquals("nimbus-tmdb-tv-1399-s1e9", ep.id)
        assertEquals("https://nimbus.invalid/t/tv/1399/s1e9", ep.url)
        assertEquals("Game of Thrones · S1:E9 “Baelor”", ep.title)
        assertNull(Comments.thread(null, false, "No id"))
        assertNull(Comments.thread(0, false, "No id"))
    }

    @Test fun paramsOnlySafeCharacters() {
        val t = Comments.thread(1399, true, "Rock & Roll <b>", null, 2, 3, "\"Quotes\"")!!
        val p = Comments.params("my-nimbus", t)!!
        assertTrue(p, Regex("^[A-Za-z0-9%._~=&-]+$").matches(p))
        assertTrue(p.startsWith("s=my-nimbus&id=nimbus-tmdb-tv-1399-s2e3&url=https%3A%2F%2Fnimbus.invalid"))
        assertNull(Comments.params("Bad Name", t))
        assertNull(Comments.params("", t))
        assertTrue(Comments.shortnameOk("") && Comments.shortnameOk("a-1") && !Comments.shortnameOk("-a") && !Comments.shortnameOk("a b"))
    }

    @Test fun configFromServer() {
        val c = CommentsConfig.from(buildJsonObject { put("available", true); put("reason", JsonNull); put("shortname", "x"); put("canChange", false); put("enabled", true); put("hideRestricted", true) })
        assertTrue(c.available); assertEquals("x", c.shortname); assertFalse(c.canChange); assertFalse(c.unsupported)
        val kid = CommentsConfig.from(buildJsonObject { put("available", false); put("reason", "restricted"); put("shortname", JsonNull); put("canChange", false) })
        assertFalse(kid.available); assertEquals("restricted", kid.reason); assertNull(kid.shortname); assertTrue(kid.enabled)
        assertTrue(CommentsConfig.UNSUPPORTED.unsupported)
        @Suppress("UNUSED_VARIABLE") val p = JsonPrimitive(1)
    }
}
