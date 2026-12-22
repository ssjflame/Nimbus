package app.nimbus.android

import app.nimbus.android.data.PairLink
import app.nimbus.android.data.Title
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.jsonObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Test

class PairLinkTest {
    private val fp = "ab".repeat(32)

    @Test fun parsesFullLink() {
        val l = PairLink.parse("nimbus://pair?u=http%3A%2F%2F192.168.1.20%3A8080,https://my.host:8443/&c=482%20913&s=srv1&f=$fp")
        assertNotNull(l)
        assertEquals(listOf("http://192.168.1.20:8080", "https://my.host:8443"), l!!.urls)
        assertEquals("482913", l.code); assertEquals("srv1", l.serverId); assertEquals(fp, l.fingerprint)
    }

    @Test fun rejectsBadLinks() {
        assertNull(PairLink.parse("https://example.com/?c=123456"))
        assertNull(PairLink.parse("nimbus://pair?u=http://a:1&c=12345"))
        assertNull(PairLink.parse("nimbus://pair?u=ftp://a&c=123456"))
        assertNull(PairLink.parse("nimbus://pair"))
    }

    @Test fun emptyFingerprintIsNull() {
        assertNull(PairLink.parse("nimbus://pair?u=http://a:1&c=123456&f=")!!.fingerprint)
        assertNull(PairLink.normalizeFingerprint("zz"))
    }

    @Test fun codes() {
        assertEquals("482913", PairLink.normalizeCode("482 913"))
        assertEquals("482913", PairLink.normalizeCode("482-913"))
        assertNull(PairLink.normalizeCode("48291"))
        assertEquals("482913705", PairLink.normalizeCode("482 913 705"))
        assertNull(PairLink.normalizeCode("48291370"))
    }

    @Test fun addresses() {
        assertEquals("http://192.168.1.5:8080", PairLink.normalizeAddress("192.168.1.5"))
        assertEquals("http://mac.local:9000", PairLink.normalizeAddress(" mac.local:9000/ "))
        assertEquals("https://nas.example.com:8443", PairLink.normalizeAddress("https://nas.example.com"))
        assertNull(PairLink.normalizeAddress("")); assertNull(PairLink.normalizeAddress("a b"))
    }

    @Test fun titleParsingIsForgiving() {
        val t = Title.from(Json.parseToJsonElement(
            """{"id":"shows/X","type":"show","title":"X","year":"2019","rating":null,"tmdbId":"42","genres":["Drama",null],
               "available":true,"episodes":[{"season":1,"episode":2,"title":"Two","videoPath":"shows/X/S01E02.mkv"},{"bad":1}]}""").jsonObject)!!
        assertEquals(2019, t.year); assertEquals(42, t.tmdbId); assertNull(t.rating)
        assertEquals(listOf("Drama"), t.genres); assertEquals(2, t.episodes.size); assertEquals(2, t.episodes[0].episode)
        assertNull(Title.from(Json.parseToJsonElement("""{"title":"no id"}""").jsonObject))
    }
}
