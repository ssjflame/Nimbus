package app.nimbus.android.ui.main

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
import androidx.compose.material.icons.filled.Bookmark
import androidx.compose.material.icons.filled.Download
import androidx.compose.material.icons.filled.Home
import androidx.compose.material.icons.filled.Search
import androidx.compose.material.icons.filled.Person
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

enum class Tab(val label: String, val icon: ImageVector) {
    Home("Home", Icons.Filled.Home), Search("Search", Icons.Filled.Search), Lists("My Lists", Icons.Filled.Bookmark),
    Downloads("Downloads", Icons.Filled.Download), Settings("You", Icons.Filled.Person),
}

/** Sizes that change with the window: phone / cover screen, unfolded foldable or small tablet, big tablet / TV. */
data class Layout(val compact: Boolean, val expanded: Boolean, val gutter: Dp, val card: Dp, val gridMin: Dp, val columns: Int = 0)

/** Everything the browse screens share, loaded once per profile and kept while the app is open. */
class BrowseData {
    var rows by mutableStateOf<List<MediaRow>?>(null)
    var library by mutableStateOf<List<Title>>(emptyList())
    var error by mutableStateOf<String?>(null)
    var version by mutableStateOf(0)        // bumped when synced state (progress, lists, ratings) changes
    fun owned(t: Title): Title? = if (t.videoPath != null || t.episodes.isNotEmpty()) t else library.firstOrNull { it.tmdbId != null && it.tmdbId == t.tmdbId && it.type == t.type }
}

@Composable
fun MainShell(size: WindowSizeClass) {
    val app = app()
    val layout = when (size.widthSizeClass) {
        WindowWidthSizeClass.Compact -> Layout(true, false, 16.dp, 168.dp, 150.dp)
        WindowWidthSizeClass.Medium -> Layout(false, false, 24.dp, 208.dp, 180.dp)
        else -> Layout(false, true, 32.dp, 248.dp, 210.dp)
    }
    .let { l -> val chosen = app.session.state.collectAsState().value.gridColumns; l.copy(columns = if (chosen > 0) chosen else if (l.compact) 3 else 0) }
    var tab by rememberSaveable { mutableStateOf(Tab.Home) }
    var openId by rememberSaveable { mutableStateOf<String?>(null) }
    val data = remember(app.session.current.profileId) { BrowseData() }

    LaunchedEffect(data) {
        app.sync?.onChange = { data.version++ }
        val api = app.api ?: return@LaunchedEffect
        try { data.library = api.library() } catch (e: ApiException) { if (e.code == 401) { app.session.signOut(); return@LaunchedEffect } }
        try { data.rows = api.catalogRows("home"); data.error = null } catch (e: ApiException) { data.rows = emptyList(); data.error = e.message }
    }

    val open: (Title) -> Unit = { t -> app.titles[t.id] = t; openId = t.id }
    val detail = openId?.let { app.titles[it] }
    BackHandler(detail != null) { openId = null }
    BackHandler(detail == null && tab != Tab.Home) { tab = Tab.Home }

    val content: @Composable (Modifier) -> Unit = { m ->
        Box(m.fillMaxSize()) {
            when (tab) {
                Tab.Home -> HomeScreen(data, layout, open)
                Tab.Search -> SearchScreen(layout, open)
                Tab.Lists -> ListScreen(data, layout, open)
                Tab.Downloads -> DownloadsScreen(data, layout, open)
                Tab.Settings -> SettingsScreen()
            }
        }
    }

    if (layout.compact) {
        // phone / cover screen: bottom tabs, details take the whole screen
        if (detail != null) DetailScreen(detail, data, layout) { openId = null }
        else Scaffold(
            containerColor = Nimbus.Bg,
            bottomBar = {
                NimbusBottomBar(tab) { tab = it }
            },
        ) { pad -> content(Modifier.background(Nimbus.Bg).padding(bottom = pad.calculateBottomPadding())) }
    } else {
        // unfolded foldable / tablet / TV: side rail; on wide windows details open beside the list
        Row(Modifier.fillMaxSize().background(Nimbus.Bg)) {
            NimbusRail(tab) { tab = it; if (!layout.expanded) openId = null }
            if (detail != null && !layout.expanded) DetailScreen(detail, data, layout) { openId = null }
            else {
                content(Modifier.weight(1f))
                if (detail != null) {
                    Box(Modifier.width(1.dp).fillMaxHeight().background(Nimbus.Line))
                    Box(Modifier.weight(0.8f).fillMaxHeight()) { DetailScreen(detail, data, layout.copy(gutter = 20.dp)) { openId = null } }
                }
            }
        }
    }
}


/** The phone's bottom bar. Kept on its own so the design can be swapped without touching the screens. */
@Composable
fun NimbusBottomBar(tab: Tab, onTab: (Tab) -> Unit) {
    NavigationBar(containerColor = Nimbus.Surface) {
        Tab.entries.forEach { t ->
            NavigationBarItem(
                selected = tab == t, onClick = { onTab(t) }, icon = { Icon(t.icon, t.label) }, label = { Text(t.label, maxLines = 1) },
                colors = NavigationBarItemDefaults.colors(selectedIconColor = Color.White, selectedTextColor = Color.White, indicatorColor = Nimbus.Blue, unselectedIconColor = Nimbus.Dim, unselectedTextColor = Nimbus.Dim),
            )
        }
    }
}

/** The side rail for unfolded foldables, tablets and TV. */
@Composable
fun NimbusRail(tab: Tab, onTab: (Tab) -> Unit) {
    NavigationRail(containerColor = Nimbus.Surface, header = { Spacer(Modifier.height(8.dp)); Wordmark(18); KidsBubble(); Spacer(Modifier.height(12.dp)) }) {
        Tab.entries.forEach { t ->
            NavigationRailItem(
                selected = tab == t, onClick = { onTab(t) }, icon = { Icon(t.icon, t.label) }, label = { Text(t.label) },
                colors = NavigationRailItemDefaults.colors(selectedIconColor = Color.White, selectedTextColor = Color.White, indicatorColor = Nimbus.Blue, unselectedIconColor = Nimbus.Dim, unselectedTextColor = Nimbus.Dim),
            )
        }
    }
}

/** Kids profiles look the same as everyone's; only this small bubble next to the wordmark says so. */
@Composable
fun KidsBubble(modifier: Modifier = Modifier) {
    if (app().session.current.profileKids) Text("kids", modifier.background(Nimbus.SurfaceHigh, androidx.compose.foundation.shape.RoundedCornerShape(50)).padding(horizontal = 8.dp, vertical = 2.dp), color = Nimbus.Sky, fontSize = 11.sp, fontWeight = androidx.compose.ui.text.font.FontWeight.Bold)
}
