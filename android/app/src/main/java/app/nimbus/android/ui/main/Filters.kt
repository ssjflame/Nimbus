// Filter pill and sheet for browse screens, and the query that applies filters via /api/library/filter and /api/catalog/filter.

package app.nimbus.android.ui.main

import androidx.compose.runtime.getValue
import androidx.compose.foundation.interaction.collectIsFocusedAsState
import app.nimbus.android.ui.tv.tvField
import androidx.compose.foundation.LocalIndication
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.Search
import androidx.compose.material.icons.outlined.Tune
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import app.nimbus.android.data.*
import app.nimbus.android.data.Row as MediaRow
import app.nimbus.android.ui.*
import app.nimbus.android.ui.theme.Nimbus
import kotlinx.coroutines.launch

/* Browse filters on Android (the web's filter bar + "More filters"): a Filters button next to Shows / Films that opens
   a centred sheet, and a grid of everything that matches — your titles first, then the catalogue, loading as you scroll. */

/** The "Filters · 3" pill. */
@Composable
internal fun FiltersButton(f: BrowseFilter, modifier: Modifier = Modifier, onClick: () -> Unit) {
    val src = remember { MutableInteractionSource() }
    val on = f.active
    Row(
        modifier.pressScale(src, 0.955f).clip(RoundedCornerShape(50)).background(if (on) Color.White else Color.Transparent)
            .border(1.dp, if (on) Color.White else Color(0x66FFFFFF), RoundedCornerShape(50))
            .clickable(interactionSource = src, indication = LocalIndication.current, onClick = onClick).padding(horizontal = 12.dp, vertical = 6.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Icon(Icons.Outlined.Tune, null, tint = if (on) Color(0xFF0F1218) else Nimbus.Text, modifier = Modifier.size(16.dp))
        Spacer(Modifier.width(6.dp))
        Text(if (on) "Filters · ${f.count}" else "Filters", color = if (on) Color(0xFF0F1218) else Nimbus.Text, fontSize = 13.sp, fontWeight = FontWeight.SemiBold)
    }
}

/** One choice pill. [state]: "" off, "inc" on (✓), "exc" excluded (✕). */
@Composable
private fun Pick(text: String, state: String, onClick: () -> Unit) {
    val src = remember { MutableInteractionSource() }
    val focused by src.collectIsFocusedAsState()     // on TV the D-pad needs to see where it is
    val bg = when (state) { "inc" -> Color.White; "exc" -> Nimbus.Red.copy(alpha = 0.22f); else -> Nimbus.SurfaceHigh }
    val fg = when (state) { "inc" -> Color(0xFF0F1218); "exc" -> Color(0xFFFFB4B6); else -> Nimbus.Text }
    Text(
        (when (state) { "inc" -> "✓ "; "exc" -> "✕ "; else -> "" }) + text, color = fg, fontSize = 13.sp, fontWeight = FontWeight.SemiBold, maxLines = 1,
        modifier = Modifier.pressScale(src, 0.955f).clip(RoundedCornerShape(50)).background(bg)
            .then(if (focused) Modifier.border(2.dp, if (state == "inc") Nimbus.Sky else Color.White, RoundedCornerShape(50))
                else if (state == "exc") Modifier.border(1.dp, Nimbus.Red.copy(alpha = 0.6f), RoundedCornerShape(50)) else Modifier)
            .clickable(interactionSource = src, indication = LocalIndication.current, onClick = onClick).padding(horizontal = 12.dp, vertical = 7.dp),
    )
}

@Composable
private fun Section(title: String, hint: String? = null, content: @Composable () -> Unit) {
    Text(title.uppercase(), Modifier.padding(top = 18.dp, bottom = if (hint == null) 8.dp else 2.dp), color = Nimbus.Faint, fontSize = 11.sp, fontWeight = FontWeight.Bold, letterSpacing = 1.sp)
    if (hint != null) Text(hint, Modifier.padding(bottom = 8.dp), color = Nimbus.Faint, fontSize = 12.sp, lineHeight = 16.sp)
    content()
}

/**
 * The centred filters sheet. Changes apply as you pick (like the web); [catalogue] false (only your server's titles)
 * hides what only the catalogue can answer (sort).
 */
@Composable
internal fun FilterSheet(f: BrowseFilter, catalogue: Boolean, onChange: (BrowseFilter) -> Unit, onDismiss: () -> Unit) {
    Dialog(onDismissRequest = onDismiss, properties = DialogProperties(usePlatformDefaultWidth = false)) {
        Box(Modifier.fillMaxSize().padding(16.dp), contentAlignment = Alignment.Center) {
            FilterSheetBody(f, catalogue, onChange, onDismiss, Modifier.widthIn(max = 560.dp).fillMaxWidth().fillMaxHeight(0.9f))
        }
    }
}

/** The sheet's card (also drawn on its own by the screenshot tests). */
@OptIn(ExperimentalLayoutApi::class)
@Composable
internal fun FilterSheetBody(f: BrowseFilter, catalogue: Boolean, onChange: (BrowseFilter) -> Unit, onDismiss: () -> Unit, modifier: Modifier = Modifier) {
    val api = app().api
    var opts by remember { mutableStateOf(FilterOptions.DEFAULT) }
    var franchises by remember { mutableStateOf<List<Pair<String, String>>>(emptyList()) }
    var genreQ by remember { mutableStateOf("") }
    var frQ by remember { mutableStateOf("") }
    var frHits by remember { mutableStateOf<List<Pair<String, String>>?>(null) }
    LaunchedEffect(api) { if (api != null) { opts = api.filterOptions(); franchises = api.franchises() } }
    LaunchedEffect(frQ) {
        if (frQ.trim().length < 2 || api == null) { frHits = null; return@LaunchedEffect }
        kotlinx.coroutines.delay(300)
        frHits = api.searchFranchises(frQ.trim())
    }
            Column(modifier.clip(RoundedCornerShape(20.dp)).background(Nimbus.Surface)) {
                Row(Modifier.fillMaxWidth().padding(start = 20.dp, end = 8.dp, top = 8.dp), verticalAlignment = Alignment.CenterVertically) {
                    Text("Filters", style = MaterialTheme.typography.titleLarge, color = Nimbus.Text, modifier = Modifier.weight(1f))
                    if (f.active) TextButton(onClick = { onChange(f.cleared()) }) { Text("Clear all", color = Nimbus.Sky) }
                    IconButton(onClick = onDismiss) { Icon(Icons.Filled.Close, "Close", tint = Nimbus.Dim) }
                }
                Column(Modifier.weight(1f).verticalScroll(rememberScrollState()).padding(horizontal = 20.dp)) {
                    if (catalogue) Section("Sort") {
                        FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                            BrowseFilter.SORTS.forEach { (k, n) -> Pick(n, if (f.sort == k) "inc" else "") { onChange(f.copy(sort = k)) } }
                        }
                    }
                    Section("Genres", "Tap once to include, twice to exclude.") {
                        OutlinedTextField(
                            value = genreQ, onValueChange = { genreQ = it }, singleLine = true, placeholder = { Text("Search genres", color = Nimbus.Faint) },
                            leadingIcon = { Icon(Icons.Filled.Search, null, tint = Nimbus.Dim) }, shape = RoundedCornerShape(50),
                            keyboardOptions = KeyboardOptions(imeAction = ImeAction.Search), modifier = Modifier.tvField().fillMaxWidth().padding(bottom = 10.dp),
                        )
                        val q = genreQ.trim().lowercase()
                        val shown = opts.genres.filter { q.isEmpty() || it.name.lowercase().contains(q) }
                        if (shown.isEmpty()) Text("No genres match “${genreQ.trim()}”", color = Nimbus.Faint, fontSize = 13.sp)
                        FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                            shown.forEach { g ->
                                val st = if (g.sub) (if (g.id in f.subs) "inc" else if (g.id in f.subsEx) "exc" else "")
                                         else (if (g.id in f.genres) "inc" else if (g.id in f.exclude) "exc" else "")
                                Pick(g.name, st) { onChange(if (g.sub) f.cycleSub(g.id) else f.cycleGenre(g.id)) }
                            }
                        }
                    }
                    Section("Age rating") {
                        FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                            BrowseFilter.CERTS.forEach { c -> Pick(if (c == "12") "12 / 12A" else c, if (c in f.certs) "inc" else "") { onChange(f.toggleCert(c)) } }
                        }
                    }
                    Section("Year") {
                        FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                            BrowseFilter.DECADES.forEach { d -> Pick(BrowseFilter.decadeLabel(d), if (f.decadeOn(d)) "inc" else "") { onChange(f.toggleDecade(d)) } }
                        }
                    }
                    Section("Length") {
                        Text("Films", Modifier.padding(bottom = 6.dp), color = Nimbus.Dim, fontSize = 12.sp)
                        FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                            BrowseFilter.RUNTIMES.filter { !it.tv }.forEach { r -> Pick(r.label, if (f.runtime == r.key) "inc" else "") { onChange(f.copy(runtime = if (f.runtime == r.key) "" else r.key)) } }
                        }
                        Text("Episodes", Modifier.padding(top = 10.dp, bottom = 6.dp), color = Nimbus.Dim, fontSize = 12.sp)
                        FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                            BrowseFilter.RUNTIMES.filter { it.tv }.forEach { r -> Pick(r.label, if (f.runtime == r.key) "inc" else "") { onChange(f.copy(runtime = if (f.runtime == r.key) "" else r.key)) } }
                        }
                    }
                    Section("Language") {
                        FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                            opts.languages.forEach { (k, n) -> Pick(n, if (f.lang == k) "inc" else "") { onChange(f.copy(lang = if (f.lang == k) "" else k)) } }
                        }
                    }
                    Section("Country") {
                        FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                            opts.countries.forEach { (k, n) -> Pick(n, if (f.country == k) "inc" else "") { onChange(f.copy(country = if (f.country == k) "" else k)) } }
                        }
                    }
                    Section("Status") {
                        FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                            BrowseFilter.STATUSES.forEach { (k, n) -> Pick(n, if (k in f.status) "inc" else "") { onChange(f.toggleStatus(k)) } }
                        }
                    }
                    Section("Score") {
                        FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                            BrowseFilter.SCORES.forEach { s -> Pick(if (s == 0) "Any" else "★ $s+", if (f.score == s) "inc" else "") { onChange(f.copy(score = s)) } }
                        }
                    }
                    Section("Franchise", "Film series and universes, like Marvel or Harry Potter.") {
                        if (f.franchise.isNotEmpty()) Pick(f.franchiseName.ifBlank { f.franchise }, "inc") { onChange(f.copy(franchise = "", franchiseName = "")) }
                        OutlinedTextField(
                            value = frQ, onValueChange = { frQ = it }, singleLine = true, placeholder = { Text("Search franchises", color = Nimbus.Faint) },
                            leadingIcon = { Icon(Icons.Filled.Search, null, tint = Nimbus.Dim) }, shape = RoundedCornerShape(50),
                            keyboardOptions = KeyboardOptions(imeAction = ImeAction.Search), modifier = Modifier.tvField().fillMaxWidth().padding(top = 8.dp, bottom = 10.dp),
                        )
                        val list = (frHits ?: franchises).filter { it.first != f.franchise }.take(24)
                        if (frHits != null && list.isEmpty()) Text("No franchise matches “${frQ.trim()}”", color = Nimbus.Faint, fontSize = 13.sp)
                        FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                            list.forEach { (k, n) -> Pick(n, "") { onChange(f.copy(franchise = k, franchiseName = n)); frQ = "" } }
                        }
                    }
                    Spacer(Modifier.height(20.dp))
                }
                Row(Modifier.fillMaxWidth().padding(16.dp), horizontalArrangement = Arrangement.End) {
                    PrimaryButton("Show results", Modifier.fillMaxWidth()) { onDismiss() }
                }
            }
}

/**
 * Everything matching [f]: titles on your server first (narrowed by `/api/library/filter`, which knows sub-genres,
 * language, score…), then the catalogue page by page from `/api/catalog/filter` — unless [mineOnly].
 */
@Composable
internal fun FilteredGrid(f: BrowseFilter, library: List<Title>, mineOnly: Boolean, layout: Layout, onClear: () -> Unit, open: (Title) -> Unit) {
    val api = app().api
    var local by remember(f, library) { mutableStateOf<List<Title>?>(null) }
    LaunchedEffect(f, library, api) {
        var mine = library.filter { it.available && f.matches(it) }
        if (api != null) {
            try { val (ids, _) = api.libraryFilterIds(f); mine = library.filter { it.available && it.id in ids && (f.type == "all" || (f.type == "show") == it.isShow) } } catch (e: Exception) { }      // offline / older server: the lenient local match stays
            if (f.franchise.isNotEmpty() && mine.isNotEmpty()) {
                val refs = mine.filter { it.tmdbId != null }.map { "${it.type}:${it.tmdbId}" }
                val ok = api.franchiseMatch(f.franchise, refs)
                mine = mine.filter { it.tmdbId != null && "${it.type}:${it.tmdbId}" in ok }
            }
        }
        local = mine
    }
    val start = local
    if (start == null) { SkeletonGrid(layout.gridCols(), layout.gutter, layout.poster); return }
    val p = remember(f, start, mineOnly) {
        if (mineOnly) PagedRow(MediaRow("", "", start, false)) else PagedRow(MediaRow("filter", "", start, false), pager = { a, n -> a.catalogFilterPage(f, n) })
    }
    if (p.done && !p.failed && p.items.isEmpty()) {
        Column(Modifier.fillMaxWidth().padding(layout.gutter + 8.dp), horizontalAlignment = Alignment.CenterHorizontally) {
            Spacer(Modifier.height(24.dp))
            val seriesOnly = f.status.isNotEmpty() && f.status.all { it == "ongoing" || it == "ended" }
            Text(if (f.type == "movie" && seriesOnly) "No films match — “${if ("ongoing" in f.status) "Ongoing" else "Ended"}” applies to series." else "Nothing matches those filters.", color = Nimbus.Dim)
            Spacer(Modifier.height(12.dp))
            QuietButton("Clear filters") { onClear() }
        }
        return
    }
    MoreGrid(p, layout, open = open)
}
