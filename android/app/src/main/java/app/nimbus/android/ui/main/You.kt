// The You tab (settings): shared row widgets and the grouped list that opens every settings sub-page.

package app.nimbus.android.ui.main

import app.nimbus.android.ui.tv.tvField
import app.nimbus.android.data.Anywhere
import app.nimbus.android.data.Failover
import app.nimbus.android.data.Party
import app.nimbus.android.ui.people.PeoplePage
import app.nimbus.android.ui.admin.*
import app.nimbus.android.ui.people.AllDevicesPage
import app.nimbus.android.ui.people.ServersPage
import app.nimbus.android.ui.people.ThisDeviceCard
import app.nimbus.android.ui.handoff.BringProfile
import app.nimbus.android.ui.pin.PinRuleSection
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
import app.nimbus.android.ui.storage.StoragePage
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
import app.nimbus.android.ui.theme.Nimbus
import app.nimbus.android.ui.theme.GlassWindow
import app.nimbus.android.ui.tv.*
import coil.compose.AsyncImage
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put

/** One line in a settings group: icon, title, optional detail on the right, chevron. */
@Composable
internal fun Item(icon: ImageVector, title: String, detail: String? = null, danger: Boolean = false, onClick: () -> Unit) {
    Row(Modifier.fillMaxWidth().heightIn(min = 56.dp).tvFocusKey(title).clickable(onClick = onClick).padding(horizontal = 16.dp), verticalAlignment = Alignment.CenterVertically) {
        Icon(icon, null, tint = if (danger) Nimbus.Red else Nimbus.Dim, modifier = Modifier.size(22.dp))
        Spacer(Modifier.width(16.dp))
        // a short status ("Home network") sits on the right; a longer explanation goes under the title in full,
        // so it is never cut off mid-word ("Roles and what each p…")
        val side = detail != null && detail.length <= 18
        Column(Modifier.weight(1f).padding(vertical = 8.dp)) {
            Text(title, color = if (danger) Nimbus.Red else Nimbus.Text, fontSize = 15.sp, maxLines = 2, overflow = androidx.compose.ui.text.style.TextOverflow.Ellipsis)
            if (detail != null && !side) Text(detail, Modifier.padding(top = 2.dp), color = Nimbus.Faint, fontSize = 13.sp, lineHeight = 17.sp, maxLines = 2, overflow = androidx.compose.ui.text.style.TextOverflow.Ellipsis)
        }
        if (side) Text(detail!!, Modifier.padding(start = 8.dp), color = Nimbus.Faint, fontSize = 13.sp, maxLines = 1, softWrap = false)
        if (!danger) Icon(Icons.AutoMirrored.Filled.KeyboardArrowRight, null, tint = Nimbus.Faint, modifier = Modifier.padding(start = 4.dp).size(20.dp))
    }
}

@Composable
internal fun Group(title: String? = null, content: @Composable ColumnScope.() -> Unit) {
    if (title != null) Text(title.uppercase(), Modifier.padding(start = 20.dp, top = 22.dp, bottom = 8.dp), color = Nimbus.Faint, fontSize = 11.sp, fontWeight = FontWeight.Bold, letterSpacing = 1.sp)
    else Spacer(Modifier.height(18.dp))
    Column(Modifier.padding(horizontal = 16.dp).fillMaxWidth().clip(RoundedCornerShape(14.dp)).background(Nimbus.Surface), content = content)
}

@Composable
internal fun Hairline() = Box(Modifier.padding(start = 54.dp).fillMaxWidth().height(1.dp).background(Nimbus.Line))

@Composable
internal fun SubPage(title: String, onBack: () -> Unit, scroll: Boolean = true, ready: Boolean = true, content: @Composable ColumnScope.() -> Unit) {
    BackHandler(onBack = onBack)
    androidx.compose.runtime.CompositionLocalProvider(LocalTvScope provides title) {
    Column(Modifier.fillMaxSize().statusBarsPadding().tvSafe(h = 16).tvEnter(title to ready)) {      // TV: focus moves into the page (again once its content has loaded)
        Row(Modifier.fillMaxWidth().height(56.dp), verticalAlignment = Alignment.CenterVertically) {
            if (LocalTv.current) Spacer(Modifier.width(16.dp))      // TV: the remote's Back, so no on-screen arrow to step over
            else IconButton(onClick = onBack) { Icon(Icons.AutoMirrored.Filled.ArrowBack, "Back", tint = Nimbus.Text) }
            Text(title, style = MaterialTheme.typography.titleLarge, color = Nimbus.Text)
        }
        Column(if (scroll) Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(bottom = 28.dp + LocalBarInset.current) else Modifier.fillMaxSize(), content = content)
    }
    }
}

/** A row of choices where exactly one is on (accent, columns, bar style…). */
@Composable
internal fun Choice(title: String, options: List<Pair<String, String>>, value: String, hint: String? = null, onPick: (String) -> Unit) {
    Column(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 12.dp)) {
        Text(title, color = Nimbus.Text, fontSize = 15.sp)
        if (hint != null) Text(hint, color = Nimbus.Faint, fontSize = 12.sp, lineHeight = 16.sp)
        Spacer(Modifier.height(10.dp))
        Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            options.forEach { (id, label) ->
                val sel = id == value
                Text(label, color = if (sel) Color(0xFF0F1218) else Nimbus.Text, fontSize = 13.sp, fontWeight = FontWeight.SemiBold,
                    modifier = Modifier.clip(RoundedCornerShape(50)).background(if (sel) Color.White else Nimbus.SurfaceHigh).clickable { onPick(id) }.padding(horizontal = 14.dp, vertical = 8.dp))
            }
        }
    }
}

@Composable
internal fun Toggle(title: String, hint: String?, on: Boolean, onChange: (Boolean) -> Unit) {
    Row(Modifier.fillMaxWidth().clickable { onChange(!on) }.padding(horizontal = 16.dp, vertical = 10.dp), verticalAlignment = Alignment.CenterVertically) {
        Column(Modifier.weight(1f)) { Text(title, color = Nimbus.Text, fontSize = 15.sp); if (hint != null) Text(hint, color = Nimbus.Faint, fontSize = 12.sp, lineHeight = 16.sp) }
        Switch(checked = on, onCheckedChange = if (LocalTv.current) null else onChange,      // TV: the row is the one thing to select
             colors = SwitchDefaults.colors(checkedTrackColor = Nimbus.Blue, checkedThumbColor = Color.White, uncheckedTrackColor = Nimbus.SurfaceHigh, uncheckedBorderColor = Color.Transparent, uncheckedThumbColor = Nimbus.Dim))
    }
}

/** The You tab: who you are, then a clean grouped list. Everything deeper opens as its own page. */
@Composable
fun SettingsScreen(data: BrowseData, layout: Layout, open: (Title) -> Unit) {
    val app = app()
    val s = app.session.state.collectAsState().value
    var page by rememberSaveable { mutableStateOf("") }
    val back = { page = "" }
    when (page) {
        "ratings" -> RatingsPage(data, layout, open, back)
        "requests" -> RequestsPage(back)
        "devices" -> SubPage("Devices", back) { Spacer(Modifier.height(8.dp)); Box(Modifier.padding(horizontal = 16.dp)) { DevicesCard() } }
        "appearance" -> AppearancePage(back)
        "playback", "advanced" -> PlaybackPage(back)
        "audiolang" -> AudioLanguagePage(back)
        "recs" -> RecsSettingsPage(back)
        "hidden" -> HiddenTitlesPage(back)
        "comments" -> CommentsSettingsPage(back)
        "activity" -> ActivityPage(back)
        "downloads" -> DownloadsPage(back)
        "account" -> AccountPage(back)
        "profile" -> ProfileEditPage(back)
        "library" -> LocalLibraryPage(back)
        "managelib" -> LibraryManagePage(data, layout, back)
        "storage" -> StoragePage(back)
        "people" -> PeoplePage(back)
        "alldevices" -> AllDevicesPage(back)
        "servers" -> ServersPage(back)
        "linked" -> LinkedDevicesPage(back)
        "parental" -> ParentalLimitsPage(back)
        "security" -> SecurityPage(back)
        "backups" -> BackupsPage(back)
        "serverstatus" -> ServerStatusPage(back)
        "dlsetup" -> DownloadSetupPage(back)
        "remote" -> RemoteAccessPage(back)
        "addprofile" -> BringProfile(first = false, onDone = { page = ""; app.session.update { it.copy(profileId = null, profileName = null, profileAvatar = null) } }, onClose = back)
        else -> Column(Modifier.fillMaxSize().statusBarsPadding().tvSafe(h = 16).tvEnter(scope = "you", steal = false).verticalScroll(rememberScrollState()).padding(bottom = 28.dp + LocalBarInset.current)) {
            val ratings = remember(data.version) { app.sync?.keys("rating/")?.size ?: 0 }
            Column(Modifier.fillMaxWidth().padding(top = 28.dp), horizontalAlignment = Alignment.CenterHorizontally) {
                ProfileAvatar(84.dp, Modifier.clip(RoundedCornerShape(20.dp)).tvFocusKey("avatar").clickable { page = "profile" })
                Spacer(Modifier.height(12.dp))
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(s.profileName ?: "You", style = MaterialTheme.typography.titleLarge, color = Nimbus.Text)
                    if (s.profileKids) { Spacer(Modifier.width(8.dp)); KidsBubble() }
                }
                Text(listOfNotNull(s.userName?.ifBlank { null }, s.serverName).joinToString("  ·  "), Modifier.padding(horizontal = 24.dp), color = Nimbus.Faint, fontSize = 13.sp, textAlign = androidx.compose.ui.text.style.TextAlign.Center, maxLines = 2, overflow = androidx.compose.ui.text.style.TextOverflow.Ellipsis)  // long server names stay inside the screen, centred
                Spacer(Modifier.height(12.dp))
                Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                    Text("Switch profile", color = Nimbus.Text, fontSize = 13.sp, fontWeight = FontWeight.SemiBold,
                        modifier = Modifier.clip(RoundedCornerShape(50)).border(1.dp, Color(0x40FFFFFF), RoundedCornerShape(50)).tvFocusKey("Switch profile").clickable { app.session.update { it.copy(profileId = null, profileName = null, profileAvatar = null) } }.padding(horizontal = 16.dp, vertical = 8.dp))
                    Text("Edit profile", color = Nimbus.Text, fontSize = 13.sp, fontWeight = FontWeight.SemiBold,
                        modifier = Modifier.clip(RoundedCornerShape(50)).border(1.dp, Color(0x40FFFFFF), RoundedCornerShape(50)).tvFocusKey("Edit profile").clickable { page = "profile" }.padding(horizontal = 16.dp, vertical = 8.dp))
                    var party by remember { mutableStateOf(false) }
                    Text("Watch party", color = Nimbus.Text, fontSize = 13.sp, fontWeight = FontWeight.SemiBold,
                        modifier = Modifier.clip(RoundedCornerShape(50)).border(1.dp, Color(0x40FFFFFF), RoundedCornerShape(50)).tvFocusKey("Watch party").clickable { party = true }.padding(horizontal = 16.dp, vertical = 8.dp))
                    if (party) PartyDialog(app) { party = false }
                }
            }
            // the same groups, in the same order and with the same names, as Settings on the web and the Mac
            val admin = s.role == "owner" || s.role == "admin" || s.role == "coowner"
            var path by remember { mutableStateOf<String?>(null) }
            LaunchedEffect(s.baseUrl) {     // how the tunnel is going, when the app is connected through it
                while (s.p2pId != null && Failover.isTunnel(s.baseUrl)) {
                    path = kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.IO) { Anywhere.path() }
                    kotlinx.coroutines.delay(5000)
                }
            }
            var query by rememberSaveable { mutableStateOf("") }
            if (!LocalTv.current) SettingsSearch(query) { query = it }
            if (query.isNotBlank()) {
                val hits = settingsIndex(standalone = s.standalone, admin = admin).filter { it.matches(query) }
                if (hits.isEmpty()) Text("No settings match \u201c${query.trim()}\u201d. Try a word like quality, PIN or subtitles.", Modifier.padding(20.dp), color = Nimbus.Dim)
                else Group("${hits.size} ${if (hits.size == 1) "match" else "matches"}") {
                    hits.forEachIndexed { i, e -> if (i > 0) Hairline(); Item(e.icon, e.title, e.where) { page = e.page } }
                }
            } else {
            Group("You") {
                Item(Icons.Outlined.StarBorder, "My ratings", if (ratings > 0) "$ratings" else null) { page = "ratings" }
                if (!s.standalone) {
                    Hairline(); Item(Icons.Outlined.NotificationsNone, "Requests") { page = "requests" }
                    Hairline(); Item(Icons.Outlined.Person, "Account & server", Failover.describe(s.baseUrl, s.fingerprint, path, s.p2pId)) { page = "account" }
                    Hairline(); Item(Icons.Outlined.Lock, "Sign-in security", "Two-factor sign-in, recent sign-ins") { page = "security" }
                }
            }
            Group("Playback") {
                Item(Icons.Outlined.Tune, "Playback & subtitles", "Quality, upscaling and subtitle style on this device") { page = "playback" }
                Hairline()
                Item(Icons.Outlined.Language, "Audio language", "Which language plays first, for your profile") { page = "audiolang" }
            }
            Group("Watching") {
                Item(Icons.Outlined.AutoAwesome, "Recommendations", "Allowed rows per movie/show, wild cards, genres to skip") { page = "recs" }
                if (!s.standalone && !LocalTv.current) { Hairline(); Item(Icons.Outlined.Forum, "Comments", "Disqus under films, shows and episodes") { page = "comments" } }
                if (!s.standalone) {
                    Hairline(); Item(Icons.Outlined.VisibilityOff, "Hidden from my library", "Titles from linked devices you hid") { page = "hidden" }
                    if (admin) { Hairline(); Item(Icons.Outlined.History, "Activity", "What people watched, downloaded, added and asked for") { page = "activity" } }
                }
            }
            Group("Appearance") {
                Item(Icons.Outlined.Palette, "Appearance") { page = "appearance" }
            }
            if (s.standalone) Group("Library") {
                Item(Icons.Outlined.Devices, "Library on this device", if (app.local.scanning) "Scanning…" else "${app.local.titles.size} titles") { page = "library" }
                if (!LocalTv.current) { Hairline(); Item(Icons.Outlined.CloudUpload, "Storage", "Copy or move to Google Drive, an SD card, a USB drive or another app") { page = "storage" } }
            } else {
                val lp = rememberLibPerms()
                val libRow = lp != null && (lp.editLibrary || lp.upload || lp.convert || lp.delete)
                val storageRow = admin && !LocalTv.current       // TV: copying is started from a phone or computer
                if (libRow || storageRow) Group("Library") {
                    if (libRow) Item(Icons.Outlined.Devices, "Manage the library", "Unmatched files, uploads, shrinking, deleting") { page = "managelib" }
                    if (libRow && storageRow) Hairline()
                    if (storageRow) Item(Icons.Outlined.CloudUpload, "Storage", "Copy or move films to Google Drive, other clouds and drives") { page = "storage" }
                }
                // everything about connecting in one place: your devices, which server this one uses, people, reaching it from away
                Group("People & devices") {
                    Item(Icons.Outlined.Devices, "Devices", "Connect a device with a code, or sign one out") { page = "devices" }
                    Hairline(); Item(Icons.Outlined.Devices, "Servers", "Which server this device uses: switch, add or remove") { page = "servers" }
                    if (admin) {
                        Hairline(); Item(Icons.Outlined.Person, "People", "Invite someone, roles and what each person may do") { page = "people" }
                        Hairline(); Item(Icons.Outlined.Devices, "All devices", "Limits and profiles for each device") { page = "alldevices" }
                        Hairline(); Item(Icons.Outlined.Lock, "Parental controls", "Age limits, blocked titles and PINs for each profile") { page = "parental" }
                        Hairline(); Item(Icons.Outlined.Devices, "Remote access", "Watch away from home: works anywhere, how the server is reached") { page = "remote" }
                        Hairline(); Item(Icons.Outlined.Devices, "Combine libraries", "Pool several Nimbus servers into one library") { page = "linked" }
                    }
                    Hairline(); Item(Icons.Outlined.Person, "Add one of my profiles to this device") { page = "addprofile" }
                }
            }
            Group("Downloads") {
                Item(Icons.Outlined.Download, "Downloads", "Wi-Fi only, storage on this device") { page = "downloads" }
                if (admin && !s.standalone) { Hairline(); Item(Icons.Outlined.Download, "Prowlarr & VPN", "Search connection, indexers, VPN") { page = "dlsetup" } }
                if (!s.standalone) {
                    Hairline()
                    Toggle("Show 3 choices before downloading", "When you press Get on an episode or season. Off: Nimbus picks the best match and goes straight to “Download … to …?”",
                        s.pref("epget.choices", "1") != "0") { on -> app.session.setPref("epget.choices", if (on) "1" else "0") }
                }
            }
            if (admin && !s.standalone) Group("This server") {
                Item(Icons.Outlined.Devices, "Server status", "Release, core, what it can do, who's connected") { page = "serverstatus" }
                Hairline(); Item(Icons.Outlined.Download, "Backups", "Export or restore profiles, progress and settings") { page = "backups" }
            }
            }
            // About: which app this is, and which Nimbus (release, Python or Rust core) the server runs. Plain text, not a row.
            val ctx = androidx.compose.ui.platform.LocalContext.current
            var status by remember { mutableStateOf<kotlinx.serialization.json.JsonObject?>(null) }
            var asked by remember { mutableStateOf(false) }
            LaunchedEffect(s.baseUrl, s.standalone) {
                status = null; asked = false
                if (!s.standalone) { status = try { app.api?.get("/api/status") } catch (_: Exception) { null }; asked = true }
            }
            val about = AboutInfo.describe(UpdateCheck.installedVersion(ctx), LocalTv.current, s.serverName, status, s.standalone, pending = !asked)
            Column(Modifier.fillMaxWidth().padding(horizontal = 24.dp, vertical = 18.dp), horizontalAlignment = Alignment.CenterHorizontally) {
                Text("This app: ${about.app}", color = Nimbus.Faint, fontSize = 12.sp, textAlign = androidx.compose.ui.text.style.TextAlign.Center)
                about.server?.let { Text("Server: $it", color = Nimbus.Faint, fontSize = 12.sp, textAlign = androidx.compose.ui.text.style.TextAlign.Center) }
                about.hint?.let { Text(it, color = Nimbus.Dim, fontSize = 12.sp, textAlign = androidx.compose.ui.text.style.TextAlign.Center) }
            }
        }
    }
}

@Composable
private fun RatingsPage(data: BrowseData, layout: Layout, open: (Title) -> Unit, onBack: () -> Unit) {
    val app = app()
    val rated = remember(data.version) {
        val known = knownTitles(app, data)
        (app.sync?.keys("rating/") ?: emptyList()).mapNotNull { k -> val n = app.sync?.get(k).int() ?: return@mapNotNull null; known[k.removePrefix("rating/")]?.let { it to n } }.sortedByDescending { it.second }
    }
    val total = remember(data.version) { app.sync?.keys("rating/")?.size ?: 0 }
    SubPage("My ratings", onBack, scroll = false) {
        if (rated.isEmpty()) Text(if (total == 0) "Rate what you watch out of 10 and it shows up here." else "You've rated $total titles. Open Home once while online to load their artwork.", Modifier.padding(20.dp), color = Nimbus.Dim)
        else {
            val scores = rated.associate { it.first.id to it.second }
            TitleGrid(rated.map { it.first }, layout, badge = { t ->
                Text("${scores[t.id]}", Modifier.align(Alignment.TopEnd).padding(6.dp).background(Nimbus.Accent, RoundedCornerShape(8.dp)).padding(horizontal = 8.dp, vertical = 2.dp), color = Color.White, fontWeight = FontWeight.Black, fontSize = 15.sp)
            }, open = open)
        }
    }
}

@Composable
private fun RequestsPage(onBack: () -> Unit) {
    val app = app()
    var list by remember { mutableStateOf<List<JsonObject>?>(null) }
    var error by remember { mutableStateOf<String?>(null) }
    var cancelling by remember { mutableStateOf<JsonObject?>(null) }
    var reload by remember { mutableStateOf(0) }
    var actionError by remember { mutableStateOf<String?>(null) }
    val scope = rememberCoroutineScope()
    // people who may add to the server answer requests here too (Approve / Decline), as on the web's Requests page
    var canApprove by remember { mutableStateOf(false) }
    LaunchedEffect(Unit) { canApprove = try { app.api?.get("/api/requests")?.get("canApprove").bool() == true } catch (e: Exception) { false } }
    fun answer(id: String, status: String) { actionError = null; scope.launch { try { app.api?.post("/api/requests/" + enc(id), buildJsonObject { put("status", status) }) } catch (e: Exception) { actionError = e.message ?: "Couldn't save that answer." }; reload++ } }
    LaunchedEffect(reload) { try { list = app.api?.requests() ?: emptyList(); error = null } catch (e: Exception) { list = emptyList(); error = if ((e as? ApiException)?.code == 404) "This server doesn't take requests yet. Update Nimbus on the server." else e.message } }
    cancelling?.let { row ->
        CancelRequestDialog(row, onCancel = { which ->
            cancelling = null
            actionError = null
            scope.launch { try { app.api?.cancelRequest(row.s("id") ?: "", which) } catch (e: Exception) { actionError = e.message ?: "Couldn't cancel that request." }; reload++ }
        }, onDismiss = { cancelling = null })
    }
    SubPage("Requests", onBack, ready = list != null) {
        val l = list
        when {
            l == null -> SkeletonList(3)
            error != null -> Text(error ?: "", Modifier.padding(20.dp), color = Nimbus.Dim)
            l.isEmpty() -> Text("Nothing requested yet. Search for a film or show that isn't on the server, open it and tap Request. You'll see the answer here.", Modifier.padding(20.dp), color = Nimbus.Dim)
            else -> {
              actionError?.let { Text(it, Modifier.padding(horizontal = 16.dp, vertical = 8.dp), color = Nimbus.Red, fontSize = 13.sp) }
              l.forEach { r ->
                val status = r.s("status") ?: "pending"
                val colour = when (status) { "available" -> Nimbus.Ok; "declined" -> Nimbus.Red; "approved" -> Nimbus.Sky; else -> Nimbus.Dim }
                Row(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 8.dp).tvReadable(), verticalAlignment = Alignment.CenterVertically) {
                    Box(Modifier.width(64.dp).aspectRatio(2f / 3f).clip(RoundedCornerShape(8.dp)).background(Nimbus.SurfaceHigh)) { AsyncImage(model = app.api?.abs(r.s("poster")), contentDescription = null, contentScale = ContentScale.Crop, modifier = Modifier.fillMaxSize()) }
                    Spacer(Modifier.width(14.dp))
                    Column(Modifier.weight(1f)) {
                        Text(r.s("title") ?: "Title", color = Nimbus.Text, fontWeight = FontWeight.SemiBold, maxLines = 1, overflow = TextOverflow.Ellipsis)
                        Text(listOfNotNull(r["year"].int()?.toString(), r["by"].arr().mapNotNull { it.obj()?.s("name") }.takeIf { it.isNotEmpty() }?.joinToString(", ") ?: r.s("userName")).joinToString("  ·  "), color = Nimbus.Faint, fontSize = 12.sp, lineHeight = 16.sp)
                        r.s("reason")?.let { Text(it, color = Nimbus.Dim, fontSize = 12.sp, maxLines = 2) }
                        // where my request went (this server and / or linked servers), with each one's answer
                        val where = r["targets"].arr().mapNotNull { it.obj() }
                        if (r["mine"].bool() && (where.size > 1 || r["remote"].bool())) {
                            Text(where.joinToString("   ") { w -> "${w.s("name") ?: "Server"} · ${requestStatusLabel(w.s("status"))}${if (w["syncing"].bool()) "…" else ""}" },
                                color = Nimbus.Dim, fontSize = 12.sp, maxLines = 3)
                        }
                    }
                    Column(horizontalAlignment = Alignment.End) {
                        Text(requestStatusLabel(status), color = colour, fontSize = 12.sp, fontWeight = FontWeight.Bold)
                        if (r["mine"].bool() && requestOpen(status)) TextButton(onClick = { cancelling = r }, contentPadding = PaddingValues(horizontal = 8.dp)) { Text("Cancel", color = Nimbus.Dim, fontSize = 13.sp, lineHeight = 18.sp) }
                        val rid = r.s("id")
                        if (canApprove && rid != null && !r["remote"].bool()) {
                            if (status == "pending") TextButton(onClick = { answer(rid, "approved") }, contentPadding = PaddingValues(horizontal = 8.dp)) { Text("Approve", color = Nimbus.Sky, fontSize = 13.sp) }
                            if (status == "pending" || status == "approved") TextButton(onClick = { answer(rid, "declined") }, contentPadding = PaddingValues(horizontal = 8.dp)) { Text("Decline", color = Nimbus.Dim, fontSize = 13.sp, lineHeight = 18.sp) }
                            RequestApproverActions(r, onChanged = { reload++ }, onError = { actionError = it })
                        }
                    }
                }
            }
            }
        }
    }
}

@Composable
private fun AppearancePage(onBack: () -> Unit) {
    val app = app()
    val s = app.session.state.collectAsState().value
    SubPage("Appearance", onBack) {
        Group("Colour") {
            Column(Modifier.padding(horizontal = 16.dp, vertical = 14.dp)) {
                Text("Accent", color = Nimbus.Text, fontSize = 15.sp)
                Spacer(Modifier.height(12.dp))
                Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                    Accents.forEach { (id, name, colours) ->
                        val sel = s.pref("accent", "nimbus") == id
                        Column(horizontalAlignment = Alignment.CenterHorizontally, modifier = Modifier.clickable(interactionSource = remember { MutableInteractionSource() }, indication = null) { app.session.setPref("accent", id) }) {
                            Box(Modifier.size(44.dp).border(2.dp, if (sel) Color.White else Color.Transparent, CircleShape).padding(4.dp).clip(CircleShape).background(Brush.linearGradient(colours)))
                            Spacer(Modifier.height(6.dp))
                            Text(name, color = if (sel) Nimbus.Text else Nimbus.Faint, fontSize = 11.sp)
                        }
                    }
                }
            }
            Hairline()
            Choice("Background", listOf("navy" to "Navy", "graphite" to "Graphite", "black" to "True black"), s.pref("bg", "navy")) { app.session.setPref("bg", it) }
            Hairline()
            val tvHere = LocalContext.current.isTv()
            val glassOn = s.pref("glass", "0") == "1"
            Toggle("Transparent", if (tvHere) "Panels turn see-through over the artwork. This device only."
                else "Your wallpaper shows through Nimbus, like a see-through window. This device only.", glassOn) { app.session.setPref("glass", if (it) "1" else "0") }
            if (glassOn) {
                Hairline()
                Choice("Background opacity", listOf("40" to "40%", "55" to "55%", "65" to "65%", "75" to "75%", "85" to "85%"), s.pref("glassOpacity", "65"),
                    "Lower shows more of what's behind. Text always keeps a darker layer under it.") { app.session.setPref("glassOpacity", it) }
                val act = LocalContext.current as? android.app.Activity
                if (!tvHere && act != null && GlassWindow.canBlur(act)) {
                    Hairline()
                    Toggle("Blur what's behind", null, s.pref("glassBlur", "1") == "1") { app.session.setPref("glassBlur", if (it) "1" else "0") }
                }
            }
        }
        Group("Layout") {
            Choice("Grid columns", listOf("0" to "Auto", "1" to "1", "2" to "2", "3" to "3", "4" to "4"), s.gridColumns.coerceIn(0, 4).toString(), "Search, My List, More like this and the grids on Home. Auto is 3 on phones.") { v -> app.session.update { it.copy(gridColumns = v.toInt()) } }
            Hairline()
            Choice("Tiles in grids", listOf("poster" to "Posters", "wide" to "Wide artwork"), s.pref("gridCard", "poster")) { app.session.setPref("gridCard", it) }
        }
        val flag: (String, Boolean) -> Unit = { k, v -> app.session.setPref(k, if (v) "1" else "0") }
        Group("Interface") {
            val motion = motionModeOf { k: String, d: String -> s.pref(k, d) }
            Choice("Animations", listOf("full" to "Full", "subtle" to "Subtle", "off" to "Off"), motion,
                when (motion) { "subtle" -> "Gentle fades only — nothing slides or grows."; "off" -> "No animation. Everything is simply there."; else -> "Pages, windows and rows glide into place." }) { v ->
                app.session.setPref("motion", v); app.session.setPref("reduceMotion", if (v == "off") "1" else "0")
            }
            Hairline()
            Toggle("Show what's on my server first", null, s.flag("mineFirst", false)) { flag("mineFirst", it) }
            Hairline()
            Toggle("Hide titles that aren't released yet", null, s.flag("hideUpcoming", false)) { flag("hideUpcoming", it) }
        }
        Text("These only change this device. Quality, upscaling and subtitles are under Playback & subtitles.", Modifier.padding(20.dp), color = Nimbus.Faint, fontSize = 12.sp, lineHeight = 16.sp)
    }
}

@Composable
private fun PlaybackPage(onBack: () -> Unit) {
    val app = app()
    val s = app.session.state.collectAsState().value
    fun set(k: String, v: String) = app.session.setPref(k, v)
    fun flag(k: String, v: Boolean) = app.session.setPref(k, if (v) "1" else "0")
    SubPage("Playback & subtitles", onBack) {
        Group("Playback") {
            Hairline()
            Toggle("Skip intros automatically", "Otherwise a Skip intro button appears.", s.flag("autoSkipIntro", false)) { flag("autoSkipIntro", it) }
            Hairline()
            Choice("Double-tap skips", listOf("5" to "5 s", "10" to "10 s", "15" to "15 s", "30" to "30 s"), s.pref("seekStep", "10")) { set("seekStep", it) }
            Hairline()
            Choice("Streaming quality", listOf("auto" to "Auto (adapts to your connection)", "highest" to "Highest available", "1080p" to "1080p", "720p" to "720p", "480p" to "480p", "saver" to "Data saver", "original" to "Original file"),
                s.pref("streamQuality", s.pref("quality", "original").takeIf { it != "original" } ?: "auto"),
                "Auto moves between qualities as your connection changes, without pausing. Change it any time from the Quality button while watching.") { set("streamQuality", it) }
            Hairline()
            // live upscaling (ui/player/Upscaler.kt) — this device only; the same choices are in the player's Quality menu
            val upTv = LocalContext.current.isTv()
            Choice("Upscaling", listOf("auto" to "Auto (low-resolution videos)", "always" to "Always", "off" to "Off"), s.pref("upscale.mode", "auto"),
                "Sharpens videos that are smaller than the screen, on this device's graphics chip. Change it any time from the Quality button while watching.") { set("upscale.mode", it) }
            if (s.pref("upscale.mode", "auto") != "off") {
                Hairline()
                Choice("Upscaling style", listOf("auto" to "Auto (Animation for cartoons and anime)", "natural" to "Natural", "sharp" to "Sharp (lightest)", "animation" to "Animation"), s.pref("upscale.preset", "auto").let { if (it == "apple") "auto" else it }) { set("upscale.preset", it) }
                Hairline()
                Choice("Upscale when", listOf("charging" to "Only when charging", "always" to "On battery too"), s.pref("upscale.when", if (upTv) "always" else "charging"),
                    "Upscaling uses a little more battery. It steps back by itself if the video starts dropping frames or the device gets warm.") { set("upscale.when", it) }
            }
            Hairline()
            Toggle("Swipe for brightness and volume", null, s.flag("gestures", true)) { flag("gestures", it) }
        }
        Group("Subtitles") {
            Choice("Size", listOf("s" to "Small", "m" to "Medium", "l" to "Large", "xl" to "Extra large"), s.pref("subSize", "m")) { set("subSize", it) }
            Hairline()
            Choice("Position", listOf("low" to "Low", "normal" to "Normal", "high" to "High"), s.pref("subPos", "normal")) { set("subPos", it) }
            Hairline()
            Toggle("Background behind subtitles", null, s.flag("subBox", false)) { flag("subBox", it) }
            Hairline()
            Toggle("Subtitles on by default", null, s.flag("subsOn", true)) { flag("subsOn", it) }
        }
        var reset by remember { mutableStateOf(false) }
        Group {
            Item(Icons.Filled.Refresh, "Reset this device's settings", "Appearance, playback and subtitles go back to how they started", danger = true) { reset = true }
        }
        if (reset) AlertDialog(
            onDismissRequest = { reset = false }, containerColor = Nimbus.SurfaceHigh,
            title = { Text("Reset this device's settings?") },
            text = { Text("Appearance, playback and subtitle choices on this device go back to how they started. Your profiles, progress, lists and downloads aren't touched.") },
            confirmButton = { TextButton(onClick = { reset = false; app.session.resetPrefs() }) { Text("Reset", color = Nimbus.Red) } },
            dismissButton = { TextButton(onClick = { reset = false }) { Text("Cancel") } },
        )
    }
}

/** Settings → Downloads (this device): when downloads may use mobile data, and whether this device keeps any. */
@Composable
private fun DownloadsPage(onBack: () -> Unit) {
    val app = app()
    val s = app.session.state.collectAsState().value
    fun flag(k: String, v: Boolean) = app.session.setPref(k, if (v) "1" else "0")
    SubPage("Downloads", onBack) {
        Group("This device") {
            Toggle("Download on Wi-Fi only", null, s.flag("wifiOnly", true)) { flag("wifiOnly", it) }
            Hairline()
            val tvBox = LocalContext.current.isTv()
            Toggle("Don't store downloads on this device", "On by default on TV boxes, which have little storage.", s.flag("noDownloads", tvBox)) { flag("noDownloads", it) }
        }
        Text("Downloads stay on this device until you remove them. Prowlarr and the VPN check are set up on the server, in Settings → Downloads.", Modifier.padding(20.dp), color = Nimbus.Faint, fontSize = 12.sp, lineHeight = 16.sp)
    }
}

@Composable
private fun AccountPage(onBack: () -> Unit) {
    val app = app()
    val scope = rememberCoroutineScope()
    val s = app.session.state.collectAsState().value
    var signOut by remember { mutableStateOf(false) }
    var delete by remember { mutableStateOf(false) }
    var password by remember { mutableStateOf("") }
    var typed by remember { mutableStateOf("") }
    var error by remember { mutableStateOf<String?>(null) }
    SubPage("Account & server", onBack) {
        Group {
            Column(Modifier.padding(16.dp)) {
                Text(s.userName ?: "Signed in", color = Nimbus.Text, style = MaterialTheme.typography.titleMedium)
                Text((s.role ?: "member").replaceFirstChar { it.uppercase() } + " on " + (s.serverName ?: "your server"), color = Nimbus.Dim, fontSize = 13.sp, lineHeight = 18.sp)
                Spacer(Modifier.height(8.dp))
                Text(s.baseUrl ?: "", color = Nimbus.Faint, fontSize = 12.sp, lineHeight = 16.sp)
                Text(if (s.fingerprint != null) "Encrypted, and checked against the code you scanned" else "Home network connection", color = Nimbus.Faint, fontSize = 12.sp, lineHeight = 16.sp)
            }
        }
        Box(Modifier.padding(horizontal = 16.dp, vertical = 8.dp)) { ThisDeviceCard(null) }
        PinRuleSection()
        Group {
            Item(Icons.AutoMirrored.Filled.KeyboardArrowRight, "Sign out of this device", danger = true) { signOut = true }
            Hairline()
            Item(Icons.Filled.Close, "Delete my account", danger = true) { delete = true; password = ""; typed = ""; error = null }
        }
        Text("Signing out keeps your profiles, progress and lists on the server. Deleting your account removes them for good.", Modifier.padding(20.dp), color = Nimbus.Faint, fontSize = 12.sp, lineHeight = 16.sp)
    }
    if (signOut) AlertDialog(
        onDismissRequest = { signOut = false }, containerColor = Nimbus.SurfaceHigh,
        title = { Text("Sign out?") }, text = { Text("This device will need a new pairing code or your password to connect again. Downloads stay on the device.") },
        confirmButton = { TextButton(onClick = { signOut = false; scope.launch { app.api?.logout(); app.session.signOut() } }) { Text("Sign out", color = Nimbus.Red) } },
        dismissButton = { TextButton(onClick = { signOut = false }) { Text("Cancel") } },
    )
    if (delete) AlertDialog(
        onDismissRequest = { delete = false }, containerColor = Nimbus.SurfaceHigh,
        title = { Text("Delete your account?") },
        text = {
            Column {
                Text("Your profiles, watch history, lists and ratings on ${s.serverName ?: "the server"} are removed for good. Films and shows on the server are not touched.", color = Nimbus.Dim)
                Spacer(Modifier.height(12.dp))
                OutlinedTextField(value = password, onValueChange = { password = it }, singleLine = true, label = { Text("Password") }, modifier = Modifier.tvField(), visualTransformation = PasswordVisualTransformation(), keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password))
                Spacer(Modifier.height(8.dp))
                OutlinedTextField(value = typed, onValueChange = { typed = it }, singleLine = true, label = { Text("Type  ${s.userName ?: ""}  to confirm") }, modifier = Modifier.tvField())
                if (error != null) Text(error ?: "", color = Nimbus.Red, fontSize = 13.sp, modifier = Modifier.padding(top = 8.dp))
            }
        },
        confirmButton = {
            val ok = password.isNotEmpty() && typed.trim().equals(s.userName ?: "", ignoreCase = true)
            TextButton(enabled = ok, onClick = {
                scope.launch {
                    try {
                        app.api?.deleteWithBody("/api/auth/account", buildJsonObject { put("password", password); put("confirm", typed.trim()) })
                        delete = false; app.session.signOut()
                    } catch (e: Exception) { error = e.message }
                }
            }) { Text("Delete account", color = if (ok) Nimbus.Red else Nimbus.Dim) }
        },
        dismissButton = { TextButton(onClick = { delete = false }) { Text("Cancel") } },
    )
}


/** You → Library on this device (only in "Nimbus on this device" mode): folders, rescan, the optional TMDB key, storage. */
@Composable
private fun LocalLibraryPage(onBack: () -> Unit) {
    val app = app()
    val scope = rememberCoroutineScope()
    @Suppress("UNUSED_VARIABLE") val v = app.libraryVersion.value        // redraw when a scan finishes
    var folders by remember { mutableStateOf(app.local.folders) }
    var key by remember { mutableStateOf(app.local.tmdbKey) }
    var note by remember { mutableStateOf<String?>(null) }
    var leave by remember { mutableStateOf(false) }
    val pick = androidx.activity.compose.rememberLauncherForActivityResult(androidx.activity.result.contract.ActivityResultContracts.OpenDocumentTree()) { uri ->
        if (uri != null) { app.local.addFolder(uri); folders = app.local.folders; app.rescanLocal() }
    }
    SubPage("Library on this device", onBack) {
        Group("Folders") {
            folders.forEachIndexed { i, f ->
                if (i > 0) Hairline()
                Row(Modifier.fillMaxWidth().padding(start = 16.dp, end = 6.dp), verticalAlignment = Alignment.CenterVertically) {
                    Text(app.local.folderName(f), Modifier.weight(1f).padding(vertical = 16.dp), color = Nimbus.Text, fontSize = 15.sp, maxLines = 1, overflow = TextOverflow.Ellipsis)
                    TextButton(onClick = { app.local.removeFolder(f); folders = app.local.folders; app.rescanLocal() }) { Text("Remove", color = Nimbus.Dim) }
                }
            }
            if (folders.isNotEmpty()) Hairline()
            Item(Icons.Filled.Refresh, "Add a folder") { try { pick.launch(null) } catch (e: Exception) { note = "This device has no folder picker." } }
        }
        Text(if (app.local.scanning) "Looking through your folders…" else "${app.local.titles.size} films and shows found. Removing a folder here never deletes its files.", Modifier.padding(horizontal = 20.dp, vertical = 10.dp), color = Nimbus.Faint, fontSize = 12.sp, lineHeight = 16.sp)
        Group {
            Item(Icons.Filled.Refresh, "Scan again", if (app.local.scanning) "Scanning…" else null) { if (!app.local.scanning) app.rescanLocal() }
        }
        Group("Artwork and descriptions") {
            Column(Modifier.padding(16.dp)) {
                val shared = app.local.tmdbKey.isEmpty() && app.local.lookupKey.isNotEmpty()
                if (shared) Text("Using the TMDB key from a connected Nimbus server.", color = Nimbus.Sky, fontSize = 13.sp)
                OutlinedTextField(value = key, onValueChange = { key = it; note = null }, singleLine = true, label = { Text("TMDB key (optional)") }, modifier = Modifier.fillMaxWidth().tvField())
                Spacer(Modifier.height(8.dp))
                Text(if (shared) "Enter a different TMDB key here to use it on this device."
                    else "Free at themoviedb.org → Settings → API → \"API Key\". Without one, Nimbus uses the file names and a frame from each video.",
                    color = Nimbus.Faint, fontSize = 12.sp, lineHeight = 16.sp)
                Spacer(Modifier.height(10.dp))
                Text(if (key.trim() == app.local.tmdbKey) "Saved" else "Save key", color = if (key.trim() == app.local.tmdbKey) Nimbus.Faint else Nimbus.Sky, fontWeight = FontWeight.SemiBold,
                    modifier = Modifier.clip(RoundedCornerShape(50)).clickable(enabled = key.trim() != app.local.tmdbKey) {
                        scope.launch {
                            val problem = if (key.isBlank()) null else kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.IO) { app.local.checkKey(key) }
                            if (problem != null) note = problem else { app.local.tmdbKey = key; key = app.local.tmdbKey; note = if (key.isEmpty()) "Key removed." else "Key saved. Fetching artwork…"; app.rescanLocal() }
                        }
                    }.padding(horizontal = 4.dp, vertical = 6.dp))
                if (note != null) Text(note ?: "", color = Nimbus.Dim, fontSize = 12.sp, modifier = Modifier.padding(top = 6.dp))
            }
        }
        Group("Storage") { StorageInfo(Modifier.padding(16.dp)) }
        Group {
            Item(Icons.AutoMirrored.Filled.KeyboardArrowRight, "Connect to another device instead") { leave = true }
        }
        Text("Your folders, profiles and progress on this device are kept, and you can come back to them from the first screen.", Modifier.padding(20.dp), color = Nimbus.Faint, fontSize = 12.sp, lineHeight = 16.sp)
    }
    if (leave) AlertDialog(
        onDismissRequest = { leave = false }, containerColor = Nimbus.SurfaceHigh,
        title = { Text("Connect to another device?") }, text = { Text("Nimbus goes back to the first screen so you can connect to a computer or NAS. Nothing on this device is removed.") },
        confirmButton = { TextButton(onClick = { leave = false; app.session.signOut() }) { Text("Continue", color = Nimbus.Sky) } },
        dismissButton = { TextButton(onClick = { leave = false }) { Text("Cancel") } },
    )
}


/* ------------------------------------------------------------------ Settings search
   One line per setting people look for, with the words they use for it. The same names and groups as the web. */
// Every typed word must appear in the title, group or keyword list. norm() drops accents, case and punctuation,
// so "data saver" still finds an entry that only lists those words as keywords.
internal class SettingEntry(val title: String, val where: String, val page: String, val icon: ImageVector, words: String) {
    private val hay = norm("$title $where $words")
    fun matches(q: String): Boolean { val ws = norm(q).split(' ').filter { it.isNotEmpty() }; return ws.isNotEmpty() && ws.all { hay.contains(it) } }
    companion object {
        fun norm(s: String): String = java.text.Normalizer.normalize(s, java.text.Normalizer.Form.NFD)
            .replace(Regex("\\p{Mn}+"), "").lowercase().replace(Regex("[^a-z0-9+]+"), " ").trim()
    }
}

internal fun settingsIndex(standalone: Boolean, admin: Boolean): List<SettingEntry> {
    val pb = "Playback & subtitles"; val ap = "Appearance"
    val list = mutableListOf(
        SettingEntry("Streaming quality", pb, "playback", Icons.Outlined.Tune, "quality resolution 4k 1080p 720p 480p hd buffering data saver mobile data auto original"),
        SettingEntry("Upscaling", pb, "playback", Icons.Outlined.Tune, "upscale ai sharpen sharper anime4k low resolution battery charging style natural animation"),
        SettingEntry("Skip intros automatically", pb, "playback", Icons.Outlined.Tune, "skip intro opening credits"),
        SettingEntry("Double-tap skips", pb, "playback", Icons.Outlined.Tune, "seek skip forward back 10 seconds"),
        SettingEntry("Swipe for brightness and volume", pb, "playback", Icons.Outlined.Tune, "gestures swipe brightness volume"),
        SettingEntry("Subtitle size and position", pb, "playback", Icons.Outlined.Tune, "subtitles subs captions size position background bigger smaller on by default"),
        SettingEntry("Reset this device's settings", pb, "playback", Icons.Filled.Refresh, "reset defaults"),
        SettingEntry("Audio language", "Playback", "audiolang", Icons.Outlined.Language, "audio language dub dubbed original japanese english anime subtitles foreign"),
        SettingEntry("Comments", "Watching", "comments", Icons.Outlined.Forum, "comments disqus discussion talk chat spoilers community"),
        SettingEntry("Recommendations", "Watching", "recs", Icons.Outlined.AutoAwesome, "recommendations allowed rows per movie show own titles per row wild cards freshness maturity anime never recommend genres taste reset"),
        SettingEntry("Accent colour and background", ap, "appearance", Icons.Outlined.Palette, "theme colour color accent background navy graphite black dark"),
        SettingEntry("Grid columns and tiles", ap, "appearance", Icons.Outlined.Palette, "grid columns posters wide artwork layout"),
        SettingEntry("Animations", ap, "appearance", Icons.Outlined.Palette, "animations motion effects reduce motion full subtle off"),
        SettingEntry("Hide titles that aren't released yet", ap, "appearance", Icons.Outlined.Palette, "upcoming unreleased coming soon"),
        SettingEntry("Show what's on my server first", ap, "appearance", Icons.Outlined.Palette, "my library first own titles"),
        SettingEntry("Download on Wi-Fi only", "Downloads", "downloads", Icons.Outlined.Download, "wifi mobile data offline downloads storage"),
        SettingEntry("Don't store downloads on this device", "Downloads", "downloads", Icons.Outlined.Download, "storage space offline tv box"),
        SettingEntry("My ratings", "You", "ratings", Icons.Outlined.StarBorder, "ratings rated stars scores"),
    )
    if (standalone || admin) list += SettingEntry("Storage", "Library", "storage", Icons.Outlined.CloudUpload, "storage copy move google drive cloud rclone onedrive dropbox mega s3 usb sd card external drive backup free space")
    if (standalone) list += SettingEntry("Library on this device", "Library", "library", Icons.Outlined.Devices, "folders scan tmdb key storage")
    else {
        list += SettingEntry("Requests", "You", "requests", Icons.Outlined.NotificationsNone, "requests request cancel ask for title")
        list += SettingEntry("Account & server", "You", "account", Icons.Outlined.Person, "account sign out log out delete account password connection remote anywhere personal device trusted pin")
        list += SettingEntry("Devices", "People & devices", "devices", Icons.Outlined.Devices, "devices phone tv laptop remove sign out pair add device connect a device code")
        list += SettingEntry("Add one of my profiles to this device", "People & devices", "addprofile", Icons.Outlined.Person, "profile hand off bring my profile add profile")
        list += SettingEntry("Servers", "People & devices", "servers", Icons.Outlined.Devices, "servers switch server add server remove join")
        list += SettingEntry("Manage the library", "Library", "managelib", Icons.Outlined.Devices, "library review unmatched match tidy upload shrink convert encode compress delete remove files")
        list += SettingEntry("Sign-in security", "You", "security", Icons.Outlined.Lock, "two factor 2fa authenticator totp recovery codes sign ins security password")
        list += SettingEntry("Show 3 choices before downloading", "Downloads", "", Icons.Outlined.Download, "get episode season download choices three 3 quick best match automatic torrent missing not downloaded")
        list += SettingEntry("Hidden from my library", "Watching", "hidden", Icons.Outlined.VisibilityOff, "hidden hide restore linked devices unhide")
        if (admin) {
            list += SettingEntry("People", "People & devices", "people", Icons.Outlined.Person, "people users invite roles admin member owner permissions pin")
            list += SettingEntry("All devices", "People & devices", "alldevices", Icons.Outlined.Devices, "limits device limits kids device allowed profiles")
            list += SettingEntry("Parental controls", "People & devices", "parental", Icons.Outlined.Lock, "parental controls age rating kids limits block allow titles pin children")
            list += SettingEntry("Combine libraries", "People & devices", "linked", Icons.Outlined.Devices, "combine libraries linked devices link pool libraries nas share exclude hide restore grant code")
            list += SettingEntry("Remote access", "People & devices", "remote", Icons.Outlined.Devices, "remote access works anywhere mobile data tailscale port forwarding relay p2p")
            list += SettingEntry("Prowlarr & VPN", "Downloads", "dlsetup", Icons.Outlined.Download, "prowlarr indexers torrent vpn protonvpn search api key")
            list += SettingEntry("Server status", "This server", "serverstatus", Icons.Outlined.Devices, "diagnostics status version release rust python core ffmpeg tmdb connected selfcheck")
            list += SettingEntry("Backups", "This server", "backups", Icons.Outlined.Download, "backup export import restore")
            list += SettingEntry("Activity", "Watching", "activity", Icons.Outlined.History, "activity history watched downloaded added requested log")
        }
    }
    return list
}

@Composable
internal fun SettingsSearch(query: String, onChange: (String) -> Unit) {
    OutlinedTextField(
        value = query, onValueChange = onChange, singleLine = true,
        placeholder = { Text("Search settings", color = Nimbus.Faint) },
        leadingIcon = { Icon(Icons.Filled.Search, null, tint = Nimbus.Dim) },
        trailingIcon = { if (query.isNotEmpty()) IconButton(onClick = { onChange("") }) { Icon(Icons.Filled.Close, "Clear search", tint = Nimbus.Dim) } },
        keyboardOptions = KeyboardOptions(imeAction = ImeAction.Search),
        shape = RoundedCornerShape(50),
        modifier = Modifier.tvField().padding(start = 16.dp, end = 16.dp, top = 18.dp).fillMaxWidth(),
    )
}
