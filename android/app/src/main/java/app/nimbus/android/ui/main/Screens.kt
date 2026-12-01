package app.nimbus.android.ui.main

import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.grid.GridCells
import androidx.compose.foundation.lazy.grid.LazyVerticalGrid
import androidx.compose.foundation.lazy.grid.items
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.Check
import androidx.compose.material.icons.filled.PlayArrow
import androidx.compose.material.icons.filled.Search
import androidx.compose.material.icons.filled.Star
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.OutlinedTextFieldDefaults
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import app.nimbus.android.NimbusApp
import app.nimbus.android.data.Episode
import app.nimbus.android.data.Row as MediaRow
import app.nimbus.android.data.Title
import app.nimbus.android.data.dbl
import app.nimbus.android.data.int
import app.nimbus.android.data.obj
import app.nimbus.android.data.s
import app.nimbus.android.ui.Loading
import app.nimbus.android.ui.Pill
import app.nimbus.android.ui.PrimaryButton
import app.nimbus.android.ui.QuietButton
import app.nimbus.android.ui.RowSection
import app.nimbus.android.ui.TitleCard
import app.nimbus.android.ui.Wordmark
import app.nimbus.android.ui.app
import app.nimbus.android.ui.player.PlayerActivity
import app.nimbus.android.ui.theme.Nimbus
import coil.compose.AsyncImage
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put

/** 0..1 watched for a film, or for a show's most recently watched episode; null when never started or finished. */
private fun progressOf(app: NimbusApp, t: Title): Float? {
    val sync = app.sync ?: return null
    fun frac(path: String?): Float? {
        val o = sync.get("progress/$path").obj() ?: return null
        val pos = o["t"].dbl() ?: return null; val d = o["d"].dbl() ?: return null
        if (d <= 0 || o["done"]?.toString() == "true" || pos / d > 0.95) return null
        return (pos / d).toFloat()
    }
    return if (t.isShow) t.episodes.mapNotNull { e -> frac(e.videoPath)?.let { it to (sync.get("progress/${e.videoPath}").obj()?.get("at").dbl() ?: 0.0) } }.maxByOrNull { it.second }?.first
    else frac(t.videoPath)
}

/** The episode to play next: the one in progress, else the first unfinished, else the first. */
private fun nextEpisode(app: NimbusApp, t: Title): Episode? {
    val sync = app.sync
    val eps = t.episodes.filter { it.videoPath != null }
    if (sync == null) return eps.firstOrNull()
    val inProgress = eps.mapNotNull { e ->
        val o = sync.get("progress/${e.videoPath}").obj() ?: return@mapNotNull null
        val pos = o["t"].dbl() ?: 0.0; val d = o["d"].dbl() ?: 0.0
        if (d > 0 && pos / d <= 0.95 && o["done"]?.toString() != "true") e to (o["at"].dbl() ?: 0.0) else null
    }.maxByOrNull { it.second }?.first
    if (inProgress != null) return inProgress
    val lastDone = eps.indexOfLast { e -> sync.get("progress/${e.videoPath}") != null }
    return eps.getOrNull(lastDone + 1) ?: eps.firstOrNull()
}

@Composable
private fun PageTitle(text: String, layout: Layout) {
    Text(text, Modifier.statusBarsPadding().padding(start = layout.gutter, end = layout.gutter, top = 18.dp, bottom = 6.dp), style = MaterialTheme.typography.headlineMedium, color = Nimbus.Text)
}

@Composable
fun HomeScreen(data: BrowseData, layout: Layout, open: (Title) -> Unit) {
    val app = app()
    val rows = data.rows
    @Suppress("UNUSED_VARIABLE") val v = data.version
    if (rows == null) { Loading(); return }
    val continueRow = remember(data.library, data.version) {
        data.library.filter { progressOf(app, it) != null }.takeIf { it.isNotEmpty() }
            ?.let { MediaRow("continue", "Continue Watching for ${app.session.current.profileName ?: "you"}", it, false) }
    }
    val libraryRow = remember(data.library) {
        data.library.filter { it.available }.sortedByDescending { it.year ?: 0 }.take(40).takeIf { it.isNotEmpty() }?.let { MediaRow("library", "On your server", it, false) }
    }
    val hero = remember(rows, data.library) { rows.firstOrNull()?.items?.firstOrNull() ?: data.library.firstOrNull() }
    LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(bottom = 28.dp)) {
        item("hero") { if (hero != null) Hero(hero, layout, open) else Spacer(Modifier.statusBarsPadding()) }
        if (continueRow != null) item("continue") { RowSection(continueRow, layout.card, layout.gutter, { progressOf(app, it) }, open) }
        if (libraryRow != null) item("library") { RowSection(libraryRow, layout.card, layout.gutter, onOpen = open) }
        items(rows) { r -> RowSection(r, layout.card, layout.gutter, onOpen = open) }
        if (rows.isEmpty() && libraryRow == null) item("empty") {
            Text(data.error ?: "Nothing here yet. Add films or shows on the server.", Modifier.padding(layout.gutter), color = Nimbus.Dim)
        }
    }
}

@Composable
private fun Hero(t: Title, layout: Layout, open: (Title) -> Unit) {
    val api = app().api
    Box(Modifier.fillMaxWidth().aspectRatio(if (layout.compact) 1.25f else 2.4f).clickable { open(t) }) {
        AsyncImage(model = api?.abs(t.backdrop ?: t.wide), contentDescription = t.title, contentScale = ContentScale.Crop, modifier = Modifier.fillMaxSize())
        Box(Modifier.fillMaxSize().background(Brush.verticalGradient(listOf(Color(0x66000000), Color.Transparent, Nimbus.Bg))))
        Column(Modifier.align(Alignment.BottomStart).padding(layout.gutter)) {
            if (layout.compact) Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.padding(bottom = 8.dp)) { Wordmark(22); Spacer(Modifier.width(8.dp)); KidsBubble() }
            Text(t.title, color = Color.White, style = MaterialTheme.typography.displaySmall, maxLines = 2, overflow = TextOverflow.Ellipsis)
            Spacer(Modifier.height(6.dp))
            Text(listOfNotNull(t.genres.firstOrNull(), t.year?.toString(), t.ageRating).joinToString("  ·  "), color = Nimbus.Dim)
        }
    }
}

@Composable
private fun TitleGrid(items: List<Title>, layout: Layout, modifier: Modifier = Modifier, progress: (Title) -> Float? = { null }, open: (Title) -> Unit) {
    LazyVerticalGrid(
        columns = if (layout.columns > 0) GridCells.Fixed(layout.columns) else GridCells.Adaptive(layout.gridMin), modifier = modifier.fillMaxSize(),
        contentPadding = PaddingValues(start = layout.gutter, end = layout.gutter, top = 8.dp, bottom = 28.dp),
        horizontalArrangement = Arrangement.spacedBy(10.dp), verticalArrangement = Arrangement.spacedBy(14.dp),
    ) {
        items(items, key = { it.id }) { t ->
            Box { TitleCard(t, layout.gridMin * 3, progress = progress(t)) { open(t) } }
        }
    }
}

@Composable
fun SearchScreen(layout: Layout, open: (Title) -> Unit) {
    val app = app()
    var q by rememberSaveable { mutableStateOf("") }
    var results by remember { mutableStateOf<List<Title>>(emptyList()) }
    var busy by remember { mutableStateOf(false) }
    LaunchedEffect(q) {
        if (q.trim().length < 2) { results = emptyList(); return@LaunchedEffect }
        delay(350); busy = true
        results = try { app.api?.search(q.trim()) ?: emptyList() } catch (e: Exception) { emptyList() }
        busy = false
    }
    Column(Modifier.fillMaxSize()) {
        PageTitle("Search", layout)
        OutlinedTextField(
            value = q, onValueChange = { q = it }, singleLine = true, placeholder = { Text("Films, shows, people") },
            leadingIcon = { Icon(Icons.Filled.Search, null) }, shape = RoundedCornerShape(16.dp),
            modifier = Modifier.fillMaxWidth().padding(horizontal = layout.gutter, vertical = 8.dp),
            keyboardOptions = KeyboardOptions(imeAction = ImeAction.Search),
            colors = OutlinedTextFieldDefaults.colors(focusedBorderColor = Nimbus.Blue, unfocusedBorderColor = Nimbus.Line, focusedContainerColor = Nimbus.Surface, unfocusedContainerColor = Nimbus.Surface),
        )
        if (busy && results.isEmpty()) Loading()
        else if (q.trim().length >= 2 && results.isEmpty()) Text("Nothing found for “${q.trim()}”.", Modifier.padding(layout.gutter), color = Nimbus.Dim)
        else TitleGrid(results, layout, open = open)
    }
}

@Composable
fun ListScreen(data: BrowseData, layout: Layout, open: (Title) -> Unit) {
    val app = app()
    val keys = remember(data.version) { app.sync?.keys("item/mylist/")?.map { it.removePrefix("item/mylist/") } ?: emptyList() }
    val items = remember(keys, data.library, data.rows) {
        val known = HashMap<String, Title>()
        data.rows?.forEach { r -> r.items.forEach { known[it.id] = it } }
        data.library.forEach { known[it.id] = it }
        app.titles.values.forEach { known[it.id] = it }
        keys.mapNotNull { known[it] }
    }
    Column(Modifier.fillMaxSize()) {
        PageTitle("My List", layout)
        if (items.isEmpty()) Text(if (keys.isEmpty()) "Tap + on anything you want to keep." else "Your list has ${keys.size} titles. Open Home once while online to load their artwork.", Modifier.padding(layout.gutter), color = Nimbus.Dim)
        else TitleGrid(items, layout, open = open)
    }
}

private fun gb(n: Long): String = if (n >= 1_000_000_000L) "%.1f GB".format(n / 1e9) else "${n / 1_000_000} MB"

/** Works with no server: everything listed here is on this device. Delete = this device's copy only. */
@Composable
fun DownloadsScreen(data: BrowseData, layout: Layout, open: (Title) -> Unit) {
    val app = app()
    val ctx = LocalContext.current
    val list = app.downloads.items.value
    var selecting by remember { mutableStateOf(false) }
    var picked by remember { mutableStateOf(setOf<String>()) }
    var confirm by remember { mutableStateOf(false) }
    var typed by remember { mutableStateOf("") }
    Column(Modifier.fillMaxSize()) {
        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
            Box(Modifier.weight(1f)) { PageTitle("Downloads", layout) }
            if (list.isNotEmpty()) TextButton(onClick = { selecting = !selecting; picked = emptySet() }, modifier = Modifier.statusBarsPadding().padding(end = 8.dp, top = 10.dp)) { Text(if (selecting) "Done" else "Select", color = Nimbus.Sky) }
        }
        val used = app.downloads.usedBytes(); val free = app.downloads.freeBytes()
        Column(Modifier.padding(horizontal = layout.gutter, vertical = 6.dp)) {
            Box(Modifier.fillMaxWidth().height(6.dp).clip(RoundedCornerShape(50)).background(Nimbus.SurfaceHigh)) {
                Box(Modifier.fillMaxWidth(if (used + free > 0) (used.toFloat() / (used + free)).coerceIn(0.01f, 1f) else 0.01f).height(6.dp).background(Nimbus.Accent))
            }
            Spacer(Modifier.height(6.dp))
            Text("${gb(used)} used by Nimbus  ·  ${gb(free)} free on this device", color = Nimbus.Dim, fontSize = 12.sp)
        }
        if (list.isEmpty()) Text("Nothing downloaded yet. Open a film or episode and tap Download to watch it without a connection.", Modifier.padding(layout.gutter), color = Nimbus.Dim)
        LazyColumn(Modifier.weight(1f), contentPadding = PaddingValues(horizontal = layout.gutter, vertical = 8.dp)) {
            items(list, key = { it.videoPath }) { d ->
                val sel = d.videoPath in picked
                Row(
                    Modifier.fillMaxWidth().padding(vertical = 5.dp).clip(RoundedCornerShape(12.dp)).background(if (sel) Nimbus.SurfaceHigh else Color.Transparent).clickable {
                        if (selecting) picked = if (sel) picked - d.videoPath else picked + d.videoPath
                        else if (d.done) ctx.startActivity(PlayerActivity.intent(ctx, d.videoPath, d.titleId))
                        else if (d.error != null) app.downloads.start(d.videoPath, d.titleId, d.title, d.subtitle, d.art)
                    }.padding(6.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Box(Modifier.width(124.dp).aspectRatio(16f / 9f).clip(RoundedCornerShape(10.dp)).background(Nimbus.SurfaceHigh)) {
                        AsyncImage(model = d.art, contentDescription = null, contentScale = ContentScale.Crop, modifier = Modifier.fillMaxSize())
                        if (selecting) Box(Modifier.align(Alignment.TopStart).padding(6.dp).size(22.dp).clip(CircleShape).background(if (sel) Nimbus.Blue else Color(0x99000000)), contentAlignment = Alignment.Center) { if (sel) Icon(Icons.Filled.Check, null, tint = Color.White, modifier = Modifier.size(16.dp)) }
                    }
                    Spacer(Modifier.width(12.dp))
                    Column(Modifier.weight(1f)) {
                        Text(d.title, color = Nimbus.Text, fontWeight = FontWeight.SemiBold, maxLines = 1, overflow = TextOverflow.Ellipsis)
                        if (d.subtitle.isNotBlank()) Text(d.subtitle, color = Nimbus.Dim, fontSize = 13.sp, maxLines = 1, overflow = TextOverflow.Ellipsis)
                        Text(
                            when { d.error != null -> d.error; d.done -> gb(d.bytes); d.total > 0 -> "Downloading ${(d.fraction * 100).toInt()}% of ${gb(d.total)}"; else -> "Waiting…" },
                            color = if (d.error != null) Nimbus.Red else Nimbus.Dim, fontSize = 12.sp,
                        )
                    }
                }
            }
        }
        if (selecting && picked.isNotEmpty()) {
            val size = list.filter { it.videoPath in picked }.sumOf { it.bytes }
            Row(Modifier.fillMaxWidth().background(Nimbus.Surface).padding(horizontal = layout.gutter, vertical = 10.dp), verticalAlignment = Alignment.CenterVertically) {
                Text("${picked.size} selected  ·  ${gb(size)}", Modifier.weight(1f), color = Nimbus.Text)
                TextButton(onClick = { typed = ""; confirm = true }) { Text("Delete…", color = Nimbus.Red, fontWeight = FontWeight.Bold) }
            }
        }
    }
    if (confirm) AlertDialog(
        onDismissRequest = { confirm = false }, containerColor = Nimbus.SurfaceHigh,
        title = { Text("Delete ${picked.size} download${if (picked.size == 1) "" else "s"}?") },
        text = {
            Column {
                Text("This removes the copies on this device only. Nothing is deleted from the server, and your progress is kept.", color = Nimbus.Dim)
                Spacer(Modifier.height(12.dp))
                list.filter { it.videoPath in picked }.take(6).forEach { Text("•  ${it.title}${if (it.subtitle.isBlank()) "" else " — ${it.subtitle}"}", color = Nimbus.Text, fontSize = 13.sp, maxLines = 1, overflow = TextOverflow.Ellipsis) }
                if (picked.size > 6) Text("…and ${picked.size - 6} more", color = Nimbus.Dim, fontSize = 13.sp)
                Spacer(Modifier.height(12.dp))
                OutlinedTextField(value = typed, onValueChange = { typed = it }, singleLine = true, label = { Text("Type  I am sure  to confirm") })
            }
        },
        confirmButton = {
            TextButton(enabled = typed.trim().equals("I am sure", ignoreCase = true), onClick = { app.downloads.delete(picked); picked = emptySet(); selecting = false; confirm = false }) { Text("Delete", color = if (typed.trim().equals("I am sure", ignoreCase = true)) Nimbus.Red else Nimbus.Dim) }
        },
        dismissButton = { TextButton(onClick = { confirm = false }) { Text("Cancel") } },
    )
}

@Composable
fun SettingsScreen() {
    val app = app()
    val scope = rememberCoroutineScope()
    val s = app.session.current
    var confirm by remember { mutableStateOf(false) }
    Column(Modifier.fillMaxSize().statusBarsPadding().verticalScroll(rememberScrollState()).padding(20.dp)) {
        Text("You", style = MaterialTheme.typography.headlineMedium, color = Nimbus.Text)
        Spacer(Modifier.height(18.dp))
        Column(Modifier.fillMaxWidth().clip(RoundedCornerShape(18.dp)).background(Nimbus.Surface).padding(18.dp)) {
            Text("Account", color = Nimbus.Dim, fontSize = 12.sp, fontWeight = FontWeight.Bold)
            Spacer(Modifier.height(8.dp))
            Text(s.userName ?: "Signed in", color = Nimbus.Text, style = MaterialTheme.typography.titleMedium)
            Text("${s.serverName ?: "Nimbus server"}  ·  ${s.baseUrl ?: ""}", color = Nimbus.Dim, fontSize = 13.sp)
            Text(if (s.fingerprint != null) "Encrypted connection, server identity verified" else "Local network connection", color = Nimbus.Dim, fontSize = 13.sp)
            Spacer(Modifier.height(14.dp))
            Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                QuietButton("Switch profile") { app.session.update { it.copy(profileId = null, profileName = null) } }
                QuietButton("Sign out") { confirm = true }
            }
        }
        Spacer(Modifier.height(14.dp))
        Column(Modifier.fillMaxWidth().clip(RoundedCornerShape(18.dp)).background(Nimbus.Surface).padding(18.dp)) {
            Text("Appearance", color = Nimbus.Dim, fontSize = 12.sp, fontWeight = FontWeight.Bold)
            Spacer(Modifier.height(8.dp))
            val cols = app.session.state.collectAsState().value.gridColumns
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text("Grid columns", Modifier.weight(1f), color = Nimbus.Text)
                TextButton(onClick = { app.session.update { it.copy(gridColumns = (cols - 1).coerceAtLeast(0)) } }) { Text("−", fontSize = 20.sp) }
                Text(if (cols == 0) "Auto" else "$cols", color = Nimbus.Text, fontWeight = FontWeight.Bold)
                TextButton(onClick = { app.session.update { it.copy(gridColumns = (cols + 1).coerceAtMost(8)) } }) { Text("+", fontSize = 20.sp) }
            }
            Text("How many titles sit side by side in Search, My Lists and View more. Auto is 3 on phones.", color = Nimbus.Dim, fontSize = 12.sp)
        }
        Spacer(Modifier.height(14.dp))
        DevicesCard()
        Spacer(Modifier.height(14.dp))
        Text("Watching as ${s.profileName ?: ""}. Progress, My List and ratings sync with the server automatically.", color = Nimbus.Dim, fontSize = 13.sp)
    }
    if (confirm) AlertDialog(
        onDismissRequest = { confirm = false }, containerColor = Nimbus.SurfaceHigh,
        title = { Text("Sign out?") }, text = { Text("This device will need the 6-digit code or your password to connect again.") },
        confirmButton = { TextButton(onClick = { confirm = false; scope.launch { app.api?.logout(); app.session.signOut() } }) { Text("Sign out", color = Nimbus.Red) } },
        dismissButton = { TextButton(onClick = { confirm = false }) { Text("Cancel") } },
    )
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
fun DetailScreen(t0: Title, data: BrowseData, layout: Layout, onBack: () -> Unit) {
    val app = app()
    val ctx = LocalContext.current
    val api = app.api
    val t = data.owned(t0) ?: t0
    @Suppress("UNUSED_VARIABLE") val v = data.version
    var extra by remember(t0.id) { mutableStateOf<kotlinx.serialization.json.JsonObject?>(null) }
    var rating by remember(t0.id, data.version) { mutableStateOf(app.sync?.get("rating/${t0.id}").int()) }
    var inList by remember(t0.id, data.version) { mutableStateOf(app.sync?.get("item/mylist/${t0.id}") != null) }
    var rate by remember { mutableStateOf(false) }
    var requested by remember(t0.id) { mutableStateOf<String?>(null) }
    val scope = rememberCoroutineScope()
    var season by rememberSaveable(t.id) { mutableStateOf(t.episodes.firstOrNull()?.season ?: 1) }
    LaunchedEffect(t0.id) {
        val id = t.tmdbId ?: return@LaunchedEffect
        extra = try { api?.details(t.type, id) } catch (e: Exception) { null }
    }
    fun play(path: String?) {
        if (path == null) return
        val after = t.episodes.mapNotNull { it.videoPath }.let { all -> val i = all.indexOf(path); if (i >= 0) all.drop(i + 1) else emptyList() }
        ctx.startActivity(PlayerActivity.intent(ctx, path, t.id, after))
    }
    val downloads = app.downloads.items.value
    fun download(path: String?, sub: String) { if (path != null) app.downloads.start(path, t.id, t.title, sub, api?.abs(t.wide)) }
    fun dlLabel(path: String?): String = downloads.firstOrNull { it.videoPath == path }.let { d ->
        when { d == null -> "Download"; d.done -> "Downloaded"; d.error != null -> "Retry download"; d.total > 0 -> "Downloading ${(d.fraction * 100).toInt()}%"; else -> "Starting…" }
    }
    val next = if (t.isShow) nextEpisode(app, t) else null
    val playable = if (t.isShow) next?.videoPath else t.videoPath
    val description = t.description.ifBlank { extra?.s("description") ?: t0.description }

    Column(Modifier.fillMaxSize().background(Nimbus.Bg).verticalScroll(rememberScrollState()).navigationBarsPadding()) {
        Box(Modifier.fillMaxWidth().aspectRatio(16f / 9f)) {
            AsyncImage(model = api?.abs(t.backdrop ?: t0.backdrop ?: t.wide), contentDescription = null, contentScale = ContentScale.Crop, modifier = Modifier.fillMaxSize())
            Box(Modifier.fillMaxSize().background(Brush.verticalGradient(listOf(Color(0x55000000), Color.Transparent, Nimbus.Bg))))
            IconButton(onClick = onBack, modifier = Modifier.statusBarsPadding().padding(8.dp).background(Color(0x99000000), CircleShape)) {
                Icon(Icons.AutoMirrored.Filled.ArrowBack, "Back", tint = Color.White)
            }
        }
        Column(Modifier.padding(horizontal = layout.gutter)) {
            Text(t.title, style = MaterialTheme.typography.headlineMedium, color = Nimbus.Text)
            Spacer(Modifier.height(8.dp))
            FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                t.year?.let { Pill("$it") }
                (t.ageRating ?: extra?.s("ageRating"))?.let { Pill(it) }
                t.rating?.takeIf { it > 0 }?.let { Pill("TMDB ${"%.1f".format(it)}") }
                rating?.let { Pill("You $it/10") }
                t.genres.take(3).forEach { Pill(it) }
            }
            Spacer(Modifier.height(16.dp))
            if (playable != null) {
                PrimaryButton(
                    if (t.isShow && next != null) "Play S${next.season} E${next.episode}" else if (progressOf(app, t) != null) "Resume" else "Play",
                    Modifier.fillMaxWidth(),
                ) { play(playable) }
            } else {
                Text(if (t.released) "Not on your server yet." else "Coming soon.", color = Nimbus.Dim)
                if (t.tmdbId != null) {
                    Spacer(Modifier.height(10.dp))
                    PrimaryButton(requested ?: "Request this title", Modifier.fillMaxWidth(), enabled = requested == null) {
                        scope.launch {
                            requested = try {
                                api?.post("/api/requests", buildJsonObject { put("tmdbId", t.tmdbId); put("kind", t.type) }); "Requested"
                            } catch (e: Exception) { e.message ?: "Couldn't send the request" }
                        }
                    }
                }
            }
            Spacer(Modifier.height(10.dp))
            Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                QuietButton(if (inList) "✓  In My List" else "+  My List", Modifier.weight(1f)) {
                    val key = "item/mylist/${t0.id}"
                    if (inList) app.sync?.delete(key) else app.sync?.set(key, buildJsonObject { put("added", System.currentTimeMillis() / 1000) })
                    inList = !inList; app.syncNow()
                }
                QuietButton(if (rating != null) "★  $rating / 10" else "☆  Rate", Modifier.weight(1f)) { rate = true }
            }
            if (!t.isShow && t.videoPath != null) {
                Spacer(Modifier.height(10.dp))
                QuietButton("↓  " + dlLabel(t.videoPath), Modifier.fillMaxWidth()) { download(t.videoPath, t.year?.toString() ?: "") }
            }
            Spacer(Modifier.height(16.dp))
            if (description.isNotBlank()) Text(description, color = Nimbus.Text.copy(alpha = 0.85f), style = MaterialTheme.typography.bodyLarge)

            if (t.isShow && t.episodes.isNotEmpty()) {
                val seasons = t.episodes.map { it.season }.distinct().sorted()
                Spacer(Modifier.height(22.dp))
                FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    seasons.forEach { sn ->
                        val sel = sn == season
                        Text(
                            if (sn == 0) "Specials" else "Season $sn", color = if (sel) Color.White else Nimbus.Dim, fontWeight = FontWeight.SemiBold,
                            modifier = Modifier.clip(RoundedCornerShape(50)).background(if (sel) Nimbus.Blue else Nimbus.Surface).clickable { season = sn }.padding(horizontal = 14.dp, vertical = 8.dp),
                        )
                    }
                }
                Spacer(Modifier.height(12.dp))
                t.episodes.filter { it.season == season }.forEach { e ->
                    Row(Modifier.fillMaxWidth().padding(vertical = 6.dp).clip(RoundedCornerShape(12.dp)).clickable { play(e.videoPath) }, verticalAlignment = Alignment.CenterVertically) {
                        Box(Modifier.width(132.dp).aspectRatio(16f / 9f).clip(RoundedCornerShape(10.dp)).background(Nimbus.SurfaceHigh)) {
                            AsyncImage(model = api?.abs(e.thumb), contentDescription = null, contentScale = ContentScale.Crop, modifier = Modifier.fillMaxSize())
                            Icon(Icons.Filled.PlayArrow, null, tint = Color.White, modifier = Modifier.align(Alignment.Center).size(30.dp))
                        }
                        Spacer(Modifier.width(12.dp))
                        Column(Modifier.weight(1f)) {
                            Text("${e.episode}. ${e.title.ifBlank { "Episode ${e.episode}" }}", color = Nimbus.Text, fontWeight = FontWeight.SemiBold, maxLines = 1, overflow = TextOverflow.Ellipsis)
                            if (e.description.isNotBlank()) Text(e.description, color = Nimbus.Dim, fontSize = 13.sp, maxLines = 2, overflow = TextOverflow.Ellipsis)
                        }
                        if (e.videoPath != null) {
                            val d = downloads.firstOrNull { it.videoPath == e.videoPath }
                            TextButton(onClick = { download(e.videoPath, "S${e.season} E${e.episode} · ${e.title}") }, enabled = d == null || d.error != null) {
                                Text(when { d == null -> "↓"; d.done -> "✓"; d.error != null -> "!"; else -> "${(d.fraction * 100).toInt()}%" }, color = if (d?.done == true) Nimbus.Ok else Nimbus.Text, fontSize = 16.sp)
                            }
                        }
                    }
                }
            }
            Spacer(Modifier.height(32.dp))
        }
    }

    if (rate) AlertDialog(
        onDismissRequest = { rate = false }, containerColor = Nimbus.SurfaceHigh,
        title = { Text("Rate ${t.title}") },
        text = {
            FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                (1..10).forEach { n ->
                    val sel = rating == n
                    Box(Modifier.size(46.dp).clip(RoundedCornerShape(12.dp)).background(if (sel) Nimbus.Blue else Nimbus.Surface).clickable {
                        app.sync?.set("rating/${t0.id}", JsonPrimitive(n)); rating = n; rate = false; app.syncNow()
                    }, contentAlignment = Alignment.Center) { Text("$n", color = Color.White, fontWeight = FontWeight.Bold) }
                }
            }
        },
        confirmButton = { TextButton(onClick = { rate = false }) { Text("Close") } },
        dismissButton = { if (rating != null) TextButton(onClick = { app.sync?.delete("rating/${t0.id}"); rating = null; rate = false; app.syncNow() }) { Text("Clear rating", color = Nimbus.Dim) } },
    )
}


private fun qrBitmap(text: String, size: Int = 640): android.graphics.Bitmap? = try {
    val m = com.google.zxing.qrcode.QRCodeWriter().encode(text, com.google.zxing.BarcodeFormat.QR_CODE, size, size)
    val px = IntArray(size * size) { i -> if (m.get(i % size, i / size)) 0xFF000000.toInt() else 0xFFFFFFFF.toInt() }
    android.graphics.Bitmap.createBitmap(px, size, size, android.graphics.Bitmap.Config.ARGB_8888)
} catch (e: Exception) { null }

/** Your signed-in devices (remove any of them) and "Add another device": the QR code and the 6-digit code together. */
@Composable
private fun DevicesCard() {
    val app = app()
    val scope = rememberCoroutineScope()
    var devices by remember { mutableStateOf<List<kotlinx.serialization.json.JsonObject>>(emptyList()) }
    var pair by remember { mutableStateOf<kotlinx.serialization.json.JsonObject?>(null) }
    var error by remember { mutableStateOf<String?>(null) }
    suspend fun load() { devices = try { (app.api?.get("/api/devices")?.get("devices") as? kotlinx.serialization.json.JsonArray)?.mapNotNull { it.obj() } ?: emptyList() } catch (e: Exception) { emptyList() } }
    LaunchedEffect(Unit) { load() }
    Column(Modifier.fillMaxWidth().clip(RoundedCornerShape(18.dp)).background(Nimbus.Surface).padding(18.dp)) {
        Text("Devices", color = Nimbus.Dim, fontSize = 12.sp, fontWeight = FontWeight.Bold)
        devices.forEach { d ->
            Row(Modifier.fillMaxWidth().padding(top = 10.dp), verticalAlignment = Alignment.CenterVertically) {
                Column(Modifier.weight(1f)) {
                    Text(d.s("name") ?: "Device", color = Nimbus.Text, fontWeight = FontWeight.SemiBold)
                    Text(if (d["current"]?.toString() == "true") "This device" else (d.s("platform") ?: ""), color = Nimbus.Dim, fontSize = 12.sp)
                }
                if (d["current"]?.toString() != "true") TextButton(onClick = {
                    scope.launch {
                        try {
                            val api = app.api ?: return@launch
                            kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.IO) {
                                api.client.newCall(okhttp3.Request.Builder().url(api.baseUrl + "/api/devices/" + (d.s("id") ?: "")).delete().build()).execute().close()
                            }
                        } catch (e: Exception) { }
                        load()
                    }
                }) { Text("Remove", color = Nimbus.Red) }
            }
        }
        Spacer(Modifier.height(12.dp))
        QuietButton("Add another device") {
            scope.launch {
                try { pair = app.api?.post("/api/pair/start", kotlinx.serialization.json.JsonObject(emptyMap())); error = null } catch (e: Exception) { error = e.message }
            }
        }
        if (error != null) Text(error ?: "", color = Nimbus.Red, fontSize = 13.sp, modifier = Modifier.padding(top = 8.dp))
    }
    val p = pair
    if (p != null) AlertDialog(
        onDismissRequest = { pair = null; scope.launch { load() } }, containerColor = Nimbus.SurfaceHigh,
        title = { Text("Add another device") },
        text = {
            Column(Modifier.fillMaxWidth(), horizontalAlignment = Alignment.CenterHorizontally) {
                val bmp = remember(p) { p.s("qr")?.let { qrBitmap(it) } }
                if (bmp != null) Image(bmp.asImageBitmap(), "Pairing QR code", Modifier.size(220.dp).clip(RoundedCornerShape(12.dp)))
                Spacer(Modifier.height(14.dp))
                Text(p.s("code") ?: "", color = Nimbus.Text, fontSize = 34.sp, fontWeight = FontWeight.Black, letterSpacing = 4.sp)
                Spacer(Modifier.height(8.dp))
                Text("On the new device open Nimbus → Connect to a server, then scan this or type the code. It works once, for 5 minutes.", color = Nimbus.Dim, fontSize = 13.sp)
            }
        },
        confirmButton = { TextButton(onClick = { pair = null; scope.launch { load() } }) { Text("Done") } },
    )
}
