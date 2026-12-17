// A title's detail page: artwork, play/resume, episodes, versions and recommendations feedback.

package app.nimbus.android.ui.main

import app.nimbus.android.data.ContinueRules
import app.nimbus.android.ui.comments.CommentsSection
import app.nimbus.android.ui.comments.EpisodeCommentsLink
import app.nimbus.android.ui.comments.rememberComments
import app.nimbus.android.ui.trailer.TrailerActivity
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
import app.nimbus.android.ui.storage.CopyToSheet
import app.nimbus.android.ui.storage.canUseStorage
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
import app.nimbus.android.downloads.DownloadConfirmSheet
import app.nimbus.android.downloads.DownloadItem
import app.nimbus.android.prowlarr.ProwlarrScreen
import app.nimbus.android.prowlarr.SeriesCompleteScreen
import app.nimbus.android.prowlarr.prowlarrAccess
import app.nimbus.android.ui.*
import app.nimbus.android.ui.player.PlayerActivity
import app.nimbus.android.ui.theme.Accents
import app.nimbus.android.ui.theme.Nimbus
import app.nimbus.android.ui.tv.*
import coil.compose.AsyncImage
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put

private fun minutes(m: Int?): String? = m?.takeIf { it > 0 }?.let { if (it >= 60) "${it / 60}h ${it % 60}m" else "${it}m" }

@OptIn(ExperimentalLayoutApi::class, ExperimentalMaterial3Api::class)
@Composable
fun DetailScreen(t0: Title, data: BrowseData, layout: Layout, open: (Title) -> Unit = {}, onBack: () -> Unit) {
    val app = app()
    val ctx = LocalContext.current
    val api = app.api
    val t = data.owned(t0) ?: t0
    @Suppress("UNUSED_VARIABLE") val v = data.version
    var extra by remember(t0.id) { mutableStateOf<JsonObject?>(api?.cachedDetails(t0.type, t0.tmdbId)) }   // prefetched on press/focus, or seen in the last few minutes
    var missing by remember(t0.id) { mutableStateOf<JsonObject?>(null) }
    var rating by remember(t0.id, data.version) { mutableStateOf(app.sync?.get("rating/${t0.id}").int()) }
    val inList = remember(t0.id, data.version) { app.lists?.listsWith(t0)?.isNotEmpty() == true }
    var rate by remember { mutableStateOf(false) }
    var notForMe by remember(t0.id) { mutableStateOf(false) }
    var more by remember(t0.id) { mutableStateOf(false) }
    var requested by remember(t0.id) { mutableStateOf<String?>(null) }
    var requestRow by remember(t0.id) { mutableStateOf<kotlinx.serialization.json.JsonObject?>(null) }
    var sendTo by remember(t0.id) { mutableStateOf<List<kotlinx.serialization.json.JsonObject>?>(null) }
    var reqTargets by remember(t0.id) { mutableStateOf<List<kotlinx.serialization.json.JsonObject>?>(null) }
    var cancelling by remember(t0.id) { mutableStateOf(false) }
    var cancelError by remember(t0.id) { mutableStateOf<String?>(null) }
    var askDownload by remember(t0.id) { mutableStateOf<List<DownloadItem>?>(null) }   // always confirmed first: what, how big, how much room
    var canFind by remember(t0.id) { mutableStateOf(false) }                             // the server says who may search Prowlarr
    var find by remember(t0.id) { mutableStateOf(false) }
    var complete by remember(t0.id) { mutableStateOf(false) }
    var moreMenu by remember(t0.id) { mutableStateOf(false) }                           // "Complete this series" (Rust core)
    var manage by remember(t0.id) { mutableStateOf(false) }                            // Manage: fix match, edit, episodes, shrink, delete (LibraryManage.kt)
    var copying by remember(t0.id) { mutableStateOf(false) }                           // Copy or move to Google Drive / a drive (ui/storage/CloudStorage.kt)
    val libPerms = rememberLibPerms()
    val comments = rememberComments()      // Disqus threads (comments.rs); null while loading
    // linked devices: the same film on several devices ("versions"), which one plays, and hiding a linked title
    val versions = remember(t.id, t.versions) { if (t.isShow) emptyList() else t.versions.filter { it.online } }
    var chosen by remember(t.id) { mutableStateOf(versions.firstOrNull { it.selected }?.videoPath) }
    var playFrom by remember(t.id) { mutableStateOf<String?>(null) }      // "play" (play straight away) or "pick" (which copy Play uses)
    var hideAsk by remember(t.id) { mutableStateOf(false) }
    var hideError by remember(t.id) { mutableStateOf<String?>(null) }
    LaunchedEffect(t0.id) { canFind = try { api?.prowlarrAccess()?.let { it.allowed && it.configured } ?: false } catch (e: Exception) { false } }
    val scope = rememberCoroutineScope()
    fun sendRequest(targets: List<String>?) = scope.launch {
        requested = try {
            val r = api?.request(t.tmdbId ?: 0, t.type, targets)
            requestRow = r?.get("request").obj()
            val refused = r?.get("sent").obj()?.filterValues { it.str() == "declined" }?.keys.orEmpty()
            if (refused.isNotEmpty() && targets?.all { it in refused } == true) "Not accepted" else "Requested"
        } catch (e: Exception) { e.message ?: "Couldn't send the request" }
    }
    sendTo?.let { ts -> SendToDialog(t.title, ts, onSend = { sendTo = null; sendRequest(it) }, onDismiss = { sendTo = null }) }
    if (cancelling) requestRow?.let { row ->
        CancelRequestDialog(row, onCancel = { which ->
            cancelling = false
            scope.launch {
                cancelError = null
                try { api?.cancelRequest(row.s("id") ?: "", which) } catch (e: Exception) { cancelError = e.message ?: "Couldn't cancel" }
                // whatever happened, show what the server now says (never an error text as the request's status)
                try {
                    val again = api?.requests()?.firstOrNull { it.s("id") == row.s("id") && it["mine"].bool() && requestOpen(it.s("status")) }
                    requestRow = again
                    requested = again?.let { requestStatusLabel(it.s("status")).let { l -> if (l == "Waiting") "Requested" else l } }
                } catch (e: Exception) { }
            }
        }, onDismiss = { cancelling = false })
    }
    var season by rememberSaveable(t.id) { mutableStateOf(t.episodes.firstOrNull { it.season > 0 }?.season ?: t.episodes.firstOrNull()?.season ?: 1) }
    LaunchedEffect(t0.id) {
        val id = t.tmdbId ?: return@LaunchedEffect
        extra = try { api?.details(t.type, id) } catch (e: Exception) { null }
        if (t.isShow && t.episodes.isNotEmpty()) missing = try { api?.missing(t.id) } catch (e: Exception) { null }
        if (!t.available) reqTargets = try { api?.requestTargets() ?: emptyList() } catch (e: Exception) { emptyList() }   // ready before Request is pressed
        if (requested == null) try {
            api?.requests()?.firstOrNull { it["tmdbId"].int() == id && ((it.s("kind") ?: t.type) == "show") == t.isShow && it["mine"].bool() && it.s("status") != "cancelled" }?.let { requestRow = it; requested = requestStatusLabel(it.s("status")).let { l -> if (l == "Waiting") "Requested" else l } }
        } catch (e: Exception) { }
    }
    val downloads = app.downloads.items.value
    fun download(path: String?, sub: String) { if (path != null) askDownload = listOf(DownloadItem(path, sub.ifBlank { t.title }, subtitle = sub)) }
    fun dlLabel(path: String?): String = downloads.firstOrNull { it.videoPath == path }.let { d ->
        when { d == null -> "Download"; d.done -> "Downloaded"; d.error != null -> "Retry download"; d.total > 0 -> "Downloading ${(d.fraction * 100).toInt()}%"; else -> "Starting…" }
    }
    val next = if (t.isShow) nextEpisode(app, t) else null
    val playable = if (t.isShow) next?.videoPath else (chosen?.takeIf { c -> versions.any { it.videoPath == c } } ?: t.videoPath)
    val description = t.description.ifBlank { extra?.s("description") ?: t0.description }
    val logo = t0.logo ?: extra?.s("logo")
    val age = t.ageRating ?: extra?.s("ageRating")
    val runtime = minutes(t.runtime ?: extra?.get("runtime").int())
    val similar = remember(extra) { extra?.get("recommendations").arr().mapNotNull { it.obj()?.let(Title::from) } ?: emptyList() }
    val collection = extra?.get("collection").obj()
    val cast = remember(extra) { extra?.get("castNames").arr().mapNotNull { it.str() }?.take(4) ?: emptyList() }

    Column(Modifier.fillMaxSize().background(Nimbus.Bg).verticalScroll(rememberScrollState()).navigationBarsPadding()) {
        Box(Modifier.fillMaxWidth().then(if (layout.compact) Modifier.aspectRatio(16f / 10.5f) else Modifier.height(if (layout.tv) 230.dp else heroHeight()))) {
            AsyncImage(model = api?.abs(t.backdrop ?: t0.backdrop ?: t.wide), contentDescription = null, contentScale = ContentScale.Crop, alignment = androidx.compose.ui.BiasAlignment(0f, -0.35f), modifier = Modifier.fillMaxSize())
            Box(Modifier.fillMaxSize().background(Brush.verticalGradient(0f to Color(0x66000000), 0.35f to Color.Transparent, 1f to Nimbus.Bg)))
            if (!layout.tv) IconButton(onClick = onBack, modifier = Modifier.statusBarsPadding().padding(8.dp).size(40.dp).background(Color(0x80000000), CircleShape)) {      // TV: the remote's Back
                Icon(Icons.AutoMirrored.Filled.ArrowBack, "Back", tint = Color.White)
            }
            Box(Modifier.align(Alignment.BottomStart).padding(horizontal = layout.gutter)) {
                if (logo != null) AsyncImage(model = api?.abs(logo), contentDescription = t.title, contentScale = ContentScale.Fit, alignment = Alignment.BottomStart, modifier = Modifier.height(64.dp).widthIn(max = 240.dp))
                else Text(t.title, style = MaterialTheme.typography.headlineMedium, color = Nimbus.Text, maxLines = 2, overflow = TextOverflow.Ellipsis)
            }
        }
        // one column on every size, like the web: picture → title, facts, buttons, description → collection → More like this
        Column(Modifier.fillMaxWidth().padding(horizontal = layout.gutter).tvEnter(t0.id)) {      // TV: focus starts on Play (or Request)
            Spacer(Modifier.height(10.dp))
            FlowRow(horizontalArrangement = Arrangement.spacedBy(10.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {      // wraps on a 360dp phone instead of running off
                t.year?.let { Text("$it", color = Nimbus.Dim, fontSize = 14.sp) }
                age?.let { AgeBadge(it) }
                (if (t.isShow) t.episodes.map { it.season }.filter { it > 0 }.distinct().size.takeIf { it > 0 }?.let { "$it season${if (it == 1) "" else "s"}" } else runtime)?.let { Text(it, color = Nimbus.Dim, fontSize = 14.sp) }
                t.rating?.takeIf { it > 0 }?.let { Text("★ ${"%.1f".format(it)}", color = Nimbus.Dim, fontSize = 14.sp) }
                rating?.let { Text("You $it", color = Nimbus.Sky, fontSize = 14.sp, fontWeight = FontWeight.Bold) }
            }
            if (versions.size > 1) {
                // which copy Play uses (the web's Version picker): tap to choose another device's copy
                val cur = versions.firstOrNull { it.videoPath == playable } ?: versions.first()
                Spacer(Modifier.height(10.dp))
                Row(Modifier.clip(RoundedCornerShape(50)).background(Nimbus.Surface).clickable { playFrom = "pick" }.padding(horizontal = 12.dp, vertical = 6.dp), verticalAlignment = Alignment.CenterVertically) {
                    Text("Version", color = Nimbus.Faint, fontSize = 12.sp, lineHeight = 16.sp); Spacer(Modifier.width(8.dp))
                    Text(versionLabel(cur), color = Nimbus.Text, fontSize = 13.sp, fontWeight = FontWeight.SemiBold, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.widthIn(max = 260.dp))
                    Icon(Icons.Filled.ArrowDropDown, null, tint = Nimbus.Dim, modifier = Modifier.size(18.dp))
                }
            } else if (t.servers.size > 1 || t.servers.any { !it.second }) {
                Spacer(Modifier.height(8.dp))
                Text("On " + t.servers.joinToString(" · ") { (n, on) -> if (on) n else "$n (offline)" }, color = Nimbus.Faint, fontSize = 12.sp, maxLines = 1, overflow = TextOverflow.Ellipsis)
            }
            Spacer(Modifier.height(14.dp))
            if (playable != null) {
                // phones: two full-width buttons stacked; wider screens: side by side, sized to their labels' column
                val playLabel = if (t.isShow && next != null) "Play S${next.season} E${next.episode}" else if (progressOf(app, t) != null) "Resume" else "Play"
                val d = downloads.firstOrNull { it.videoPath == t.videoPath }
                val buttons: @Composable (Modifier) -> Unit = { m ->
                    WideButton(playLabel, Icons.Filled.PlayArrow, true, m) { playTitle(ctx, app, t, playable) }
                    if (!t.isShow && app.canDownloadHere) {
                        Spacer(Modifier.size(8.dp))
                        WideButton(dlLabel(t.videoPath), if (d?.done == true) Icons.Filled.Check else Icons.Outlined.FileDownload, false, m, enabled = d == null || d.error != null) { download(t.videoPath, t.year?.toString() ?: "") }
                    }
                }
                if (layout.compact) buttons(Modifier.fillMaxWidth()) else Row { buttons(Modifier.width(220.dp)) }
            } else {
                // not on the server: asking for it is the main action
                val can = t.tmdbId != null && requested == null
                WideButton(requested ?: if (t.released) "Request this title" else "Request when it's out", if (requested != null) Icons.Filled.Check else Icons.Outlined.NotificationsNone, can, if (layout.compact) Modifier.fillMaxWidth() else Modifier.width(300.dp), enabled = can) {
                    val known = reqTargets
                    if (known != null) { if (known.size > 1) sendTo = known else sendRequest(null) }   // linked servers too: pick where it goes
                    else scope.launch {
                        val ts = try { api?.requestTargets() ?: emptyList() } catch (e: Exception) { emptyList() }
                        reqTargets = ts
                        if (ts.size > 1) sendTo = ts else sendRequest(null)
                    }
                }
                if (requestRow != null && requestOpen(requestRow?.s("status"))) {
                    TextButton(onClick = { cancelling = true }) { Text("Cancel request", color = Nimbus.Dim) }
                }
                cancelError?.let { Text(it, color = Nimbus.Red, fontSize = 12.sp) }
                Spacer(Modifier.height(6.dp))
                Text(if (t.released) "It isn't on your server yet. Whoever runs it will see your request." else "Not released yet.", color = Nimbus.Faint, fontSize = 12.sp, lineHeight = 16.sp)
            }
            Spacer(Modifier.height(6.dp))
            Row(Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.Start) {      // scrolls sideways if a narrow screen can't fit every action
                IconAction(if (inList) Icons.Filled.Check else Icons.Filled.Add, "My List") { SaveTo.title = t0 }      // the list picker ("Save to…")
                IconAction(if (rating != null) Icons.Filled.Star else Icons.Outlined.StarBorder, if (rating != null) "$rating / 10" else "Rate", tint = if (rating != null) Nimbus.Sky else Nimbus.Text) { rate = true }
                if (t.isShow && playable != null && app.canDownloadHere) IconAction(Icons.Outlined.FileDownload, "Season") {
                    askDownload = t.episodes.filter { e -> e.season == season && e.videoPath != null && downloads.none { it.videoPath == e.videoPath } }
                        .map { e -> DownloadItem(e.videoPath ?: "", "${e.episode}. ${e.title.ifBlank { "Episode ${e.episode}" }}", minutes(e.runtime) ?: "", "S${e.season} E${e.episode} · ${e.title}") }
                        .takeIf { it.isNotEmpty() }
                }
                // Show in Continue Watching (on by default; off keeps it out of the row for this profile, synced)
                if (t0.available) {
                    var cwShown by remember(t0.id, data.version) { mutableStateOf(!ContinueRules.hidden(app.sync?.get(ContinueRules.hiddenKey(t0.id)))) }
                    IconAction(if (cwShown) Icons.Filled.Check else Icons.Outlined.VisibilityOff, if (cwShown) "In Continue" else "Not in Continue", tint = if (cwShown) Nimbus.Text else Nimbus.Dim) {
                        cwShown = !cwShown; setContinueShown(app, t0, cwShown); data.version++
                    }
                }
                if (versions.size > 1) IconAction(Icons.Outlined.Devices, "Play from") { playFrom = "play" }
                if (t0.id.startsWith("linked:") || t.id.startsWith("linked:")) IconAction(Icons.Outlined.VisibilityOff, "Hide") { hideAsk = true }      // a title from a linked device: hide it from my library
                // films: search releases directly; shows: "Complete the series" lives in the missing-episodes banner and the
                // manual finder sits behind ⋯ (power users)
                if (canFind && !t.isShow) IconAction(Icons.Filled.Search, "Find") { find = true }
                if (canFind && t.isShow) Box {
                    IconAction(Icons.Filled.MoreHoriz, "More") { moreMenu = true }
                    DropdownMenu(expanded = moreMenu, onDismissRequest = { moreMenu = false }) {
                        DropdownMenuItem(text = { Text("Complete the series") }, leadingIcon = { Icon(Icons.Outlined.FileDownload, null) }, onClick = { moreMenu = false; complete = true })
                        DropdownMenuItem(text = { Text("Search releases manually…") }, leadingIcon = { Icon(Icons.Filled.Search, null) }, onClick = { moreMenu = false; find = true })
                    }
                }
                if (libPerms?.let { it.editLibrary || it.convert || it.delete } == true && !LocalTv.current && t.videoFiles().isNotEmpty() && !t.id.startsWith("linked:")) IconAction(Icons.Outlined.Tune, "Manage") { manage = true }
                if (canUseStorage(app.session.current.standalone, app.session.current.role) && !LocalTv.current && t.videoFiles().isNotEmpty() && !t.id.startsWith("linked:"))
                    IconAction(Icons.Outlined.CloudUpload, "Copy or move") { copying = true }
                // the title's trailer, played inside Nimbus (YouTube's embedded player; the YouTube app when it can't be embedded)
                extra?.s("trailer")?.let { yt ->
                    IconAction(Icons.Outlined.Movie, "Trailer") { TrailerActivity.start(ctx, yt) }
                }
                // "Not interested" for something that isn't on the server: stops it being recommended (Undo puts it back)
                if (!t.available && t.tmdbId != null) IconAction(if (notForMe) Icons.Filled.ThumbDown else Icons.Outlined.ThumbDown, if (notForMe) "Undo" else "Not for me", tint = if (notForMe) Nimbus.Sky else Nimbus.Text) {
                    val want = !notForMe
                    notForMe = want
                    val pid = app.session.current.profileId
                    scope.launch {
                        try {
                            api?.post("/api/recs/feedback" + (if (pid != null) "?p=" + enc(pid) else ""), buildJsonObject { put("id", t0.id); put("action", if (want) "not_interested" else "undo") })
                            if (want) data.rows = data.rows?.map { r -> r.copy(items = r.items.filter { it.id != t0.id }) }      // gone from Home's rows straight away
                        } catch (e: Exception) { notForMe = !want }
                    }
                }
            }
            if (description.isNotBlank()) {
                Spacer(Modifier.height(6.dp))
                Text(description, color = Nimbus.Text.copy(alpha = 0.86f), fontSize = 14.sp, lineHeight = 20.sp, maxLines = if (more || !layout.compact) 40 else 3, overflow = TextOverflow.Ellipsis, modifier = Modifier.widthIn(max = 720.dp).then(if (layout.compact) Modifier.clickable(interactionSource = remember { MutableInteractionSource() }, indication = null) { more = !more } else Modifier))
            }
            if (layout.compact && (cast.isNotEmpty() || t.genres.isNotEmpty())) {
                Spacer(Modifier.height(8.dp))
                if (cast.isNotEmpty()) Text("Cast: " + cast.joinToString(", "), color = Nimbus.Faint, fontSize = 12.sp, maxLines = 1, overflow = TextOverflow.Ellipsis)
                if (t.genres.isNotEmpty()) Text(t.genres.take(4).joinToString(" · "), color = Nimbus.Faint, fontSize = 12.sp, maxLines = 1, overflow = androidx.compose.ui.text.style.TextOverflow.Ellipsis)
            }

            // new / missing episodes (only for shows you own; the server works it out): one button that fills every gap
            val newCount = missing?.get("new").arr().size.takeIf { it > 0 } ?: missing?.get("newCount").int() ?: 0
            val missCount = missing?.get("missingCount").int() ?: newCount
            if (missCount > 0) {
                Spacer(Modifier.height(14.dp))
                val head = if (newCount > 0) "$newCount new episode${if (newCount == 1) "" else "s"} available" else "$missCount missing episode${if (missCount == 1) "" else "s"}"
                val sub = listOfNotNull(missing?.s("label")?.takeIf { it.isNotBlank() }, if (newCount > 0 && missCount > newCount) "${missCount - newCount} more missing" else null).joinToString(" · ")
                Column(Modifier.fillMaxWidth().clip(RoundedCornerShape(14.dp)).background(Nimbus.Surface).padding(14.dp)) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Box(Modifier.size(34.dp).background(Nimbus.Sky.copy(alpha = 0.18f), CircleShape), contentAlignment = Alignment.Center) {
                            Icon(Icons.Outlined.FileDownload, null, Modifier.size(18.dp), tint = Nimbus.Sky)
                        }
                        Spacer(Modifier.width(12.dp))
                        Column(Modifier.weight(1f)) {
                            Text(head, color = Nimbus.Text, fontWeight = FontWeight.Bold, fontSize = 14.sp, maxLines = 1, overflow = TextOverflow.Ellipsis)
                            if (sub.isNotBlank()) Text(sub, color = Nimbus.Faint, fontSize = 12.sp, maxLines = 2, overflow = TextOverflow.Ellipsis)
                        }
                    }
                    if (canFind) {
                        Spacer(Modifier.height(10.dp))
                        Button(onClick = { complete = true }, modifier = Modifier.fillMaxWidth().heightIn(min = 44.dp), shape = RoundedCornerShape(50)) {
                            Icon(Icons.Outlined.FileDownload, null, Modifier.size(18.dp)); Spacer(Modifier.width(8.dp))
                            Text(if (missCount > 1) "Complete the series" else "Get it", fontWeight = FontWeight.Bold)
                        }
                    }
                }
            }

            val tmdbSeasons = remember(extra) { extra?.get("tmdbSeasons").arr().mapNotNull { x -> x.obj()?.let { o -> o["season"].int()?.let { n -> Triple(n, o.s("name"), o["episodes"].int() ?: o["episodeCount"].int() ?: 0) } } } }
            if (t.isShow && (t.episodes.isNotEmpty() || tmdbSeasons.isNotEmpty())) {
                // every season: the ones on the server plus every season TMDB knows (later ones show as "Not downloaded"); Specials last
                val ownedSeasons = t.episodes.map { it.season }.distinct()
                val seasons = (ownedSeasons + tmdbSeasons.map { it.first }.filter { it != 0 || 0 in ownedSeasons }).distinct().sortedBy { if (it == 0) Int.MAX_VALUE else it }
                LaunchedEffect(seasons) { if (season !in seasons && seasons.isNotEmpty()) season = seasons.first() }
                Spacer(Modifier.height(20.dp))
                Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(18.dp)) {
                    seasons.forEach { sn ->
                        val sel = sn == season
                        val have = t.episodes.filter { it.season == sn }.sumOf { 1 + maxOf(0, (it.episodeEnd ?: it.episode) - it.episode) }
                        val total = tmdbSeasons.firstOrNull { it.first == sn }?.third ?: 0
                        val sub = when { total == 0 || have >= total -> null; have == 0 -> "Not downloaded"; else -> "$have/$total" }
                        Column(Modifier.clickable(interactionSource = remember { MutableInteractionSource() }, indication = null) { season = sn }.width(IntrinsicSize.Max)) {
                            Text(if (sn == 0) "Specials" else "Season $sn", color = if (sel) Color.White else Nimbus.Faint, fontWeight = FontWeight.Bold, fontSize = 15.sp, maxLines = 1)
                            if (sub != null) Text(sub, color = if (have == 0) Color(0xFFF0B35A) else Nimbus.Faint, fontSize = 11.sp, maxLines = 1)
                            Spacer(Modifier.height(6.dp))
                            Box(Modifier.fillMaxWidth().height(3.dp).clip(RoundedCornerShape(2.dp)).background(if (sel) Nimbus.Accent else Brush.linearGradient(listOf(Color.Transparent, Color.Transparent))))
                        }
                    }
                }
                Spacer(Modifier.height(8.dp))
                SeasonEpisodeList(app, t, season, t.episodes.filter { it.season == season }) { e ->
                    val d = downloads.firstOrNull { it.videoPath == e.videoPath }
                    Row(Modifier.fillMaxWidth().clip(RoundedCornerShape(10.dp)).clickable(enabled = e.videoPath != null) { playTitle(ctx, app, t, e.videoPath) }.padding(vertical = 7.dp), verticalAlignment = Alignment.CenterVertically) {
                        Box(Modifier.width(124.dp).aspectRatio(16f / 9f).clip(RoundedCornerShape(8.dp)).background(Nimbus.SurfaceHigh)) {
                            AsyncImage(model = api?.abs(e.thumb), contentDescription = null, contentScale = ContentScale.Crop, modifier = Modifier.fillMaxSize())
                        }
                        Spacer(Modifier.width(12.dp))
                        Column(Modifier.weight(1f)) {
                            Text("${e.episode}. ${e.title.ifBlank { "Episode ${e.episode}" }}", color = Nimbus.Text, fontWeight = FontWeight.SemiBold, fontSize = 14.sp, maxLines = 1, overflow = TextOverflow.Ellipsis)
                            minutes(e.runtime)?.let { Text(it, color = Nimbus.Faint, fontSize = 12.sp, lineHeight = 16.sp) }
                            if (e.description.isNotBlank()) Text(e.description, color = Nimbus.Dim, fontSize = 12.sp, lineHeight = 16.sp, maxLines = 2, overflow = TextOverflow.Ellipsis)
                            EpisodeCommentsLink(comments, t.tmdbId, t.title, e.season, e.episode, e.title, watched = app.sync?.get("progress/${e.videoPath}").obj()?.get("done").bool() == true, tv = layout.tv)
                        }
                        if (e.videoPath != null && app.canDownloadHere) IconButton(onClick = { download(e.videoPath, "S${e.season} E${e.episode} · ${e.title}") }, enabled = d == null || d.error != null) {
                            when {
                                d == null -> Icon(Icons.Outlined.FileDownload, "Download", tint = Nimbus.Dim)
                                d.done -> Icon(Icons.Filled.CheckCircle, "Downloaded", tint = Nimbus.Ok)
                                d.error != null -> Icon(Icons.Filled.Refresh, "Retry", tint = Nimbus.Red)
                                else -> CircularProgressIndicator(progress = { d.fraction }, modifier = Modifier.size(22.dp), color = Nimbus.Sky, strokeWidth = 2.5.dp, trackColor = Nimbus.SurfaceHigh)
                            }
                        }
                    }
                }
            }

            if (collection != null) {
                val prev = collection["prev"].obj()?.let(Title::from); val nxt = collection["next"].obj()?.let(Title::from)
                if (prev != null || nxt != null) {
                    Spacer(Modifier.height(24.dp))
                    SectionTitle(collection.s("name") ?: "Collection")
                    Text("Film ${collection["index"].int() ?: 1} of ${collection["total"].int() ?: 1}", color = Nimbus.Faint, fontSize = 12.sp, lineHeight = 16.sp)
                    Spacer(Modifier.height(10.dp))
                    Row(Modifier.widthIn(max = 560.dp), horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                        // only the films that exist, from the left: a lone sequel sits on the left, not floating on the right
                        val films = listOf("Previous" to prev, "Next" to nxt).mapNotNull { (label, c) -> c?.let { label to it } }
                        films.forEach { (label, c) ->
                            Column(Modifier.weight(1f).clip(RoundedCornerShape(12.dp)).background(Nimbus.Surface).clickable { open(c) }) {
                                Box(Modifier.fillMaxWidth().aspectRatio(16f / 9f)) {
                                    AsyncImage(model = api?.abs(c.wide), contentDescription = c.title, contentScale = ContentScale.Crop, modifier = Modifier.fillMaxSize())
                                    Text(label.uppercase(), Modifier.padding(8.dp).background(Color(0xB3000000), RoundedCornerShape(6.dp)).padding(horizontal = 6.dp, vertical = 2.dp), color = Color.White, fontSize = 10.sp, fontWeight = FontWeight.Bold, letterSpacing = 0.8.sp)
                                }
                                Column(Modifier.padding(10.dp)) {
                                    Text(c.title, color = Nimbus.Text, fontWeight = FontWeight.SemiBold, fontSize = 14.sp, maxLines = 1, overflow = TextOverflow.Ellipsis)
                                    Text(if (c.released) (c.year?.toString() ?: "") else "Coming ${c.year ?: "soon"}", color = Nimbus.Faint, fontSize = 12.sp, lineHeight = 16.sp)
                                }
                            }
                        }
                        if (films.size == 1) Spacer(Modifier.weight(1f))
                    }
                }
            }

            // wider screens: a tidy two-column credits block under the collection
            if (!layout.compact) {
                val credits = listOfNotNull(
                    (extra?.get("directorNames").arr()?.mapNotNull { it.str() } ?: emptyList()).takeIf { it.isNotEmpty() }?.let { (if (t.isShow) "Created by" else "Directed by") to it.take(3).joinToString(", ") },
                    (extra?.get("castNames").arr()?.mapNotNull { it.str() } ?: emptyList()).takeIf { it.isNotEmpty() }?.let { "Cast" to it.take(8).joinToString(", ") },
                    t.genres.takeIf { it.isNotEmpty() }?.let { "Genres" to it.joinToString(", ") },
                    extra?.s("originalLanguage")?.let { "Language" to it },
                )
                if (credits.isNotEmpty()) {
                    Spacer(Modifier.height(24.dp))
                    credits.forEach { (label, value) ->
                        Row(Modifier.then(if (similar.isEmpty()) Modifier.tvReadable() else Modifier).padding(vertical = 4.dp).widthIn(max = 720.dp)) {      // TV: nothing selectable below, so the D-pad can still scroll down to these
                            Text(label, Modifier.width(120.dp), color = Nimbus.Faint, fontSize = 13.sp)
                            Text(value, Modifier.weight(1f), color = Nimbus.Dim, fontSize = 13.sp, lineHeight = 18.sp)
                        }
                    }
                }
            }

            CommentsSection(comments, t.tmdbId, t.isShow, t.title, t.year, tv = layout.tv)

            if (similar.isNotEmpty()) {
                Spacer(Modifier.height(24.dp))
                SectionTitle("More like this")
                Spacer(Modifier.height(10.dp))
            }
        }
        if (similar.isNotEmpty()) GridBlock(similar, layout, maxRows = if (layout.compact) 4 else 3, open = open)
        Spacer(Modifier.height(32.dp))
    }

    playFrom?.let { mode ->
        PlayFromDialog(t.title, versions, current = playable, play = mode == "play", onPick = { v ->
            playFrom = null; chosen = v.videoPath
            if (mode == "play") playTitle(ctx, app, t, v.videoPath)
        }) { playFrom = null }
    }
    if (hideAsk) AlertDialog(
        onDismissRequest = { hideAsk = false }, containerColor = Nimbus.SurfaceHigh,
        title = { Text("Hide ${t.title} from your library?") },
        text = { Text("It comes from a linked device. Nothing is deleted and the other device isn't told. Get it back any time in Settings \u2192 Watching \u2192 Hidden from my library.") },
        confirmButton = { TextButton(onClick = {
            hideAsk = false
            scope.launch {
                try {
                    api?.hideLinked(t.id.takeIf { it.startsWith("linked:") } ?: t0.id)
                    data.library = data.library.filter { it.id != t.id && it.id != t0.id }
                    data.rows = data.rows?.map { r -> r.copy(items = r.items.filter { it.id != t.id && it.id != t0.id }) }
                    onBack()
                } catch (e: Exception) { hideError = e.message ?: "Couldn't hide it." }
            }
        }) { Text("Hide", color = Nimbus.Red) } },
        dismissButton = { TextButton(onClick = { hideAsk = false }) { Text("Cancel") } },
    )
    hideError?.let { msg -> AlertDialog(onDismissRequest = { hideError = null }, containerColor = Nimbus.SurfaceHigh, title = { Text("Couldn't hide it") }, text = { Text(msg) },
        confirmButton = { TextButton(onClick = { hideError = null }) { Text("OK") } }) }

    askDownload?.let { items -> DownloadConfirmSheet(t.title, t.id, t.isShow, api?.abs(t.wide), items) { askDownload = null } }
    if (manage) libPerms?.let { p -> TitleManageSheet(t, p, onDismiss = { manage = false }) { data.reload++ } }
    if (copying) CopyToSheet(t, onDismiss = { copying = false }) { data.reload++ }
    if (find) ProwlarrScreen(t, owned = playable != null || t.episodes.isNotEmpty(), onRequested = { requested = it }) { find = false }
    if (complete) SeriesCompleteScreen(t) { complete = false }

    if (rate) ModalBottomSheet(onDismissRequest = { rate = false }, containerColor = Nimbus.Surface) {
        Column(Modifier.fillMaxWidth().padding(start = 20.dp, end = 20.dp, bottom = 28.dp), horizontalAlignment = Alignment.CenterHorizontally) {
            Text("Rate ${t.title}", style = MaterialTheme.typography.titleMedium, color = Nimbus.Text, maxLines = 1, overflow = TextOverflow.Ellipsis)
            Spacer(Modifier.height(16.dp))
            FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp, Alignment.CenterHorizontally), verticalArrangement = Arrangement.spacedBy(8.dp), maxItemsInEachRow = 5) {
                (1..10).forEach { n ->
                    val sel = rating == n
                    Box(Modifier.size(52.dp).clip(RoundedCornerShape(14.dp)).background(if (sel) Nimbus.Accent else Brush.linearGradient(listOf(Nimbus.SurfaceHigh, Nimbus.SurfaceHigh))).tvInitialFocus(enabled = n == (rating ?: 7)).clickable {
                        app.sync?.set("rating/${t0.id}", JsonPrimitive(n)); rating = n; rate = false; data.version++; app.syncNow()
                    }, contentAlignment = Alignment.Center) { Text("$n", color = Color.White, fontWeight = FontWeight.Bold, fontSize = 17.sp) }
                }
            }
            if (rating != null) TextButton(onClick = { app.sync?.delete("rating/${t0.id}"); rating = null; rate = false; data.version++; app.syncNow() }, modifier = Modifier.padding(top = 8.dp)) { Text("Clear my rating", color = Nimbus.Dim) }
        }
    }
}

/** "4K · Living-room Mac · 12.3 GB" for a copy of a film. */
internal fun versionLabel(v: VideoVersion): String = listOfNotNull(
    v.quality ?: "Original", (v.device?.let { if (v.here) "$it (this server)" else it }), v.size?.let { bytesText(it) },
).joinToString(" · ").ifBlank { v.label }

internal fun bytesText(b: Long): String = when {
    b >= 1_000_000_000_000L -> "%.1f TB".format(b / 1e12)
    b >= 10_000_000_000L -> "%.0f GB".format(b / 1e9)
    b >= 1_000_000_000L -> "%.1f GB".format(b / 1e9)
    else -> "${maxOf(1L, b / 1_000_000L)} MB"
}

/** "Play from…": each copy of the film with where it is, its quality and size (the web's Play from popover). */
@Composable
internal fun PlayFromDialog(title: String, versions: List<VideoVersion>, current: String?, play: Boolean, onPick: (VideoVersion) -> Unit, onDismiss: () -> Unit) {
    AlertDialog(
        onDismissRequest = onDismiss, containerColor = Nimbus.SurfaceHigh,
        title = { Text(if (play) "Play from" else "Version", maxLines = 1, overflow = TextOverflow.Ellipsis) },
        text = {
            Column {
                Text(if (play) "Each copy of $title. Pick which device it plays from." else "Which copy Play uses for $title.", color = Nimbus.Dim, fontSize = 13.sp, lineHeight = 18.sp)
                Spacer(Modifier.height(10.dp))
                versions.forEach { v ->
                    val on = v.videoPath == current
                    Row(Modifier.fillMaxWidth().clip(RoundedCornerShape(12.dp)).background(if (on) Nimbus.Surface else Color.Transparent).clickable { onPick(v) }.padding(horizontal = 10.dp, vertical = 10.dp), verticalAlignment = Alignment.CenterVertically) {
                        Column(Modifier.weight(1f)) {
                            Text(v.device ?: v.label, color = Nimbus.Text, fontWeight = FontWeight.SemiBold, fontSize = 15.sp, maxLines = 1, overflow = TextOverflow.Ellipsis)
                            Text(listOfNotNull(if (v.here) "This server" else "Linked device", v.quality, v.size?.let { bytesText(it) }).joinToString(" · "), color = Nimbus.Faint, fontSize = 12.sp, lineHeight = 16.sp)
                        }
                        if (on) Icon(Icons.Filled.Check, "In use", tint = Nimbus.Sky, modifier = Modifier.size(20.dp))
                    }
                }
            }
        },
        confirmButton = { TextButton(onClick = onDismiss) { Text("Cancel") } },
    )
}
