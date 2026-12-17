// The Home tab plus the grids and play helpers (playableOf, playTitle) other screens reuse.

package app.nimbus.android.ui.main

import androidx.activity.compose.BackHandler
import androidx.compose.animation.animateColorAsState
import androidx.compose.animation.core.*
import androidx.compose.foundation.*
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.*
import androidx.compose.foundation.lazy.grid.*
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.automirrored.filled.KeyboardArrowRight
import androidx.compose.material.icons.filled.*
import androidx.compose.material.icons.outlined.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import app.nimbus.android.NimbusApp
import app.nimbus.android.data.*
import app.nimbus.android.data.Row as MediaRow
import app.nimbus.android.ui.*
import app.nimbus.android.ui.player.PlayerActivity
import app.nimbus.android.ui.theme.Accents
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.focus.onFocusChanged
import app.nimbus.android.ui.theme.Nimbus
import app.nimbus.android.ui.tv.*
import coil.compose.AsyncImage
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put

/** The path this profile would play for a title: the film itself, or the next episode of a show. */
internal fun playableOf(app: NimbusApp, t: Title): String? = if (t.isShow) nextEpisode(app, t)?.videoPath else currentPart(app, t)

/** A split film resumes in the part you were watching (or the next one when that one is finished). */
internal fun currentPart(app: NimbusApp, t: Title): String? {
    val sync = app.sync
    if (t.parts.size < 2 || sync == null) return t.videoPath
    for (k in t.parts.indices.reversed()) {
        val o = sync.get("progress/${t.parts[k]}").obj() ?: continue
        val pos = o["t"].dbl() ?: 0.0; val d = o["d"].dbl() ?: 0.0
        if (d <= 0) continue
        return if (pos / d < 0.95 && o["done"]?.toString() != "true") t.parts[k] else t.parts[minOf(k + 1, t.parts.size - 1)]
    }
    return t.videoPath
}

internal fun playTitle(ctx: android.content.Context, app: NimbusApp, t: Title, path: String? = playableOf(app, t)) {
    if (path == null) return
    if (partyPick(app, t, path)) return      // in a watch party: picked for everyone (PartyDialog.kt)
    ctx.startActivity(PlayerActivity.intent(ctx, path, t.id, t.queueAfter(path)))
}

/** How many tiles sit side by side in grids: the user's choice, else 3 on phones, 4 unfolded, 6 on big screens. */
internal fun Layout.gridCols(): Int = if (columns > 0) columns else if (compact) 3 else if (expanded) 6 else 4

/** A fixed grid that can live inside a scrolling column (a few rows only, not lazy). */
@Composable
fun GridBlock(items: List<Title>, layout: Layout, maxRows: Int = 2, progress: (Title) -> Float? = { null }, open: (Title) -> Unit) {
    val cols = layout.gridCols()
    Column(Modifier.padding(horizontal = layout.gutter), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        items.take(cols * maxRows).chunked(cols).forEach { line ->
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                line.forEach { t -> Box(Modifier.weight(1f)) { TitleCard(t, 0.dp, progress = progress(t), poster = layout.poster, fill = true) { open(t) } } }
                repeat(cols - line.size) { Spacer(Modifier.weight(1f)) }
            }
        }
    }
}

/**
 * Two rows of tiles that scroll sideways together (touch screens: Recently Added and every third row on Home). Tiles
 * are the size the static grid used, a touch narrower so the next column peeks in and says "there's more this way".
 */
@Composable
fun SideGrid(key: String, items: List<Title>, layout: Layout, rows: Int = 2, progress: (Title) -> Float? = { null }, open: (Title) -> Unit) {
    val cols = layout.gridCols()
    BoxWithConstraints(Modifier.fillMaxWidth()) {
        val w = ((maxWidth - layout.gutter * 2 - 8.dp * (cols - 1)) / cols) * (if (items.size > cols * rows) 0.92f else 1f)
        val h = if (layout.poster) w * 1.5f else w * 9f / 16f
        val lines = if (items.size <= cols) 1 else rows
        LazyHorizontalGrid(
            rows = GridCells.Fixed(lines), modifier = Modifier.fillMaxWidth().height(h * lines + 8.dp * (lines - 1)),
            contentPadding = PaddingValues(horizontal = layout.gutter), horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            items(items, key = { "$key:${it.id}" }, contentType = { "card" }) { t -> Box(Modifier.width(w)) { TitleCard(t, w, progress = progress(t), poster = layout.poster) { open(t) } } }
        }
    }
}

@Composable
fun TitleGrid(items: List<Title>, layout: Layout, modifier: Modifier = Modifier, top: Dp = 8.dp, progress: (Title) -> Float? = { null }, badge: (@Composable BoxScope.(Title) -> Unit)? = null, state: androidx.compose.foundation.lazy.grid.LazyGridState? = null, footer: (@Composable () -> Unit)? = null, open: (Title) -> Unit) {
    LazyVerticalGrid(
        columns = GridCells.Fixed(layout.gridCols()), modifier = modifier.fillMaxSize(), state = state ?: androidx.compose.foundation.lazy.grid.rememberLazyGridState(),
        contentPadding = PaddingValues(start = layout.gutter, end = layout.gutter, top = top, bottom = 28.dp + LocalBarInset.current),
        horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        items(items, key = { it.id }, contentType = { "card" }) { t ->
            Box { TitleCard(t, 0.dp, progress = progress(t), poster = layout.poster, fill = true) { open(t) }; if (badge != null) badge(t) }
        }
        if (footer != null) item(key = "footer", span = { GridItemSpan(maxLineSpan) }) { footer() }
    }
}

/**
 * "View more" for a catalogue row: starts with what the row showed, then pages through `/api/catalog/row?key=&page=N`
 * (as the web's expanded rows do) while you scroll. Lives in HomeScreen, so coming back from a title keeps the list
 * and the scroll position. Titles already shown are never added twice; a row the server can't page (Recently Added,
 * Continue Watching) just shows what it has.
 */
@Stable
class PagedRow(
    val row: MediaRow,
    /** A section of the For You page: instead of numbered pages, asks for more titles given the ids already here. */
    private val source: (suspend (app.nimbus.android.data.NimbusApi, Set<String>) -> List<Title>)? = null,
    /** Numbered pages from somewhere other than the catalogue row (the filters' `/api/catalog/filter`): (api, page) → (titles, total pages). */
    private val pager: (suspend (app.nimbus.android.data.NimbusApi, Int) -> Pair<List<Title>, Int>)? = null,
) {
    val items = mutableStateListOf<Title>().apply { addAll(row.items.distinctBy { it.id }) }
    private val ids = HashSet(items.map { it.id })
    val grid = LazyGridState()
    var loading by mutableStateOf(false); private set
    var done by mutableStateOf(source == null && pager == null && (row.top10 || row.key in setOf("recent", "continue") || row.key.isBlank())); private set
    var failed by mutableStateOf(false); private set
    companion object {
        /** Whether the grid should fetch another page now (kept as a function so the rule is unit-tested). */
        fun wantsMore(near: Boolean, failed: Boolean, done: Boolean) = near && !failed && !done
    }
    private var next = 1        // page 1 too: Home drops titles that another row already showed, the full page fills those gaps

    /** How this row gets its next page from [api]: the catalogue's numbered pages, or [source] (which ends the row
     *  the first time it brings nothing new, or at 600 titles). */
    fun fetcher(api: app.nimbus.android.data.NimbusApi): suspend (String, Int) -> Pair<List<Title>, Int> {
        pager?.let { pg -> return { _: String, n: Int -> pg(api, n) } }
        val src = source ?: return { k: String, n: Int -> api.catalogRowPage(k, n) }
        return { _: String, n: Int -> val got = src(api, ids.toSet()); got to (if (got.none { it.id !in ids } || ids.size >= 600) n else n + 1) }
    }

    suspend fun more(api: app.nimbus.android.data.NimbusApi) = more(fetcher(api))

    /** Fetch pages until the list no longer wants more ([near] false), the row ends, or a page fails. */
    suspend fun fill(near: () -> Boolean, pause: Long = 30, fetch: suspend (String, Int) -> Pair<List<Title>, Int>) {
        while (wantsMore(near(), failed, done)) { more(fetch); if (pause > 0) kotlinx.coroutines.delay(pause) }
    }

    suspend fun more(fetch: suspend (String, Int) -> Pair<List<Title>, Int>) {
        if (loading || done) return
        loading = true; failed = false
        try {
            var added = 0; var tries = 0
            while (added == 0 && !done && tries++ < 4) {        // a page of titles we already have: go straight on to the next
                val (got, total) = fetch(row.key, next)
                for (t in got) if (ids.add(t.id)) { items.add(t); added++ }
                if (got.isEmpty() || next >= total) done = true
                next++
            }
        } catch (e: app.nimbus.android.data.ApiException) { if (e.code in 400..499) done = true else failed = true }
        catch (e: kotlinx.coroutines.CancellationException) { throw e }
        catch (e: Exception) { failed = true }
        finally { loading = false }
    }
}

@Composable
internal fun MoreGrid(p: PagedRow, layout: Layout, filter: BrowseFilter? = null, open: (Title) -> Unit) {
    val api = app().api
    val scope = rememberCoroutineScope()
    // the "View more" grid's own filters: what the row's titles carry decides (see BrowseFilter.matches)
    val shown by remember(p, filter) { derivedStateOf { if (filter == null || !filter.active && filter.type == "all") p.items.toList() else p.items.filter(filter::matches) } }
    // a filter that hides most titles: stop asking for more after 4 pages in a row add nothing visible (Load more takes over)
    var dry by remember(p, filter) { mutableStateOf(0) }
    // ask for the next page while about two screens of titles are still below
    val near by remember(p, filter) { derivedStateOf {
        val info = p.grid.layoutInfo; val last = info.visibleItemsInfo.lastOrNull()?.index ?: 0
        dry < 4 && last >= shown.size - 1 - 2 * info.visibleItemsInfo.size.coerceAtLeast(layout.gridCols() * 3)
    } }
    // one collector for the page's life: a key that changes while loading would cancel the request it started.
    // snapshotFlow only emits when its value CHANGES, and a page that leaves the end of the list still near (a short
    // page, a wide grid, titles we already had) puts it straight back to `true`: so keep fetching here until the list
    // reaches well past the screen, instead of waiting for an emission that never comes (the spinner then stayed forever).
    LaunchedEffect(p, api, filter) {
        if (api != null) snapshotFlow { near && !p.failed && !p.done }.collect { go ->
            if (go) {
                val fetch = p.fetcher(api)
                if (filter == null) p.fill({ near }, fetch = fetch)
                else while (PagedRow.wantsMore(near, p.failed, p.done)) {      // count pages that add nothing the filter lets through
                    val before = shown.size
                    p.more(fetch)
                    if (shown.size == before) dry++ else dry = 0
                    delay(30)
                }
            }
        }
    }
    if (filter != null && p.done && !p.failed && shown.isEmpty()) {
        Text("None of these match your filters.", Modifier.fillMaxWidth().padding(24.dp), color = Nimbus.Dim, textAlign = TextAlign.Center)
        return
    }
    TitleGrid(shown, layout, state = p.grid, open = open, footer = if (p.done && !p.failed) null else ({
        Box(Modifier.fillMaxWidth().padding(vertical = 18.dp), contentAlignment = Alignment.Center) {
            if (dry >= 4 && !p.failed && !p.loading) Text("Load more", color = Nimbus.Text, fontSize = 13.sp, fontWeight = FontWeight.SemiBold, modifier = Modifier.clip(RoundedCornerShape(50)).background(Nimbus.SurfaceHigh).clickable { dry = 0 }.padding(horizontal = 16.dp, vertical = 8.dp))
            else if (p.failed) Text("Couldn't load more · Try again", color = Nimbus.Dim, fontSize = 13.sp, modifier = Modifier.clip(RoundedCornerShape(50)).clickable { if (api != null) scope.launch { p.more(api) } }.padding(horizontal = 14.dp, vertical = 8.dp))
            else CircularProgressIndicator(Modifier.size(24.dp), color = Nimbus.Dim, strokeWidth = 2.5.dp)
        }
    }))
}

@Composable
private fun FilterChip(text: String, selected: Boolean, modifier: Modifier = Modifier, onClick: () -> Unit) {
    Text(
        text, color = if (selected) Color(0xFF0F1218) else Nimbus.Text, fontSize = 13.sp, fontWeight = FontWeight.SemiBold,
        modifier = modifier.clip(RoundedCornerShape(50)).background(if (selected) Color.White else Color.Transparent)
            .border(1.dp, if (selected) Color.White else Color(0x66FFFFFF), RoundedCornerShape(50)).clickable(onClick = onClick).padding(horizontal = 14.dp, vertical = 6.dp),
    )
}

/** Wordmark left, profile right, Shows / Films chips under it. Clear over the hero, solid once you scroll. */
@Composable
private fun HomeTopBar(solid: Boolean, layout: Layout, onProfile: () -> Unit) {
    val s = app().session.state.collectAsState().value
    val bg by animateColorAsState(if (solid) Nimbus.Bg.copy(alpha = 0.97f) else Color.Transparent, tween(220), label = "bar")
    Column(
        Modifier.fillMaxWidth()
            .background(if (solid) Brush.verticalGradient(listOf(bg, bg)) else Brush.verticalGradient(listOf(Color(0xB3000000), Color.Transparent)))
            .statusBarsPadding().padding(horizontal = layout.gutter),
    ) {
        Row(Modifier.fillMaxWidth().height(52.dp), verticalAlignment = Alignment.CenterVertically) {
            if (!layout.tv) { Wordmark(if (layout.compact) 21 else 23); Spacer(Modifier.width(8.dp)); KidsBubble() }      // TV shows it on the rail
            Spacer(Modifier.weight(1f))
            if (!layout.tv) ProfileAvatar(30.dp, Modifier.clickable(onClick = onProfile))      // TV: the rail's You does this
        }
    }
}

/** Shows / Films / On my server, between the hero's buttons and Continue Watching: centred under the centred phone hero,
 *  on wider windows left-aligned on the same edge as the hero's Play / My List buttons. */
@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun CategoryStrip(filter: String, layout: Layout, filters: BrowseFilter? = null, onFilters: () -> Unit = {}, onFilter: (String) -> Unit) {
    FlowRow(      // wraps onto a second line on the narrowest screens (the fold's outer display) instead of running off
        Modifier.fillMaxWidth().padding(top = 14.dp).then(if (layout.compact) Modifier.padding(horizontal = layout.gutter) else Modifier.padding(start = layout.gutter + 8.dp)),
        horizontalArrangement = if (layout.compact) Arrangement.spacedBy(8.dp, Alignment.CenterHorizontally) else Arrangement.spacedBy(8.dp),
        verticalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        FilterChip("Shows", filter == "show", Modifier.tvLeftToRail()) { onFilter(if (filter == "show") "all" else "show") }
        FilterChip("Films", filter == "movie") { onFilter(if (filter == "movie") "all" else "movie") }
        FilterChip("On my server", filter == "mine") { onFilter(if (filter == "mine") "all" else "mine") }
        if (filters != null) FiltersButton(filters, onClick = onFilters)      // genres, age rating, year, length, language… (the web's filter bar)
    }
}

@Composable
fun HomeScreen(data: BrowseData, layout: Layout, open: (Title) -> Unit, onProfile: () -> Unit = {}) {
    var more by remember { mutableStateOf<MediaRow?>(null) }
    val pages = remember(data.rows) { HashMap<String, PagedRow>() }      // expanded rows keep what they loaded (and where you were) until Home reloads
    var returnTo by remember { mutableStateOf<Any?>(null) }       // TV: what had focus when "View more" was opened
    LaunchedEffect(more) { if (more == null && returnTo != null) { withFrameNanos { }; withFrameNanos { }; TvFocus.restoreTo(returnTo); returnTo = null } }
    // Home stays alive under "View more" (not drawn, not focusable), so Back returns to the same row at the same scroll position
    Box(Modifier.fillMaxSize().keepAlive(more == null)) { HomeBody(data, layout, open, onProfile) { returnTo = TvFocus.mark(); more = it } }
    more?.let { r ->
        var mf by remember(r) { mutableStateOf(BrowseFilter()) }      // this grid's own filters
        var mfSheet by remember(r) { mutableStateOf(false) }
        BackHandler { more = null }
        if (mfSheet) FilterSheet(mf, catalogue = false, onChange = { mf = it }) { mfSheet = false }
        Column(Modifier.fillMaxSize().background(Nimbus.Bg).statusBarsPadding().tvSafe(h = 48).tvEnter(r.key)) {
            Row(Modifier.fillMaxWidth().height(56.dp).padding(end = layout.gutter), verticalAlignment = Alignment.CenterVertically) {
                if (layout.tv) Spacer(Modifier.width(layout.gutter)) else IconButton(onClick = { more = null }) { Icon(Icons.AutoMirrored.Filled.ArrowBack, "Back", tint = Nimbus.Text) }
                Text(r.title, style = MaterialTheme.typography.titleLarge, color = Nimbus.Text, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f))
                FiltersButton(mf) { mfSheet = true }
            }
            MoreGrid(remember(r) { pages.getOrPut(r.key + ":" + r.items.size) { PagedRow(r) } }, layout, filter = mf.takeIf { it.active }, open = open)
        }
    }
}

@Composable
private fun HomeBody(data: BrowseData, layout: Layout, open: (Title) -> Unit, onProfile: () -> Unit, showMore: (MediaRow) -> Unit) {
    val app = app()
    val rows = data.rows
    @Suppress("UNUSED_VARIABLE") val v = data.version
    if (rows == null) { HomeSkeleton(layout); return }
    var filter by rememberSaveable { mutableStateOf("all") }
    var browse by remember { mutableStateOf(BrowseFilter()) }      // the Filters sheet's choices
    var sheet by remember { mutableStateOf(false) }
    if (sheet) FilterSheet(browse, catalogue = filter != "mine", onChange = { browse = it }) { sheet = false }
    if (browse.active) {
        // filters on: one grid of everything that matches (your titles first, then the catalogue), like the web
        BackHandler { browse = browse.cleared() }
        Box(Modifier.fillMaxSize()) {
            Column(Modifier.fillMaxSize().statusBarsPadding().padding(top = 52.dp)) {
                CategoryStrip(filter, layout, browse, { sheet = true }) { filter = it }
                Spacer(Modifier.height(8.dp))
                FilteredGrid(browse.copy(type = when (filter) { "show" -> "show"; "movie" -> "movie"; else -> "all" }), data.library, filter == "mine", layout, onClear = { browse = browse.cleared() }, open = open)
            }
            HomeTopBar(true, layout, onProfile)
        }
        return
    }
    fun keep(t: Title) = when (filter) { "show" -> t.isShow; "movie" -> !t.isShow; "mine" -> t.available; else -> true }
    val prefs = app.session.state.collectAsState().value
    val mineFirst = prefs.flag("mineFirst", false); val hideUpcoming = prefs.flag("hideUpcoming", false)
    val shown = remember(rows, filter, mineFirst, hideUpcoming) {
        rows.map { r ->
            var items = r.items.filter(::keep)
            if (hideUpcoming) items = items.filter { it.released }
            if (mineFirst && !r.top10) items = items.sortedByDescending { it.available }      // stable: keeps the row's own order inside each half
            r.copy(items = items)
        }.filter { it.items.isNotEmpty() }
    }
    val library = remember(data.library, filter) { data.library.filter(::keep) }
    val continuing = remember(library, data.version) { library.filter { inContinueWatching(app, it) } }
    val recent = remember(library) { library.filter { it.available }.sortedByDescending { it.year ?: 0 } }
    val listRows = remember(data.version, data.library, rows, filter) { homeListRows(app, data).map { r -> r.copy(items = r.items.filter(::keep)) }.filter { it.items.isNotEmpty() } }
    val hero = remember(shown, library) { shown.firstOrNull { !it.top10 }?.items?.firstOrNull() ?: library.firstOrNull() }
    val state = rememberLazyListState()
    val heroScope = rememberCoroutineScope()      // TV: focusing the hero's buttons scrolls Home right back to the top
    val solid by remember { derivedStateOf { state.firstVisibleItemIndex > 0 || state.firstVisibleItemScrollOffset > 260 } }
    Box(Modifier.fillMaxSize()) {
        LazyColumn(Modifier.fillMaxSize(), state = state, contentPadding = PaddingValues(bottom = 28.dp + LocalBarInset.current)) {
            item("hero") { if (hero != null) Hero(hero, data, layout, open, onFocus = { if (layout.tv) heroScope.launch { state.animateScrollToItem(0) } }) else Spacer(Modifier.statusBarsPadding().height(64.dp)) }
            item("filters") { CategoryStrip(filter, layout, browse, { sheet = true }) { filter = it } }
            if (continuing.isNotEmpty()) item("continue") {
                RowSection(MediaRow("continue", "Continue Watching for ${app.session.current.profileName ?: "you"}", continuing, false), layout.card, layout.gutter, { progressOf(app, it) }, open)
            }
            listRows.forEach { r -> item("home-" + r.key) { RowSection(r, layout.card, layout.gutter, onOpen = open, onMore = { showMore(r) }) } }      // lists with "Show on Home" on
            if (recent.isNotEmpty()) item("recent") {
                Column(Modifier.padding(top = 22.dp)) {
                    RowHeader("Recently Added", layout.gutter) { showMore(MediaRow("recent", "Recently Added", recent, false)) }
                    if (layout.tv) GridBlock(recent, layout, open = open) else SideGrid("recent", recent, layout, open = open)
                }
            }
            itemsIndexed(shown, key = { i, r -> "row:$i:${r.key}" }) { i, r ->
                // every third row opens up into a small grid, so Home isn't only strips
                if (i % 3 == 2 && !r.top10 && r.items.size >= layout.gridCols()) Column(Modifier.padding(top = 22.dp)) {
                    RowHeader(r.title, layout.gutter) { showMore(r) }
                    if (layout.tv) GridBlock(r.items, layout, open = open) else SideGrid(r.key, r.items, layout, open = open)
                } else RowSection(r, layout.card, layout.gutter, onOpen = open, onMore = if (r.top10) null else ({ showMore(r) }), loop = !layout.tv)
            }
            if (shown.isEmpty() && recent.isEmpty()) item("empty") {
                Text(data.error ?: if (filter == "all") "Nothing here yet. Add films or shows on the server." else "Nothing matches that filter.", Modifier.padding(layout.gutter), color = Nimbus.Dim)
            }
        }
        HomeTopBar(solid, layout, onProfile)
    }
}

/** Hero height on wide windows: 16:9 of the width, but never more than about half the window's height. */
@Composable
internal fun heroHeight(): Dp {
    val cfg = androidx.compose.ui.platform.LocalConfiguration.current
    return minOf(cfg.screenWidthDp * 9f / 16f, cfg.screenHeightDp * 0.48f).coerceAtLeast(220f).dp
}

@Composable
private fun Hero(t0: Title, data: BrowseData, layout: Layout, open: (Title) -> Unit, onFocus: () -> Unit = {}) {
    val app = app(); val api = app.api; val ctx = LocalContext.current
    val t = data.owned(t0) ?: t0
    val playable = playableOf(app, t)
    @Suppress("UNUSED_VARIABLE") val v = data.version
    val inList = app.lists?.listsWith(t0)?.isNotEmpty() == true
    Box(Modifier.fillMaxWidth().then(if (layout.compact) Modifier.aspectRatio(0.74f) else Modifier.height(heroHeight())).then(if (layout.tv) Modifier else Modifier.clickable { open(t0) })) {
        // wide windows: a 16:9-ish crop focused a little above the middle (faces, titles), never a stretched poster
        AsyncImage(model = api?.abs(if (layout.compact) (t0.poster ?: t0.backdrop ?: t0.wide) else (t0.backdrop ?: t0.wide)), contentDescription = t0.title, contentScale = ContentScale.Crop,
            alignment = if (layout.compact) Alignment.Center else androidx.compose.ui.BiasAlignment(0f, -0.35f), modifier = Modifier.fillMaxSize())
        if (layout.compact) Box(Modifier.fillMaxSize().background(Brush.verticalGradient(0f to Color(0x33000000), 0.45f to Color.Transparent, 0.82f to Nimbus.Bg.copy(alpha = 0.92f), 1f to Nimbus.Bg)))
        else {
            // a clean fade into the page at the bottom, and a soft shade on the left behind the title and buttons
            Box(Modifier.fillMaxSize().background(Brush.horizontalGradient(0f to Nimbus.Bg.copy(alpha = 0.75f), 0.5f to Color.Transparent)))
            Box(Modifier.fillMaxSize().background(Brush.verticalGradient(0f to Color(0x40000000), 0.25f to Color.Transparent, 0.6f to Color.Transparent, 0.88f to Nimbus.Bg.copy(alpha = 0.85f), 1f to Nimbus.Bg)))
        }
        Column(Modifier.align(Alignment.BottomCenter).fillMaxWidth().padding(horizontal = layout.gutter + 8.dp, vertical = 6.dp), horizontalAlignment = if (layout.compact) Alignment.CenterHorizontally else Alignment.Start) {
            if (t0.logo != null) AsyncImage(model = api?.abs(t0.logo), contentDescription = t0.title, contentScale = ContentScale.Fit, modifier = Modifier.height(72.dp).widthIn(max = 260.dp))
            else Text(t0.title, color = Color.White, style = MaterialTheme.typography.displaySmall, maxLines = 2, overflow = TextOverflow.Ellipsis, textAlign = if (layout.compact) TextAlign.Center else TextAlign.Start)
            Spacer(Modifier.height(8.dp))
            Text(listOfNotNull(t0.genres.take(2).joinToString(" · ").ifBlank { null }, t0.year?.toString()).joinToString("  ·  "), color = Nimbus.Dim, fontSize = 13.sp, maxLines = 1, overflow = androidx.compose.ui.text.style.TextOverflow.Ellipsis)
            Spacer(Modifier.height(12.dp))
            Row(Modifier.then(if (layout.compact) Modifier.fillMaxWidth() else Modifier.width(360.dp)), horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                WideButton(if (playable != null) "Play" else "Details", if (playable != null) Icons.Filled.PlayArrow else Icons.Outlined.Info, true, Modifier.weight(1f).tvHomeFocus().tvLeftToRail().onFocusChanged { if (it.isFocused) onFocus() }) { if (playable != null) playTitle(ctx, app, t, playable) else open(t0) }
                WideButton("My List", if (inList) Icons.Filled.Check else Icons.Filled.Add, false, Modifier.weight(1f)) { SaveTo.title = t0 }      // the list picker ("Save to…")
            }
        }
    }
}

/** Shimmering placeholders in the shape of Home, so first load never shows a blank screen or a spinner. */
@Composable
fun HomeSkeleton(layout: Layout) {
    Column(Modifier.fillMaxSize().shimmer()) {
        Box(Modifier.fillMaxWidth().then(if (layout.compact) Modifier.aspectRatio(0.9f) else Modifier.height(heroHeight())).background(Nimbus.Surface))
        repeat(2) {
            Box(Modifier.padding(start = layout.gutter, top = 22.dp).width(170.dp).height(16.dp).clip(RoundedCornerShape(6.dp)).background(Nimbus.Surface))
            Row(Modifier.padding(start = layout.gutter, top = 10.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                repeat(4) { Box(Modifier.width(layout.card).aspectRatio(16f / 9f).clip(RoundedCornerShape(10.dp)).background(Nimbus.Surface)) }
            }
        }
    }
}

@Composable
fun SearchScreen(layout: Layout, open: (Title) -> Unit, st: SearchState = remember { SearchState() }, library: () -> List<Title> = { emptyList() }) {
    val app = app()
    // kept in BrowseData (outside this page), so the query, results and scroll survive fold / unfold, rotation and tab changes
    var q by st::q
    var mode by st::mode     // people only show under their own tab
    var results by st::results
    var people by st::people
    var person by remember { mutableStateOf<JsonObject?>(null) }
    var busy by remember { mutableStateOf(false) }
    val scope = rememberCoroutineScope()
    LaunchedEffect(q) {
        if (q == st.loaded) return@LaunchedEffect      // already have these results (page shown again)
        person = null
        if (q.trim().length < 2) { results = emptyList(); people = emptyList(); st.loaded = q; return@LaunchedEffect }
        delay(350); busy = true
        try {
            // your own titles first, matched ignoring accents and punctuation (files TMDB doesn't know are found too)
            val needle = foldText(q)
            val mine = if (needle.isEmpty()) emptyList() else library().filter { foldText(it.title).contains(needle) }.take(30)
            val o = try { app.api?.get("/api/catalog/search?q=${enc(q.trim())}&people=1") } catch (e: Exception) { if (mine.isEmpty()) throw e else null }
            val remote = o?.get("results").arr().mapNotNull { it.obj()?.let(Title::from) }
            results = mine + remote.filter { r -> mine.none { m -> m.id == r.id || (r.tmdbId != null && m.tmdbId == r.tmdbId && m.type == r.type) } }
            people = o?.get("people").arr().mapNotNull { it.obj() }
            st.loaded = q
        } catch (e: Exception) { results = emptyList(); people = emptyList() }
        busy = false
    }
    BackHandler(person != null) { person = null }
    val box = remember { androidx.compose.ui.focus.FocusRequester() }; val chips = remember { androidx.compose.ui.focus.FocusRequester() }
    Column(Modifier.fillMaxSize().statusBarsPadding().tvSafe(h = 48).tvEntry(box)) {      // TV: coming in from the rail lands on the search box
        OutlinedTextField(
            value = q, onValueChange = { q = it }, singleLine = true, placeholder = { Text("Search films and shows", color = Nimbus.Faint) },
            leadingIcon = { Icon(Icons.Filled.Search, null, tint = Nimbus.Dim) },
            trailingIcon = { if (q.isNotEmpty()) IconButton(onClick = { q = "" }) { Icon(Icons.Filled.Close, "Clear", tint = Nimbus.Dim) } },
            shape = RoundedCornerShape(12.dp), modifier = Modifier.fillMaxWidth().padding(start = layout.gutter, end = layout.gutter, top = 12.dp, bottom = 8.dp).tvField().focusRequester(box).tvNext(down = chips).testTag("search"),      // TV: box, then the chips, then the results
            keyboardOptions = KeyboardOptions(imeAction = ImeAction.Search),
            colors = OutlinedTextFieldDefaults.colors(focusedBorderColor = Color.Transparent, unfocusedBorderColor = Color.Transparent, focusedContainerColor = Nimbus.SurfaceHigh, unfocusedContainerColor = Nimbus.SurfaceHigh),
        )
        Row(Modifier.padding(horizontal = layout.gutter, vertical = 4.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            FilterChip("Films & shows", mode == "titles", Modifier.tvLeftToRail().focusRequester(chips)) { mode = "titles"; person = null }
            FilterChip("People", mode == "people") { mode = "people" }
        }
        val p = person
        when {
            busy && results.isEmpty() && people.isEmpty() -> if (mode == "titles") SkeletonGrid(layout.gridCols(), layout.gutter, layout.poster) else SkeletonList()
            q.trim().length < 2 -> Text("Find anything on your server or in the catalogue.", Modifier.padding(layout.gutter), color = Nimbus.Dim)
            mode == "titles" -> if (results.isEmpty()) Text("Nothing found for “${q.trim()}”.", Modifier.padding(layout.gutter), color = Nimbus.Dim) else TitleGrid(results, layout, open = open, state = st.grid)
            p != null -> Column {
                Text(p.s("name") ?: "", Modifier.padding(horizontal = layout.gutter, vertical = 8.dp), style = MaterialTheme.typography.titleLarge, color = Nimbus.Text)
                TitleGrid((p["knownForCredits"].arr().ifEmpty { p["credits"].arr() }).mapNotNull { it.obj()?.let(Title::from) }.distinctBy { it.id }, layout, open = open)
            }
            people.isEmpty() -> Text("No people found for “${q.trim()}”.", Modifier.padding(layout.gutter), color = Nimbus.Dim)
            else -> LazyColumn(contentPadding = PaddingValues(horizontal = layout.gutter, vertical = 8.dp)) {
                items(people, key = { it["id"].int() ?: it.hashCode() }) { o ->
                    Row(Modifier.fillMaxWidth().clip(RoundedCornerShape(12.dp)).clickable {
                        val id = o["id"].int() ?: return@clickable
                        scope.launch { person = try { app.api?.person(id) } catch (e: Exception) { null } }
                    }.padding(vertical = 8.dp), verticalAlignment = Alignment.CenterVertically) {
                        Box(Modifier.size(52.dp).clip(CircleShape).background(Nimbus.SurfaceHigh)) { AsyncImage(model = app.api?.abs(o.s("photo")), contentDescription = null, contentScale = ContentScale.Crop, modifier = Modifier.fillMaxSize()) }
                        Spacer(Modifier.width(14.dp))
                        Column { Text(o.s("name") ?: "", color = Nimbus.Text, fontWeight = FontWeight.SemiBold); o.s("knownFor")?.let { Text(it, color = Nimbus.Dim, fontSize = 13.sp, lineHeight = 18.sp) } }
                    }
                }
            }
        }
    }
}

/** Every title the app has seen this session, by id (for lists and ratings, which only store ids). */
internal fun knownTitles(app: NimbusApp, data: BrowseData): Map<String, Title> {
    val known = HashMap<String, Title>()
    data.rows?.forEach { r -> r.items.forEach { known[it.id] = it } }
    data.library.forEach { known[it.id] = it }
    app.titles.values.forEach { known[it.id] = it }
    return known
}

@Composable
fun ListScreen(data: BrowseData, layout: Layout, open: (Title) -> Unit) = ListsScreen(data, layout, open)
