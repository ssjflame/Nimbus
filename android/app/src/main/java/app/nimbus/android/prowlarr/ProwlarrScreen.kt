// The Prowlarr release search screen (search, filters, pick and download). Calls go through ProwlarrApi.kt.

package app.nimbus.android.prowlarr

import app.nimbus.android.ui.tv.tvField
import android.content.ActivityNotFoundException
import android.content.Context
import android.content.Intent
import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import android.net.Uri
import android.provider.Settings
import androidx.compose.animation.Crossfade
import androidx.compose.foundation.LocalIndication
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.interaction.collectIsFocusedAsState
import androidx.compose.foundation.selection.toggleable
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.outlined.Shield
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.semantics.Role
import app.nimbus.android.ui.pressScale
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.IntrinsicSize
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.systemBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyListScope
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.filled.Check
import androidx.compose.material.icons.filled.KeyboardArrowDown
import androidx.compose.material.icons.filled.Search
import androidx.compose.material.icons.outlined.FileDownload
import androidx.compose.material.icons.outlined.Info
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import app.nimbus.android.NimbusApp
import app.nimbus.android.data.Title
import app.nimbus.android.ui.theme.Nimbus
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch

/** Everything the Prowlarr screen shows. A plain state holder so the screen can be drawn without a server (tests, renders). */
class ProwlarrUi(val title: Title, owned: Boolean) {
    /** 0 = Search, 1 = Episodes, 2 = Complete seasons. A show that isn't on the server opens on Complete seasons. */
    var mode by mutableStateOf(if (title.isShow && !owned) 2 else 0)
    var query by mutableStateOf(title.title)
    var busy by mutableStateOf(false)
    var error by mutableStateOf<String?>(null)
    var results by mutableStateOf<List<Release>?>(null)
    var filters by mutableStateOf(ReleaseFilters())
    var moreFilters by mutableStateOf(false)
    var episodes by mutableStateOf<List<AiredEpisode>?>(null)
    var episodeResults by mutableStateOf<Map<String, List<Release>>>(emptyMap())
    var episodeBusy by mutableStateOf<Set<String>>(emptySet())
    var openSeason by mutableStateOf<Int?>(null)
    var expanded by mutableStateOf<Set<String>>(emptySet())
    var groups by mutableStateOf<List<ReleaseGroup>?>(null)
    var picking by mutableStateOf<Release?>(null)
    var targets by mutableStateOf<SaveTargets?>(null)
    var sending by mutableStateOf(false)
    /** The ticked places in the Download popup (PHONE_TARGET or a target id). null = not touched yet: the default applies. */
    var chosen by mutableStateOf<Set<String>?>(null)
    /** The download went out: the button shows its tick for a moment before the popup closes. */
    var sent by mutableStateOf(false)
    /** Set when the server refused because its VPN is off: offer "connect and retry" / "download anyway". */
    var vpnRefused by mutableStateOf<SaveTarget?>(null)
    var phoneVpn by mutableStateOf(true)
    var canRequest by mutableStateOf(title.tmdbId != null)
    var toast by mutableStateOf<String?>(null)

    /** Every release behind the current tab (what "More filters" counts and offers indexers from). */
    fun shownReleases(): List<Release>? = when (mode) {
        0 -> results
        1 -> episodeResults.values.flatten().takeIf { episodeResults.isNotEmpty() }
        else -> groups?.flatMap { it.results }
    }
}

interface ProwlarrActions {
    fun close()
    fun search()
    fun loadEpisodes()
    fun searchEpisode(e: AiredEpisode)
    fun loadComplete()
    fun pick(r: Release)
    fun send(target: SaveTarget, r: Release, anyway: Boolean)
    /** Sends to every ticked server or linked device, then hands it to this phone's torrent app when that is ticked too. */
    fun download(r: Release, targets: List<SaveTarget>, phone: Boolean) {}
    fun connectVpnAndSend(target: SaveTarget, r: Release)
    fun openOnPhone(r: Release)
    fun openVpnSettings()
    fun request()
}

private val Clear = Brush.linearGradient(listOf(Color.Transparent, Color.Transparent))

@Composable
private fun Badge(text: String, strong: Boolean = false) {
    Text(
        text, Modifier.border(1.dp, if (strong) Nimbus.Sky else Nimbus.Faint, RoundedCornerShape(4.dp)).padding(horizontal = 5.dp, vertical = 1.dp),
        color = if (strong) Nimbus.Sky else Nimbus.Dim, fontSize = 10.sp, fontWeight = FontWeight.SemiBold, maxLines = 1,
    )
}

@Composable
private fun NextBest(text: String = "Next best") {
    Text(
        text, Modifier.background(Nimbus.Sky.copy(alpha = 0.18f), RoundedCornerShape(4.dp)).padding(horizontal = 5.dp, vertical = 1.dp),
        color = Nimbus.Text, fontSize = 10.sp, fontWeight = FontWeight.SemiBold,
    )
}

@Composable
private fun BestMatch() {
    Text(
        "Best match", Modifier.background(Color(0x2E46C878), RoundedCornerShape(4.dp)).padding(horizontal = 5.dp, vertical = 1.dp),
        color = Color(0xFF7BE3A4), fontSize = 10.sp, fontWeight = FontWeight.SemiBold, maxLines = 1,
    )
}

@Composable
private fun SmallDownload(enabled: Boolean, onClick: () -> Unit) = AccentButton("Download", Icons.Outlined.FileDownload, enabled = enabled, compact = true, onClick = onClick)

/** One result: the release name wraps, small quality badges, then size · seeders · indexer and the Download button. */
@OptIn(ExperimentalLayoutApi::class)
@Composable
fun ReleaseRow(r: Release, short: List<String> = emptyList(), picked: Boolean = false, onDownload: () -> Unit) {
    Column(Modifier.fillMaxWidth().padding(vertical = 10.dp)) {
        Text(r.title, color = Nimbus.Text, fontSize = 14.sp, lineHeight = 19.sp, fontWeight = FontWeight.Medium, maxLines = 3, overflow = TextOverflow.Ellipsis)
        val badges = r.tags.badges
        if (badges.isNotEmpty() || r.chip != null || short.isNotEmpty() || picked) {
            Spacer(Modifier.height(6.dp))
            FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                r.chip?.let { Badge(it, strong = true) }
                // not what you picked, but the best there is for it (filters are preferences unless set to match exactly)
                if (short.isNotEmpty()) NextBest(short.joinToString(" · ")) else if (picked) BestMatch()
                badges.forEach { Badge(it) }
            }
        }
        Spacer(Modifier.height(8.dp))
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(
                listOfNotNull(sizeText(r.size).takeIf { it != "—" }, r.seeders?.let { "$it seeding" }, r.indexer.takeIf { it.isNotBlank() }).joinToString("  ·  "),
                Modifier.weight(1f), color = Nimbus.Faint, fontSize = 12.sp, maxLines = 1, overflow = TextOverflow.Ellipsis,
            )
            Spacer(Modifier.width(10.dp))
            SmallDownload(r.canDownload, onDownload)
        }
    }
}

@Composable
private fun ChipMenu(label: String, value: String?, options: List<String>, anyLabel: String = "Any", onPick: (String?) -> Unit) {
    var open by remember { mutableStateOf(false) }
    Box {
        Row(
            Modifier.clip(RoundedCornerShape(50)).background(if (value != null) Nimbus.Sky.copy(alpha = 0.16f) else Color.Transparent)
                .border(1.dp, if (value != null) Nimbus.Sky else Nimbus.Line, RoundedCornerShape(50)).clickable { open = true }.padding(start = 13.dp, end = 8.dp, top = 8.dp, bottom = 8.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Text(label, color = Nimbus.Faint, fontSize = 13.sp)
            Spacer(Modifier.width(6.dp))
            Text(value ?: anyLabel, color = Nimbus.Text, fontSize = 13.sp, fontWeight = FontWeight.SemiBold, maxLines = 1)
            Icon(Icons.Filled.KeyboardArrowDown, null, tint = Nimbus.Dim, modifier = Modifier.size(18.dp))
        }
        DropdownMenu(expanded = open, onDismissRequest = { open = false }) {
            if (anyLabel.isNotEmpty()) DropdownMenuItem(text = { Text(anyLabel) }, onClick = { open = false; onPick(null) })
            options.forEach { o -> DropdownMenuItem(text = { Text(o) }, onClick = { open = false; onPick(o) }) }
        }
    }
}

@Composable
private fun Tabs(labels: List<String>, selected: Int, onPick: (Int) -> Unit) {
    Row(Modifier.horizontalScroll(rememberScrollState()).padding(horizontal = 20.dp), horizontalArrangement = Arrangement.spacedBy(20.dp)) {
        labels.forEachIndexed { i, l ->
            val sel = i == selected
            Column(Modifier.clickable(interactionSource = remember { MutableInteractionSource() }, indication = null) { onPick(i) }.width(IntrinsicSize.Max)) {
                Text(l, color = if (sel) Color.White else Nimbus.Faint, fontWeight = FontWeight.Bold, fontSize = 15.sp, maxLines = 1)
                Spacer(Modifier.height(6.dp))
                Box(Modifier.fillMaxWidth().height(3.dp).clip(RoundedCornerShape(2.dp)).background(if (sel) Nimbus.Accent else Clear))
            }
        }
    }
}

@Composable
private fun Hint(text: String, modifier: Modifier = Modifier) {
    Text(text, modifier.fillMaxWidth().padding(horizontal = 20.dp, vertical = 24.dp), color = Nimbus.Dim, fontSize = 14.sp, lineHeight = 20.sp)
}

@Composable
private fun Busy() {
    Box(Modifier.fillMaxWidth().padding(28.dp), contentAlignment = Alignment.Center) { CircularProgressIndicator(Modifier.size(26.dp), color = Nimbus.Sky, strokeWidth = 2.5.dp) }
}

private fun LazyListScope.releases(key: String, list: List<Release>, limit: Int, filters: ReleaseFilters, onDownload: (Release) -> Unit) {
    val shown = list.take(limit)
    val exact = if (filters.picked) shown.count { filters.missOf(it.tags).isEmpty() } else 0
    items(shown.size, key = { i -> "$key#$i" }) { i ->
        Column(Modifier.padding(horizontal = 20.dp)) {
            // "Matches your filters" first, then "Closest alternatives" (only when both kinds are there)
            if (filters.picked && exact in 1 until shown.size && (i == 0 || i == exact)) GroupHeading(if (i == 0) "Matches your filters" else "Closest alternatives")
            ReleaseRow(shown[i], filters.missOf(shown[i].tags), filters.picked) { onDownload(shown[i]) }
        }
    }
}

@Composable
private fun GroupHeading(text: String) {
    Text(text.uppercase(), Modifier.padding(top = 12.dp, bottom = 2.dp), color = Nimbus.Dim, fontSize = 11.sp, fontWeight = FontWeight.Bold, letterSpacing = 0.8.sp)
}

/** The whole screen. Pure UI over `ProwlarrUi`; `ProwlarrScreen` below wires it to the server. */
@Composable
fun ProwlarrContent(ui: ProwlarrUi, actions: ProwlarrActions, modifier: Modifier = Modifier) {
    val t = ui.title
    Box(modifier.fillMaxSize().background(Nimbus.Bg)) {
        Column(Modifier.fillMaxSize()) {
            Row(Modifier.fillMaxWidth().padding(start = 8.dp, end = 20.dp, top = 8.dp, bottom = 6.dp), verticalAlignment = Alignment.CenterVertically) {
                IconButton(onClick = actions::close) { Icon(Icons.AutoMirrored.Filled.ArrowBack, "Back", tint = Nimbus.Text) }
                Column(Modifier.weight(1f)) {
                    Text("Find with Prowlarr", style = MaterialTheme.typography.titleLarge, color = Nimbus.Text, maxLines = 1)
                    Text(listOfNotNull(t.title, t.year?.toString()).joinToString("  ·  "), color = Nimbus.Dim, fontSize = 13.sp, maxLines = 1, overflow = TextOverflow.Ellipsis)
                }
            }
            if (t.isShow) {
                Tabs(listOf("Search", "Episodes", "Complete seasons"), ui.mode) { m ->
                    ui.mode = m; ui.error = null
                    if (m == 1 && ui.episodes == null) actions.loadEpisodes()
                    if (m == 2 && ui.groups == null) actions.loadComplete()
                }
                Spacer(Modifier.height(10.dp))
            }
            when (ui.mode) {
                0 -> SearchMode(ui, actions)
                1 -> EpisodesMode(ui, actions)
                else -> CompleteMode(ui, actions)
            }
        }
        if (ui.moreFilters) MoreFilters(ui)
        ui.picking?.let { TargetPicker(ui, it, actions) }
        ui.toast?.let { msg ->
            LaunchedEffect(msg) { delay(3200); if (ui.toast == msg) ui.toast = null }
            Text(
                msg, Modifier.align(Alignment.BottomCenter).navigationBarsPadding().padding(start = 24.dp, end = 24.dp, bottom = 40.dp).clip(RoundedCornerShape(12.dp)).background(Nimbus.SurfaceHigh).padding(horizontal = 16.dp, vertical = 12.dp),
                color = Nimbus.Text, fontSize = 14.sp,
            )
        }
    }
}

/** One filter bar for every result list on this screen (Search, Episodes, Complete seasons), like the web app. */
@Composable
private fun FilterBar(ui: ProwlarrUi) {
    val f = ui.filters
    if (ui.title.isShow) {
        // quick choices for series; the chips below fine-tune them (each is a preference: best available at or below it)
        Row(Modifier.horizontalScroll(rememberScrollState()).padding(start = 20.dp, end = 20.dp, bottom = 8.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            val cur = f.preset
            ReleasePreset.values().forEach { p -> FilterChip(p.label, cur == p) { ui.filters = p.apply(f).copy(sort = ReleaseSort.Best) } }
        }
    }
    Row(Modifier.horizontalScroll(rememberScrollState()).padding(horizontal = 20.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        ChipMenu("Resolution", f.resolution, ReleaseFilters.Resolutions) { ui.filters = f.copy(resolution = it) }
        ChipMenu("Source", f.source, ReleaseFilters.Sources) { ui.filters = f.copy(source = it) }
        ChipMenu("HDR", f.hdr, ReleaseFilters.Hdrs) { ui.filters = f.copy(hdr = it) }
        ChipMenu("Audio", f.audio, ReleaseFilters.Audios) { ui.filters = f.copy(audio = it) }
        if (ui.title.isShow) ChipMenu("Pack", f.pack, ReleaseFilters.Packs) { ui.filters = f.copy(pack = it) }
        ChipMenu("Sort", f.sort.label, ReleaseSort.values().map { it.label }, anyLabel = "") { l -> ui.filters = f.copy(sort = ReleaseSort.values().firstOrNull { it.label == l } ?: ReleaseSort.Best) }
        FilterChip(if (f.moreCount > 0) "More filters · ${f.moreCount}" else "More filters", f.moreCount > 0) { ui.moreFilters = true }
        if (f.any) Text("Reset", Modifier.clip(RoundedCornerShape(50)).clickable { ui.filters = ReleaseFilters(sort = f.sort) }.padding(horizontal = 10.dp, vertical = 8.dp), color = Nimbus.Sky, fontSize = 13.sp)
    }
}

/** A finder group's releases after the filter bar, or a line saying the filters hid them (with Reset). */
private fun LazyListScope.filtered(ui: ProwlarrUi, key: String, found: List<Release>, limit: Int, onDownload: (Release) -> Unit): List<Release> {
    val kept = ui.filters.apply(found)
    if (found.isNotEmpty() && kept.isEmpty()) item(key = "hid$key") {
        Row(Modifier.fillMaxWidth().padding(horizontal = 20.dp, vertical = 6.dp), verticalAlignment = Alignment.CenterVertically) {
            Text("${found.size} release${if (found.size == 1) "" else "s"} hidden by your filters.", Modifier.weight(1f), color = Nimbus.Faint, fontSize = 13.sp)
            Text("Reset", Modifier.clip(RoundedCornerShape(50)).clickable { ui.filters = ReleaseFilters(sort = ui.filters.sort) }.padding(horizontal = 10.dp, vertical = 6.dp), color = Nimbus.Sky, fontSize = 13.sp)
        }
    }
    releases(key, kept, limit, ui.filters, onDownload)
    return kept
}

@Composable
private fun SearchMode(ui: ProwlarrUi, actions: ProwlarrActions) {
    Row(Modifier.fillMaxWidth().padding(horizontal = 20.dp), verticalAlignment = Alignment.CenterVertically) {
        OutlinedTextField(
            value = ui.query, onValueChange = { ui.query = it }, singleLine = true, modifier = Modifier.tvField().weight(1f),
            placeholder = { Text("Search title") }, shape = RoundedCornerShape(12.dp),
            keyboardOptions = KeyboardOptions(imeAction = ImeAction.Search), keyboardActions = KeyboardActions(onSearch = { actions.search() }),
        )
        Spacer(Modifier.width(10.dp))
        Button(
            onClick = actions::search, enabled = !ui.busy && ui.query.isNotBlank(), modifier = Modifier.height(50.dp), shape = RoundedCornerShape(12.dp),
            colors = ButtonDefaults.buttonColors(containerColor = Color.White, contentColor = Color(0xFF0F1218)), contentPadding = PaddingValues(horizontal = 14.dp),
        ) { Icon(Icons.Filled.Search, "Search", modifier = Modifier.size(22.dp)) }
    }
    Spacer(Modifier.height(10.dp))
    FilterBar(ui)
    val f = ui.filters
    val all = ui.results
    val shown = remember(all, f) { all?.let { f.apply(it) } }
    when {
        ui.busy -> Busy()
        ui.error != null -> Hint(ui.error ?: "")
        shown == null -> Hint("Search every indexer you've set up in Prowlarr. Edit the title if it needs a year or a different spelling.")
        shown.isEmpty() -> Hint(if (all.isNullOrEmpty()) "Nothing found for “${ui.query}”. Try a shorter title." else "Nothing matches these filters. ${all.size} result${if (all.size == 1) "" else "s"} hidden.")
        else -> LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(bottom = 72.dp)) {
            item(key = "count") { Text("${shown.size} of ${all?.size ?: shown.size} results", Modifier.padding(start = 20.dp, top = 12.dp), color = Nimbus.Faint, fontSize = 12.sp) }
            releases("s", shown, 200, f, actions::pick)
        }
    }
}

@Composable
private fun EpisodesMode(ui: ProwlarrUi, actions: ProwlarrActions) {
    val eps = ui.episodes
    when {
        ui.error != null -> Hint(ui.error ?: "")
        eps == null -> Busy()
        eps.isEmpty() -> Hint("Every aired episode is already on the server.")
        else -> Column(Modifier.fillMaxSize()) {
            FilterBar(ui)
            Spacer(Modifier.height(6.dp))
            val seasons = eps.map { it.season }.distinct().sortedDescending()
            val open = ui.openSeason ?: seasons.first()
            LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(bottom = 72.dp)) {
                seasons.forEach { sn ->
                    val list = eps.filter { it.season == sn }
                    item(key = "season$sn") {
                        Row(Modifier.fillMaxWidth().clickable { ui.openSeason = if (open == sn) -1 else sn }.padding(horizontal = 20.dp, vertical = 12.dp), verticalAlignment = Alignment.CenterVertically) {
                            Text(if (sn == 0) "Specials" else "Season $sn", Modifier.weight(1f), color = Nimbus.Text, fontWeight = FontWeight.Bold, fontSize = 16.sp)
                            Text("${list.size} episode${if (list.size == 1) "" else "s"}", color = Nimbus.Faint, fontSize = 12.sp)
                        }
                    }
                    if (open == sn) list.forEach { e ->
                        val found = ui.episodeResults[e.key]
                        item(key = "ep${e.key}") {
                            Row(Modifier.fillMaxWidth().padding(start = 20.dp, end = 12.dp, top = 4.dp, bottom = 4.dp), verticalAlignment = Alignment.CenterVertically) {
                                Column(Modifier.weight(1f)) {
                                    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                        Text(e.code, color = Nimbus.Dim, fontSize = 13.sp, fontWeight = FontWeight.SemiBold)
                                        if (e.isNew) Badge("NEW", strong = true)
                                    }
                                    Text(e.title.ifBlank { "Episode ${e.episode}" }, color = Nimbus.Text, fontSize = 14.sp, maxLines = 1, overflow = TextOverflow.Ellipsis)
                                }
                                when {
                                    e.key in ui.episodeBusy -> CircularProgressIndicator(Modifier.padding(end = 14.dp).size(20.dp), color = Nimbus.Sky, strokeWidth = 2.dp)
                                    found == null -> TextButton(onClick = { actions.searchEpisode(e) }) { Text("Search", color = Nimbus.Sky, fontWeight = FontWeight.SemiBold) }
                                    else -> Text("${found.size} found", Modifier.padding(end = 12.dp), color = Nimbus.Faint, fontSize = 12.sp)
                                }
                            }
                        }
                        if (found != null) {
                            if (found.isEmpty()) item(key = "none${e.key}") { Text("No release of this episode yet.", Modifier.padding(horizontal = 20.dp, vertical = 6.dp), color = Nimbus.Faint, fontSize = 13.sp) }
                            val more = e.key in ui.expanded
                            val kept = filtered(ui, "e${e.key}", found, if (more) 30 else 3, actions::pick)
                            if (kept.size > 3 && !more) item(key = "more${e.key}") {
                                TextButton(onClick = { ui.expanded = ui.expanded + e.key }, modifier = Modifier.padding(horizontal = 8.dp)) { Text("Show ${kept.size - 3} more", color = Nimbus.Sky) }
                            }
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun CompleteMode(ui: ProwlarrUi, actions: ProwlarrActions) {
    val groups = ui.groups
    when {
        ui.error != null -> Hint(ui.error ?: "")
        groups == null -> Busy()
        groups.isEmpty() -> Hint("No complete seasons found. Try the Search tab, or the Episodes tab for single episodes.")
        else -> Column(Modifier.fillMaxSize()) {
          FilterBar(ui)
          Spacer(Modifier.height(6.dp))
          LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(bottom = 72.dp)) {
            groups.forEach { g ->
                item(key = "g${g.key}") {
                    Row(Modifier.fillMaxWidth().padding(start = 20.dp, end = 20.dp, top = 18.dp, bottom = 2.dp), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                        Text(g.label, color = Nimbus.Text, fontWeight = FontWeight.Bold, fontSize = 16.sp)
                        if (!g.full) Badge("partial")
                    }
                }
                val more = g.key in ui.expanded
                val kept = filtered(ui, "g${g.key}", g.results, if (more) 40 else 3, actions::pick)
                if (kept.size > 3 && !more) item(key = "gm${g.key}") {
                    TextButton(onClick = { ui.expanded = ui.expanded + g.key }, modifier = Modifier.padding(horizontal = 8.dp)) { Text("Show ${kept.size - 3} more", color = Nimbus.Sky) }
                }
            }
          }
        }
    }
}

enum class ActionState { Idle, Busy, Done }

/** The app's "do it" button: accent gradient, press animation, and a spinner → tick while the work happens. */
@Composable
fun AccentButton(
    text: String, icon: ImageVector?, modifier: Modifier = Modifier, enabled: Boolean = true, state: ActionState = ActionState.Idle, compact: Boolean = false, onClick: () -> Unit,
) {
    val src = remember { MutableInteractionSource() }
    val focused by src.collectIsFocusedAsState()
    val shape = RoundedCornerShape(if (compact) 10.dp else 12.dp)
    val live = enabled || state != ActionState.Idle
    Box(
        modifier.height(if (compact) 38.dp else 50.dp).pressScale(src).clip(shape)
            .background(if (live) Nimbus.Accent else SolidColor(Nimbus.SurfaceHigh))
            .border(if (focused) 2.dp else 1.dp, if (focused) Color.White else Color.White.copy(alpha = if (live) 0.14f else 0f), shape)
            .clickable(interactionSource = src, indication = LocalIndication.current, enabled = enabled && state == ActionState.Idle, role = Role.Button, onClick = onClick)
            .padding(horizontal = if (compact) 13.dp else 20.dp),
        contentAlignment = Alignment.Center,
    ) {
        Crossfade(state, label = "button") { s ->
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.Center) {
                val tint = if (live) Color.White else Nimbus.Faint
                when (s) {
                    ActionState.Busy -> CircularProgressIndicator(Modifier.size(if (compact) 18.dp else 22.dp), color = Color.White, strokeWidth = 2.5.dp)
                    ActionState.Done -> {
                        Icon(Icons.Filled.Check, null, tint = Color.White, modifier = Modifier.size(if (compact) 18.dp else 22.dp))
                        if (!compact) { Spacer(Modifier.width(8.dp)); Text("Sent", color = Color.White, fontSize = 15.sp, fontWeight = FontWeight.SemiBold) }
                    }
                    else -> {
                        if (icon != null) { Icon(icon, null, tint = tint, modifier = Modifier.size(if (compact) 17.dp else 20.dp)); Spacer(Modifier.width(if (compact) 5.dp else 8.dp)) }
                        Text(text, color = tint, fontSize = if (compact) 13.sp else 15.sp, fontWeight = FontWeight.SemiBold, maxLines = 1)
                    }
                }
            }
        }
    }
}

/** The quieter button that sits beside or under an AccentButton. */
@Composable
fun SoftButton(text: String, modifier: Modifier = Modifier, strong: Boolean = false, onClick: () -> Unit) {
    val src = remember { MutableInteractionSource() }
    val focused by src.collectIsFocusedAsState()
    val shape = RoundedCornerShape(12.dp)
    Box(
        modifier.height(46.dp).pressScale(src).clip(shape).background(if (strong) Nimbus.SurfaceHigh else Color.Transparent)
            .border(if (focused) 2.dp else 1.dp, if (focused) Color.White else if (strong) Nimbus.Line else Color.Transparent, shape)
            .clickable(interactionSource = src, indication = LocalIndication.current, role = Role.Button, onClick = onClick).padding(horizontal = 16.dp),
        contentAlignment = Alignment.Center,
    ) { Text(text, color = if (strong) Nimbus.Text else Nimbus.Dim, fontSize = 14.sp, fontWeight = FontWeight.Medium, maxLines = 1) }
}

private val Warn = Color(0xFFFFC857)

/** "VPN off · Open settings": a small pill, not a button the size of the screen. */
@Composable
private fun VpnChip(onClick: () -> Unit) {
    Row(
        Modifier.clip(RoundedCornerShape(50)).background(Warn.copy(alpha = 0.12f)).border(1.dp, Warn.copy(alpha = 0.45f), RoundedCornerShape(50))
            .clickable(role = Role.Button, onClick = onClick).padding(start = 9.dp, end = 12.dp, top = 6.dp, bottom = 6.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Icon(Icons.Outlined.Shield, null, tint = Warn, modifier = Modifier.size(15.dp)); Spacer(Modifier.width(6.dp))
        Text("VPN off", color = Warn, fontSize = 12.sp, fontWeight = FontWeight.SemiBold)
        Text("  ·  Open settings", color = Nimbus.Text, fontSize = 12.sp)
    }
}

/**
 * A centred popup: dimmed screen, a rounded card that never grows past 80% of the height (its middle scrolls), and it
 * keeps clear of the system bars and the keyboard on both of a foldable's screens.
 */
@Composable
private fun Popup(onClose: () -> Unit, header: @Composable ColumnScope.() -> Unit, footer: @Composable ColumnScope.() -> Unit, body: @Composable ColumnScope.() -> Unit) {
    BoxWithConstraints(
        Modifier.fillMaxSize().background(Color(0xB3000000)).clickable(interactionSource = remember { MutableInteractionSource() }, indication = null, onClick = onClose)
            .navigationBarsPadding().imePadding().padding(horizontal = 20.dp, vertical = 16.dp),
        contentAlignment = Alignment.Center,
    ) {
        val shape = RoundedCornerShape(20.dp)
        Column(
            Modifier.widthIn(max = if (maxWidth >= 600.dp) 480.dp else 420.dp).fillMaxWidth().heightIn(max = maxHeight * 0.8f).clip(shape).background(Nimbus.Surface).border(1.dp, Nimbus.Line, shape)
                .clickable(interactionSource = remember { MutableInteractionSource() }, indication = null) { }.padding(20.dp),
        ) {
            header()
            Column(Modifier.weight(1f, fill = false).verticalScroll(rememberScrollState())) { body() }
            footer()
        }
    }
}

@Composable
private fun FilterChip(text: String, selected: Boolean, onClick: () -> Unit) {
    Text(
        text, Modifier.clip(RoundedCornerShape(50)).background(if (selected) Nimbus.Sky.copy(alpha = 0.16f) else Color.Transparent).border(1.dp, if (selected) Nimbus.Sky else Nimbus.Line, RoundedCornerShape(50))
            .clickable(onClick = onClick).padding(horizontal = 13.dp, vertical = 8.dp),
        color = if (selected) Color.White else Nimbus.Text, fontSize = 13.sp, fontWeight = if (selected) FontWeight.SemiBold else FontWeight.Normal, maxLines = 1,
    )
}

@Composable
private fun OptionLine(label: String, options: List<Pair<String, Int>>, value: Int, onPick: (Int) -> Unit) {
    Text(label, color = Nimbus.Dim, fontSize = 13.sp)
    Spacer(Modifier.height(8.dp))
    // wraps instead of hiding options past the dialog's edge ("Under 4…")
    FlowRowOf(options) { (text, v) -> FilterChip(text, v == value) { onPick(v) } }
    Spacer(Modifier.height(16.dp))
}

@Composable
private fun MoreFilters(ui: ProwlarrUi) {
    val f = ui.filters
    Popup(
        onClose = { ui.moreFilters = false },
        header = {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text("More filters", Modifier.weight(1f), style = MaterialTheme.typography.titleMedium, color = Nimbus.Text)
                if (f.moreCount > 0) Text("Reset", Modifier.clip(RoundedCornerShape(50)).clickable { ui.filters = f.copy(minSeeders = 0, maxGb = 0, indexer = null, codec = null, strict = emptySet()) }.padding(horizontal = 10.dp, vertical = 6.dp), color = Nimbus.Sky, fontSize = 13.sp)
            }
            Spacer(Modifier.height(14.dp))
        },
        footer = {
            Spacer(Modifier.height(4.dp))
            val n = remember(ui.mode, ui.results, ui.episodeResults, ui.groups, f) { ui.shownReleases()?.let { f.apply(it).size } }
            AccentButton(if (n == null) "Done" else "Show $n result" + (if (n == 1) "" else "s"), null, Modifier.fillMaxWidth()) { ui.moreFilters = false }
        },
    ) {
        OptionLine("Seeders", listOf("Any" to 0, "5+" to 5, "20+" to 20, "50+" to 50), f.minSeeders) { ui.filters = f.copy(minSeeders = it) }
        OptionLine(if (ui.title.isShow) "Max size per file" else "Size", listOf("Any" to 0, "Under 2 GB" to 2, "Under 5 GB" to 5, "Under 15 GB" to 15, "Under 40 GB" to 40), f.maxGb) { ui.filters = f.copy(maxGb = it) }
        Text("Video codec", color = Nimbus.Dim, fontSize = 13.sp)
        Spacer(Modifier.height(8.dp))
        FlowRowOf(listOf<String?>(null) + ReleaseFilters.Codecs) { c -> FilterChip(c ?: "Any", f.codec == c) { ui.filters = f.copy(codec = c) } }
        Spacer(Modifier.height(16.dp))
        val picked = listOf("resolution" to f.resolution, "source" to f.source, "hdr" to f.hdr, "audio" to f.audio, "codec" to f.codec).filter { it.second != null }
        if (picked.isNotEmpty()) {
            Text("Must match exactly", color = Nimbus.Dim, fontSize = 13.sp)
            Text("Otherwise you get the best available at or below what you picked.", color = Nimbus.Faint, fontSize = 12.sp, lineHeight = 16.sp)
            Spacer(Modifier.height(8.dp))
            FlowRowOf(picked) { (k, v) -> FilterChip(v!!, k in f.strict) { ui.filters = f.copy(strict = if (k in f.strict) f.strict - k else f.strict + k) } }
            Spacer(Modifier.height(16.dp))
        }
        val indexers = remember(ui.mode, ui.results, ui.episodeResults, ui.groups) { ui.shownReleases().orEmpty().map { it.indexer }.filter { it.isNotBlank() }.distinct().sorted() }
        if (indexers.size > 1) {
            Text("Indexer", color = Nimbus.Dim, fontSize = 13.sp)
            Spacer(Modifier.height(8.dp))
            FlowRowOf((listOf<String?>(null) + indexers)) { ix -> FilterChip(ix ?: "Any", f.indexer == ix) { ui.filters = f.copy(indexer = ix) } }
            Spacer(Modifier.height(12.dp))
        }
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun <T> FlowRowOf(items: List<T>, item: @Composable (T) -> Unit) {
    FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) { items.forEach { item(it) } }
}

/** One place a download can go, with a tick box. */
@Composable
private fun CheckRow(title: String, detail: String, checked: Boolean, enabled: Boolean = true, onToggle: () -> Unit) {
    val shape = RoundedCornerShape(12.dp)
    Row(
        Modifier.fillMaxWidth().padding(vertical = 4.dp).clip(shape).background(if (checked) Nimbus.SurfaceHigh else Color.Transparent).border(1.dp, if (checked) Nimbus.Sky.copy(alpha = 0.55f) else Nimbus.Line, shape)
            .toggleable(value = checked, enabled = enabled, role = Role.Checkbox, onValueChange = { onToggle() }).padding(horizontal = 14.dp, vertical = 11.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Box(
            Modifier.size(22.dp).clip(RoundedCornerShape(7.dp)).background(if (checked) Nimbus.Accent else Clear).border(1.5.dp, if (checked) Color.Transparent else Nimbus.Faint, RoundedCornerShape(7.dp)),
            contentAlignment = Alignment.Center,
        ) { if (checked) Icon(Icons.Filled.Check, null, tint = Color.White, modifier = Modifier.size(16.dp)) }
        Spacer(Modifier.width(12.dp))
        Column(Modifier.weight(1f)) {
            Text(title, color = if (enabled) Nimbus.Text else Nimbus.Faint, fontSize = 15.sp, fontWeight = FontWeight.SemiBold, maxLines = 1, overflow = TextOverflow.Ellipsis)
            if (detail.isNotBlank()) Text(detail, color = Nimbus.Faint, fontSize = 12.sp, lineHeight = 16.sp)
        }
    }
}

/** The id the tick list uses for "this phone" (its own torrent app), next to the servers' and linked devices' ids. */
const val PHONE_TARGET = "phone"

/** What is ticked when the popup opens: this phone when the release can be opened here, otherwise the usual server. */
fun defaultTargets(r: Release, targets: SaveTargets): Set<String> = when {
    isMagnet(r.magnet) -> setOf(PHONE_TARGET)
    targets.targets.isEmpty() -> emptySet()
    else -> setOf((targets.targets.firstOrNull { it.id == targets.default } ?: targets.targets.first()).id)
}

/** "Download": tick where it should go (this phone's torrent app, the server, linked devices), then one button. */
@Composable
private fun TargetPicker(ui: ProwlarrUi, r: Release, actions: ProwlarrActions) {
    val close = { if (!ui.sending && !ui.sent) { ui.picking = null; ui.vpnRefused = null; ui.chosen = null } }
    val refused = ui.vpnRefused
    val targets = ui.targets
    val onPhone = isMagnet(r.magnet)
    val chosen = ui.chosen ?: targets?.let { defaultTargets(r, it) } ?: emptySet()
    val ids = targets?.let { (if (onPhone) listOf(PHONE_TARGET) else emptyList()) + it.targets.map { t -> t.id } } ?: emptyList()
    fun toggle(id: String) { if (!ui.sending && !ui.sent) ui.chosen = if (id in chosen) chosen - id else chosen + id }
    val nowhere = targets != null && ids.isEmpty()
    Popup(
        onClose = close,
        header = {
            Text("Download", style = MaterialTheme.typography.titleMedium, color = Nimbus.Text)
            Spacer(Modifier.height(2.dp))
            Text(r.title, color = Nimbus.Dim, fontSize = 13.sp, lineHeight = 17.sp, maxLines = 2, overflow = TextOverflow.Ellipsis)
            Spacer(Modifier.height(12.dp))
        },
        footer = {
            Spacer(Modifier.height(12.dp))
            when {
                refused != null -> {
                    AccentButton("Connect the VPN and retry", Icons.Outlined.Shield, Modifier.fillMaxWidth(), state = if (ui.sending) ActionState.Busy else ActionState.Idle) { actions.connectVpnAndSend(refused, r) }
                    Spacer(Modifier.height(8.dp))
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        SoftButton("Cancel", Modifier.weight(1f), onClick = close)
                        SoftButton("Download anyway", Modifier.weight(1.4f), strong = true) { if (!ui.sending) actions.send(refused, r, true) }
                    }
                }
                nowhere -> {
                    if (ui.canRequest) { AccentButton("Request this title", null, Modifier.fillMaxWidth(), onClick = actions::request); Spacer(Modifier.height(8.dp)) }
                    SoftButton("Close", Modifier.fillMaxWidth(), onClick = close)
                }
                else -> Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
                    SoftButton("Cancel", Modifier.weight(1f), onClick = close)
                    AccentButton(
                        if (chosen.size > 1) "Download · ${chosen.size}" else "Download", Icons.Outlined.FileDownload, Modifier.weight(1.6f), enabled = chosen.isNotEmpty() && targets != null,
                        state = when { ui.sent -> ActionState.Done; ui.sending -> ActionState.Busy; else -> ActionState.Idle },
                    ) { actions.download(r, targets?.targets.orEmpty().filter { it.id in chosen }, PHONE_TARGET in chosen) }
                }
            }
        },
    ) {
        when {
            refused != null -> Row(verticalAlignment = Alignment.Top) {
                Icon(Icons.Outlined.Info, null, tint = Warn, modifier = Modifier.size(18.dp)); Spacer(Modifier.width(8.dp))
                Text("The VPN on ${refused.name} isn't connected, so nothing was sent there. Nimbus can switch it on and send the download, or send it without a VPN this once.", color = Nimbus.Text, fontSize = 14.sp, lineHeight = 20.sp)
            }
            targets == null -> Busy()
            nowhere -> Text("You can't add to the server from this account, and this release can't be opened on this phone. The server's owner can allow you, or you can ask for the title.", color = Nimbus.Dim, fontSize = 14.sp, lineHeight = 20.sp)
            else -> {
                Row(Modifier.fillMaxWidth().padding(bottom = 2.dp), verticalAlignment = Alignment.CenterVertically) {
                    Text("Save to", Modifier.weight(1f), color = Nimbus.Faint, fontSize = 12.sp, fontWeight = FontWeight.SemiBold)
                    if (ids.size > 1) {
                        val all = chosen.containsAll(ids)
                        Text(if (all) "Clear all" else "Select all", Modifier.clip(RoundedCornerShape(50)).clickable(role = Role.Button) { if (!ui.sending && !ui.sent) ui.chosen = if (all) emptySet() else ids.toSet() }.padding(horizontal = 10.dp, vertical = 6.dp), color = Nimbus.Sky, fontSize = 13.sp, fontWeight = FontWeight.SemiBold)
                    }
                }
                if (onPhone) {
                    CheckRow("Download on this phone", "Opens in the torrent app on this phone", PHONE_TARGET in chosen) { toggle(PHONE_TARGET) }
                    if (!ui.phoneVpn && PHONE_TARGET in chosen) Box(Modifier.padding(start = 2.dp, top = 2.dp, bottom = 6.dp)) { VpnChip(actions::openVpnSettings) }
                }
                targets.targets.forEach { t ->
                    CheckRow(
                        "Download on ${t.name}", listOfNotNull(if (t.here) "Your server" else "Linked device", t.free?.takeIf { it > 0 }?.let { "${sizeText(it)} free" }).joinToString("  ·  "),
                        t.id in chosen,
                    ) { toggle(t.id) }
                }
                if (!onPhone) Text("This release can only be sent to a server, not opened on this phone.", Modifier.padding(top = 6.dp), color = Nimbus.Faint, fontSize = 12.sp, lineHeight = 16.sp)
            }
        }
    }
}

/** True when this phone's traffic is going through a VPN right now. */
fun phoneVpnActive(ctx: Context): Boolean = try {
    val cm = ctx.getSystemService(Context.CONNECTIVITY_SERVICE) as ConnectivityManager
    cm.getNetworkCapabilities(cm.activeNetwork)?.hasTransport(NetworkCapabilities.TRANSPORT_VPN) == true
} catch (e: Exception) { false }

/**
 * Full-screen Prowlarr finder for one title: Search, and for shows Episodes and Complete seasons.
 * `owned`: the title is on the server (a show that isn't opens on Complete seasons).
 */
@Composable
fun ProwlarrScreen(t: Title, owned: Boolean, onRequested: (String) -> Unit = {}, onDismiss: () -> Unit) {
    val ctx = LocalContext.current
    val app = ctx.applicationContext as NimbusApp
    val scope = rememberCoroutineScope()
    // the filter choices are remembered per profile on this device, like the web app's
    val filtersKey = "prowlarr.filters." + (app.session.current.profileId ?: "_")
    val ui = remember(t.id) { ProwlarrUi(t, owned).also { it.filters = ReleaseFilters.decode(app.session.current.pref(filtersKey, "")) } }
    LaunchedEffect(ui.filters) { val v = ui.filters.encode(); if (v != app.session.current.pref(filtersKey, "")) app.session.setPref(filtersKey, v) }
    fun fail(e: Exception): String = e.message ?: "Something went wrong. Try again."
    val actions = remember(t.id) {
        object : ProwlarrActions {
            override fun close() = onDismiss()
            override fun search() {
                val api = app.api ?: return
                val q = ui.query.trim(); if (q.isEmpty() || ui.busy) return
                ui.busy = true; ui.error = null
                scope.launch {
                    try { ui.results = api.prowlarrSearch(q, t.isShow, t.year.takeIf { q.equals(t.title, ignoreCase = true) && !t.isShow }) } catch (e: Exception) { ui.error = fail(e) }
                    ui.busy = false
                }
            }
            override fun loadEpisodes() {
                val api = app.api ?: return
                ui.error = null
                scope.launch { try { ui.episodes = api.airedEpisodes(t) } catch (e: Exception) { ui.error = fail(e) } }
            }
            override fun searchEpisode(e: AiredEpisode) {
                val api = app.api ?: return
                if (e.key in ui.episodeBusy) return
                ui.episodeBusy = ui.episodeBusy + e.key
                scope.launch {
                    try { ui.episodeResults = ui.episodeResults + (e.key to api.prowlarrEpisode(t, e.season, e.episode).sortedByDescending { it.seeders ?: -1 }) } catch (x: Exception) { ui.toast = fail(x) }
                    ui.episodeBusy = ui.episodeBusy - e.key
                }
            }
            override fun loadComplete() {
                val api = app.api ?: return
                ui.error = null
                scope.launch { try { ui.groups = api.prowlarrComplete(t) } catch (e: Exception) { ui.error = fail(e) } }
            }
            override fun pick(r: Release) {
                val api = app.api ?: return
                ui.phoneVpn = phoneVpnActive(ctx); ui.vpnRefused = null; ui.chosen = null; ui.sent = false; ui.picking = r
                if (ui.targets == null) scope.launch { ui.targets = api.saveTargets() }
            }
            override fun send(target: SaveTarget, r: Release, anyway: Boolean) {
                val api = app.api ?: return
                ui.sending = true
                scope.launch {
                    val res = api.sendRelease(target, r, anyway)
                    ui.sending = false
                    when {
                        res.ok -> { ui.picking = null; ui.vpnRefused = null; ui.toast = res.message }
                        res.vpn -> ui.vpnRefused = target
                        else -> { ui.vpnRefused = null; ui.toast = res.message }
                    }
                }
            }
            override fun download(r: Release, targets: List<SaveTarget>, phone: Boolean) {
                val api = app.api
                if (ui.sending || ui.sent || (targets.isEmpty() && !phone)) return
                ui.sending = true
                scope.launch {
                    val done = ArrayList<SaveTarget>(); var refused: SaveTarget? = null; var failed: String? = null
                    for (t in targets) {
                        val res = try { api?.sendRelease(t, r, false) } catch (e: Exception) { null }
                        when { res == null -> failed = "Couldn't reach ${t.name}."; res.ok -> done += t; res.vpn -> if (refused == null) refused = t; else -> failed = res.message }
                    }
                    ui.sending = false
                    ui.chosen = (ui.chosen ?: (targets.map { it.id } + (if (phone) listOf(PHONE_TARGET) else emptyList())).toSet()) - done.map { it.id }.toSet()
                    val wait = refused
                    if (wait != null) { ui.vpnRefused = wait; return@launch }          // the popup now offers "connect the VPN and retry"
                    if (failed != null && done.isEmpty() && !phone) { ui.toast = failed; return@launch }
                    ui.sent = true
                    delay(650)
                    val phoneNote = if (phone) openMagnet(r) else null
                    ui.sent = false; ui.picking = null; ui.chosen = null
                    val places = done.map { it.name } + (if (phone && phoneNote == null) listOf("your torrent app") else emptyList())
                    ui.toast = phoneNote ?: failed ?: when (places.size) { 0 -> null; 1 -> "Sent to ${places[0]}"; 2 -> "Sent to ${places[0]} and ${places[1]}"; else -> "Sent to ${places.size} places" }
                }
            }
            /** Hands the magnet to a torrent app on this phone. Returns what to tell the user when that didn't work. */
            private fun openMagnet(r: Release): String? {
                val magnet = r.magnet ?: ""
                if (!isMagnet(magnet)) return "This release has no magnet link."
                return try { ctx.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(magnet)).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)); null }
                catch (e: ActivityNotFoundException) { "No torrent app on this phone can open it." } catch (e: Exception) { "Couldn't open it on this phone." }
            }
            override fun connectVpnAndSend(target: SaveTarget, r: Release) {
                val api = app.api ?: return
                ui.sending = true
                scope.launch {
                    val on = api.vpnConnect()
                    if (!on) { ui.sending = false; ui.toast = "Couldn't switch the VPN on there. Connect it on ${target.name}, then try again." }
                    else {
                        val res = api.sendRelease(target, r, false)
                        ui.sending = false
                        if (res.ok) { ui.picking = null; ui.vpnRefused = null }
                        ui.toast = res.message
                    }
                }
            }
            override fun openOnPhone(r: Release) {
                val magnet = r.magnet ?: ""
                if (!isMagnet(magnet)) { ui.toast = "This release has no magnet link."; return }
                try {
                    ctx.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(magnet)).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
                    ui.picking = null; ui.toast = "Download started"
                } catch (e: ActivityNotFoundException) { ui.toast = "No torrent app on this phone can open it." } catch (e: Exception) { ui.toast = "Couldn't open it on this phone." }
            }
            override fun openVpnSettings() {
                try { ctx.startActivity(Intent(Settings.ACTION_VPN_SETTINGS).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)) } catch (e: Exception) { ui.toast = "Open your phone's settings to switch the VPN on." }
            }
            override fun request() {
                val api = app.api ?: return
                val id = t.tmdbId ?: return
                scope.launch {
                    try { api.request(id, t.type); ui.picking = null; ui.toast = "Requested"; onRequested("Requested") } catch (e: Exception) { ui.toast = fail(e) }
                }
            }
        }
    }
    LaunchedEffect(t.id) {
        when (ui.mode) { 2 -> actions.loadComplete(); 1 -> actions.loadEpisodes(); else -> actions.search() }
    }
    Dialog(onDismissRequest = onDismiss, properties = DialogProperties(usePlatformDefaultWidth = false)) {
        ProwlarrContent(ui, actions, Modifier.systemBarsPadding())
    }
}
