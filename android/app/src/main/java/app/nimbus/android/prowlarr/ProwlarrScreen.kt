package app.nimbus.android.prowlarr

import android.content.ActivityNotFoundException
import android.content.Context
import android.content.Intent
import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import android.net.Uri
import android.provider.Settings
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
    /** Set when the server refused because its VPN is off: offer "connect and retry" / "download anyway". */
    var vpnRefused by mutableStateOf<SaveTarget?>(null)
    var phoneVpn by mutableStateOf(true)
    var canRequest by mutableStateOf(title.tmdbId != null)
    var toast by mutableStateOf<String?>(null)
}

interface ProwlarrActions {
    fun close()
    fun search()
    fun loadEpisodes()
    fun searchEpisode(e: AiredEpisode)
    fun loadComplete()
    fun pick(r: Release)
    fun send(target: SaveTarget, r: Release, anyway: Boolean)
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
private fun SmallDownload(enabled: Boolean, onClick: () -> Unit) {
    Button(
        onClick = onClick, enabled = enabled, modifier = Modifier.height(36.dp), shape = RoundedCornerShape(10.dp),
        colors = ButtonDefaults.buttonColors(containerColor = Color.White, contentColor = Color(0xFF0F1218), disabledContainerColor = Nimbus.SurfaceHigh, disabledContentColor = Nimbus.Faint),
        contentPadding = PaddingValues(horizontal = 12.dp),
    ) {
        Icon(Icons.Outlined.FileDownload, null, modifier = Modifier.size(18.dp)); Spacer(Modifier.width(4.dp))
        Text("Download", fontSize = 13.sp, fontWeight = FontWeight.SemiBold, maxLines = 1)
    }
}

/** One result: the release name wraps, small quality badges, then size · seeders · indexer and the Download button. */
@OptIn(ExperimentalLayoutApi::class)
@Composable
fun ReleaseRow(r: Release, onDownload: () -> Unit) {
    Column(Modifier.fillMaxWidth().padding(vertical = 10.dp)) {
        Text(r.title, color = Nimbus.Text, fontSize = 14.sp, lineHeight = 19.sp, fontWeight = FontWeight.Medium, maxLines = 3, overflow = TextOverflow.Ellipsis)
        val badges = r.tags.badges
        if (badges.isNotEmpty() || r.chip != null) {
            Spacer(Modifier.height(6.dp))
            FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                r.chip?.let { Badge(it, strong = true) }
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
            Modifier.clip(RoundedCornerShape(50)).background(if (value != null) Nimbus.SurfaceHigh else Color.Transparent)
                .border(1.dp, if (value != null) Nimbus.Sky else Nimbus.Line, RoundedCornerShape(50)).clickable { open = true }.padding(start = 12.dp, end = 8.dp, top = 7.dp, bottom = 7.dp),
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

private fun LazyListScope.releases(key: String, list: List<Release>, limit: Int, onDownload: (Release) -> Unit) {
    items(list.take(limit).size, key = { i -> "$key#$i" }) { i ->
        Box(Modifier.padding(horizontal = 20.dp)) { ReleaseRow(list[i]) { onDownload(list[i]) } }
    }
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
                msg, Modifier.align(Alignment.BottomCenter).padding(24.dp).clip(RoundedCornerShape(12.dp)).background(Nimbus.SurfaceHigh).padding(horizontal = 16.dp, vertical = 12.dp),
                color = Nimbus.Text, fontSize = 14.sp,
            )
        }
    }
}

@Composable
private fun SearchMode(ui: ProwlarrUi, actions: ProwlarrActions) {
    Row(Modifier.fillMaxWidth().padding(horizontal = 20.dp), verticalAlignment = Alignment.CenterVertically) {
        OutlinedTextField(
            value = ui.query, onValueChange = { ui.query = it }, singleLine = true, modifier = Modifier.weight(1f),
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
    val f = ui.filters
    Row(Modifier.horizontalScroll(rememberScrollState()).padding(horizontal = 20.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        ChipMenu("Resolution", f.resolution, ReleaseFilters.Resolutions) { ui.filters = f.copy(resolution = it) }
        ChipMenu("Source", f.source, ReleaseFilters.Sources) { ui.filters = f.copy(source = it) }
        ChipMenu("HDR", f.hdr, ReleaseFilters.Hdrs) { ui.filters = f.copy(hdr = it) }
        ChipMenu("Audio", f.audio, ReleaseFilters.Audios) { ui.filters = f.copy(audio = it) }
        ChipMenu("Sort", f.sort.label, ReleaseSort.values().map { it.label }, anyLabel = "") { l -> ui.filters = f.copy(sort = ReleaseSort.values().firstOrNull { it.label == l } ?: ReleaseSort.Seeders) }
        Text(
            if (f.moreCount > 0) "More filters · ${f.moreCount}" else "More filters",
            Modifier.clip(RoundedCornerShape(50)).border(1.dp, if (f.moreCount > 0) Nimbus.Sky else Nimbus.Line, RoundedCornerShape(50)).clickable { ui.moreFilters = true }.padding(horizontal = 12.dp, vertical = 7.dp),
            color = Nimbus.Text, fontSize = 13.sp, fontWeight = FontWeight.SemiBold,
        )
        if (f.any) Text("Reset", Modifier.clip(RoundedCornerShape(50)).clickable { ui.filters = ReleaseFilters(sort = f.sort) }.padding(horizontal = 10.dp, vertical = 7.dp), color = Nimbus.Sky, fontSize = 13.sp)
    }
    val all = ui.results
    val shown = remember(all, f) { all?.let { f.apply(it) } }
    when {
        ui.busy -> Busy()
        ui.error != null -> Hint(ui.error ?: "")
        shown == null -> Hint("Search every indexer you've set up in Prowlarr. Edit the title if it needs a year or a different spelling.")
        shown.isEmpty() -> Hint(if (all.isNullOrEmpty()) "Nothing found for “${ui.query}”. Try a shorter title." else "Nothing matches these filters. ${all.size} result${if (all.size == 1) "" else "s"} hidden.")
        else -> LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(bottom = 32.dp)) {
            item(key = "count") { Text("${shown.size} of ${all?.size ?: shown.size} results", Modifier.padding(start = 20.dp, top = 12.dp), color = Nimbus.Faint, fontSize = 12.sp) }
            releases("s", shown, 200, actions::pick)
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
        else -> {
            val seasons = eps.map { it.season }.distinct().sortedDescending()
            val open = ui.openSeason ?: seasons.first()
            LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(bottom = 32.dp)) {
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
                            releases("e${e.key}", found, if (more) 30 else 3, actions::pick)
                            if (found.size > 3 && !more) item(key = "more${e.key}") {
                                TextButton(onClick = { ui.expanded = ui.expanded + e.key }, modifier = Modifier.padding(horizontal = 8.dp)) { Text("Show ${found.size - 3} more", color = Nimbus.Sky) }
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
        else -> LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(bottom = 32.dp)) {
            groups.forEach { g ->
                item(key = "g${g.key}") {
                    Row(Modifier.fillMaxWidth().padding(start = 20.dp, end = 20.dp, top = 18.dp, bottom = 2.dp), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                        Text(g.label, color = Nimbus.Text, fontWeight = FontWeight.Bold, fontSize = 16.sp)
                        if (!g.full) Badge("partial")
                    }
                }
                val more = g.key in ui.expanded
                releases("g${g.key}", g.results, if (more) 40 else 3, actions::pick)
                if (g.results.size > 3 && !more) item(key = "gm${g.key}") {
                    TextButton(onClick = { ui.expanded = ui.expanded + g.key }, modifier = Modifier.padding(horizontal = 8.dp)) { Text("Show ${g.results.size - 3} more", color = Nimbus.Sky) }
                }
            }
        }
    }
}

@Composable
private fun Scrim(onClose: () -> Unit, content: @Composable () -> Unit) {
    Box(Modifier.fillMaxSize().background(Color(0x99000000)).clickable(interactionSource = remember { MutableInteractionSource() }, indication = null, onClick = onClose), contentAlignment = Alignment.BottomCenter) {
        Column(
            Modifier.widthIn(max = 520.dp).fillMaxWidth().clip(RoundedCornerShape(topStart = 20.dp, topEnd = 20.dp)).background(Nimbus.Surface)
                .clickable(interactionSource = remember { MutableInteractionSource() }, indication = null) { }.padding(start = 20.dp, end = 20.dp, top = 18.dp, bottom = 20.dp),
        ) { content() }
    }
}

@Composable
private fun OptionLine(label: String, options: List<Pair<String, Int>>, value: Int, onPick: (Int) -> Unit) {
    Text(label, color = Nimbus.Dim, fontSize = 13.sp)
    Spacer(Modifier.height(8.dp))
    Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        options.forEach { (text, v) ->
            val sel = v == value
            Text(
                text, Modifier.clip(RoundedCornerShape(50)).background(if (sel) Nimbus.SurfaceHigh else Color.Transparent).border(1.dp, if (sel) Nimbus.Sky else Nimbus.Line, RoundedCornerShape(50)).clickable { onPick(v) }.padding(horizontal = 12.dp, vertical = 7.dp),
                color = Nimbus.Text, fontSize = 13.sp, fontWeight = if (sel) FontWeight.SemiBold else FontWeight.Normal,
            )
        }
    }
    Spacer(Modifier.height(16.dp))
}

@Composable
private fun MoreFilters(ui: ProwlarrUi) {
    val f = ui.filters
    Scrim(onClose = { ui.moreFilters = false }) {
        Text("More filters", style = MaterialTheme.typography.titleMedium, color = Nimbus.Text)
        Spacer(Modifier.height(14.dp))
        OptionLine("Seeders", listOf("Any" to 0, "5+" to 5, "20+" to 20, "50+" to 50), f.minSeeders) { ui.filters = f.copy(minSeeders = it) }
        OptionLine("Size", listOf("Any" to 0, "Under 5 GB" to 5, "Under 15 GB" to 15, "Under 40 GB" to 40), f.maxGb) { ui.filters = f.copy(maxGb = it) }
        val indexers = remember(ui.results) { ui.results.orEmpty().map { it.indexer }.filter { it.isNotBlank() }.distinct().sorted() }
        if (indexers.size > 1) {
            Text("Indexer", color = Nimbus.Dim, fontSize = 13.sp)
            Spacer(Modifier.height(8.dp))
            Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                (listOf<String?>(null) + indexers).forEach { ix ->
                    val sel = f.indexer == ix
                    Text(
                        ix ?: "Any", Modifier.clip(RoundedCornerShape(50)).background(if (sel) Nimbus.SurfaceHigh else Color.Transparent).border(1.dp, if (sel) Nimbus.Sky else Nimbus.Line, RoundedCornerShape(50)).clickable { ui.filters = f.copy(indexer = ix) }.padding(horizontal = 12.dp, vertical = 7.dp),
                        color = Nimbus.Text, fontSize = 13.sp, maxLines = 1,
                    )
                }
            }
            Spacer(Modifier.height(16.dp))
        }
        TextButton(onClick = { ui.moreFilters = false }, modifier = Modifier.fillMaxWidth()) { Text("Done", color = Nimbus.Sky, fontWeight = FontWeight.SemiBold) }
    }
}

@Composable
private fun TargetLine(title: String, detail: String, enabled: Boolean = true, onClick: () -> Unit) {
    Row(
        Modifier.fillMaxWidth().padding(vertical = 4.dp).clip(RoundedCornerShape(12.dp)).background(Nimbus.SurfaceHigh).clickable(enabled = enabled, onClick = onClick).padding(horizontal = 14.dp, vertical = 12.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Column(Modifier.weight(1f)) {
            Text(title, color = if (enabled) Nimbus.Text else Nimbus.Faint, fontSize = 15.sp, fontWeight = FontWeight.SemiBold, maxLines = 1, overflow = TextOverflow.Ellipsis)
            if (detail.isNotBlank()) Text(detail, color = Nimbus.Faint, fontSize = 12.sp, lineHeight = 16.sp)
        }
    }
}

/** "Save to": every device this person may add to, this phone's own torrent app, or a request when neither is possible. */
@Composable
private fun TargetPicker(ui: ProwlarrUi, r: Release, actions: ProwlarrActions) {
    Scrim(onClose = { if (!ui.sending) { ui.picking = null; ui.vpnRefused = null } }) {
        Text("Download", style = MaterialTheme.typography.titleMedium, color = Nimbus.Text)
        Text(r.title, color = Nimbus.Dim, fontSize = 13.sp, lineHeight = 17.sp, maxLines = 2, overflow = TextOverflow.Ellipsis)
        Spacer(Modifier.height(12.dp))
        val refused = ui.vpnRefused
        val targets = ui.targets
        when {
            ui.sending -> Busy()
            refused != null -> {
                Row(verticalAlignment = Alignment.Top) {
                    Icon(Icons.Outlined.Info, null, tint = Nimbus.Red, modifier = Modifier.size(18.dp)); Spacer(Modifier.width(8.dp))
                    Text("The VPN on ${refused.name} isn't connected, so nothing was sent.", color = Nimbus.Text, fontSize = 14.sp, lineHeight = 19.sp)
                }
                Spacer(Modifier.height(10.dp))
                TargetLine("Connect the VPN and retry", "Nimbus switches it on there, then sends the download.") { actions.connectVpnAndSend(refused, r) }
                TargetLine("Download anyway, this once", "Sends it without a VPN.") { actions.send(refused, r, true) }
            }
            targets == null -> Busy()
            else -> {
                if (targets.targets.isNotEmpty()) Text("Save to", color = Nimbus.Faint, fontSize = 12.sp)
                targets.targets.forEach { t ->
                    TargetLine(t.name, listOfNotNull(if (t.here) "Your server" else "Linked device", t.free?.takeIf { it > 0 }?.let { "${sizeText(it)} free" }).joinToString("  ·  ")) { actions.send(t, r, false) }
                }
                if (isMagnet(r.magnet)) {
                    Spacer(Modifier.height(6.dp))
                    TargetLine("Open on this phone", if (ui.phoneVpn) "Hands it to a torrent app on this phone." else "Your VPN is off on this phone. A torrent app would connect without it.") { actions.openOnPhone(r) }
                    if (!ui.phoneVpn) TextButton(onClick = actions::openVpnSettings) { Text("Open VPN settings", color = Nimbus.Sky) }
                }
                if (targets.targets.isEmpty()) {
                    Spacer(Modifier.height(6.dp))
                    Text("You can't add to the server from this account. Its owner can allow you, or you can ask for the title.", color = Nimbus.Dim, fontSize = 13.sp, lineHeight = 18.sp)
                    Spacer(Modifier.height(6.dp))
                    if (ui.canRequest) TargetLine("Request this title", "Whoever runs the server will see it.") { actions.request() }
                }
            }
        }
        Spacer(Modifier.height(6.dp))
        if (!ui.sending) TextButton(onClick = { ui.picking = null; ui.vpnRefused = null }, modifier = Modifier.fillMaxWidth()) { Text("Cancel", color = Nimbus.Dim) }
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
    val ui = remember(t.id) { ProwlarrUi(t, owned) }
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
                ui.phoneVpn = phoneVpnActive(ctx); ui.vpnRefused = null; ui.picking = r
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
                    ui.picking = null; ui.toast = "Sent to your torrent app"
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
