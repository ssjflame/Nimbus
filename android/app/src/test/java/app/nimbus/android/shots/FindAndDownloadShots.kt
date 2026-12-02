package app.nimbus.android.shots

import android.os.Looper
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onRoot
import androidx.compose.ui.unit.dp
import androidx.test.ext.junit.runners.AndroidJUnit4
import app.nimbus.android.data.Title
import app.nimbus.android.data.obj
import app.nimbus.android.downloads.DownloadConfirmContent
import app.nimbus.android.downloads.DownloadItem
import app.nimbus.android.prowlarr.AiredEpisode
import app.nimbus.android.prowlarr.ProwlarrActions
import app.nimbus.android.prowlarr.ProwlarrContent
import app.nimbus.android.prowlarr.ProwlarrUi
import app.nimbus.android.prowlarr.Release
import app.nimbus.android.prowlarr.ReleaseFilters
import app.nimbus.android.prowlarr.ReleaseGroup
import app.nimbus.android.prowlarr.SaveTarget
import app.nimbus.android.prowlarr.SaveTargets
import app.nimbus.android.ui.theme.Nimbus
import app.nimbus.android.ui.theme.NimbusTheme
import com.github.takahirom.roborazzi.captureRoboImage
import kotlinx.serialization.json.Json
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode

/** Renders of the Prowlarr finder and the "Download X?" sheet, drawn from fixed state (no server needed). */
@RunWith(AndroidJUnit4::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(sdk = [34])
class FindAndDownloadShots {
    @get:Rule val rule = createComposeRule()

    private fun shot(name: String, content: @Composable () -> Unit) {
        rule.mainClock.autoAdvance = false
        rule.setContent { NimbusTheme { content() } }
        repeat(6) { rule.mainClock.advanceTimeBy(250); shadowOf(Looper.getMainLooper()).idle() }
        rule.onRoot().captureRoboImage("build/outputs/roborazzi/$name.png")
    }

    private fun title(show: Boolean) = Title.from(Json.parseToJsonElement(
        """{"id":"tmdb:${if (show) "show" else "movie"}:7","type":"${if (show) "show" else "movie"}","tmdbId":7,"title":"${if (show) "Glass Harbour" else "The Long Orbit"}","year":2025}""",
    ).obj()!!)!!

    private fun rel(name: String, gb: Double, seeds: Int, indexer: String, chip: String? = null, magnet: Boolean = true) =
        Release(name, indexer, "torrent", (gb * 1e9).toLong(), seeds, 4, "2026-11-2${seeds % 9}", null, if (magnet) "magnet:?xt=urn:btih:abc123" else null, if (magnet) null else "g1", chip)

    private val films = listOf(
        rel("The.Long.Orbit.2025.2160p.WEB-DL.DV.HDR10+.DDP5.1.Atmos.H265-NMB", 21.4, 412, "Indexer One"),
        rel("The Long Orbit 2025 1080p BluRay REMUX AVC DTS-HD MA 5.1-FRAME", 31.0, 188, "Indexer Two", magnet = false),
        rel("The.Long.Orbit.2025.1080p.WEB-DL.DDP5.1.H.264-NMB", 6.2, 951, "Indexer One"),
        rel("The Long Orbit (2025) 720p WEBRip x265 AAC", 1.4, 77, "Indexer Three"),
        rel("The.Long.Orbit.2025.2160p.UHD.BluRay.HDR.TrueHD.7.1.Atmos.x265-ORB", 58.9, 64, "Indexer Two"),
    )
    private val noActions = object : ProwlarrActions {
        override fun close() {} ; override fun search() {} ; override fun loadEpisodes() {} ; override fun searchEpisode(e: AiredEpisode) {} ; override fun loadComplete() {}
        override fun pick(r: Release) {} ; override fun send(target: SaveTarget, r: Release, anyway: Boolean) {} ; override fun connectVpnAndSend(target: SaveTarget, r: Release) {}
        override fun openOnPhone(r: Release) {} ; override fun openVpnSettings() {} ; override fun request() {}
    }

    @Test @Config(qualifiers = "w412dp-h915dp-420dpi") fun phone_20_find_search() = shot("phone_20_find_search") {
        ProwlarrContent(ProwlarrUi(title(false), false).apply { results = films; filters = ReleaseFilters(resolution = null) }, noActions)
    }

    @Test @Config(qualifiers = "w412dp-h915dp-420dpi") fun phone_21_find_save_to() = shot("phone_21_find_save_to") {
        ProwlarrContent(ProwlarrUi(title(false), false).apply {
            results = films; picking = films[0]; phoneVpn = false
            targets = SaveTargets(listOf(SaveTarget("local", "Jordan's MacBook Pro", true, 182_000_000_000L), SaveTarget("d2", "Living-room NAS", false, 3_400_000_000_000L)), "local")
        }, noActions)
    }

    private fun saving(vpn: Boolean, many: Boolean) = ProwlarrUi(title(false), false).apply {
        results = films; picking = films[0]; phoneVpn = vpn
        val more = if (many) (1..6).map { SaveTarget("x$it", "Office PC $it", false, 90_000_000_000L * it) } else emptyList()
        targets = SaveTargets(listOf(SaveTarget("local", "Jordan's MacBook Pro", true, 182_000_000_000L), SaveTarget("d2", "Living-room NAS", false, 3_400_000_000_000L)) + more, "local")
        if (many) chosen = setOf("phone", "local", "d2")
    }
    @Test @Config(qualifiers = "w840dp-h900dp-420dpi") fun fold_06_find_save_to() = shot("fold_06_find_save_to_unfolded") { ProwlarrContent(saving(true, false), noActions) }
    @Test @Config(qualifiers = "w412dp-h915dp-420dpi") fun phone_26_find_save_to_many() = shot("phone_26_find_save_to_many") { ProwlarrContent(saving(false, true), noActions) }
    @Test @Config(qualifiers = "w412dp-h915dp-420dpi") fun phone_27_find_more_filters() = shot("phone_27_find_more_filters") {
        ProwlarrContent(ProwlarrUi(title(false), false).apply { results = films; filters = ReleaseFilters(minSeeders = 20); moreFilters = true }, noActions)
    }
    @Test @Config(qualifiers = "w412dp-h915dp-420dpi") fun phone_28_find_vpn_refused() = shot("phone_28_find_vpn_refused") {
        ProwlarrContent(saving(true, false).apply { vpnRefused = targets!!.targets[0] }, noActions)
    }

    @Test @Config(qualifiers = "w412dp-h915dp-420dpi") fun phone_22_find_episodes() = shot("phone_22_find_episodes") {
        val eps = (5 downTo 1).map { AiredEpisode(2, it, "Chapter ${it + 6}", "2026-11-1$it", it >= 4) } + (6 downTo 1).map { AiredEpisode(1, it, "Chapter $it", "2025-03-0$it", false) }
        ProwlarrContent(ProwlarrUi(title(true), true).apply {
            mode = 1; episodes = eps; episodeBusy = setOf("s2e4")
            episodeResults = mapOf("s2e5" to listOf(
                rel("Glass.Harbour.S02E05.2160p.WEB-DL.DV.HDR.DDP5.1.Atmos.H265-NMB", 4.9, 297, "Indexer One"),
                rel("Glass.Harbour.S02E05.1080p.WEB-DL.DDP5.1.H.264-NMB", 1.8, 512, "Indexer One"),
                rel("Glass Harbour S02E05 720p WEBRip x265", 0.6, 91, "Indexer Three"),
                rel("Glass Harbour 2x05 1080p HDTV", 1.1, 12, "Indexer Two"),
            ))
        }, noActions)
    }

    @Test @Config(qualifiers = "w412dp-h915dp-420dpi") fun phone_23_find_complete() = shot("phone_23_find_complete") {
        ProwlarrContent(ProwlarrUi(title(true), false).apply {
            groups = listOf(
                ReleaseGroup("all", "Complete series (S01–S02)", true, listOf(
                    rel("Glass.Harbour.S01-S02.COMPLETE.1080p.BluRay.x265.DTS-HD", 48.0, 133, "Indexer Two", chip = "S01–S02 · complete"),
                    rel("Glass Harbour Season 1-2 720p WEB-DL AAC", 14.2, 58, "Indexer Three", chip = "S01–S02 · complete"),
                )),
                ReleaseGroup("s2", "Season 2", false, listOf(rel("Glass.Harbour.S02.2160p.WEB-DL.DV.HDR.DDP5.1.Atmos-NMB", 39.5, 204, "Indexer One", chip = "S02 · 5 of 8"))),
                ReleaseGroup("s1", "Season 1", true, listOf(rel("Glass.Harbour.S01.1080p.BluRay.REMUX.AVC.TrueHD.5.1", 96.0, 41, "Indexer Two", chip = "S01 · complete"))),
            )
        }, noActions)
    }

    // the same filter bar over Complete seasons: 4K only hides the 1080p/720p packs and says so per group
    @Test @Config(qualifiers = "w412dp-h915dp-420dpi") fun phone_29_find_complete_filtered() = shot("phone_29_find_complete_filtered") {
        ProwlarrContent(ProwlarrUi(title(true), false).apply {
            filters = ReleaseFilters(resolution = "4K", pack = "Season pack")
            groups = listOf(
                ReleaseGroup("all", "Complete series (S01–S02)", true, listOf(
                    rel("Glass.Harbour.S01-S02.COMPLETE.1080p.BluRay.x265.DTS-HD", 48.0, 133, "Indexer Two", chip = "S01–S02 · complete"),
                )),
                ReleaseGroup("s2", "Season 2", false, listOf(rel("Glass.Harbour.S02.2160p.WEB-DL.DV.HDR.DDP5.1.Atmos-NMB", 39.5, 204, "Indexer One", chip = "S02 · 5 of 8"))),
            )
        }, noActions)
    }

    @Test @Config(qualifiers = "w840dp-h900dp-420dpi") fun fold_05_find_search() = shot("fold_05_find_search_unfolded") {
        ProwlarrContent(ProwlarrUi(title(false), false).apply { results = films }, noActions)
    }

    private val season = (1..8).map { DownloadItem("shows/Glass Harbour/S02E0$it.mkv", "$it. Chapter ${it + 6}", "${41 + it}m", "S2 E$it · Chapter ${it + 6}") }
    @Composable private fun Sheet(content: @Composable () -> Unit) = Box(Modifier.fillMaxSize().background(Nimbus.Bg), contentAlignment = Alignment.BottomCenter) {
        Box(Modifier.background(Nimbus.Surface).padding(top = 20.dp)) { content() }
    }

    @Test @Config(qualifiers = "w412dp-h915dp-420dpi") fun phone_24_download_season() = shot("phone_24_download_season") {
        Sheet {
            DownloadConfirmContent("Glass Harbour", true, season, season.map { it.videoPath }.toSet() - season[6].videoPath, season.associate { it.videoPath to 1_050_000_000L + it.label.length * 9_000_000L },
                sizing = false, free = 21_000_000_000L, metered = false, wifiOnly = true, onToggle = { }, onAll = { }, onConfirm = { }, onCancel = { })
        }
    }

    @Test @Config(qualifiers = "w412dp-h915dp-420dpi") fun phone_25_download_film_no_room() = shot("phone_25_download_film_no_room") {
        val film = listOf(DownloadItem("movies/The Long Orbit/film.mkv", "The Long Orbit", "", "2025"))
        Sheet {
            DownloadConfirmContent("The Long Orbit", false, film, setOf(film[0].videoPath), mapOf(film[0].videoPath to 14_900_000_000L),
                sizing = false, free = 9_200_000_000L, metered = true, wifiOnly = true, onToggle = { }, onAll = { }, onConfirm = { }, onCancel = { })
        }
    }
}
