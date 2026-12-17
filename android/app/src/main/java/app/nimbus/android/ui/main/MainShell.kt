// The signed-in app frame: tabs, window-size Layout, BrowseData and navigation between pages.

package app.nimbus.android.ui.main

import app.nimbus.android.ui.CardMenu
import app.nimbus.android.data.ConnHealth
import app.nimbus.android.ui.FirstPaint
import app.nimbus.android.data.HomeCache
import kotlinx.coroutines.async

import app.nimbus.android.ui.SaveTo
import app.nimbus.android.ui.handoff.ApprovalHost
import androidx.compose.ui.graphics.graphicsLayer
import app.nimbus.android.ui.Appear
import app.nimbus.android.ui.GrowFrom
import kotlinx.coroutines.launch
import app.nimbus.android.ui.Motion
import app.nimbus.android.ui.pressScale
import androidx.activity.compose.BackHandler
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.AutoAwesome
import androidx.compose.material.icons.outlined.AutoAwesome
import androidx.compose.material.icons.filled.Bookmark
import androidx.compose.material.icons.filled.Download
import androidx.compose.material.icons.filled.Home
import androidx.compose.material.icons.filled.LiveTv
import androidx.compose.material.icons.filled.Search
import androidx.compose.material.icons.filled.Person
import androidx.compose.material.icons.outlined.BookmarkBorder
import androidx.compose.material.icons.outlined.FileDownload
import androidx.compose.material.icons.outlined.Home
import androidx.compose.material.icons.outlined.LiveTv
import androidx.compose.material.icons.outlined.Person
import androidx.compose.material.icons.outlined.Search
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.interaction.collectIsFocusedAsState
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.union
import androidx.compose.foundation.layout.only
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.foundation.layout.navigationBars
import androidx.compose.foundation.layout.mandatorySystemGestures
import androidx.compose.foundation.layout.size
import androidx.compose.ui.draw.clip
import androidx.compose.runtime.key
import androidx.compose.material3.Icon
import androidx.compose.material3.NavigationBar
import androidx.compose.material3.NavigationBarItem
import androidx.compose.material3.NavigationBarItemDefaults
import androidx.compose.material3.NavigationRail
import androidx.compose.material3.NavigationRailItem
import androidx.compose.material3.NavigationRailItemDefaults
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.material3.windowsizeclass.WindowSizeClass
import androidx.compose.material3.windowsizeclass.WindowWidthSizeClass
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import app.nimbus.android.data.ApiException
import app.nimbus.android.data.Row as MediaRow
import app.nimbus.android.data.Title
import app.nimbus.android.ui.Wordmark
import app.nimbus.android.ui.app
import app.nimbus.android.ui.theme.Nimbus
import app.nimbus.android.ui.tv.TvShell
import app.nimbus.android.ui.tv.isTv

enum class Tab(val label: String, val icon: ImageVector, val outline: ImageVector) {
    Home("Home", Icons.Filled.Home, Icons.Outlined.Home),
    /** Phones and tablets only (the TV rail leaves it out): grids of recommendations, yours first. */
    Recommended("For You", Icons.Filled.AutoAwesome, Icons.Outlined.AutoAwesome), Search("Search", Icons.Filled.Search, Icons.Outlined.Search),
    Lists("My List", Icons.Filled.Bookmark, Icons.Outlined.BookmarkBorder),
    /** only once the server has live channels (LiveState.available) */
    Live("Live", Icons.Filled.LiveTv, Icons.Outlined.LiveTv),
    Downloads("Downloads", Icons.Filled.Download, Icons.Outlined.FileDownload), Settings("You", Icons.Filled.Person, Icons.Outlined.Person),
}

/** Sizes that change with the window: phone / cover screen, unfolded foldable or small tablet, big tablet / TV. */
data class Layout(val compact: Boolean, val expanded: Boolean, val gutter: Dp, val card: Dp, val gridMin: Dp, val columns: Int = 0, val poster: Boolean = true, val tv: Boolean = false)

/** Everything the browse screens share, loaded once per profile and kept while the app is open. */
class BrowseData {
    var rows by mutableStateOf<List<MediaRow>?>(null)
    var library by mutableStateOf<List<Title>>(emptyList())
    var error by mutableStateOf<String?>(null)
    var version by mutableStateOf(0)        // bumped when synced state (progress, lists, ratings) changes
    var reload by mutableStateOf(0)         // bumped by "Try again": loads the library and rows again
    val search = SearchState()
    val recs = RecsState()
    fun owned(t: Title): Title? = if (t.videoPath != null || t.episodes.isNotEmpty()) t else library.firstOrNull { it.tmdbId != null && it.tmdbId == t.tmdbId && it.type == t.type }
}

/** What the Search page was doing: the query, its results and where the grid was scrolled to. */
class SearchState {
    var q by mutableStateOf("")
    var mode by mutableStateOf("titles")
    var results by mutableStateOf<List<Title>>(emptyList())
    var people by mutableStateOf<List<kotlinx.serialization.json.JsonObject>>(emptyList())
    var loaded: String? = null
    val grid = androidx.compose.foundation.lazy.grid.LazyGridState()
}

/** Window width → sizes. Shared with tests and the TV layout. */
fun layoutFor(width: WindowWidthSizeClass, columns: Int, poster: Boolean, tv: Boolean): Layout = when (width) {
    WindowWidthSizeClass.Compact -> Layout(true, false, 18.dp, 148.dp, 150.dp)
    WindowWidthSizeClass.Medium -> Layout(false, false, 24.dp, 200.dp, 180.dp)
    else -> Layout(false, true, if (tv) 48.dp else 32.dp, if (tv) 264.dp else 232.dp, 210.dp)
}.copy(columns = columns, poster = poster, tv = tv)

@Composable
fun MainShell(size: WindowSizeClass, startTab: Tab = Tab.Home) {
    val app = app()
    val ctx = androidx.compose.ui.platform.LocalContext.current
    val session = app.session.state.collectAsState().value
    val tv = remember { ctx.isTv() }
    val layout = layoutFor(size.widthSizeClass, session.gridColumns, session.pref("gridCard", "poster") == "poster", tv)
    var tab by rememberSaveable { mutableStateOf(startTab) }
    var stack by rememberSaveable { mutableStateOf(listOf<String>()) }     // details opened from details keep a back stack
    val data = remember(session.profileId) { BrowseData() }
    // the bottom bar no longer has two looks: drop the old choice ("bar") and its labels switch from stored settings
    LaunchedEffect(Unit) { if ("bar" in session.prefs || "barLabels" in session.prefs) app.session.update { it.copy(prefs = it.prefs - "bar" - "barLabels") } }
    UpdatePrompt()   // a newer Nimbus on GitHub Releases: asks once (at most one check a day)

    // reloads when the app moves to another address of the server (home Wi-Fi ↔ mobile data ↔ the tunnel) too, so a
    // screen that couldn't load a moment ago fills in by itself
    LaunchedEffect(session.baseUrl) { LiveState.refresh(app.api) }      // shows the Live tab when the server has channels
    LaunchedEffect(data, app.libraryVersion.value, data.reload, session.baseUrl) {
        app.sync?.onChange = { data.version++ }
        val api = app.api ?: return@LaunchedEffect
        val server = session.serverId ?: session.baseUrl ?: ""
        val pid = session.profileId
        // cache-first: the last library + Home rows this device saw draw at once, then the server's answers replace them
        if (data.rows == null) {
            val (lib0, rows0) = kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.IO) {
                HomeCache.load(ctx, server, pid, "library") to HomeCache.load(ctx, server, pid, "rows-home")
            }
            if (data.rows == null) {
                try { lib0?.let { if (data.library.isEmpty()) data.library = api.libraryFrom(it) } } catch (_: Exception) {}
                try { rows0?.let { api.rowsFrom(it).takeIf { r -> r.isNotEmpty() }?.let { r -> data.rows = r } } } catch (_: Exception) {}
            }
        }
        // both asked for at once (they used to go one after the other)
        val libQ = async { try { Result.success(api.libraryJson()) } catch (e: Exception) { Result.failure(e) } }
        val rowsQ = async { try { Result.success(api.catalogRowsJson("home")) } catch (e: Exception) { Result.failure(e) } }
        // a sign-in that the server no longer accepts goes back to the sign-in screen; an unreachable server keeps what is
        // already on screen and offers "Try again"
        libQ.await().onSuccess { o ->
            data.library = api.libraryFrom(o)
            launch(kotlinx.coroutines.Dispatchers.IO) { HomeCache.save(ctx, server, pid, "library", o) }
        }.onFailure { e ->
            if (e is ApiException) {
                if (e.code == 401) { rowsQ.cancel(); app.session.signOut(); return@LaunchedEffect }
            }
        }
        rowsQ.await().onSuccess { o ->
            data.rows = api.rowsFrom(o); data.error = null
            launch(kotlinx.coroutines.Dispatchers.IO) { HomeCache.save(ctx, server, pid, "rows-home", o) }
        }.onFailure { e ->
            if (e is ApiException && e.code == 401) { app.session.signOut(); return@LaunchedEffect }
            if (data.rows == null) data.rows = emptyList()
            data.error = e.message
        }
    }
    // first real content on screen (cached or fresh rows, or an error to show): the launch screen can go
    LaunchedEffect(data.rows, data.error) { if (data.rows != null || data.error != null) FirstPaint.ready = true }
    // reachability follows what really happens to requests on the address in use (ConnHealth), not one failed call
    val health = ConnHealth.status.collectAsState().value
    // while requests are failing, check again quietly (a light auth/state call after trying every address); once the
    // server answers, the screen refreshes by itself
    LaunchedEffect(health != ConnHealth.Status.Ok) {
        if (health == ConnHealth.Status.Ok) return@LaunchedEffect
        while (true) {
            kotlinx.coroutines.delay(if (ConnHealth.status.value == ConnHealth.Status.Down) 10_000 else 3_000)
            kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.IO) {
                try { app.reconnect() } catch (e: Exception) { }
                try { app.api?.authState() } catch (e: Exception) { }
            }
            if (ConnHealth.status.value == ConnHealth.Status.Ok) { data.reload++; break }
        }
    }
    val scope = androidx.compose.runtime.rememberCoroutineScope()
    val retry: () -> Unit = { scope.launch { kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.IO) { try { app.reconnect() } catch (e: Exception) { } }; data.reload++ } }

    val open: (Title) -> Unit = { t -> app.titles[t.id] = t; stack = stack + t.id }
    val back = { stack = stack.dropLast(1) }
    val detail = stack.lastOrNull()?.let { app.titles[it] }
    if (tv) BackHandler(detail != null) { back() }
    BackHandler(detail == null && tab != Tab.Home) { tab = Tab.Home }

    val content: @Composable (Modifier) -> Unit = { m ->
        Box(m.fillMaxSize()) {
            // changing tab: the new page fades in with a slight rise (Motion.Base); Home itself stays put so its scroll isn't lost
            if (tab == Tab.Home) HomeScreen(data, layout, open) { tab = Tab.Settings }
            else Appear(tab) {
                when (tab) {
                    Tab.Recommended -> RecommendedScreen(data, layout, open)
                    Tab.Search -> SearchScreen(layout, open, data.search) { data.library }
                    Tab.Lists -> ListScreen(data, layout, open)
                    Tab.Live -> LiveScreen(layout)
                    Tab.Downloads -> DownloadsScreen(data, layout, open)
                    else -> SettingsScreen(data, layout, open)
                }
            }
            ApprovalHost()
            SaveTo.title?.let { t -> SaveToListDialog(t, data) { SaveTo.title = null } }      // "Save to…" (list picker)
            CardMenu.title?.let { t -> CardMenuDialog(t, data, open) { CardMenu.title = null } }      // hold a card: quick menu
            val secureHint by app.secureDownHint.collectAsState()
            if (health == ConnHealth.Status.Down && tab != Tab.Downloads) OfflineBanner(session.serverName, Modifier.align(androidx.compose.ui.Alignment.TopCenter), secureHint, retry)
        }
    }

    if (!tv) {
        // phones, cover screens, unfolded foldables and tablets: one layout, bottom bar everywhere. The tree is the same
        // whatever the window size, so folding / unfolding / rotating keeps every page's state (search, scroll, tab);
        // details open on top of the page, which stays composed underneath and comes back exactly as it was.
        Box(Modifier.fillMaxSize().background(Nimbus.Bg)) {
            // the floating pill is the only bottom bar: pages run full height underneath it and end their lists with
            // LocalBarInset of space, so the last line is never hidden behind the pill
            androidx.compose.runtime.CompositionLocalProvider(LocalBarInset provides 84.dp) { content(Modifier) }
            Box(Modifier.align(androidx.compose.ui.Alignment.BottomCenter)) { NimbusBottomBar(tab) { tab = it; stack = emptyList() } }
            if (detail != null) Box(Modifier.fillMaxSize().background(Nimbus.Bg)
                .clickable(interactionSource = remember { androidx.compose.foundation.interaction.MutableInteractionSource() }, indication = null) { }) {
                BackHandler { back() }      // composed after the page, so it wins over the page's own back handling
                key(detail.id) { GrowFrom(detail.id) { DetailScreen(detail, data, layout, open) { back() } } }
            }
        }
    } else {
        // Android TV: side rail (easy with a remote); an opened title is drawn over the page, which stays alive underneath
        // so Back lands on the same card at the same scroll position. See ui/tv/TvShell.kt
        TvShell(tab, { tab = it; stack = emptyList() }, detail?.id, { back() }, content) { if (detail != null) key(detail.id) { DetailScreen(detail, data, layout, open) { back() } } }
    }
}


/** How much room a page leaves at the end of its lists for the floating bottom bar (0 on TV and on pages drawn over it). */
val LocalBarInset = androidx.compose.runtime.compositionLocalOf { 0.dp }

/** Bottom inset for the bar and the content above it: the navigation bar or, where a device reports none for its
 *  gesture pill (some foldables' inner screens), the gesture area, so labels never sit under the pill. */
@Composable
fun Modifier.bottomSystemPadding(): Modifier = this.windowInsetsPadding(
    androidx.compose.foundation.layout.WindowInsets.navigationBars
        .union(androidx.compose.foundation.layout.WindowInsets.mandatorySystemGestures)
        .only(androidx.compose.foundation.layout.WindowInsetsSides.Bottom),
)


/** The bottom bar on phones, foldables and tablets: one floating pill of icons (the only look there is). */
@Composable
fun NimbusBottomBar(tab: Tab, onTab: (Tab) -> Unit) {
    Row(
        Modifier.bottomSystemPadding().padding(bottom = 10.dp).clip(androidx.compose.foundation.shape.RoundedCornerShape(50)).background(Nimbus.SurfaceHigh.copy(alpha = 0.97f))
            .border(1.dp, Nimbus.Line, androidx.compose.foundation.shape.RoundedCornerShape(50)).padding(horizontal = 8.dp, vertical = 6.dp),
        horizontalArrangement = androidx.compose.foundation.layout.Arrangement.spacedBy(4.dp),
    ) {
        Tab.entries.filter { it != Tab.Live || LiveState.available }.forEach { t ->
            val sel = tab == t
            val src = remember { androidx.compose.foundation.interaction.MutableInteractionSource() }
            val bg by androidx.compose.animation.animateColorAsState(if (sel) Color(0x1FFFFFFF) else Color.Transparent, androidx.compose.animation.core.tween(Motion.Fast), label = "tabBg")
            val tint by androidx.compose.animation.animateColorAsState(if (sel) Color.White else Nimbus.Dim, androidx.compose.animation.core.tween(Motion.Fast), label = "tab")
            Box(Modifier.size(48.dp).pressScale(src, 0.9f).clip(androidx.compose.foundation.shape.CircleShape).background(bg).clickable(interactionSource = src, indication = null) { onTab(t) }, contentAlignment = androidx.compose.ui.Alignment.Center) {
                Icon(if (sel) t.icon else t.outline, t.label, tint = tint, modifier = Modifier.size(24.dp))
            }
        }
    }
}

/** The side rail, Android TV only: wordmark on top, quiet icons, white when selected. */
@Composable
fun NimbusRail(tab: Tab, onTab: (Tab) -> Unit) {
    Column(Modifier.width(84.dp).fillMaxHeight().background(Nimbus.Bg).statusBarsPadding().padding(vertical = 14.dp), horizontalAlignment = androidx.compose.ui.Alignment.CenterHorizontally) {
        Wordmark(15); KidsBubble(Modifier.padding(top = 4.dp)); Spacer(Modifier.height(22.dp))
        Tab.entries.filter { it != Tab.Recommended && (it != Tab.Live || LiveState.available) }.forEach { t ->
            val sel = tab == t
            val src = remember { androidx.compose.foundation.interaction.MutableInteractionSource() }
            val focused = src.collectIsFocusedAsState().value
            Column(
                Modifier.padding(vertical = 4.dp).size(68.dp, 60.dp).clip(androidx.compose.foundation.shape.RoundedCornerShape(14.dp))
                    .background(if (focused) Color.White else if (sel) Color(0x14FFFFFF) else Color.Transparent).clickable(interactionSource = src, indication = null) { onTab(t) },
                horizontalAlignment = androidx.compose.ui.Alignment.CenterHorizontally, verticalArrangement = androidx.compose.foundation.layout.Arrangement.Center,
            ) {
                val c = if (focused) Color(0xFF0F1218) else if (sel) Color.White else Nimbus.Faint
                Icon(if (sel) t.icon else t.outline, t.label, tint = c, modifier = Modifier.size(24.dp))
                Text(t.label, color = c, fontSize = tabLabelSize(), maxLines = 1, overflow = androidx.compose.ui.text.style.TextOverflow.Ellipsis, softWrap = false, modifier = Modifier.padding(top = 3.dp))
            }
        }
    }
}

/** Kids profiles look the same as everyone's; only this small bubble next to the wordmark says so. */
@Composable
fun KidsBubble(modifier: Modifier = Modifier) {
    if (app().session.state.collectAsState().value.profileKids) Text(
        "kids", modifier.background(Nimbus.Accent, androidx.compose.foundation.shape.RoundedCornerShape(50)).padding(horizontal = 7.dp, vertical = 1.dp),
        color = Color.White, fontSize = 10.sp, fontWeight = androidx.compose.ui.text.font.FontWeight.Black, letterSpacing = 0.3.sp,
    )
}

/** Shown over a page when the server didn't answer: says so plainly and offers another go. Downloads keep working. */
@Composable
fun OfflineBanner(server: String?, modifier: Modifier = Modifier, hint: String? = null, onRetry: () -> Unit) {
    Row(
        modifier.statusBarsPadding().padding(horizontal = 14.dp, vertical = 8.dp).clip(androidx.compose.foundation.shape.RoundedCornerShape(14.dp))
            .background(Nimbus.SurfaceHigh).border(1.dp, Nimbus.Line, androidx.compose.foundation.shape.RoundedCornerShape(14.dp)).padding(start = 14.dp, end = 6.dp, top = 6.dp, bottom = 6.dp),
        verticalAlignment = androidx.compose.ui.Alignment.CenterVertically,
    ) {
        Column(Modifier.weight(1f, fill = false)) {
            Text("Can't reach ${server?.takeIf { it.isNotBlank() } ?: "the server"}", color = Nimbus.Text, fontSize = 14.sp, fontWeight = androidx.compose.ui.text.font.FontWeight.SemiBold, maxLines = 1, overflow = androidx.compose.ui.text.style.TextOverflow.Ellipsis)
            Text(hint ?: "Your downloads still play.", color = Nimbus.Dim, fontSize = 12.sp, maxLines = if (hint != null) 2 else 1, overflow = androidx.compose.ui.text.style.TextOverflow.Ellipsis)
        }
        Spacer(Modifier.width(10.dp))
        Text("Try again", color = Nimbus.Sky, fontSize = 14.sp, fontWeight = androidx.compose.ui.text.font.FontWeight.Bold,
            modifier = Modifier.clip(androidx.compose.foundation.shape.RoundedCornerShape(10.dp)).clickable(onClick = onRetry).padding(horizontal = 12.dp, vertical = 10.dp))
    }
}


/** Tab labels follow the system text size up to 1.2× and then stop growing, so "Downloads" still fits a 68dp rail item
 *  or a fifth of a folded phone's outer screen at the largest text sizes (the icons say the rest). */
@Composable
internal fun tabLabelSize(): androidx.compose.ui.unit.TextUnit {
    val scale = androidx.compose.ui.platform.LocalDensity.current.fontScale
    return (10f * minOf(scale, 1.2f) / scale).sp
}
