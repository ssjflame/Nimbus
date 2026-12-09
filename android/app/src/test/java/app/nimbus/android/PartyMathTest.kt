package app.nimbus.android

import app.nimbus.android.data.PartyMath
import app.nimbus.android.data.PartyPlay
import app.nimbus.android.data.PartyView
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.jsonObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class PartyMathTest {
    private fun play(state: String, pos: Double, ref: Double, rate: Double = 1.0) = PartyPlay("t", "", 1, state, "playing", pos, ref, rate, emptyList())

    @Test fun targetFollowsTheSharedClock() {
        assertEquals(10.0, PartyMath.target(play("playing", 10.0, 1000.0), 900.0), 1e-9)     // not started yet
        assertEquals(12.0, PartyMath.target(play("playing", 10.0, 1000.0), 3000.0), 1e-9)
        assertEquals(13.0, PartyMath.target(play("playing", 10.0, 1000.0, 1.5), 3000.0), 1e-9)
        assertEquals(10.0, PartyMath.target(play("paused", 10.0, 1000.0), 9000.0), 1e-9)
    }

    @Test fun smallDriftNudgesBigDriftSeeks() {
        assertEquals(PartyMath.Fix.Rate(1.0), PartyMath.correct(0.01, 1.0, 5.0))
        val behind = PartyMath.correct(-0.1, 1.0, 5.0) as PartyMath.Fix.Rate
        assertTrue(behind.rate > 1.0 && behind.rate <= 1.04)
        val ahead = PartyMath.correct(0.25, 2.0, 5.0) as PartyMath.Fix.Rate
        assertEquals(2.0 * 0.96, ahead.rate, 1e-9)
        assertEquals(PartyMath.Fix.Seek(5.0), PartyMath.correct(0.8, 1.0, 5.0))
    }

    @Test fun clockUsesTheFastestSample() {
        val s = listOf(Triple(0L, 1050.0, 100L), Triple(200L, 1210.0, 220L), Triple(300L, 1400.0, 500L))
        assertEquals(1000.0, PartyMath.offset(s), 1e-9)   // 1210 - (200+220)/2
    }

    @Test fun parsesTheServerView() {
        val o = Json.parseToJsonElement("""{"code":"123456","me":"a","host":true,"canControl":true,"canPick":true,
            "settings":{"anyoneControl":false,"guestsPick":true},"members":[{"id":"a","name":"Ann","host":true,"look":{"color":2,"face":1}}],
            "blocked":false,"play":{"titleId":"m1","epId":"","seq":3,"state":"loading","resume":"paused","pos":12.5,"ref":1000,"rate":1,"waiting":["Bo"]},"version":9}""").jsonObject
        val v = PartyView.from(o)
        assertEquals("123456", v.code); assertTrue(v.guestsPick); assertEquals(2, v.members[0].color)
        assertEquals(listOf("Bo"), v.play.waiting); assertEquals("paused", v.play.resume); assertEquals(9L, v.version)
    }
}
