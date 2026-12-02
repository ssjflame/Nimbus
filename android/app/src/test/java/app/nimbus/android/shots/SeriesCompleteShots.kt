package app.nimbus.android.shots

import android.os.Looper
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onRoot
import androidx.test.ext.junit.runners.AndroidJUnit4
import app.nimbus.android.data.Title
import app.nimbus.android.data.obj
import app.nimbus.android.prowlarr.Filters
import app.nimbus.android.prowlarr.Footer
import app.nimbus.android.prowlarr.PlanView
import app.nimbus.android.prowlarr.SeriesFilter
import app.nimbus.android.prowlarr.SeriesPreset
import app.nimbus.android.prowlarr.SeriesUi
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

/** Renders of "Complete this series" with the best-available plan: presets, quality summary, storage block, Next best picks. */
@RunWith(AndroidJUnit4::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(sdk = [34])
class SeriesCompleteShots {
    @get:Rule val rule = createComposeRule()

    private fun shot(name: String, content: @Composable () -> Unit) {
        rule.mainClock.autoAdvance = false
        rule.setContent { NimbusTheme { content() } }
        repeat(6) { rule.mainClock.advanceTimeBy(250); shadowOf(Looper.getMainLooper()).idle() }
        rule.onRoot().captureRoboImage("build/outputs/roborazzi/$name.png")
    }

    private val show = Title.from(Json.parseToJsonElement(
        """{"id":"tmdb:show:7","type":"show","tmdbId":7,"title":"Glass Harbour","year":2019}""",
    ).obj()!!)!!

    private val labels = mapOf(
        "resolution" to listOf("2160p / 4K", "1080p", "720p", "480p"),
        "source" to listOf("BluRay", "WEB-DL", "WEBRip", "HDTV"),
        "range" to listOf("Dolby Vision", "HDR10+", "HDR10", "Any HDR", "SDR"),
        "audio" to listOf("Atmos", "TrueHD", "DTS-HD", "DD+", "AAC"),
    )

    private fun pick(title: String, kind: String, covers: String, gb: Double, seeds: Int, res: String, src: String, short: Boolean = false) = """
        {"title":"$title","kind":"$kind","covers":"$covers","size":${(gb * 1e9).toLong()},"seeders":$seeds,"indexer":"Indexer One",
         "short":${if (short) "[[2,5]]" else "[]"},"tags":{"resolution":["$res"],"source":["$src"],"codec":["HEVC"]}}"""

    private fun state(fits: Boolean) = Json.parseToJsonElement("""
        {"job":"j1","phase":"ready","freeSpace":${if (fits) 900000000000 else 60000000000},"qbt":{"ready":true},"filter":{},"overrides":[],"skip":[],
         "plan":{"torrents":3,"totalSize":${(if (fits) 74.8 else 118.0).let { (it * 1e9).toLong() }},
          "counts":{"missing":43,"planned":42,"busy":0,"unmatched":1},
          "quality":{"text":"38 episodes in 4K, 4 in 1080p, 1 not found","groups":[
             {"label":"2160p / 4K","count":38,"covers":"Seasons 1, 3 and most of 2","short":false,"episodes":[]},
             {"label":"1080p","count":4,"why":"no 4K release exists","covers":"S02E05–S02E08","short":true,"episodes":[[2,5],[2,6],[2,7],[2,8]]}]},
          "storage":${if (fits) """{"fits":true}""" else """{"fits":false,"needs":118000000000,"free":60000000000,"options":[
             {"text":"Smaller files (HEVC/AV1), same quality","bytes":71000000000,"fits":false,"filter":{"codec":"HEVC"}},
             {"text":"1080p for seasons 2 and 3","bytes":52000000000,"fits":true,"filter":{"resolution":"1080p"}},
             {"text":"Pick another place to download to","bytes":118000000000,"fits":true,"filter":{}}]}"""},
          "unmatched":[{"season":3,"episode":9}],
          "picks":[${pick("Glass.Harbour.S01.2160p.WEB-DL.DV.HDR.DDP5.1.H265-NMB", "Season pack", "S01 · 10 episodes", 41.2, 211, "2160p / 4K", "WEB-DL")},
                   ${pick("Glass.Harbour.S02E01-E04.2160p.WEB-DL.H265", "Single episodes", "S02E01–E04", 14.6, 88, "2160p / 4K", "WEB-DL")},
                   ${pick("Glass Harbour S02E05-E08 1080p BluRay x265", "Single episodes", "S02E05–E08", 6.1, 140, "1080p", "BluRay", short = true)}],
          "seasons":[{"season":1,"missing":10,"filled":10,"picks":[0]},{"season":2,"missing":8,"filled":8,"picks":[1,2]},{"season":3,"missing":25,"filled":24,"picks":[]}],
          "busy":[]}}""").obj()

    private fun ui(fits: Boolean, filter: SeriesFilter = SeriesFilter()) = SeriesUi(show).apply {
        labels = this@SeriesCompleteShots.labels
        packs = listOf("Complete series", "Season pack", "Single episodes")
        loading = false
        this.filter = filter
        state = state(fits)
    }

    @Composable
    private fun Screen(u: SeriesUi) {
        Column(Modifier.fillMaxSize().background(Nimbus.Bg)) {
            Filters(u) {}
            Box(Modifier.weight(1f)) { PlanView(u, onFix = {}, onSearchMore = {}) }
            u.state?.let { Footer(u, it, onSend = {}, onAgain = {}, onDone = {}) }
        }
    }

    @Test @Config(qualifiers = "w412dp-h915dp-420dpi") fun phone_40_sercomp_best_available() = shot("phone_40_sercomp_best_available") { Screen(ui(fits = true)) }
    @Test @Config(qualifiers = "w412dp-h915dp-420dpi") fun phone_41_sercomp_storage() = shot("phone_41_sercomp_storage") { Screen(ui(fits = false)) }
    @Test @Config(qualifiers = "w412dp-h915dp-420dpi") fun phone_42_sercomp_save_space() = shot("phone_42_sercomp_save_space") { Screen(ui(fits = true, filter = SeriesFilter().preset(SeriesPreset.Save))) }
    @Test @Config(qualifiers = "w344dp-h882dp-420dpi") fun outer_sercomp_storage() = shot("stress_07_outer_sercomp_storage") { Screen(ui(fits = false)) }
    @Test @Config(qualifiers = "w840dp-h900dp-420dpi") fun fold_07_sercomp() = shot("fold_07_sercomp_unfolded") { Screen(ui(fits = true)) }
}
