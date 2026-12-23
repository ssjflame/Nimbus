// Settings -> Watching pages: audio language order, recommendation settings and hidden titles.

package app.nimbus.android.ui.main

import app.nimbus.android.ui.tv.tvField
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.composed
import androidx.compose.foundation.horizontalScroll
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import app.nimbus.android.data.*
import app.nimbus.android.ui.*
import app.nimbus.android.ui.theme.Nimbus
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put

/* Settings → Watching on Android: the web's Recommendations controls (recs.js), audio language order (lang.js),
   "Hidden from my library" (linked.js) and, for owners / admins, Activity (parental.js). Same endpoints, same names. */

/** Audio language choices, in the web's order and with its ISO 639-2 codes ("orig" = the title's own language). */
internal val AUDIO_CHOICES = listOf("orig" to "Original language", "jpn" to "Japanese", "eng" to "English", "kor" to "Korean", "spa" to "Spanish",
    "fra" to "French", "deu" to "German", "ita" to "Italian", "por" to "Portuguese", "zho" to "Chinese", "hin" to "Hindi")

/** Tap a language: add it to the end of the order, or take it out (never leaving the list empty), like the web. */
internal fun toggleAudioLang(order: List<String>, code: String): List<String> =
    if (code in order) (if (order.size > 1) order - code else order) else order + code

/** The synced `pref/<name>` the web and Mac also read (STATE.prefs). */
private fun syncPref(app: app.nimbus.android.NimbusApp, k: String): JsonElement? = app.sync?.get("pref/$k")
private fun setSyncPref(app: app.nimbus.android.NimbusApp, k: String, v: JsonElement) { app.sync?.set("pref/$k", v); app.syncNow() }

@Composable
internal fun AudioLanguagePage(onBack: () -> Unit) {
    val app = app()
    var tick by remember { mutableStateOf(0) }
    @Suppress("UNUSED_VARIABLE") val t = tick
    val order = syncPref(app, "audioLangOrder").arr().mapNotNull { it.str() }.ifEmpty { listOf("orig") }
    val anime = syncPref(app, "animeOriginal")?.let { (it as? JsonPrimitive)?.content != "false" } ?: true
    val autoSubs = syncPref(app, "autoSubsForForeignAudio")?.let { (it as? JsonPrimitive)?.content != "false" } ?: true
    val perShow = (syncPref(app, "perShowAudio") as? JsonObject)?.size ?: 0
    SubPage("Audio language", onBack) {
        Group("Preferred audio, in order") {
            Text("The first language a file has plays. Tap to add or remove; the number is its place in the order. Switch any time from the player.", Modifier.padding(16.dp), color = Nimbus.Faint, fontSize = 12.sp, lineHeight = 16.sp)
            AUDIO_CHOICES.forEachIndexed { i, (code, name) ->
                if (i > 0) Hairline()
                val at = order.indexOf(code)
                Row(Modifier.fillMaxWidth().clickable { setSyncPref(app, "audioLangOrder", JsonArray(toggleAudioLang(order, code).map { JsonPrimitive(it) })); tick++ }.padding(horizontal = 16.dp, vertical = 14.dp), verticalAlignment = Alignment.CenterVertically) {
                    Box(Modifier.size(26.dp).clip(RoundedCornerShape(50)).background(if (at >= 0) Nimbus.Blue else Nimbus.SurfaceHigh), contentAlignment = Alignment.Center) {
                        if (at >= 0) Text("${at + 1}", color = Color.White, fontSize = 13.sp, fontWeight = FontWeight.Bold)
                    }
                    Spacer(Modifier.width(14.dp))
                    Text(name, color = Nimbus.Text, fontSize = 15.sp)
                }
            }
        }
        Group {
            Toggle("Original audio for Japanese and Korean titles", "Includes anime and K-dramas, even if English is higher in your list", anime) { setSyncPref(app, "animeOriginal", JsonPrimitive(it)); tick++ }
            Hairline()
            Toggle("Subtitles for other languages", "Turn on subtitles in your language when the audio isn't in it", autoSubs) { setSyncPref(app, "autoSubsForForeignAudio", JsonPrimitive(it)); tick++ }
            if (perShow > 0) { Hairline(); Item(Icons.Filled.Refresh, "Forget per-show choices", "$perShow") { setSyncPref(app, "perShowAudio", JsonObject(emptyMap())); tick++ } }
        }
        Text("These follow your profile to every device.", Modifier.padding(20.dp), color = Nimbus.Faint, fontSize = 12.sp, lineHeight = 16.sp)
    }
}

/** Settings → Watching → Recommendations: the web's taste summary and controls (POST /api/recs/settings). */
@OptIn(ExperimentalLayoutApi::class)
@Composable
internal fun RecsSettingsPage(onBack: () -> Unit) {
    val app = app()
    val api = app.api
    val pid = app.session.current.profileId
    val scope = rememberCoroutineScope()
    var prof by remember { mutableStateOf<JsonObject?>(null) }
    var error by remember { mutableStateOf<String?>(null) }
    var reload by remember { mutableStateOf(0) }
    var resetAsk by remember { mutableStateOf(false) }
    LaunchedEffect(reload, api) { error = null; prof = try { api?.recsProfile(pid) } catch (e: Exception) { error = e.message ?: "Couldn't load your recommendations."; null } }
    val s = prof?.get("settings").obj() ?: JsonObject(emptyMap())
    fun send(patch: JsonObject) = scope.launch {
        try { val r = api?.recsSettings(pid, patch); prof = prof?.let { p -> JsonObject(p + ("settings" to (r?.get("settings") ?: JsonObject(s + patch)))) } }
        catch (e: Exception) { error = e.message ?: "Couldn't save" }
    }
    SubPage("Recommendations", onBack, ready = prof != null || error != null) {
        error?.let { Text(it, Modifier.padding(20.dp), color = Nimbus.Red, fontSize = 13.sp) }
        if (prof == null && error == null) { SkeletonList(); return@SubPage }
        val sig = prof?.get("signals").obj()
        if (sig != null) Text(
            "Built from ${sig["ratings"].int() ?: 0} ratings, ${sig["library"].int() ?: 0} library titles, ${sig["lists"].int() ?: 0} on your lists and ${sig["watched"].int() ?: 0} finished." + (if (prof?.get("building").bool()) " Updating…" else ""),
            Modifier.padding(horizontal = 20.dp, vertical = 12.dp), color = Nimbus.Dim, fontSize = 13.sp,
        )
        Group("Home rows") {
            val perTitle = s["ownRowsPerTitle"].let { if (it.str() == "all") "all" else (it.int() ?: 2).toString() }
            Choice("Allowed rows per movie/show", (1..10).map { "$it" to (if (it == 1) "1 row" else "$it rows") } + ("all" to "Unlimited"), perTitle,
                "How many Home rows each of your titles can appear in") { v -> send(buildJsonObject { if (v == "all") put("ownRowsPerTitle", "all") else put("ownRowsPerTitle", v.toInt()) }) }
            Hairline()
            val own = s["ownTitlesPerRow"].let { if (it == null || it.str() == "all") "all" else (it.int() ?: 0).toString() }
            Choice("Your titles per row", listOf("all" to "All of them", "0" to "None — only recommendations", "3" to "Up to 3", "5" to "Up to 5", "10" to "Up to 10", "20" to "Up to 20"), own,
                "In “Available + Recommended” mode") { v -> send(buildJsonObject { if (v == "all") put("ownTitlesPerRow", "all") else put("ownTitlesPerRow", v.toInt()) }) }
        }
        Group("Picks") {
            val wild = Math.round(((s["wildcardShare"].dbl() ?: 0.15) * 100)).toInt()
            Choice("Wild cards", listOf(0, 15, 30, 50).map { "$it" to "$it%" }, listOf(0, 15, 30, 50).minByOrNull { kotlin.math.abs(it - wild) }.toString(),
                "Acclaimed picks outside your usual taste") { v -> send(buildJsonObject { put("wildcardShare", v.toInt() / 100.0) }) }
            Hairline()
            val fresh = Math.round(((s["freshness"].dbl() ?: 0.3) * 100)).toInt()
            Choice("Freshness", listOf(0, 30, 60, 100).map { "$it" to "$it%" }, listOf(0, 30, 60, 100).minByOrNull { kotlin.math.abs(it - fresh) }.toString(),
                "How much newer titles are favoured") { v -> send(buildJsonObject { put("freshness", v.toInt() / 100.0) }) }
            Hairline()
            Choice("Maturity limit", listOf("" to "Any", "U" to "U", "PG" to "PG", "12" to "12", "12A" to "12A", "15" to "15", "18" to "18"), s.s("maturityMax") ?: "",
                "For recommended titles") { v -> send(buildJsonObject { if (v.isEmpty()) put("maturityMax", kotlinx.serialization.json.JsonNull) else put("maturityMax", v) }) }
            Hairline()
            Toggle("Include anime", null, s["includeAnime"]?.let { (it as? JsonPrimitive)?.content != "false" } ?: true) { on -> send(buildJsonObject { put("includeAnime", on) }) }
        }
        Group("Never recommend") {
            val ex = s["excludeGenres"].arr().mapNotNull { it.str() }
            FlowRow(Modifier.padding(14.dp), horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                RECS_GENRES.forEach { g ->
                    val on = g in ex
                    Text(g, color = if (on) Color(0xFF0F1218) else Nimbus.Text, fontSize = 13.sp, fontWeight = FontWeight.SemiBold,
                        modifier = Modifier.clip(RoundedCornerShape(50)).background(if (on) Color.White else Nimbus.SurfaceHigh)
                            .clickable { val next = if (on) ex - g else ex + g; send(buildJsonObject { put("excludeGenres", JsonArray(next.map { JsonPrimitive(it) })) }) }
                            .padding(horizontal = 12.dp, vertical = 7.dp))
                }
            }
        }
        Group {
            Item(Icons.Filled.Refresh, "Reset taste profile", "Clears “not interested”, controls and cached picks. Your ratings stay.", danger = true) { resetAsk = true }
        }
        if (resetAsk) AlertDialog(
            onDismissRequest = { resetAsk = false }, containerColor = Nimbus.SurfaceHigh,
            title = { Text("Reset your taste profile?") },
            text = { Text("“Not interested” picks, these controls and cached recommendations are cleared. Your ratings stay.") },
            confirmButton = { TextButton(onClick = { resetAsk = false; scope.launch { try { api?.recsSettings(pid, buildJsonObject { put("reset", true) }) } catch (e: Exception) { error = e.message }; reload++ } }) { Text("Reset", color = Nimbus.Red) } },
            dismissButton = { TextButton(onClick = { resetAsk = false }) { Text("Cancel") } },
        )
    }
}

internal val RECS_GENRES = listOf("Action", "Adventure", "Animation", "Comedy", "Crime", "Documentary", "Drama", "Family", "Fantasy",
    "History", "Horror", "Music", "Mystery", "Romance", "Science Fiction", "Thriller", "War", "Western", "Reality", "Talk")

/** Settings → Watching → Hidden from my library: linked titles you've hidden, with Restore (linked.js mountAccount). */
@Composable
internal fun HiddenTitlesPage(onBack: () -> Unit) {
    val app = app()
    val api = app.api
    val scope = rememberCoroutineScope()
    var items by remember { mutableStateOf<List<JsonObject>?>(null) }
    var error by remember { mutableStateOf<String?>(null) }
    var reload by remember { mutableStateOf(0) }
    LaunchedEffect(reload, api) { error = null; items = try { api?.hiddenLinked() ?: emptyList() } catch (e: Exception) { error = e.message ?: "Couldn't load them."; emptyList() } }
    fun restore(e: JsonObject?) = scope.launch {
        try { api?.unhideLinked(e); app.libraryVersion.value++ }      // Home and the library load again with it back
        catch (x: Exception) { error = x.message ?: "Couldn't restore that." }
        reload++
    }
    SubPage("Hidden from my library", onBack, ready = items != null) {
        Text("Titles from linked devices you've hidden. Nothing was deleted, and the other device isn't told.", Modifier.padding(20.dp), color = Nimbus.Faint, fontSize = 12.sp, lineHeight = 16.sp)
        error?.let { Text(it, Modifier.padding(horizontal = 20.dp), color = Nimbus.Red, fontSize = 13.sp) }
        val list = items
        when {
            list == null -> SkeletonList()
            list.isEmpty() -> Text("Nothing hidden.", Modifier.padding(20.dp), color = Nimbus.Dim)
            else -> {
                Group {
                    list.forEachIndexed { i, e ->
                        if (i > 0) Hairline()
                        Row(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 10.dp), verticalAlignment = Alignment.CenterVertically) {
                            Column(Modifier.weight(1f)) {
                                Text(e.s("title") ?: e.s("id") ?: "Title", color = Nimbus.Text, fontSize = 15.sp, maxLines = 2, overflow = TextOverflow.Ellipsis)
                                e.s("device")?.let { Text(it, color = Nimbus.Faint, fontSize = 12.sp, lineHeight = 16.sp) }
                            }
                            TextButton(onClick = { restore(e) }) { Text("Restore", color = Nimbus.Sky) }
                        }
                    }
                }
                if (list.size > 1) Group { Item(Icons.Filled.Refresh, "Restore everything") { restore(null) } }
            }
        }
    }
}

/** An activity event's time: the server sends ms (or seconds) since 1970. */
internal fun activityMillis(e: JsonObject): Long? = e["t"].long()?.let { if (it < 100_000_000_000L) it * 1000 else it }
    ?: e.s("t")?.let { runCatching { java.time.Instant.parse(it).toEpochMilli() }.getOrNull() }

internal fun activityDay(ms: Long, now: Long = System.currentTimeMillis()): String {
    val z = java.time.ZoneId.systemDefault()
    val d = java.time.Instant.ofEpochMilli(ms).atZone(z).toLocalDate()
    val today = java.time.Instant.ofEpochMilli(now).atZone(z).toLocalDate()
    return when (d) {
        today -> "Today"
        today.minusDays(1) -> "Yesterday"
        else -> d.format(java.time.format.DateTimeFormatter.ofPattern("EEEE d MMMM", java.util.Locale.UK))
    }
}

private val KINDS = listOf("" to "All", "watch" to "Watched", "download" to "Downloaded", "add" to "Added", "request" to "Requested")

/** Settings → Watching → Activity (owner / admins): what people watched, downloaded, added and asked for (parental.js). */
@Composable
internal fun ActivityPage(onBack: () -> Unit) {
    val api = app().api
    val scope = rememberCoroutineScope()
    var kind by remember { mutableStateOf("") }
    var user by remember { mutableStateOf("") }
    var users by remember { mutableStateOf<List<Pair<String, String>>>(emptyList()) }
    var names by remember { mutableStateOf<Map<String, String>>(emptyMap()) }
    val events = remember { mutableStateListOf<JsonObject>() }
    var loading by remember { mutableStateOf(false) }
    var more by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf<String?>(null) }
    suspend fun load(older: Boolean) {
        if (api == null) return
        loading = true; error = null
        val q = buildList {
            add("limit=100")
            if (kind.isNotEmpty()) add("kind=" + enc(kind))
            if (user.isNotEmpty()) add("user=" + enc(user))
            if (older) events.lastOrNull()?.get("t")?.str()?.let { add("before=" + enc(it)) }
        }.joinToString("&")
        try {
            val j = api.activity(q)
            if (users.isEmpty()) users = j["users"].arr().mapNotNull { u -> u.obj()?.let { (it.s("id") ?: return@let null) to (it.s("name") ?: "") } }
            names = names + (j["profileNames"].obj()?.mapValues { it.value.str() ?: "" } ?: emptyMap())
            val got = j["events"].arr().mapNotNull { it.obj() }
            if (!older) events.clear()
            events.addAll(got)
            more = got.size >= 100
        } catch (e: ApiException) { error = if (e.code == 403) "Only the owner and admins can see activity." else e.message }
        catch (e: Exception) { error = e.message ?: "Couldn't load activity." }
        finally { loading = false }
    }
    LaunchedEffect(kind, user, api) { load(false) }
    SubPage("Activity", onBack, scroll = false, ready = !loading || events.isNotEmpty()) {
        Row(Modifier.fillMaxWidth().horizontalScrollRow().padding(horizontal = 16.dp, vertical = 6.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            KINDS.forEach { (k, n) -> SmallPick(n, kind == k) { kind = k } }
        }
        if (users.size > 1) Row(Modifier.fillMaxWidth().horizontalScrollRow().padding(horizontal = 16.dp, vertical = 4.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            SmallPick("Everyone", user.isEmpty()) { user = "" }
            users.forEach { (id, n) -> SmallPick(n.ifBlank { "Someone" }, user == id) { user = id } }
        }
        error?.let { Text(it, Modifier.padding(20.dp), color = Nimbus.Red, fontSize = 13.sp) }
        if (events.isEmpty() && loading) { SkeletonList(); return@SubPage }
        if (events.isEmpty() && error == null) { Text("Nothing here yet.", Modifier.padding(20.dp), color = Nimbus.Dim); return@SubPage }
        LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(start = 16.dp, end = 16.dp, bottom = 28.dp + LocalBarInset.current)) {
            var lastDay = ""
            events.forEachIndexed { i, e ->
                val ms = activityMillis(e)
                val day = ms?.let { activityDay(it) } ?: ""
                if (day != lastDay) { lastDay = day; item(key = "d:$i:$day") { Text(day, Modifier.padding(top = 16.dp, bottom = 6.dp), color = Nimbus.Faint, fontSize = 12.sp, fontWeight = FontWeight.Bold) } }
                item(key = "e:$i") {
                    val k = KINDS.firstOrNull { it.first == e.s("kind") }?.second ?: (e.s("kind") ?: "")
                    Row(Modifier.fillMaxWidth().padding(vertical = 8.dp), verticalAlignment = Alignment.CenterVertically) {
                        Column(Modifier.weight(1f)) {
                            Text((e.s("title") ?: e.s("id") ?: "Something") + (e.s("detail")?.let { "  ·  $it" } ?: ""), color = Nimbus.Text, fontSize = 14.sp, maxLines = 2, overflow = TextOverflow.Ellipsis)
                            Text(listOfNotNull(k, e.s("userName")?.let { "by $it" }, e.s("profile")?.let { names[it] }).joinToString(" · "), color = Nimbus.Faint, fontSize = 12.sp, lineHeight = 16.sp)
                        }
                        ms?.let { Text(java.time.Instant.ofEpochMilli(it).atZone(java.time.ZoneId.systemDefault()).format(java.time.format.DateTimeFormatter.ofPattern("HH:mm")), color = Nimbus.Faint, fontSize = 12.sp, lineHeight = 16.sp) }
                    }
                }
            }
            if (more) item(key = "older") {
                Box(Modifier.fillMaxWidth().padding(vertical = 14.dp), contentAlignment = Alignment.Center) {
                    if (loading) CircularProgressIndicator(Modifier.size(22.dp), color = Nimbus.Dim, strokeWidth = 2.5.dp)
                    else Text("Show older", color = Nimbus.Text, fontSize = 13.sp, fontWeight = FontWeight.SemiBold,
                        modifier = Modifier.clip(RoundedCornerShape(50)).background(Nimbus.SurfaceHigh).clickable { scope.launch { load(true) } }.padding(horizontal = 16.dp, vertical = 8.dp))
                }
            }
        }
    }
}

@Composable
private fun SmallPick(text: String, on: Boolean, onClick: () -> Unit) {
    Text(text, color = if (on) Color(0xFF0F1218) else Nimbus.Text, fontSize = 13.sp, fontWeight = FontWeight.SemiBold, maxLines = 1,
        modifier = Modifier.clip(RoundedCornerShape(50)).background(if (on) Color.White else Nimbus.SurfaceHigh).clickable(onClick = onClick).padding(horizontal = 12.dp, vertical = 7.dp))
}

private fun Modifier.horizontalScrollRow(): Modifier = composed { this.horizontalScroll(androidx.compose.foundation.rememberScrollState()) }

/** Settings → Watching → Comments: Disqus under films, shows and episodes (comments.rs; the web's comments.js).
    Everyone: this profile (synced) and this device. Owners / admins: the Disqus site, on / off, limited profiles. */
@Composable
internal fun CommentsSettingsPage(onBack: () -> Unit) {
    val app = app()
    val api = app.api
    val scope = rememberCoroutineScope()
    val pid = app.session.current.profileId
    var cfg by remember { mutableStateOf<CommentsConfig?>(null) }
    var msg by remember { mutableStateOf<String?>(null) }
    var tick by remember { mutableStateOf(0) }
    @Suppress("UNUSED_VARIABLE") val t = tick
    LaunchedEffect(api, pid) {
        cfg = if (api == null || app.session.current.standalone) CommentsConfig.UNSUPPORTED
        else try { api.commentsConfig(pid) } catch (e: Exception) { msg = e.message; CommentsConfig.UNSUPPORTED.copy(unsupported = false, reason = "error") }
    }
    fun save(shortname: String? = null, enabled: Boolean? = null, hide: Boolean? = null) = scope.launch {
        msg = try { cfg = api?.setComments(shortname, enabled, hide); "Saved" } catch (e: Exception) { e.message ?: "Couldn't save that." }
    }
    val c = cfg
    SubPage("Comments", onBack, ready = c != null) {
        Text("Talk about films, shows and single episodes with everyone using the same Disqus site. Comments load only when you open them; " +
            "that contacts Disqus, a third-party service that may use cookies and tracking.", Modifier.padding(20.dp), color = Nimbus.Faint, fontSize = 12.sp, lineHeight = 16.sp)
        if (c == null) return@SubPage
        if (c.unsupported) {
            Text(if (app.session.current.standalone) "Comments need a computer running Nimbus as the server." else "This needs the Rust core. Switch in This server → Server core on the computer running Nimbus.",
                Modifier.padding(horizontal = 20.dp), color = Nimbus.Dim, fontSize = 14.sp, lineHeight = 20.sp)
            return@SubPage
        }
        if (c.canChange) {
            var short by remember(c.shortname) { mutableStateOf(c.shortname ?: "") }
            Group("This server") {
                Column(Modifier.padding(16.dp)) {
                    Text("Disqus shortname", color = Nimbus.Text, fontSize = 15.sp)
                    Text("From your Disqus site's settings, like my-nimbus. Empty turns comments off.", color = Nimbus.Faint, fontSize = 12.sp, lineHeight = 16.sp)
                    Spacer(Modifier.height(8.dp))
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        OutlinedTextField(short, { short = it.trim().lowercase().take(80) }, Modifier.tvField().weight(1f), singleLine = true, placeholder = { Text("my-nimbus") })
                        Spacer(Modifier.width(8.dp))
                        TextButton(onClick = { save(shortname = short) }, enabled = short != (c.shortname ?: "")) { Text("Save") }
                    }
                }
                Hairline()
                Toggle("Comments", "Show a Comments section on films, shows and episodes", c.enabled) { save(enabled = it) }
                Hairline()
                Toggle("Hide for limited profiles", "Profiles with parental limits never load Disqus", c.hideRestricted) { save(hide = it) }
            }
        }
        Group("You") {
            val profOff = app.sync?.get(Comments.PROFILE_PREF).bool() == true
            Toggle("Show comments on this profile", "Your choice, on every device", !profOff) { setSyncPref(app, "commentsOff", JsonPrimitive(!it)); tick++ }
            Hairline()
            val devOff = app.session.current.pref(Comments.DEVICE_PREF, "0") == "1"
            Toggle("Show comments on this device", "Only here", !devOff) { app.session.setPref(Comments.DEVICE_PREF, if (it) "0" else "1"); tick++ }
        }
        msg?.let { Text(it, Modifier.padding(horizontal = 20.dp), color = Nimbus.Faint, fontSize = 12.sp) }
    }
}
