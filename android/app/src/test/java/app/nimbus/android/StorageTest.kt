package app.nimbus.android

import app.nimbus.android.data.etaText
import app.nimbus.android.data.obj
import app.nimbus.android.data.parseStoragePlan
import app.nimbus.android.data.parseStorageState
import app.nimbus.android.data.storageSize
import app.nimbus.android.local.Drive
import app.nimbus.android.local.LocalStorage
import app.nimbus.android.local.parseRange
import kotlinx.serialization.json.Json
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class StorageTest {
    @Test fun driveResumeRange() {
        assertEquals(1048575L, Drive.rangeEnd("bytes=0-1048575"))
        assertEquals(-1L, Drive.rangeEnd(null))       // nothing received yet
        assertEquals(-1L, Drive.rangeEnd("garbage"))
    }

    @Test fun driveQueryQuoting() {
        assertEquals("Ocean\\'s Eleven", Drive.q("Ocean's Eleven"))
        assertEquals("a\\\\b", Drive.q("a\\b"))
    }

    @Test fun driveChunksAreWhole256KiB() = assertEquals(0, Drive.CHUNK % (256 * 1024))

    @Test fun rangeHeader() {
        assertEquals(100L to 199L, parseRange("bytes=100-199"))
        assertEquals(5L to null, parseRange("bytes=5-"))
        assertEquals(null to null, parseRange(null))
        assertEquals(null to null, parseRange("items=1-2"))
        assertEquals(null to null, parseRange("bytes=-500"))     // suffix ranges: the whole file is fine
    }

    @Test fun whereFilesGo() {
        assertEquals("movies/Dune (2021)/Dune.mkv", LocalStorage.relFor("Films/Dune (2021)/Dune.mkv", show = false, subfolders = true))
        assertEquals("shows/Fool Night/S01E01.mkv", LocalStorage.relFor("Series/Fool Night/S01E01.mkv", show = true, subfolders = true))
        assertEquals("Dune (2021)/Dune.mkv", LocalStorage.relFor("Films/Dune (2021)/Dune.mkv", show = false, subfolders = false))
        assertEquals("loose.mkv", LocalStorage.relFor("loose.mkv", show = false, subfolders = false))
    }

    @Test fun readsTheSharedShapes() {
        val s = parseStorageState(Json.parseToJsonElement("""{"available":true,"destinations":[
            {"id":"lib:a","kind":"library","provider":"local","name":"Films","target":"Films","detected":false,"saved":true,"subfolders":false,"libraryRoot":"Films","canKeepInLibrary":true},
            {"id":"drive:x","kind":"cloud","provider":"drive","native":true,"name":"Google Drive","target":"Nimbus (me@example.com)","account":"me@example.com","subfolders":true,"canKeepInLibrary":true}],
            "jobs":{"running":{"id":"j1","title":"Dune","op":"move","dest":{"id":"drive:x","name":"Google Drive"},"state":"running","files":1,"filesDone":0,"bytes":1000,"bytesDone":250,"speed":50,"eta":15,"keepInLibrary":true},
                    "queue":[],"history":[],"paused":false},
            "settings":{"bwlimit":"0"},"phone":{"wifiOnly":true,"chargingOnly":false}}""").obj()!!)
        assertTrue(s.onPhone); assertEquals(true, s.wifiOnly)
        assertEquals(2, s.destinations.size)
        assertTrue(s.destinations[0].isLibrary)
        assertTrue(s.destinations[1].isNativeDrive)
        val j = s.running!!
        assertEquals(0.25f, j.fraction, 0.001f)
        assertTrue(j.line().startsWith("Moving to Google Drive"))
        assertTrue(j.active)
    }

    @Test fun computerServerHasNoPhoneOptions() {
        val s = parseStorageState(Json.parseToJsonElement("""{"available":false,"destinations":[],"jobs":{"running":null,"queue":[],"history":[],"paused":true},"settings":{"bwlimit":"5M"}}""").obj()!!)
        assertFalse(s.onPhone); assertTrue(s.engineMissing); assertTrue(s.paused); assertEquals("5M", s.bwlimit); assertNull(s.running)
    }

    @Test fun planFitsCanBeUnknown() {
        val p = parseStoragePlan(Json.parseToJsonElement("""{"titles":1,"files":3,"bytes":5000000000,"free":null,"fits":null,"canKeepInLibrary":true,"where":"Google Drive › Nimbus/shows","items":[{"id":"shows/X","title":"X","what":"Whole show","files":3,"bytes":5000000000}]}""").obj()!!)
        assertNull(p.fits); assertNull(p.free); assertEquals(3, p.files); assertEquals("Whole show", p.items[0].what)
        val q = parseStoragePlan(Json.parseToJsonElement("""{"titles":1,"files":1,"bytes":10,"free":5,"fits":false,"canKeepInLibrary":false,"where":"","items":[]}""").obj()!!)
        assertEquals(false, q.fits)
    }

    @Test fun sizesAndTimesReadNaturally() {
        assertEquals("7.5 GB", storageSize(7_530_000_000L))
        assertEquals("12 GB", storageSize(12_100_000_000L))
        assertEquals("950 MB", storageSize(950_000_000L))
        assertEquals("4 min", etaText(220))
        assertEquals("under a minute", etaText(20))
        assertEquals("1 h 5 min", etaText(3900))
    }
}
