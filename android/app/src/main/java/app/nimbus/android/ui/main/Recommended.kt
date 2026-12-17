// The Recommended tab: grids from /api/recs, grouped by reason, with paging and "View more".

package app.nimbus.android.ui.main

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.height
import androidx.activity.compose.BackHandler
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.ui.text.font.FontWeight
import app.nimbus.android.data.Row as MediaRow
import app.nimbus.android.ui.tv.keepAlive
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.background
import androidx.compose.foundation.lazy.grid.GridCells
import androidx.compose.foundation.lazy.grid.GridItemSpan
import androidx.compose.foundation.lazy.grid.LazyGridState
import androidx.compose.foundation.lazy.grid.LazyVerticalGrid
import androidx.compose.foundation.lazy.grid.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.pulltorefresh.PullToRefreshBox
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.Stable
import androidx.compose.runtime.derivedStateOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.runtime.snapshotFlow
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import app.nimbus.android.NimbusApp
import app.nimbus.android.data.ApiException
import app.nimbus.android.data.BrowseFilter
import app.nimbus.android.data.NimbusApi
import app.nimbus.android.data.Title
import app.nimbus.android.data.obj
import app.nimbus.android.ui.TitleCard
import app.nimbus.android.ui.app
import app.nimbus.android.ui.shimmer
import app.nimbus.android.ui.theme.Nimbus
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.async
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.launch

/** One headed grid on the Recommended page. */
@Stable
class RecSection(val key: String, val title: String, items: List<Title>, /** the `/api/recs` row "View more" keeps loading from */ val row: String = "for-you") {
    val items = mutableStateListOf<Title>().apply { addAll(items) }
}

/** How many tiles a section shows: whole lines only, so no grid ends in a ragged row. */
internal fun wholeLines(n: Int, cols: Int, maxLines: Int): Int = if (n <= cols) n else minOf(n / cols, maxLines) * cols

/**
 * Splits the server's "for you" picks by their reason ("Because you liked X", "More sci-fi"...): a reason shared by a
 * line or more of titles becomes its own section (at most [maxGroups]), the rest stay under "Picked for you".
 */
internal fun groupByReason(picks: List<Title>, cols: Int, maxGroups: Int = 4): List<Pair<String, List<Title>>> {
    val by = LinkedHashMap<String, MutableList<Title>>()
    for (t in picks) by.getOrPut(t.reason?.trim().orEmpty()) { ArrayList() }.add(t)
    val groups = by.filter { it.key.isNotEmpty() && it.value.size >= cols }.entries.sortedByDescending { it.value.size }.take(maxGroups)
    val grouped = groups.flatMap { it.value }.map { it.id }.toSet()
    val rest = picks.filter { it.id !in grouped }
    return buildList {
        if (rest.isNotEmpty()) add("Picked for you" to rest)
        groups.forEach { add(it.key to it.value) }
    }
}

/**
 * What the Recommended page has loaded for this profile. Kept in [BrowseData], so the page comes back as it was (same
 * titles, same scroll position) after another tab, a title, a rotation or a fold.
 */
@Stable
class RecsState {
    val sections = mutableStateListOf<RecSection>()
    val more = mutableStateListOf<Title>()         // the last grid: keeps loading while you scroll
    val grid = LazyGridState()
    /** "View more" pages by section, and the one that is open: kept here so a title opened from one comes back to it. */
    val pages = HashMap<String, PagedRow>()
    var open by mutableStateOf<String?>(null)
    /** Set once a finger has dragged the page: until then the page stays at its top while sections arrive above and below. */
    var touched = false
    private val ids = HashSet<String>()
    var loaded by mutableStateOf(false); private set
    var loading by mutableStateOf(false); private set
    var refreshing by mutableStateOf(false); private set
    var done by mutableStateOf(false); private set
    var failed by mutableStateOf(false); private set
    var error by mutableStateOf<String?>(null); private set
    private var dry = 0

    private fun fresh(list: List<Title>) = list.filter { ids.add(it.id) }

    /** First load and pull-to-refresh: three rows asked for at once; what is on screen stays until the answers are in. */
    suspend fun load(api: NimbusApi, profile: String, cols: Int, refresh: Boolean = false) {
        if (loading || (loaded && !refresh)) return
        loading = true; refreshing = refresh; error = null
        try {
            val (forYou, trending, popular) = coroutineScope {
                val a = async { api.recs(profile, "for-you", 40) }
                val b = async { try { api.recs(profile, "trending", 30) } catch (e: ApiException) { emptyList() } }
                val c = async { try { api.recs(profile, "popular", 30) } catch (e: ApiException) { emptyList() } }
                Triple(a.await(), b.await(), c.await())
            }
            ids.clear(); dry = 0
            val out = ArrayList<RecSection>()
            groupByReason(fresh(forYou), cols).forEach { (title, items) -> out.add(RecSection("for:$title", title, items)) }
            fresh(trending).takeIf { it.isNotEmpty() }?.let { out.add(RecSection("trending", "Trending for you", it, "trending")) }
            fresh(popular).takeIf { it.isNotEmpty() }?.let { out.add(RecSection("popular", "Popular with your taste", it, "popular")) }
            sections.clear(); sections.addAll(out); more.clear(); pages.clear(); open = null; touched = false
            done = out.isEmpty(); failed = false; loaded = true
        } catch (e: CancellationException) { throw e }
        catch (e: Exception) { error = e.message ?: "Couldn't load recommendations"; if (!loaded) done = true }
        finally { loading = false; refreshing = false }
    }

    /** Keep fetching batches while the end of the grid is [near], until the server runs dry or a batch fails. */
    suspend fun fill(near: () -> Boolean, pause: Long = 30, next: suspend () -> Unit) {
        var rounds = 0
        while (near() && loaded && !failed && !done && rounds++ < 40) { next(); if (pause > 0) kotlinx.coroutines.delay(pause) }
    }

    /** The next batch for the last grid: the same "for you" row, leaving out everything already on the page. */
    suspend fun next(api: NimbusApi, profile: String) {
        if (loading || done || !loaded) return
        loading = true; failed = false
        try {
            val got = fresh(api.recs(profile, "for-you", 40, ids))
            more.addAll(got)
            if (got.isEmpty()) dry++ else dry = 0
            if (dry >= 2 || ids.size >= 600) done = true      // the server has nothing new for this taste right now
        } catch (e: CancellationException) { throw e }
        catch (e: ApiException) { if (e.code in 400..499) done = true else failed = true }
        catch (e: Exception) { failed = true }
        finally { loading = false }
    }
}

/** Library titles this profile hasn't started or finished, best rated first: "yours" at the top of the page. */
internal fun libraryPicks(app: NimbusApp, library: List<Title>): List<Title> {
    val sync = app.sync
    fun watched(t: Title) = sync != null && !t.isShow && sync.get("progress/${t.videoPath}").obj()?.get("done")?.toString() == "true"
    return library.filter { it.available && !watched(it) }.sortedWith(compareByDescending<Title> { it.rating ?: 0.0 }.thenByDescending { it.year ?: 0 })
}

/**
 * Recommended (phones, foldables, tablets; next to Home in the bar): grids on grids. "In your library" first, then
 * one grid per reason the server gives ("Picked for you", "Because you liked …", "Trending for you" …), and a last
 * grid that keeps loading as you scroll. Pull down to refresh. Parental limits are applied by the server.
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun RecommendedScreen(data: BrowseData, layout: Layout, open: (Title) -> Unit) {
    val app = app(); val api = app.api
    val profile = app.session.current.profileId
    val st = data.recs
    val cols = layout.gridCols()
    val scope = rememberCoroutineScope()
    @Suppress("UNUSED_VARIABLE") val v = data.version
    val mine = remember(data.library, data.version) { libraryPicks(app, data.library) }
    LaunchedEffect(api, profile) { if (api != null && profile != null) st.load(api, profile, cols) }
    // ask for more while about two screens of tiles are still below
    val near by remember(st) { derivedStateOf {
        val info = st.grid.layoutInfo; val last = info.visibleItemsInfo.lastOrNull()?.index ?: 0
        last >= info.totalItemsCount - 1 - 2 * info.visibleItemsInfo.size.coerceAtLeast(cols * 3)
    } }
    LaunchedEffect(st, api, profile) {
        // snapshotFlow only emits when its value CHANGES: a batch that leaves the end still near (few or no new titles)
        // puts it straight back to `true` and nothing would ask again - the wheel then turned forever. So keep asking
        // here until the grid reaches well past the screen, the server runs dry, or a batch fails ("Try again").
        if (api != null && profile != null) snapshotFlow { near && st.loaded && !st.failed && !st.done }.collect { go ->
            if (go) st.fill({ near }) { st.next(api, profile) }
        }
    }
    val page = st.open?.let { st.pages[it] }
    // the page stays alive under "View more" (not drawn), so Back returns to the same place
    // sections arrive in any order (your library, then the server's picks): a lazy grid keeps its first visible tile in
    // place when something is inserted above it, which would open the page part-way down. Stay at the top until touched.
    LaunchedEffect(st) { st.grid.interactionSource.interactions.collect { if (it is androidx.compose.foundation.interaction.DragInteraction.Start) st.touched = true } }
    LaunchedEffect(mine.isNotEmpty(), st.loaded, st.sections.size) { if (!st.touched) st.grid.scrollToItem(0) }
    Column(Modifier.fillMaxSize().keepAlive(page == null)) {
        PageTitle("For You", layout)
        PullToRefreshBox(isRefreshing = st.refreshing, onRefresh = { if (api != null && profile != null) scope.launch { st.load(api, profile, cols, refresh = true) } }, modifier = Modifier.fillMaxSize()) {
            LazyVerticalGrid(
                columns = GridCells.Fixed(cols), state = st.grid, modifier = Modifier.fillMaxSize(),
                contentPadding = PaddingValues(start = layout.gutter, end = layout.gutter, top = 4.dp, bottom = 28.dp + LocalBarInset.current),
                horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                // every section opens into its own full grid ("View more", as on Home) that keeps loading
                fun header(key: String, text: String, items: List<Title>, row: String?) = item(key = "h:$key", span = { GridItemSpan(maxLineSpan) }, contentType = "header") {
                    Row(Modifier.fillMaxWidth().padding(top = 14.dp, bottom = 2.dp), verticalAlignment = Alignment.CenterVertically) {
                        Text(text, Modifier.weight(1f), style = MaterialTheme.typography.titleMedium, color = Nimbus.Text, maxLines = 1, overflow = TextOverflow.Ellipsis)
                        Text("View more", color = Nimbus.Dim, fontSize = 13.sp, fontWeight = FontWeight.Medium, modifier = Modifier.clip(RoundedCornerShape(8.dp)).clickable {
                            st.pages.getOrPut(key) {
                                val r = MediaRow("recs:$key", text, items.toList(), false)
                                if (row == null || profile == null) PagedRow(r, source = { _, _ -> emptyList() }) else PagedRow(r, source = { a, have -> a.recs(profile, row, 40, have) })
                            }
                            st.open = key
                        }.padding(horizontal = 6.dp, vertical = 4.dp))
                    }
                }
                fun tiles(key: String, list: List<Title>) = items(list, key = { "$key:${it.id}" }, contentType = { "tile" }) { t ->
                    TitleCard(t, 0.dp, progress = progressOf(app, t), poster = layout.poster, fill = true, tag = false) { open(t) }
                }
                if (mine.isNotEmpty()) { header("mine", "In your library", mine, null); tiles("mine", mine.take(wholeLines(mine.size, cols, 3))) }
                if (!st.loaded && st.error == null) {
                    // grey tiles in the shape of what is coming, under whatever of yours is already there
                    item(key = "h:skeleton", span = { GridItemSpan(maxLineSpan) }, contentType = "header") {
                        Box(Modifier.padding(top = 16.dp, bottom = 4.dp).fillMaxWidth(0.45f).aspectRatio(11f).clip(RoundedCornerShape(6.dp)).background(Nimbus.SurfaceHigh).shimmer())
                    }
                    items(cols * 3, key = { "sk:$it" }, contentType = { "skeleton" }) {
                        Box(Modifier.fillMaxWidth().aspectRatio(if (layout.poster) 2f / 3f else 16f / 9f).clip(RoundedCornerShape(8.dp)).background(Nimbus.SurfaceHigh).shimmer())
                    }
                }
                st.sections.forEach { s -> header(s.key, s.title, s.items, s.row); tiles(s.key, s.items.take(wholeLines(s.items.size, cols, 4))) }
                if (st.more.isNotEmpty()) { header("more", "More for you", st.more, "for-you"); tiles("more", st.more) }
                val problem = st.error
                when {
                    problem != null && st.sections.isEmpty() -> item(key = "error", span = { GridItemSpan(maxLineSpan) }) {
                        Column(Modifier.fillMaxWidth().padding(vertical = 24.dp), horizontalAlignment = Alignment.CenterHorizontally) {
                            Text(if (mine.isEmpty()) "Recommendations couldn't load." else "More recommendations couldn't load.", color = Nimbus.Dim, fontSize = 14.sp)
                            Text("Try again", color = Nimbus.Sky, fontSize = 14.sp, modifier = Modifier.padding(top = 6.dp).clip(RoundedCornerShape(50))
                                .clickable { if (api != null && profile != null) scope.launch { st.load(api, profile, cols, refresh = true) } }.padding(horizontal = 14.dp, vertical = 8.dp))
                        }
                    }
                    st.loaded && st.sections.isEmpty() && mine.isEmpty() -> item(key = "empty", span = { GridItemSpan(maxLineSpan) }) {
                        Text("Nothing to recommend yet. Rate or watch a few things and this page fills up.", Modifier.padding(vertical = 24.dp), color = Nimbus.Dim)
                    }
                    st.loaded && !st.done -> item(key = "footer", span = { GridItemSpan(maxLineSpan) }) {
                        Box(Modifier.fillMaxWidth().padding(vertical = 18.dp), contentAlignment = Alignment.Center) {
                            if (st.failed) Text("Couldn't load more · Try again", color = Nimbus.Dim, fontSize = 13.sp, modifier = Modifier.clip(RoundedCornerShape(50))
                                .clickable { if (api != null && profile != null) scope.launch { st.next(api, profile) } }.padding(horizontal = 14.dp, vertical = 8.dp))
                            else CircularProgressIndicator(Modifier.size(24.dp), color = Nimbus.Dim, strokeWidth = 2.5.dp)
                        }
                    }
                }
            }
        }
    }
    if (page != null) {
        var mf by remember(page) { mutableStateOf(BrowseFilter()) }      // the section's own filters, like Home's View more
        var mfSheet by remember(page) { mutableStateOf(false) }
        BackHandler { st.open = null }
        if (mfSheet) FilterSheet(mf, catalogue = false, onChange = { mf = it }) { mfSheet = false }
        Column(Modifier.fillMaxSize().background(Nimbus.Bg).statusBarsPadding()) {
            Row(Modifier.fillMaxWidth().height(56.dp).padding(end = layout.gutter), verticalAlignment = Alignment.CenterVertically) {
                IconButton(onClick = { st.open = null }) { Icon(Icons.AutoMirrored.Filled.ArrowBack, "Back", tint = Nimbus.Text) }
                Text(page.row.title, style = MaterialTheme.typography.titleLarge, color = Nimbus.Text, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f))
                FiltersButton(mf) { mfSheet = true }
            }
            MoreGrid(page, layout, filter = mf.takeIf { it.active }, open = open)
        }
    }
}
