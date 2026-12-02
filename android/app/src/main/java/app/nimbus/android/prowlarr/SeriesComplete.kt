package app.nimbus.android.prowlarr

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.systemBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.filled.Check
import androidx.compose.material.icons.filled.KeyboardArrowDown
import androidx.compose.material.icons.filled.Search
import androidx.compose.material.icons.outlined.FileDownload
import androidx.compose.material.icons.outlined.Info
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Checkbox
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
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
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import app.nimbus.android.NimbusApp
import app.nimbus.android.data.ApiException
import app.nimbus.android.data.NimbusApi
import app.nimbus.android.data.Title
import app.nimbus.android.data.arr
import app.nimbus.android.data.bool
import app.nimbus.android.data.int
import app.nimbus.android.data.long
import app.nimbus.android.data.obj
import app.nimbus.android.data.s
import app.nimbus.android.data.str
import app.nimbus.android.ui.theme.Nimbus
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put

/*
 * "Complete this series" (server: server-rs/src/sercomp.rs, Rust core only): every missing episode of a show, found on
 * Prowlarr with the person's filters, planned into the fewest downloads, added to qBittorrent with one button. Same flow as
 * the web (server/static/sercomp.js): filters → search (runs on the server, survives closing) → plan → fix what can't
 * be matched → "Add all".
 */

/** The filter object of the shared Prowlarr model (API_NOTES.md): key → value ("" or missing = Any). */
data class SeriesFilter(val values: Map<String, String> = emptyMap()) {
    operator fun get(k: String): String? = values[k]?.takeIf { it.isNotEmpty() }
    fun with(k: String, v: String?): SeriesFilter = SeriesFilter(if (v.isNullOrEmpty()) values - k else values + (k to v))
    val moreCount: Int get() = listOf("codec", "channels", "language", "minSeeders", "maxSize", "include", "exclude").count { get(it) != null }
    fun json(): JsonObject = buildJsonObject {
        values.forEach { (k, v) ->
            if (v.isEmpty()) return@forEach
            if (k in setOf("minSeeders", "maxSize", "minSize")) v.toDoubleOrNull()?.let { put(k, it) } else put(k, v)
        }
    }
    companion object {
        fun from(o: JsonObject?): SeriesFilter = SeriesFilter(o?.entries?.mapNotNull { (k, v) -> (v as? JsonPrimitive)?.content?.takeIf { it.isNotEmpty() }?.let { k to it } }?.toMap() ?: emptyMap())
    }
}

class SeriesUi(val title: Title) {
    var labels by mutableStateOf<Map<String, List<String>>>(emptyMap())
    var packs by mutableStateOf<List<String>>(emptyList())
    var filter by mutableStateOf(SeriesFilter())
    var specials by mutableStateOf(false)
    var state by mutableStateOf<JsonObject?>(null)
    var loading by mutableStateOf(true)
    var needsRust by mutableStateOf(false)
    var complete by mutableStateOf(false)
    var error by mutableStateOf<String?>(null)
    var more by mutableStateOf(false)
    var fix by mutableStateOf(false)
    var confirm by mutableStateOf(false)
    var vpnAsk by mutableStateOf(false)
    var askedFor by mutableStateOf("")
    var toast by mutableStateOf<String?>(null)
    val phase: String get() = state?.s("phase") ?: ""
    val job: String? get() = state?.s("job")
}

private fun showRef(t: Title): String = "id=${app.nimbus.android.data.enc(t.id)}" + (t.tmdbId?.let { "&tmdb=$it" } ?: "")
private class NeedsRust : Exception("rust")

/** The Python fallback has no /api/sercomp: its 404 (or a server that says it runs Python) means "needs the Rust core". */
private suspend fun <T> rust(block: suspend () -> T): T = try { block() } catch (e: ApiException) {
    if ((e.code == 404 || e.code == 501) && !(e.message ?: "").contains("plan", ignoreCase = true)) throw NeedsRust() else throw e
}

suspend fun NimbusApi.seriesOptions(): JsonObject = rust { get("/api/sercomp/options") }
suspend fun NimbusApi.seriesJob(t: Title): JsonObject = rust { get("/api/sercomp/job?${showRef(t)}") }
suspend fun NimbusApi.seriesJobById(id: String): JsonObject = rust { get("/api/sercomp/job?job=$id") }
suspend fun NimbusApi.seriesStart(t: Title, f: SeriesFilter, specials: Boolean): JsonObject = rust {
    post("/api/sercomp/start", buildJsonObject { put("id", t.id); t.tmdbId?.let { put("tmdb", it) }; put("filter", f.json()); put("specials", specials) })
}
suspend fun NimbusApi.seriesPlan(job: String, body: JsonObject.() -> JsonObject): JsonObject = rust { post("/api/sercomp/plan", buildJsonObject { put("job", job) }.body()) }
suspend fun NimbusApi.seriesAction(path: String, job: String, anyway: Boolean = false): JsonObject = rust {
    post("/api/sercomp/$path", buildJsonObject { put("job", job); if (anyway) put("anyway", true) })
}

private fun JsonObject.plus(k: String, v: JsonElement): JsonObject = JsonObject(this + (k to v))
private fun epCode(s: Int, e: Int) = "S%02dE%02d".format(s, e)
private fun plural(n: Int, one: String, many: String = one + "s") = "$n ${if (n == 1) one else many}"

@Composable
private fun Chip(label: String, value: String?, options: List<String>, anyLabel: String = "Any", texts: Map<String, String> = emptyMap(), onPick: (String?) -> Unit) {
    var open by remember { mutableStateOf(false) }
    Box {
        Row(
            Modifier.clip(RoundedCornerShape(50)).background(if (value != null) Nimbus.Sky.copy(alpha = 0.16f) else Color.Transparent)
                .border(1.dp, if (value != null) Nimbus.Sky else Nimbus.Line, RoundedCornerShape(50)).clickable { open = true }
                .padding(start = 13.dp, end = 8.dp, top = 8.dp, bottom = 8.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Text(label, color = Nimbus.Faint, fontSize = 13.sp)
            Spacer(Modifier.width(6.dp))
            Text(value?.let { texts[it] ?: it } ?: anyLabel, color = Nimbus.Text, fontSize = 13.sp, fontWeight = FontWeight.SemiBold, maxLines = 1)
            Icon(Icons.Filled.KeyboardArrowDown, null, tint = Nimbus.Dim, modifier = Modifier.size(18.dp))
        }
        DropdownMenu(expanded = open, onDismissRequest = { open = false }) {
            DropdownMenuItem(text = { Text(anyLabel) }, onClick = { open = false; onPick(null) })
            options.forEach { o -> DropdownMenuItem(text = { Text(texts[o] ?: o) }, onClick = { open = false; onPick(o) }) }
        }
    }
}

private val PackText = mapOf("Complete series" to "Complete series only", "Season pack" to "Season packs only", "Single episodes" to "Single episodes only")

/** Full-screen "Complete this series" for one show. */
@OptIn(ExperimentalLayoutApi::class)
@Composable
fun SeriesCompleteScreen(t: Title, onDismiss: () -> Unit) {
    val ctx = LocalContext.current
    val app = ctx.applicationContext as NimbusApp
    val scope = rememberCoroutineScope()
    val ui = remember(t.id) { SeriesUi(t) }
    fun failText(e: Exception) = e.message ?: "Something went wrong. Try again."
    fun handle(e: Exception) { if (e is NeedsRust) ui.needsRust = true else ui.toast = failText(e) }
    fun replan(body: JsonObject.() -> JsonObject) {
        val api = app.api ?: return; val job = ui.job ?: return
        scope.launch { try { ui.state = api.seriesPlan(job, body) } catch (e: Exception) { handle(e) } }
    }
    fun start() {
        val api = app.api ?: return
        ui.loading = true; ui.error = null
        scope.launch {
            try {
                val st = api.seriesStart(t, ui.filter, ui.specials)
                if (st["complete"].bool()) ui.complete = true else ui.state = st
            } catch (e: NeedsRust) { ui.needsRust = true } catch (e: Exception) { ui.error = failText(e) }
            ui.loading = false
        }
    }
    fun send(anyway: Boolean) {
        val api = app.api ?: return; val job = ui.job ?: return
        scope.launch {
            try { ui.state = api.seriesAction("send", job, anyway) }
            catch (e: ApiException) { if (e.code == 409 && (e.message ?: "").contains("VPN")) ui.vpnAsk = true else ui.toast = failText(e) }
            catch (e: Exception) { handle(e) }
        }
    }

    LaunchedEffect(t.id) {
        val api = app.api ?: return@LaunchedEffect
        try {
            val o = api.seriesOptions()
            ui.labels = o["labels"].obj()?.mapValues { (_, v) -> v.arr().mapNotNull { it.str() } } ?: emptyMap()
            ui.packs = o["packs"].arr().mapNotNull { it.str() }
            val st = api.seriesJob(t)
            if (st.s("job") != null) { ui.state = st; ui.filter = SeriesFilter.from(st["filter"].obj()); ui.specials = st["specials"].bool() }
        } catch (e: NeedsRust) { ui.needsRust = true } catch (e: Exception) { ui.error = failText(e) }
        ui.loading = false
    }
    // poll while the server is searching or sending (it keeps going if this screen closes)
    LaunchedEffect(ui.job, ui.phase) {
        val api = app.api ?: return@LaunchedEffect
        val job = ui.job ?: return@LaunchedEffect
        while (ui.phase == "searching" || ui.phase == "sending") {
            delay(1200)
            try { ui.state = api.seriesJobById(job) } catch (e: Exception) { delay(2000) }
        }
    }

    Dialog(onDismissRequest = onDismiss, properties = DialogProperties(usePlatformDefaultWidth = false)) {
        Box(Modifier.fillMaxSize().background(Nimbus.Bg).systemBarsPadding()) {
            Column(Modifier.fillMaxSize()) {
                Row(Modifier.fillMaxWidth().padding(start = 8.dp, end = 20.dp, top = 8.dp, bottom = 6.dp), verticalAlignment = Alignment.CenterVertically) {
                    IconButton(onClick = onDismiss) { Icon(Icons.AutoMirrored.Filled.ArrowBack, "Back", tint = Nimbus.Text) }
                    Column(Modifier.weight(1f)) {
                        Text("Complete this series", style = MaterialTheme.typography.titleLarge, color = Nimbus.Text, maxLines = 1)
                        Text(listOfNotNull(t.title, t.year?.toString()).joinToString("  ·  "), color = Nimbus.Dim, fontSize = 13.sp, maxLines = 1, overflow = TextOverflow.Ellipsis)
                    }
                }
                if (!ui.needsRust && ui.labels.isNotEmpty()) Filters(ui) { f -> ui.filter = f; if (ui.state != null) replan { plus("filter", f.json()).plus("overrides", JsonArray(emptyList())) } }
                Box(Modifier.weight(1f)) {
                    when {
                        ui.needsRust -> Message("This needs the Rust core", "Completing a whole series runs on Nimbus's Rust server. Switch it on in Settings → This server → Server core on the computer running Nimbus.")
                        ui.loading -> Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) { androidx.compose.material3.CircularProgressIndicator(color = Nimbus.Sky) }
                        ui.complete -> Message("You have every aired episode", "Nothing to complete. New episodes show up on the show's page when they air.")
                        ui.error != null && ui.state == null -> Message("Couldn't start", ui.error ?: "")
                        ui.state == null -> Intro { start() }
                        ui.phase == "searching" -> Progress(ui, "Stop searching") { scope.launch { try { app.api?.seriesAction("cancel", ui.job ?: return@launch) } catch (_: Exception) {} } }
                        ui.phase == "sending" -> Progress(ui, "Stop") { scope.launch { try { app.api?.seriesAction("cancel", ui.job ?: return@launch) } catch (_: Exception) {} } }
                        else -> PlanView(ui, onFix = { ui.fix = true }, onSearchMore = {
                            val api = app.api; val job = ui.job
                            if (api != null && job != null) scope.launch { try { ui.state = api.seriesAction("search", job) } catch (e: Exception) { handle(e) } }
                        })
                    }
                }
                ui.state?.let { st ->
                    if (ui.phase == "ready" || ui.phase == "done") Footer(ui, st, onSend = { ui.confirm = true }, onAgain = { start() }, onDone = onDismiss)
                }
            }
            if (ui.more) MoreFilters(ui) { f, sp ->
                ui.more = false
                val specialsChanged = sp != ui.specials
                ui.filter = f; ui.specials = sp
                if (ui.state != null) { if (specialsChanged) start() else replan { plus("filter", f.json()).plus("overrides", JsonArray(emptyList())) } }
            }
            // the popup, once per plan, when episodes can't be matched
            ui.state?.let { st ->
                val plan = st["plan"].obj()
                val unmatched = plan?.get("counts")?.obj()?.get("unmatched").int() ?: 0
                val key = "${ui.job}|$unmatched|${st["filter"]}|${st["overrides"].arr().size}"
                LaunchedEffect(key, ui.phase) { if (ui.phase == "ready" && unmatched > 0 && ui.askedFor != key) { ui.askedFor = key; ui.fix = true } }
                if (ui.fix && plan != null) FixDialog(plan,
                    onSuggestion = { sug ->
                        ui.fix = false
                        val overrides = buildJsonArray { st["overrides"].arr().forEach { add(it) }; add(buildJsonObject { put("eps", sug["episodes"] ?: JsonArray(emptyList())); put("filter", sug["filter"] ?: JsonObject(emptyMap())) }) }
                        replan { plus("overrides", overrides) }
                    },
                    onSkip = {
                        ui.fix = false
                        val skip = buildJsonArray {
                            st["skip"].arr().forEach { add(it) }
                            plan["unmatched"].arr().forEach { u -> val o = u.obj() ?: return@forEach; add(buildJsonArray { add(JsonPrimitive(o["season"].int() ?: 0)); add(JsonPrimitive(o["episode"].int() ?: 0)) }) }
                        }
                        replan { plus("skip", skip) }
                    },
                    onSearch = { ui.fix = false; val api = app.api; val job = ui.job; if (api != null && job != null) scope.launch { try { ui.state = api.seriesAction("search", job) } catch (e: Exception) { handle(e) } } },
                    onDismiss = { ui.fix = false })
                if (ui.confirm && plan != null) {
                    val n = plan["torrents"].int() ?: 0
                    val qbt = st["qbt"].obj()?.get("ready").bool()
                    AlertDialog(onDismissRequest = { ui.confirm = false }, containerColor = Nimbus.SurfaceHigh,
                        title = { Text("Add ${plural(n, "download")}?") },
                        text = {
                            val free = st["freeSpace"].long()
                            val size = plan["totalSize"].long()
                            Text("${sizeText(size)} for ${plural(plan["counts"].obj()?.get("planned").int() ?: 0, "episode")} of ${t.title}" +
                                (if (qbt) ", straight into qBittorrent." else ". Each one opens in the torrent app on the computer running Nimbus.") +
                                (if (free != null && size != null && size > free) " That's more than the ${sizeText(free)} free." else ""))
                        },
                        confirmButton = { TextButton(onClick = { ui.confirm = false; send(false) }) { Text("Add them all") } },
                        dismissButton = { TextButton(onClick = { ui.confirm = false }) { Text("Cancel") } })
                }
            }
            if (ui.vpnAsk) AlertDialog(onDismissRequest = { ui.vpnAsk = false }, containerColor = Nimbus.SurfaceHigh,
                title = { Text("The server's VPN isn't connected") },
                text = { Text("Nimbus can switch it on first, or add the downloads anyway this once.") },
                confirmButton = { TextButton(onClick = { ui.vpnAsk = false; scope.launch { val ok = app.api?.vpnConnect() == true; if (ok) send(false) else ui.toast = "The VPN didn't connect." } }) { Text("Connect & add") } },
                dismissButton = { TextButton(onClick = { ui.vpnAsk = false; send(true) }) { Text("Add anyway") } })
            ui.toast?.let { msg ->
                LaunchedEffect(msg) { delay(3200); if (ui.toast == msg) ui.toast = null }
                Text(msg, Modifier.align(Alignment.BottomCenter).navigationBarsPadding().padding(start = 24.dp, end = 24.dp, bottom = 96.dp).clip(RoundedCornerShape(12.dp)).background(Nimbus.SurfaceHigh).padding(horizontal = 16.dp, vertical = 12.dp), color = Nimbus.Text, fontSize = 14.sp)
            }
        }
    }
}

@Composable
private fun Filters(ui: SeriesUi, onChange: (SeriesFilter) -> Unit) {
    val f = ui.filter
    Row(Modifier.horizontalScroll(rememberScrollState()).padding(horizontal = 20.dp, vertical = 6.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        listOf("resolution" to "Resolution", "source" to "Source", "range" to "HDR", "audio" to "Audio").forEach { (k, label) ->
            Chip(label, f[k], ui.labels[k] ?: emptyList()) { onChange(f.with(k, it)) }
        }
        Chip("Downloads", f["pack"], ui.packs, anyLabel = "Best mix", texts = PackText) { onChange(f.with("pack", it)) }
        val n = f.moreCount + (if (ui.specials) 1 else 0)
        Text(if (n > 0) "More filters · $n" else "More filters", Modifier.clip(RoundedCornerShape(50)).border(1.dp, if (n > 0) Nimbus.Sky else Nimbus.Line, RoundedCornerShape(50)).clickable { ui.more = true }.padding(horizontal = 13.dp, vertical = 8.dp), color = Nimbus.Text, fontSize = 13.sp)
        if (f.values.isNotEmpty()) Text("Reset", Modifier.clip(RoundedCornerShape(50)).clickable { onChange(SeriesFilter()) }.padding(horizontal = 10.dp, vertical = 8.dp), color = Nimbus.Sky, fontSize = 13.sp)
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun MoreFilters(ui: SeriesUi, onDone: (SeriesFilter, Boolean) -> Unit) {
    var f by remember { mutableStateOf(ui.filter) }
    var specials by remember { mutableStateOf(ui.specials) }
    AlertDialog(onDismissRequest = { onDone(ui.filter, ui.specials) }, containerColor = Nimbus.SurfaceHigh,
        title = { Text("More filters") },
        text = {
            Column(Modifier.verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    listOf("codec" to "Codec", "channels" to "Channels", "language" to "Language").forEach { (k, label) -> Chip(label, f[k], ui.labels[k] ?: emptyList()) { f = f.with(k, it) } }
                }
                OutlinedTextField(f["minSeeders"] ?: "", { f = f.with("minSeeders", it.filter(Char::isDigit)) }, label = { Text("At least this many seeders") }, singleLine = true, keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number), modifier = Modifier.fillMaxWidth())
                OutlinedTextField(f["maxSize"] ?: "", { f = f.with("maxSize", it.filter { c -> c.isDigit() || c == '.' }) }, label = { Text("Largest size per episode (GB)") }, singleLine = true, keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Decimal), modifier = Modifier.fillMaxWidth())
                OutlinedTextField(f["include"] ?: "", { f = f.with("include", it) }, label = { Text("Name must include") }, singleLine = true, modifier = Modifier.fillMaxWidth())
                OutlinedTextField(f["exclude"] ?: "", { f = f.with("exclude", it) }, label = { Text("Leave out names with") }, singleLine = true, modifier = Modifier.fillMaxWidth())
                Row(Modifier.fillMaxWidth().clip(RoundedCornerShape(8.dp)).clickable { specials = !specials }, verticalAlignment = Alignment.CenterVertically) {
                    Checkbox(specials, { specials = it })
                    Text("Include specials (season 0)", color = Nimbus.Text, fontSize = 14.sp)
                }
            }
        },
        confirmButton = { TextButton(onClick = { onDone(f, specials) }) { Text("Done") } },
        dismissButton = { TextButton(onClick = { onDone(ui.filter, ui.specials) }) { Text("Cancel") } })
}

@Composable
private fun Message(title: String, body: String) {
    Row(Modifier.fillMaxWidth().padding(20.dp).clip(RoundedCornerShape(14.dp)).background(Nimbus.Surface).padding(18.dp)) {
        Icon(Icons.Outlined.Info, null, tint = Nimbus.Sky, modifier = Modifier.size(22.dp))
        Spacer(Modifier.width(12.dp))
        Column { Text(title, color = Nimbus.Text, fontWeight = FontWeight.Bold, fontSize = 15.sp); Spacer(Modifier.height(4.dp)); Text(body, color = Nimbus.Dim, fontSize = 14.sp, lineHeight = 20.sp) }
    }
}

@Composable
private fun Intro(onStart: () -> Unit) {
    Column(Modifier.fillMaxWidth().padding(20.dp), verticalArrangement = Arrangement.spacedBy(16.dp)) {
        Text("Nimbus looks for every episode you're missing with the filters above: a complete-series pack when that's best, season packs for whole seasons, then single episodes for the gaps. You'll see the plan before anything is downloaded.",
            color = Nimbus.Dim, fontSize = 14.sp, lineHeight = 21.sp)
        AccentButton("Find every missing episode", Icons.Filled.Search, onClick = onStart)
    }
}

@Composable
private fun Progress(ui: SeriesUi, stop: String, onStop: () -> Unit) {
    val st = ui.state ?: return
    val p = st["progress"].obj()
    val send = st["send"].obj()
    val sending = ui.phase == "sending"
    val done = if (sending) (send?.get("at").int() ?: send?.get("sent").int() ?: 0) else (p?.get("done").int() ?: 0)
    val total = if (sending) (send?.get("total").int() ?: 0) else (p?.get("total").int() ?: 0)
    Column(Modifier.fillMaxWidth().padding(20.dp).clip(RoundedCornerShape(14.dp)).background(Nimbus.Surface).padding(18.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
        Row {
            Text(if (sending) "Adding downloads…" else (p?.s("label") ?: "Searching Prowlarr"), Modifier.weight(1f), color = Nimbus.Text, fontWeight = FontWeight.SemiBold, fontSize = 15.sp)
            if (total > 0) Text("$done of $total", color = Nimbus.Faint, fontSize = 13.sp)
        }
        LinearProgressIndicator(progress = { if (total > 0) done.toFloat() / total else 0f }, modifier = Modifier.fillMaxWidth().height(6.dp).clip(RoundedCornerShape(3.dp)), color = Nimbus.Sky, trackColor = Nimbus.Line)
        if (!sending) Text("You can close this; the search carries on and the plan is here when you come back.", color = Nimbus.Faint, fontSize = 13.sp, lineHeight = 18.sp)
        SoftButton(stop, strong = true, onClick = onStop)
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun PlanView(ui: SeriesUi, onFix: () -> Unit, onSearchMore: () -> Unit) {
    val st = ui.state ?: return
    val plan = st["plan"].obj() ?: return
    val counts = plan["counts"].obj()
    val picks = plan["picks"].arr().mapNotNull { it.obj() }
    val missing = counts?.get("missing").int() ?: 0
    val planned = counts?.get("planned").int() ?: 0
    val busy = counts?.get("busy").int() ?: 0
    val unmatched = counts?.get("unmatched").int() ?: 0
    LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(start = 20.dp, end = 20.dp, top = 8.dp, bottom = 24.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
        if (st["interrupted"].bool()) item(key = "int") {
            Text("Nimbus restarted while this was running. Tap to search the rest.", Modifier.fillMaxWidth().clip(RoundedCornerShape(10.dp)).background(Nimbus.Surface).clickable(onClick = onSearchMore).padding(14.dp), color = Nimbus.Sky, fontSize = 13.sp)
        }
        st.s("error")?.let { e -> item(key = "err") { Text(e, color = Nimbus.Red, fontSize = 13.sp) } }
        item(key = "sum") {
            Column {
                Text("${plural(plan["torrents"].int() ?: 0, "download")} · ${sizeText(plan["totalSize"].long())} · fills $planned of $missing", color = Nimbus.Text, fontWeight = FontWeight.Bold, fontSize = 15.sp)
                val extra = listOfNotNull(busy.takeIf { it > 0 }?.let { "$it already downloading" }, st["freeSpace"].long()?.let { "${sizeText(it)} free" }).joinToString("  ·  ")
                if (extra.isNotEmpty()) Text(extra, color = Nimbus.Faint, fontSize = 12.sp)
            }
        }
        if (ui.phase == "done") item(key = "done") {
            val s = st["send"].obj()
            val failed = s?.get("failed").arr().mapNotNull { it.obj() }
            Row(Modifier.fillMaxWidth().clip(RoundedCornerShape(14.dp)).background(Nimbus.Surface).padding(16.dp)) {
                Icon(Icons.Filled.Check, null, tint = Nimbus.Ok, modifier = Modifier.size(22.dp))
                Spacer(Modifier.width(12.dp))
                Column {
                    Text("Added ${plural(s?.get("sent").int() ?: 0, "download")}${if (s?.s("via") == "qbittorrent") " to qBittorrent" else " to the torrent app"}.", color = Nimbus.Text, fontWeight = FontWeight.Bold)
                    Text("New episodes appear in your library as they finish downloading.", color = Nimbus.Dim, fontSize = 13.sp)
                    failed.forEach { f -> Text("${f.s("title")} — ${f.s("error")}", color = Nimbus.Red, fontSize = 12.sp) }
                }
            }
        }
        if (unmatched > 0) item(key = "un") {
            val list = plan["unmatched"].arr().mapNotNull { it.obj() }
            Column(Modifier.fillMaxWidth().clip(RoundedCornerShape(14.dp)).background(Color(0x1FFFB800)).border(1.dp, Color(0x73FFB800), RoundedCornerShape(14.dp)).padding(14.dp)) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text("${plural(unmatched, "episode")} without a matching release", Modifier.weight(1f), color = Nimbus.Text, fontWeight = FontWeight.SemiBold, fontSize = 14.sp)
                    TextButton(onClick = onFix) { Text("Fix this", color = Nimbus.Sky) }
                }
                Text(list.take(12).joinToString(", ") { epCode(it["season"].int() ?: 0, it["episode"].int() ?: 0) } + if (list.size > 12) " …" else "", color = Nimbus.Dim, fontSize = 12.sp)
            }
        }
        plan["seasons"].arr().mapNotNull { it.obj() }.forEach { s ->
            val sn = s["season"].int() ?: 0
            val idx = s["picks"].arr().mapNotNull { it.int() }
            item(key = "s$sn") {
                Column(Modifier.fillMaxWidth().padding(top = 6.dp)) {
                    Text(if (sn == 0) "Specials" else "Season $sn", color = Nimbus.Text, fontWeight = FontWeight.Bold, fontSize = 16.sp)
                    val m = s["missing"].int() ?: 0; val f = s["filled"].int() ?: 0
                    Text("${plural(m, "missing episode")} · ${if (f == m) "all covered" else "$f covered"}", color = Nimbus.Faint, fontSize = 12.sp)
                    if (idx.isEmpty()) Text("Nothing planned for this season yet.", Modifier.padding(top = 8.dp), color = Nimbus.Dim, fontSize = 13.sp)
                    idx.mapNotNull { picks.getOrNull(it) }.forEach { p ->
                        Column(Modifier.fillMaxWidth().padding(top = 8.dp).clip(RoundedCornerShape(12.dp)).background(Nimbus.Surface).padding(12.dp)) {
                            Text(p.s("title") ?: "", color = Nimbus.Text, fontSize = 14.sp, fontWeight = FontWeight.Medium, maxLines = 3, overflow = TextOverflow.Ellipsis)
                            Spacer(Modifier.height(6.dp))
                            FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                                Tag(p.s("kind") ?: "", strong = true)
                                Tag(p.s("covers") ?: "")
                                val tags = p["tags"].obj()
                                listOf("resolution", "source", "range", "codec").forEach { k -> tags?.get(k).arr().firstOrNull()?.str()?.let { Tag(it.replace(" / 4K", "").replace("Any HDR", "HDR")) } }
                            }
                            Spacer(Modifier.height(6.dp))
                            Text(listOfNotNull(sizeText(p["size"].long()), p["seeders"].int()?.let { "$it seeding" }, p.s("indexer")).joinToString("  ·  "), color = Nimbus.Faint, fontSize = 12.sp)
                        }
                    }
                }
            }
        }
        val busyList = plan["busy"].arr().mapNotNull { it.obj() }
        if (busyList.isNotEmpty()) item(key = "busy") {
            Column(Modifier.fillMaxWidth().padding(top = 6.dp)) {
                Text("Already downloading", color = Nimbus.Text, fontWeight = FontWeight.Bold, fontSize = 16.sp)
                busyList.forEach { b -> Text("${b.s("title")} · ${b.s("covers")}", Modifier.padding(top = 6.dp), color = Nimbus.Dim, fontSize = 13.sp) }
            }
        }
    }
}

@Composable
private fun Tag(text: String, strong: Boolean = false) {
    if (text.isEmpty()) return
    Text(text, Modifier.border(1.dp, if (strong) Nimbus.Sky else Nimbus.Faint, RoundedCornerShape(4.dp)).padding(horizontal = 5.dp, vertical = 1.dp),
        color = if (strong) Nimbus.Sky else Nimbus.Dim, fontSize = 10.sp, fontWeight = FontWeight.SemiBold, maxLines = 1)
}

@Composable
private fun Footer(ui: SeriesUi, st: JsonObject, onSend: () -> Unit, onAgain: () -> Unit, onDone: () -> Unit) {
    val plan = st["plan"].obj()
    val n = plan?.get("torrents").int() ?: 0
    val qbt = st["qbt"].obj()?.get("ready").bool()
    Column(Modifier.fillMaxWidth().background(Nimbus.Surface).navigationBarsPadding().padding(horizontal = 20.dp, vertical = 12.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        if (ui.phase == "done") {
            Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                SoftButton("Check again", Modifier.weight(1f), strong = true, onClick = onAgain)
                AccentButton("Done", null, Modifier.weight(1f), onClick = onDone)
            }
        } else {
            Text(if (qbt) "Goes straight into qBittorrent on the server." else "Each download opens in the server's torrent app. Connect qBittorrent's Web UI in Settings → Downloads to add them all silently.", color = Nimbus.Faint, fontSize = 12.sp, lineHeight = 16.sp)
            AccentButton(if (n > 0) "Add all (${plural(n, "torrent")}, ${sizeText(plan?.get("totalSize").long())})" else "Nothing matches yet", Icons.Outlined.FileDownload, Modifier.fillMaxWidth(), enabled = n > 0, onClick = onSend)
        }
    }
}

@Composable
private fun FixDialog(plan: JsonObject, onSuggestion: (JsonObject) -> Unit, onSkip: () -> Unit, onSearch: () -> Unit, onDismiss: () -> Unit) {
    val n = plan["counts"].obj()?.get("unmatched").int() ?: 0
    val sugs = plan["suggestions"].arr().mapNotNull { it.obj() }
    val unsearched = plan["unsearched"].int() ?: 0
    AlertDialog(onDismissRequest = onDismiss, containerColor = Nimbus.SurfaceHigh,
        title = { Text("${plural(n, "episode")} ${if (n == 1) "doesn't" else "don't"} have a release matching your filters") },
        text = {
            Column(Modifier.verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text("Pick a change that works for ${if (n == 1) "it" else "them"}. Everything else keeps your filters.", color = Nimbus.Dim, fontSize = 14.sp)
                if (sugs.isEmpty()) Text("No release of ${if (n == 1) "it" else "them"} was found with any filter.", color = Nimbus.Faint, fontSize = 13.sp)
                sugs.forEach { s ->
                    Row(Modifier.fillMaxWidth().clip(RoundedCornerShape(10.dp)).border(1.dp, Nimbus.Line, RoundedCornerShape(10.dp)).clickable { onSuggestion(s) }.padding(12.dp), verticalAlignment = Alignment.CenterVertically) {
                        Text(s.s("text") ?: "", Modifier.weight(1f), color = Nimbus.Text, fontSize = 14.sp)
                        Text("finds ${s["finds"].int() ?: 0} of ${s["of"].int() ?: n}", color = Nimbus.Sky, fontSize = 12.sp, fontWeight = FontWeight.Bold)
                    }
                }
                if (unsearched > 0) TextButton(onClick = onSearch) { Text("Search the ${plural(unsearched, "episode")} not searched yet") }
            }
        },
        confirmButton = { TextButton(onClick = onDismiss) { Text("Keep as is") } },
        dismissButton = { TextButton(onClick = onSkip) { Text("Skip ${if (n == 1) "it" else "them"}") } })
}
