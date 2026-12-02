package app.nimbus.android

import app.nimbus.android.data.EncodeQueue
import app.nimbus.android.data.Http
import app.nimbus.android.data.LibPerms
import app.nimbus.android.data.ReviewItem
import app.nimbus.android.data.groupReview
import app.nimbus.android.data.obj
import app.nimbus.android.data.parseFileTitle
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** Library management on Android: permissions from /api/auth/state, review grouping, file names, the shrink queue's shape. */
class LibraryApiTest {
    private fun json(s: String) = Http.json.parseToJsonElement(s).obj()!!

    @Test fun perms_comeFromThisDevice_thenThePerson_thenTheRole() {
        val member = LibPerms.from(json("""{"user":{"role":"member","perms":{"editLibrary":true}},"device":{"perms":{"editLibrary":false,"upload":true,"convert":true}}}"""))
        assertFalse("this device's narrower permissions win", member.editLibrary)
        assertTrue(member.upload); assertTrue(member.convert); assertFalse(member.delete); assertFalse(member.approve)
        val person = LibPerms.from(json("""{"user":{"role":"member","perms":{"approveRequests":true,"download":true}}}"""))
        assertTrue(person.approve); assertTrue(person.download); assertFalse(person.editLibrary)
        val legacy = LibPerms.from(json("""{"user":{"role":"member","perms":{"canAddToServer":true,"canDeleteFromServer":false}}}"""))
        assertTrue(legacy.editLibrary); assertTrue(legacy.upload); assertFalse(legacy.delete)
        val oldOwner = LibPerms.from(json("""{"user":{"role":"owner"}}"""))
        assertTrue(oldOwner.delete && oldOwner.convert && oldOwner.editLibrary)
        assertFalse(LibPerms.from(json("""{"user":{"role":"member"}}""")).any)
    }

    @Test fun review_groupsTheEpisodesOfOneShowIntoOneQuestion() {
        fun ep(v: String, title: String, s: Int, e: Int) = ReviewItem(v, v.substringAfterLast('/'), json("""{"kind":"episode","title":"$title","season":$s,"episode":$e}"""), emptyList(), null)
        val g = groupReview(listOf(ep("Shows/x/b.mkv", "The Office", 1, 2), ep("Shows/x/a.mkv", "Office", 1, 1),
            ReviewItem("Films/m.mkv", "m.mkv", json("""{"kind":"movie","title":"Heat","year":1995}"""), emptyList(), null)))
        assertEquals(2, g.size)
        assertEquals(listOf("Shows/x/a.mkv", "Shows/x/b.mkv"), g[0].items.map { it.video })   // "The Office" and "Office" are one show, in episode order
        assertTrue(g[0].episodes); assertFalse(g[1].episodes)
    }

    @Test fun fileNames_becomeTitleAndYear() {
        assertEquals("Old Movie" to 1999, parseFileTitle("Old.Movie.1999.1080p.BluRay.x264.mkv"))
        assertEquals("Heat" to 1995, parseFileTitle("Heat (1995).mp4"))
        assertEquals("Some Show" to null, parseFileTitle("Some.Show.S01E02.720p.mkv"))
        assertEquals("plain", parseFileTitle("plain.mkv").first)
    }

    @Test fun shrinkQueue_readsBothServersShape() {
        val q = EncodeQueue.from(json("""{"mode":"balanced","paused":false,
            "running":{"id":"a1","video":"Films/x.mkv","title":"X","state":"running","progress":42.5,"sizes":{"original":4000000000,"estimated":1000000000}},
            "jobs":[{"id":"a1","video":"Films/x.mkv","title":"X","state":"running","progress":42.5},{"id":"b2","video":"Films/y.mkv","title":"Y","state":"queued"}],
            "history":[{"id":"c3","title":"Z","state":"done","sizes":{"original":3000000000,"final":1000000000},"saved":2000000000}]}"""))
        assertEquals("a1", q.current?.id); assertEquals(42, q.current?.progress)
        assertEquals(listOf("b2"), q.queue.map { it.id })
        assertEquals(2_000_000_000L, q.savedTotal)
        assertEquals("balanced", q.mode)
        assertNull(EncodeQueue.from(json("""{"jobs":[],"history":[]}""")).current)
    }
}
