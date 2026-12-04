package app.nimbus.android

import app.nimbus.android.data.obj
import app.nimbus.android.downloads.DownloadPlan
import app.nimbus.android.prowlarr.AiredEpisode
import app.nimbus.android.prowlarr.Release
import app.nimbus.android.prowlarr.ReleaseFilters
import app.nimbus.android.prowlarr.ReleaseGroup
import app.nimbus.android.prowlarr.ReleasePreset
import app.nimbus.android.prowlarr.ReleaseSort
import app.nimbus.android.prowlarr.ReleaseTags
import app.nimbus.android.prowlarr.isMagnet
import app.nimbus.android.prowlarr.packOf
import app.nimbus.android.prowlarr.sizeText
import kotlinx.serialization.json.Json
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class ReleaseTest {
    private fun rel(title: String, size: Long? = null, seeders: Int? = null, indexer: String = "X", date: String? = null) =
        Release(title, indexer, "torrent", size, seeders, null, date, null, "magnet:?xt=urn:btih:abc123", null)

    @Test fun readsTagsFromCommonNames() {
        val a = ReleaseTags.parse("VisionQuest.S01E03.2160p.DSNP.WEB-DL.DV.HDR10+.DDP5.1.Atmos.H265.MP4-BTM")
        assertEquals("4K", a.resolution); assertEquals("WEB-DL", a.source); assertEquals(listOf("DV", "HDR10+"), a.hdr)
        assertEquals("HEVC", a.codec); assertTrue("Atmos" in a.audio); assertTrue("DD+" in a.audio)
        val b = ReleaseTags.parse("Dune.Part.Two.2024.1080p.BluRay.REMUX.AVC.DTS-HD.MA.7.1-FGT")
        assertEquals("1080p", b.resolution); assertEquals("Remux", b.source); assertTrue(b.hdr.isEmpty()); assertEquals("H.264", b.codec); assertTrue("DTS-HD" in b.audio)
        val c = ReleaseTags.parse("Sherlock S01 720p BluRay x264 AAC")
        assertEquals("720p", c.resolution); assertEquals("BluRay", c.source); assertEquals("H.264", c.codec); assertEquals(listOf("AAC"), c.audio)
        val d = ReleaseTags.parse("Some Home Video")
        assertNull(d.resolution); assertNull(d.source); assertTrue(d.badges.isEmpty())
    }

    @Test fun doesNotMistakeLettersInsideWords() {
        val t = ReleaseTags.parse("Hidden.Words.2019.1080p.WEBRip.x265")   // "dd" inside Hidden, "ts" inside Words
        assertEquals("WEBRip", t.source); assertTrue(t.audio.isEmpty())
    }

    @Test fun parsesServerRowsAndSkipsBrokenOnes() {
        val o = Json.parseToJsonElement("""{"results":[{"title":"A 1080p","indexer":"TPB","size":4930000000,"seeders":297,"magnet":"magnet:?xt=urn:btih:abc"},{"indexer":"no title"},{"title":"B","grab":"g1","size":null}]}""").obj()!!
        val list = Release.list(o)
        assertEquals(2, list.size); assertEquals(297, list[0].seeders); assertTrue(list[0].canDownload); assertEquals("g1", list[1].grab); assertTrue(list[1].canDownload)
        assertFalse(Release("C", "", null, null, null, null, null, null, null, null).canDownload)
    }

    @Test fun parsesGroupsAndEpisodes() {
        val g = Json.parseToJsonElement("""{"groups":[{"key":"all","label":"Complete series (S01–S03)","full":true,"results":[{"title":"Show S01-S03 1080p","chip":"S01–S03 · complete"}]},{"key":"s2","label":"Season 2","full":false,"results":[]}]}""").obj()!!
        val groups = ReleaseGroup.list(g)
        assertEquals(2, groups.size); assertTrue(groups[0].full); assertEquals("S01–S03 · complete", groups[0].results[0].chip); assertFalse(groups[1].full)
        val m = Json.parseToJsonElement("""{"missing":[{"season":3,"episode":2,"title":"Two","airDate":"2026-11-20","new":true},{"season":3,"title":"no number"}]}""").obj()!!
        val eps = AiredEpisode.list(m)
        assertEquals(1, eps.size); assertEquals("S03E02", eps[0].code); assertTrue(eps[0].isNew); assertEquals("s3e2", eps[0].key)
    }

    @Test fun filtersAndSorts() {
        val list = listOf(
            rel("Film 2160p WEB-DL DV HDR Atmos", 20_000_000_000L, 50, "A", "2026-01-02"),
            rel("Film 1080p BluRay x264 DTS", 9_000_000_000L, 300, "B", "2026-01-05"),
            rel("Film 1080p WEB-DL DDP5.1", 4_000_000_000L, 3, "A", "2026-01-01"),
            rel("Film 720p HDTV", 1_000_000_000L, null, "B", null),
        )
        assertEquals(listOf(300, 50, 3, null), ReleaseFilters(sort = ReleaseSort.Seeders).apply(list).map { it.seeders })
        // nothing picked = best quality first
        assertEquals(listOf(50, 300, 3, null), ReleaseFilters().apply(list).map { it.seeders })
        // a pick is a preference: the matches first, then the next best, nothing hidden
        assertEquals(listOf(300, 3, null, 50), ReleaseFilters(resolution = "1080p").apply(list).map { it.seeders })
        assertEquals("Film 1080p WEB-DL DDP5.1", ReleaseFilters(resolution = "1080p", source = "WEB-DL").apply(list).first().title)
        // 720p asked, nothing at 720p would still put the next lower before anything higher
        assertEquals(listOf("Film 720p HDTV", "Film 1080p BluRay x264 DTS"), ReleaseFilters(resolution = "720p").apply(list).take(2).map { it.title })
        // "Must match exactly" hides the rest, like before
        assertEquals(2, ReleaseFilters(resolution = "1080p", strict = setOf("resolution")).apply(list).size)
        assertEquals(1, ReleaseFilters(resolution = "1080p", source = "WEB-DL", strict = setOf("resolution", "source")).apply(list).size)
        assertEquals(1, ReleaseFilters(hdr = "DV", strict = setOf("hdr")).apply(list).size); assertEquals(1, ReleaseFilters(hdr = "HDR", strict = setOf("hdr")).apply(list).size); assertEquals(3, ReleaseFilters(hdr = "SDR", strict = setOf("hdr")).apply(list).size)
        assertEquals(1, ReleaseFilters(audio = "Atmos", strict = setOf("audio")).apply(list).size)
        // "Next best" badge: what it falls short of
        val f720 = ReleaseFilters(resolution = "4K", source = "WEB-DL")
        assertEquals(listOf("resolution"), f720.shortOf(list[1].tags)) // BluRay beats WEB-DL: not short
        assertEquals(listOf("resolution", "source"), f720.shortOf(list[3].tags)); assertEquals(emptyList<String>(), f720.shortOf(list[0].tags))
        assertEquals(2, ReleaseFilters(minSeeders = 20).apply(list).size)
        assertEquals(2, ReleaseFilters(maxGb = 5).apply(list).size)
        assertEquals(2, ReleaseFilters(indexer = "A").apply(list).size)
        assertEquals(1_000_000_000L, ReleaseFilters(sort = ReleaseSort.Smallest).apply(list).first().size)
        assertEquals(20_000_000_000L, ReleaseFilters(sort = ReleaseSort.Largest).apply(list).first().size)
        assertEquals("2026-01-05", ReleaseFilters(sort = ReleaseSort.Newest).apply(list).first().date)
        assertEquals(3, ReleaseFilters(minSeeders = 5, maxGb = 15, indexer = "B").moreCount)
        assertFalse(ReleaseFilters().any); assertTrue(ReleaseFilters(minSeeders = 5).any)
    }

    @Test fun preferencesComeBeforeTheChosenSort() {
        // a real search (Project Hail Mary) with 4K + BluRay + HDR10+ picked and "Most seeders": the 4K Blu-ray HDR
        // releases lead even with fewer seeders; DV counts as HDR and a remux as a Blu-ray
        val list = listOf(
            rel("Project Hail Mary (2026) [1080p] [WEBRip] [5.1]", 3_100_000_000L, 3758, "TPB", null),
            rel("Project.Hail.Mary.2026.PROPER.HDR.2160p.WEB.h265-GRACE", 29_000_000_000L, 760, "TPB", null),
            rel("Project.Hail.Mary.2026.2160p.WEB-DL.DDP5.1.Atmos.H.265-RDNYB", 25_000_000_000L, 738, "TPB", null),
            rel("Project.Hail.Mary.2026.2160p.UHD.BluRay.Remux.DV.P7.HDR.MULTi.TrueHD.Atmos-BTM", 86_000_000_000L, 479, "TPB", null),
        )
        val f = ReleaseFilters(resolution = "4K", source = "BluRay", hdr = "HDR10+", sort = ReleaseSort.Seeders)
        val out = f.apply(list)
        assertEquals("Project.Hail.Mary.2026.2160p.UHD.BluRay.Remux.DV.P7.HDR.MULTi.TrueHD.Atmos-BTM", out.first().title)
        assertEquals(emptyList<String>(), f.missOf(out.first().tags))
        assertEquals("Project Hail Mary (2026) [1080p] [WEBRip] [5.1]", out.last().title)
        assertTrue(f.missOf(out.last().tags).contains("1080p instead of 4K"))
        assertTrue(f.picked); assertFalse(ReleaseFilters().picked)
    }

    @Test fun packsCodecsAndRememberedFilters() {
        assertEquals("Season pack", packOf("Fool.Night.S03.1080p.WEB-PACK"))
        assertEquals("Single episodes", packOf("Fool.Night.S03E03.2160p.WEB.H265-GRP"))
        assertEquals("Complete series", packOf("Fool.Night.S01-S03.COMPLETE.1080p.BluRay.x265"))
        assertEquals("Complete series", packOf("Fool_Night_Complete_Series_720p"))
        assertEquals("", packOf("A.Film.2020.1080p"))
        // the Rust core's parse wins over the name when it's there
        val o = Json.parseToJsonElement("""{"results":[{"title":"Odd Name","tags":{"pack":"Season pack"}},{"title":"Show S02E01 1080p x265"}]}""").obj()!!
        val list = Release.list(o)
        assertEquals("Season pack", list[0].pack); assertEquals("Single episodes", list[1].pack)
        assertEquals(1, ReleaseFilters(pack = "Season pack").apply(list).size)
        assertEquals("Show S02E01 1080p x265", ReleaseFilters(codec = "HEVC").apply(list).first().title)
        assertEquals(listOf("Show S02E01 1080p x265"), ReleaseFilters(codec = "HEVC", strict = setOf("codec")).apply(list).map { it.title })
        val f = ReleaseFilters(resolution = "4K", pack = "Single episodes", codec = "HEVC", sort = ReleaseSort.Largest, minSeeders = 20, indexer = "TPB", strict = setOf("resolution", "codec"))
        val back = ReleaseFilters.decode(f.encode())
        assertEquals(f.copy(indexer = null), back)
        assertEquals(ReleaseFilters(), ReleaseFilters.decode("resolution=8K;sort=Nope;junk"))
        assertTrue(ReleaseFilters(pack = "Season pack").any); assertEquals(1, ReleaseFilters(codec = "AV1").moreCount)
    }

    @Test fun presets() {
        assertEquals(ReleasePreset.Best, ReleaseFilters().preset)
        val save = ReleasePreset.Save.apply(ReleaseFilters(resolution = "4K", sort = ReleaseSort.Seeders, pack = "Season pack"))
        assertEquals(ReleaseFilters(resolution = "720p", codec = "HEVC", maxGb = 2, sort = ReleaseSort.Seeders, pack = "Season pack"), save)
        assertEquals(ReleasePreset.Save, save.preset)
        assertEquals(ReleasePreset.Balanced, ReleasePreset.Balanced.apply(ReleaseFilters()).preset)
        assertNull(ReleaseFilters(resolution = "4K").preset)
        assertNull(ReleaseFilters(resolution = "1080p", maxGb = 4, strict = setOf("resolution")).preset)
    }

    @Test fun sizesAndMagnets() {
        assertEquals("4.9 GB", sizeText(4_930_000_000L)); assertEquals("700 MB", sizeText(700_000_000L)); assertEquals("—", sizeText(null))
        assertTrue(isMagnet("magnet:?xt=urn:btih:ABCDEF0123&dn=x")); assertTrue(isMagnet("magnet:?xt=urn:btmh:1220abcd"))
        assertFalse(isMagnet("http://example.com/x.torrent")); assertFalse(isMagnet("magnet:?dn=x")); assertFalse(isMagnet(null)); assertFalse(isMagnet("intent://evil"))
    }

    // ---- the "Download X?" sheet
    private val GB = 1_000_000_000L
    private fun plan(show: Boolean = true, count: Int = 12, total: Int = 12, bytes: Long = 8_400_000_000L, unknown: Int = 0, sizing: Boolean = false, free: Long = 21 * 1_000_000_000L, metered: Boolean = false, wifiOnly: Boolean = true) =
        DownloadPlan.of("Sherlock", show, count, total, bytes, unknown, sizing, free, metered, wifiOnly)

    @Test fun planSaysWhatAndHowBig() {
        val p = plan()
        assertEquals("Download all 12 episodes of Sherlock?", p.headline); assertEquals("8.4 GB  ·  21.0 GB free on this device", p.sizeLine)
        assertNull(p.warning); assertFalse(p.blocked); assertEquals("Download 12", p.button)
        assertEquals("Download 3 episodes of Sherlock?", plan(count = 3).headline)
        assertEquals("Download 1 episode of Sherlock?", plan(count = 1, total = 1).headline)
        val film = plan(show = false, count = 1, total = 1, bytes = 14_900_000_000L)
        assertEquals("Download Sherlock?", film.headline); assertEquals("Download", film.button); assertTrue(film.sizeLine.startsWith("14.9 GB"))
    }

    @Test fun planWarnsAndBlocks() {
        val tooBig = plan(bytes = 30 * GB)
        assertTrue(tooBig.blocked); assertTrue(tooBig.warning!!.contains("enough room"))
        assertTrue(plan(bytes = 20 * GB + 600_000_000L).blocked)                       // keeps half a gigabyte spare
        val none = plan(count = 0, bytes = 0)
        assertTrue(none.blocked); assertEquals("Pick what to download", none.headline)
        assertTrue(plan(metered = true, wifiOnly = true).warning!!.contains("Wi-Fi")); assertFalse(plan(metered = true, wifiOnly = true).blocked)
        assertTrue(plan(metered = true, wifiOnly = false).warning!!.contains("mobile data"))
        assertTrue(plan(bytes = 18 * GB).warning!!.contains("less than 5 GB"))
    }

    @Test fun planCopesWithUnknownSizes() {
        assertTrue(plan(bytes = 0, unknown = 12, sizing = true).sizeLine.startsWith("Working out the size"))
        assertTrue(plan(bytes = 0, unknown = 12, sizing = false).sizeLine.startsWith("Size unknown")); assertFalse(plan(bytes = 0, unknown = 12).blocked)
        assertTrue(plan(bytes = 2 * GB, unknown = 3).sizeLine.startsWith("At least 2.0 GB"))
    }
}
