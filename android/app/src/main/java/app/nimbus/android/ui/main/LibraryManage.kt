// Settings -> Library: permissions, the "Which one is this?" tidy review queue and the shrink queue.

package app.nimbus.android.ui.main

import app.nimbus.android.ui.tv.tvField
import android.content.Intent
import android.net.Uri
import android.provider.OpenableColumns
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Check
import androidx.compose.material.icons.filled.Pause
import androidx.compose.material.icons.filled.PlayArrow
import androidx.compose.material.icons.outlined.AutoFixHigh
import androidx.compose.material.icons.outlined.CloudUpload
import androidx.compose.material.icons.outlined.Close
import androidx.compose.material.icons.outlined.Compress
import androidx.compose.material.icons.outlined.Delete
import androidx.compose.material.icons.outlined.Edit
import androidx.compose.material.icons.outlined.TaskAlt
import androidx.compose.material.icons.outlined.VideoLibrary
import androidx.compose.material.icons.outlined.Refresh
import androidx.compose.material.icons.outlined.Search
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import app.nimbus.android.data.*
import app.nimbus.android.data.Row as MediaRow
import app.nimbus.android.ui.*
import app.nimbus.android.ui.theme.Nimbus
import app.nimbus.android.ui.tv.LocalTv
import coil.compose.AsyncImage
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put

/*
 * Running the library from a phone or tablet, for people who may: review unmatched files, fix a title's match,
 * edit a title and its episodes, shrink files, upload files, delete from the server (type to confirm).
 * The same endpoints and the same checks as the web's Library page; the server enforces every permission.
 */

/** This person's library permissions on this device (null while loading, or when signed in to no server). */
@Composable
fun rememberLibPerms(): LibPerms? {
    val app = app()
    val s = app.session.state.collectAsState().value
    var perms by remember(s.baseUrl, s.token) { mutableStateOf<LibPerms?>(null) }
    LaunchedEffect(s.baseUrl, s.token) { if (!s.standalone) perms = try { app.api?.libPerms() } catch (e: Exception) { null } }
    return perms
}

// ================================================================ the Library page (Settings → Library)

@Composable
fun LibraryManagePage(data: BrowseData, layout: Layout, onBack: () -> Unit) {
    val app = app()
    val perms = rememberLibPerms()
    val tv = LocalTv.current
    var page by rememberSaveable { mutableStateOf("") }
    var reviewN by remember { mutableStateOf<Int?>(null) }
    var queueN by remember { mutableStateOf<Int?>(null) }
    var bump by remember { mutableStateOf(0) }
    val changed: () -> Unit = { data.reload++; bump++ }
    LaunchedEffect(perms, bump, page) {
        if (page.isNotEmpty() || perms == null) return@LaunchedEffect
        if (perms.editLibrary) reviewN = try { app.api?.tidyStatus()?.review?.size } catch (e: Exception) { null }
        if (perms.convert) queueN = try { app.api?.encodeQueue()?.let { q -> q.queue.size + (if (q.current != null) 1 else 0) } } catch (e: Exception) { null }
    }
    val back = { page = "" }
    when (page) {
        "review" -> ReviewQueuePage(back, changed)
        "convert" -> ConvertQueuePage(back)
        "upload" -> UploadPage(back, changed) { page = "review" }
        "delete" -> DeletePickPage(data, back, changed)
        "folders" -> FoldersPage(admin = app.session.current.role.let { it == null || it == "owner" || it == "admin" || it == "coowner" }, back, changed)
        else -> SubPage("Library", onBack, ready = perms != null) {
            when {
                perms == null -> SkeletonList(3)
                !perms.any -> Text("Your account can watch and ask for titles, but not change the library on this server. The owner or an admin can give you permission in People.", Modifier.padding(20.dp), color = Nimbus.Dim)
                else -> {
                    Group("Files") {
                        if (perms.editLibrary) {
                            Item(Icons.Outlined.TaskAlt, "Check unmatched files", when (reviewN) { null -> "Files Nimbus couldn't name for sure"; 0 -> "Nothing to check"; else -> "$reviewN to check" }) { page = "review" }
                        }
                        if (perms.upload && !tv) {
                            if (perms.editLibrary) Hairline()
                            Item(Icons.Outlined.CloudUpload, "Upload films and episodes", "From this device to the server, then matched on TMDB") { page = "upload" }
                        }
                        if (perms.convert) {
                            if (perms.editLibrary || (perms.upload && !tv)) Hairline()
                            Item(Icons.Outlined.Compress, "Shrink queue", when (queueN) { null -> "Make files smaller"; 0 -> "Nothing shrinking"; else -> "$queueN in the queue" }) { page = "convert" }
                        }
                        if (perms.delete) {
                            if (perms.editLibrary || perms.convert || (perms.upload && !tv)) Hairline()
                            Item(Icons.Outlined.Delete, "Select and delete", "Removes files from the server for everyone", danger = false) { page = "delete" }
                        }
                    }
                    if (perms.editLibrary) Group("Where the films live") {
                        Item(Icons.Outlined.VideoLibrary, "Folders", "The folders on the server that make up the library: rescan, tidy, add or remove") { page = "folders" }
                    }
                    Text("To fix a title's match, edit it or its episodes, open the title and tap Manage.", Modifier.padding(horizontal = 24.dp, vertical = 14.dp), color = Nimbus.Faint, fontSize = 12.sp, lineHeight = 16.sp)
                }
            }
        }
    }
}

// ================================================================ "Which one is this?" (tidy review queue)

// Goes through the server's tidy review queue one group at a time. Skip leaves a group's files as they were;
// the last screen reports how many were filed and how many were left.
@Composable
fun ReviewQueuePage(onBack: () -> Unit, onChanged: () -> Unit) {
    val app = app()
    val api = app.api
    val scope = rememberCoroutineScope()
    var groups by remember { mutableStateOf<List<ReviewGroup>?>(null) }
    var error by remember { mutableStateOf<String?>(null) }
    var idx by remember { mutableStateOf(0) }
    var filed by remember { mutableStateOf(0) }
    var left by remember { mutableStateOf(0) }
    var busy by remember { mutableStateOf(false) }
    var undo by remember { mutableStateOf<String?>(null) }
    LaunchedEffect(Unit) {
        try { groups = groupReview(api?.tidyStatus()?.review ?: emptyList()) } catch (e: Exception) { groups = emptyList(); error = e.message }
    }
    SubPage("Check unmatched files", onBack, ready = groups != null) {
        val gs = groups
        when {
            gs == null -> SkeletonList(3)
            error != null -> Text(error ?: "", Modifier.padding(20.dp), color = Nimbus.Dim)
            gs.isEmpty() -> EmptyNote("Nothing needs checking", "When Nimbus can't tell for sure what a new file is, it asks here.")
            idx >= gs.size -> EmptyNote("All sorted", buildString {
                append(if (filed > 0) "$filed file${if (filed == 1) "" else "s"} matched and filed." else "Nothing was changed.")
                if (left > 0) append(" $left left as ${if (left == 1) "it was" else "they were"}.")
            })
            else -> {
                val g = gs[idx]
                ReviewStep(g, idx, gs.size, busy,
                    onBack = { if (idx > 0) idx-- },
                    onSkip = { left += g.items.size; idx++ },
                    onApply = { pick ->
                        busy = true
                        scope.launch {
                            try {
                                val r = api!!.tidyApply(g.items.map { it.video to it.parsed }, pick)
                                if (r.ok == 0) throw ApiException(400, r.error ?: "Couldn't apply that")
                                if (pick == null) left += r.ok else filed += r.ok
                                if (r.autoCount > 0) {
                                    filed += r.autoCount
                                    val gone = r.autoVideos.toSet()
                                    groups = gs.mapIndexed { i, x -> if (i <= idx) x else x.copy(items = x.items.filter { it.video !in gone }) }.filterIndexed { i, x -> i <= idx || x.items.isNotEmpty() }
                                    undo = "Matched ${r.autoCount} more file${if (r.autoCount == 1) "" else "s"}"
                                }
                                onChanged()
                                idx++
                            } catch (e: Exception) { error = null; undo = e.message ?: "Couldn't apply that" }
                            busy = false
                        }
                    })
            }
        }
        undo?.let { msg ->
            LaunchedEffect(msg) { delay(7000); if (undo == msg) undo = null }
            Row(Modifier.padding(16.dp).fillMaxWidth().clip(RoundedCornerShape(12.dp)).background(Nimbus.SurfaceHigh).padding(horizontal = 14.dp, vertical = 6.dp), verticalAlignment = Alignment.CenterVertically) {
                Text(msg, Modifier.weight(1f), color = Nimbus.Text, fontSize = 13.sp)
                if (msg.startsWith("Matched")) TextButton(onClick = { undo = null; scope.launch { try { api?.tidyUndo(); onChanged() } catch (e: Exception) { undo = e.message } } }) { Text("Undo", color = Nimbus.Sky) }
            }
        }
    }
}

@Composable
private fun ReviewStep(g: ReviewGroup, idx: Int, total: Int, busy: Boolean, onBack: () -> Unit, onSkip: () -> Unit, onApply: (MatchCandidate?) -> Unit) {
    val n = g.items.size
    val many = n > 1
    var results by remember(g.key) { mutableStateOf(g.lead.candidates) }
    var picked by remember(g.key) { mutableStateOf(g.lead.candidates.firstOrNull()?.takeIf { (it.score ?: 0.0) >= 0.6 }) }
    Column(Modifier.padding(horizontal = 16.dp)) {
        Text("${idx + 1} of $total", color = Nimbus.Faint, fontSize = 12.sp, lineHeight = 16.sp)
        Spacer(Modifier.height(4.dp))
        if (many) Text("${g.name.ifBlank { "These files" }} · $n ${if (g.episodes) "episodes" else "files"}", color = Nimbus.Sky, fontSize = 13.sp, fontWeight = FontWeight.SemiBold)
        Text(if (!many) "Which one is this?" else if (g.episodes) "Which show is this?" else "Which film is this?", style = MaterialTheme.typography.titleLarge, color = Nimbus.Text)
        Spacer(Modifier.height(6.dp))
        g.items.take(3).forEach { Text(it.name, color = Nimbus.Dim, fontSize = 12.sp, maxLines = 1, overflow = TextOverflow.Ellipsis) }
        if (n > 3) Text("and ${n - 3} more", color = Nimbus.Faint, fontSize = 12.sp, lineHeight = 16.sp)
        Spacer(Modifier.height(12.dp))
        if (results.isEmpty()) Text("Nimbus couldn't find a match${if (g.name.isNotBlank()) " for “${g.name}”" else ""}. Search for it below.", color = Nimbus.Dim, fontSize = 13.sp, lineHeight = 18.sp)
        else CandidateRow(results, picked) { picked = it }
        Spacer(Modifier.height(10.dp))
        MatchSearch(g.name, if (g.episodes) "show" else "movie") { results = it; picked = null }
        Spacer(Modifier.height(14.dp))
        Row(Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()), verticalAlignment = Alignment.CenterVertically) {
            TextButton(onClick = onBack, enabled = idx > 0 && !busy) { Text("Back") }
            TextButton(onClick = { onApply(null) }, enabled = !busy) { Text("Keep as is", color = Nimbus.Dim) }
            TextButton(onClick = onSkip, enabled = !busy) { Text(if (many) "Skip all" else "Skip", color = Nimbus.Dim) }
        }
        Spacer(Modifier.height(6.dp))
        WideButton(if (busy) "Filing…" else if (many) "Use this for all $n" else "Use this", Icons.Filled.Check, true, Modifier.fillMaxWidth(), enabled = picked != null && !busy) { picked?.let(onApply) }
    }
}

@Composable
private fun CandidateRow(list: List<MatchCandidate>, picked: MatchCandidate?, onPick: (MatchCandidate) -> Unit) {
    LazyRow(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
        items(list, key = { "${it.kind}:${it.tmdbId}" }) { c ->
            val on = picked != null && picked.tmdbId == c.tmdbId && picked.kind == c.kind
            Column(Modifier.width(108.dp).clip(RoundedCornerShape(10.dp)).clickable { onPick(c) }.padding(2.dp)) {
                Box(Modifier.fillMaxWidth().aspectRatio(2f / 3f).clip(RoundedCornerShape(8.dp)).background(Nimbus.SurfaceHigh)
                    .then(if (on) Modifier.border(3.dp, Nimbus.Sky, RoundedCornerShape(8.dp)) else Modifier)) {
                    AsyncImage(model = c.poster, contentDescription = null, contentScale = ContentScale.Crop, modifier = Modifier.fillMaxSize())
                    if (on) Icon(Icons.Filled.Check, null, tint = Color.White, modifier = Modifier.align(Alignment.TopEnd).padding(6.dp).clip(RoundedCornerShape(50)).background(Nimbus.Sky).padding(3.dp).size(16.dp))
                }
                Spacer(Modifier.height(4.dp))
                Text(c.title, color = Nimbus.Text, fontSize = 12.sp, fontWeight = FontWeight.SemiBold, maxLines = 2, overflow = TextOverflow.Ellipsis)
                Text(listOfNotNull(c.year?.toString() ?: "—", if (c.kind == "show") "Series" else "Film", c.score?.let { "${(it * 100).toInt()}%" }).joinToString(" · "), color = Nimbus.Faint, fontSize = 11.sp, maxLines = 1)
            }
        }
    }
}

/** Search TMDB through the server ("add a year to narrow it"), films or series. */
@Composable
private fun MatchSearch(initial: String, initialKind: String, onResults: (List<MatchCandidate>) -> Unit) {
    val api = app().api
    val scope = rememberCoroutineScope()
    var q by remember(initial) { mutableStateOf(initial) }
    var kind by remember(initialKind) { mutableStateOf(initialKind) }
    var searching by remember { mutableStateOf(false) }
    var note by remember { mutableStateOf<String?>(null) }
    fun go() {
        val text = q.trim(); if (text.isEmpty()) return
        searching = true; note = null
        scope.launch {
            val r = try { api?.tidySearch(text, kind) ?: emptyList() } catch (e: Exception) { note = e.message; emptyList() }
            if (r.isEmpty() && note == null) note = "Nothing found for “$text”."
            onResults(r); searching = false
        }
    }
    OutlinedTextField(q, { q = it }, Modifier.tvField().fillMaxWidth(), singleLine = true, placeholder = { Text("Search by title (add a year to narrow it)") },
        leadingIcon = { Icon(Icons.Outlined.Search, null) },
        trailingIcon = { if (searching) CircularProgressIndicator(Modifier.size(18.dp), strokeWidth = 2.dp) },
        keyboardOptions = KeyboardOptions(imeAction = ImeAction.Search), keyboardActions = KeyboardActions(onSearch = { go() }))
    Row(Modifier.padding(top = 8.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        listOf("movie" to "Films", "show" to "Series").forEach { (k, label) ->
            val sel = k == kind
            Text(label, color = if (sel) Color(0xFF0F1218) else Nimbus.Text, fontSize = 13.sp, fontWeight = FontWeight.SemiBold,
                modifier = Modifier.clip(RoundedCornerShape(50)).background(if (sel) Color.White else Nimbus.SurfaceHigh).clickable { kind = k; go() }.padding(horizontal = 14.dp, vertical = 8.dp))
        }
        Spacer(Modifier.weight(1f))
        TextButton(onClick = { go() }, enabled = !searching) { Text("Search", color = Nimbus.Sky) }
    }
    note?.let { Text(it, color = Nimbus.Dim, fontSize = 12.sp) }
}

@Composable
private fun EmptyNote(title: String, body: String) {
    Column(Modifier.fillMaxWidth().padding(28.dp), horizontalAlignment = Alignment.CenterHorizontally) {
        Text(title, style = MaterialTheme.typography.titleMedium, color = Nimbus.Text)
        Spacer(Modifier.height(6.dp))
        Text(body, color = Nimbus.Dim, fontSize = 13.sp, textAlign = androidx.compose.ui.text.style.TextAlign.Center)
    }
}

// ================================================================ shrink queue

// Polls the server's shrink queue: every 2 s while a job runs, every 6 s otherwise. A 404 means a server without this feature.
@Composable
fun ConvertQueuePage(onBack: () -> Unit) {
    val api = app().api
    val scope = rememberCoroutineScope()
    var q by remember { mutableStateOf<EncodeQueue?>(null) }
    var error by remember { mutableStateOf<String?>(null) }
    var tick by remember { mutableStateOf(0) }
    LaunchedEffect(Unit) {
        while (true) {
            try { q = api?.encodeQueue(); error = null } catch (e: Exception) { error = if ((e as? ApiException)?.code == 404) "This server can't shrink files yet. Update Nimbus on the server." else e.message }
            delay(if (q?.current != null) 2000 else 6000)
        }
    }
    fun control(action: String, job: String? = null, mode: String? = null) {
        scope.launch {
            try { api?.encodeControl(action, job, mode); q = api?.encodeQueue() } catch (e: Exception) { error = e.message }
            tick++
        }
    }
    SubPage("Shrink queue", onBack, ready = q != null || error != null) {
        val qq = q
        error?.let { Text(it, Modifier.padding(horizontal = 20.dp, vertical = 8.dp), color = Nimbus.Red, fontSize = 13.sp) }
        if (qq == null) { if (error == null) SkeletonList(3); return@SubPage }
        Row(Modifier.fillMaxWidth().padding(horizontal = 16.dp), verticalAlignment = Alignment.CenterVertically) {
            Column(Modifier.weight(1f)) {
                Text("Jobs run one after another and carry on after a restart.", color = Nimbus.Faint, fontSize = 12.sp, lineHeight = 16.sp)
                if (qq.savedTotal > 0) Text("Space saved so far: ${libSizeText(qq.savedTotal)}", color = Nimbus.Ok, fontSize = 13.sp, fontWeight = FontWeight.SemiBold)
            }
            if (qq.current != null || qq.queue.isNotEmpty()) TextButton(onClick = { control(if (qq.paused) "resumeAll" else "pauseAll") }) { Text(if (qq.paused) "Resume queue" else "Pause queue", color = Nimbus.Sky) }
        }
        Group("Speed") {
            Choice("How hard the server works", listOf("background" to "Background", "balanced" to "Balanced", "full" to "Full speed"), qq.mode,
                "Background barely slows the server; full speed finishes soonest.") { control("mode", mode = it) }
        }
        Group("Now") {
            val j = qq.current
            if (j == null) Text(if (qq.queue.isNotEmpty()) "Starting the next job…" else "Nothing shrinking. Open a title, tap Manage, then Shrink.", Modifier.padding(16.dp), color = Nimbus.Dim, fontSize = 13.sp, lineHeight = 18.sp)
            else JobRow(j, qq.paused, current = true, onPause = { control("pause", j.id) }, onResume = { control("resume", j.id) }, onCancel = { control("cancel", j.id) })
        }
        if (qq.queue.isNotEmpty()) Group("Up next") {
            qq.queue.forEachIndexed { i, j ->
                if (i > 0) Hairline()
                JobRow(j, qq.paused, current = false, onPause = { control("pause", j.id) }, onResume = { control("resume", j.id) }, onCancel = { control("cancel", j.id) })
            }
        }
        if (qq.history.isNotEmpty()) Group("History") {
            qq.history.take(30).forEachIndexed { i, j ->
                if (i > 0) Hairline()
                Row(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 10.dp), verticalAlignment = Alignment.CenterVertically) {
                    Column(Modifier.weight(1f)) {
                        Text(j.title, color = Nimbus.Text, fontSize = 14.sp, maxLines = 1, overflow = TextOverflow.Ellipsis)
                        Text(when (j.status) {
                            "done" -> "Saved ${libSizeText(j.saved ?: ((j.original ?: 0) - (j.final ?: 0)).coerceAtLeast(0))} · ${libSizeText(j.original)} → ${libSizeText(j.final)}"
                            "failed" -> j.error ?: "Failed"
                            else -> "Cancelled"
                        }, color = if (j.status == "failed") Nimbus.Red else Nimbus.Faint, fontSize = 12.sp, maxLines = 2)
                    }
                    TextButton(onClick = { control("remove", j.id) }) { Text("Clear", color = Nimbus.Dim, fontSize = 13.sp, lineHeight = 18.sp) }
                }
            }
        }
    }
}

@Composable
private fun JobRow(j: EncodeJob, allPaused: Boolean, current: Boolean, onPause: () -> Unit, onResume: () -> Unit, onCancel: () -> Unit) {
    var confirm by remember { mutableStateOf(false) }
    Column(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 10.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Column(Modifier.weight(1f)) {
                Text(j.title, color = Nimbus.Text, fontSize = 14.sp, fontWeight = FontWeight.SemiBold, maxLines = 1, overflow = TextOverflow.Ellipsis)
                val phase = when (j.status) { "verifying" -> "Checking the new file"; "uploading" -> "Uploading to Google Drive"; "replacing" -> "Swapping in the new file"; "paused" -> "Paused"; "queued" -> j.reason ?: "Waiting"; else -> null }
                Text(listOfNotNull(phase, if (current && j.working) "${j.progress}%" else null, j.eta?.takeIf { current && it > 0 }?.let { "about ${etaText(it)} left" },
                    if (j.original != null) "${libSizeText(j.original)} → ${libSizeText(j.estimated)}" else null).joinToString(" · "), color = Nimbus.Faint, fontSize = 12.sp, maxLines = 2)
            }
            val paused = j.status == "paused"
            IconButton(onClick = if (paused) onResume else onPause, enabled = !allPaused || paused) { Icon(if (paused) Icons.Filled.PlayArrow else Icons.Filled.Pause, if (paused) "Resume" else "Pause", tint = Nimbus.Text) }
            IconButton(onClick = { confirm = true }) { Icon(Icons.Outlined.Close, "Cancel", tint = Nimbus.Dim) }
        }
        if (current && j.working) {
            Spacer(Modifier.height(6.dp))
            LinearProgressIndicator(progress = { j.progress / 100f }, Modifier.fillMaxWidth().height(4.dp).clip(RoundedCornerShape(2.dp)), color = Nimbus.Sky, trackColor = Nimbus.SurfaceHigh)
        }
    }
    if (confirm) AlertDialog(onDismissRequest = { confirm = false }, containerColor = Nimbus.SurfaceHigh,
        title = { Text("Cancel shrinking?") }, text = { Text("“${j.title}” stays exactly as it is now.", color = Nimbus.Dim) },
        confirmButton = { TextButton(onClick = { confirm = false; onCancel() }) { Text("Cancel the job", color = Nimbus.Red) } },
        dismissButton = { TextButton(onClick = { confirm = false }) { Text("Keep it") } })
}

private fun etaText(s: Int): String = when { s >= 3600 -> "${s / 3600} h ${(s % 3600) / 60} min"; s >= 60 -> "${s / 60} min"; else -> "$s s" }

/** Shrink one title (or some of its episodes) with one of the server's presets. */
@Composable
fun ShrinkDialog(t: Title, onDismiss: () -> Unit, onQueued: (String) -> Unit) {
    val api = app().api
    val scope = rememberCoroutineScope()
    var caps by remember { mutableStateOf<EncodeCaps?>(null) }
    var error by remember { mutableStateOf<String?>(null) }
    var preset by remember { mutableStateOf("tidy") }
    var busy by remember { mutableStateOf(false) }
    val files = remember(t.id) {
        if (t.isShow) t.episodes.filter { it.videoPath != null }.distinctBy { it.videoPath }.map { (it.videoPath ?: "") to "S${it.season} E${it.episode}${if (it.title.isNotBlank()) " · ${it.title}" else ""}" }
        else t.videoFiles().map { it to it.substringAfterLast('/') }
    }
    val chosen = remember(t.id) { mutableStateListOf<String>().apply { addAll(files.map { it.first }) } }
    LaunchedEffect(Unit) { try { caps = api?.encodeCaps() } catch (e: Exception) { error = if ((e as? ApiException)?.code == 404) "This server can't shrink files yet. Update Nimbus on the server." else e.message } }
    AlertDialog(onDismissRequest = { if (!busy) onDismiss() }, containerColor = Nimbus.SurfaceHigh,
        title = { Text("Shrink “${t.title}”") },
        text = {
            Column(Modifier.heightIn(max = 460.dp).verticalScroll(rememberScrollState())) {
                val c = caps
                when {
                    error != null -> Text(error ?: "", color = Nimbus.Red, fontSize = 13.sp)
                    c == null -> CircularProgressIndicator(Modifier.size(22.dp), strokeWidth = 2.dp)
                    !c.available -> Text(c.reason ?: "Shrinking isn't available on this server.", color = Nimbus.Dim, fontSize = 13.sp, lineHeight = 18.sp)
                    else -> {
                        Text("The original is kept until the new file has been checked.", color = Nimbus.Dim, fontSize = 12.sp)
                        Spacer(Modifier.height(8.dp))
                        c.presets.filter { it.key != "loved" }.forEach { p ->
                            Row(Modifier.fillMaxWidth().clip(RoundedCornerShape(10.dp)).clickable { preset = p.key }.padding(vertical = 6.dp), verticalAlignment = Alignment.CenterVertically) {
                                RadioButton(selected = preset == p.key, onClick = { preset = p.key })
                                Column { Text(p.name, color = Nimbus.Text, fontSize = 14.sp, fontWeight = FontWeight.SemiBold); Text(p.desc, color = Nimbus.Faint, fontSize = 12.sp, lineHeight = 16.sp) }
                            }
                        }
                        if (files.size > 1) {
                            Spacer(Modifier.height(10.dp))
                            Row(verticalAlignment = Alignment.CenterVertically) {
                                Text("${chosen.size} of ${files.size} files", Modifier.weight(1f), color = Nimbus.Dim, fontSize = 13.sp, lineHeight = 18.sp)
                                TextButton(onClick = { if (chosen.size == files.size) chosen.clear() else { chosen.clear(); chosen.addAll(files.map { it.first }) } }) { Text(if (chosen.size == files.size) "Clear" else "Select all", color = Nimbus.Sky) }
                            }
                            files.forEach { (path, label) ->
                                Row(Modifier.fillMaxWidth().clickable { if (path in chosen) chosen.remove(path) else chosen.add(path) }, verticalAlignment = Alignment.CenterVertically) {
                                    Checkbox(path in chosen, { if (it) chosen.add(path) else chosen.remove(path) })
                                    Text(label, color = Nimbus.Text, fontSize = 13.sp, maxLines = 1, overflow = TextOverflow.Ellipsis)
                                }
                            }
                        }
                    }
                }
            }
        },
        confirmButton = {
            TextButton(enabled = caps?.available == true && chosen.isNotEmpty() && !busy, onClick = {
                busy = true
                scope.launch {
                    try {
                        val (added, skipped) = api!!.encodeAdd(t.id, chosen.toList(), preset)
                        onQueued(if (added == 0) "Nothing to change in ${if (skipped == 1) "that file" else "those files"}" else "Added $added file${if (added == 1) "" else "s"} to the shrink queue${if (skipped > 0) " ($skipped already tidy)" else ""}")
                    } catch (e: Exception) { error = e.message; busy = false }
                }
            }) { Text(if (busy) "Adding…" else "Add to queue", color = Nimbus.Sky) }
        },
        dismissButton = { TextButton(onClick = onDismiss, enabled = !busy) { Text("Cancel") } })
}

// ================================================================ upload

private data class UploadRow(val uri: Uri, val name: String, val size: Long, var sent: Long = 0, var path: String? = null, var error: String? = null)

@Composable
fun UploadPage(onBack: () -> Unit, onChanged: () -> Unit, openReview: () -> Unit) {
    val app = app()
    val api = app.api
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    val rows = remember { mutableStateListOf<UploadRow>() }
    var running by remember { mutableStateOf(false) }
    var status by remember { mutableStateOf<String?>(null) }
    var needsReview by remember { mutableStateOf(0) }
    fun refresh(i: Int, f: (UploadRow) -> UploadRow) { if (i in rows.indices) rows[i] = f(rows[i].copy()) }
    val pick = rememberLauncherForActivityResult(ActivityResultContracts.OpenMultipleDocuments()) { uris ->
        if (uris.isEmpty() || running) return@rememberLauncherForActivityResult
        val start = rows.size
        uris.forEach { u ->
            var name = "file"; var size = -1L
            try {
                ctx.contentResolver.query(u, arrayOf(OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE), null, null, null)?.use { c ->
                    if (c.moveToFirst()) { name = c.getString(0) ?: name; if (!c.isNull(1)) size = c.getLong(1) }
                }
            } catch (e: Exception) { }
            rows += UploadRow(u, name, size)
        }
        running = true; status = null
        scope.launch {
            val done = mutableListOf<String>()
            for (i in start until rows.size) {
                val r = rows[i]
                try {
                    val (title, year) = parseFileTitle(r.name)
                    val id = api!!.createTitle("movie", title, year)
                    var last = 0L
                    val path = api.uploadFile(ctx.contentResolver, r.uri, r.name, r.size, mapOf("id" to id, "role" to "video")) { sent ->
                        if (sent - last > 2_000_000 || sent == r.size) { last = sent; scope.launch { refresh(i) { it.apply { this.sent = sent } } } }
                    }
                    refresh(i) { it.apply { this.path = path; this.sent = r.size } }
                    done += path
                } catch (e: Exception) { refresh(i) { it.apply { error = e.message ?: "Upload failed" } } }
            }
            onChanged()
            if (done.isNotEmpty()) {
                status = "Identifying ${done.size} file${if (done.size == 1) "" else "s"} on TMDB…"
                try {
                    if (api!!.tidyStart(done)) {
                        while (true) {
                            delay(1200)
                            val st = api.tidyStatus()
                            val j = st.job ?: break
                            status = "Identifying… ${j.done}/${j.total}"
                            if (j.status != "running") { needsReview = st.review.size; status = "${j.applied} matched and filed${if (j.review > 0) " · ${j.review} need a quick check" else ""}"; break }
                        }
                    } else status = "Uploaded"
                } catch (e: Exception) { status = "Uploaded. Matching didn't run: ${e.message}" }
                onChanged()
            }
            running = false
        }
    }
    SubPage("Upload", onBack) {
        Column(Modifier.padding(horizontal = 16.dp)) {
            Text("Pick video files on this device. Each one goes to the server's main library folder, then Nimbus matches it on TMDB and files it (episodes go with their show).", color = Nimbus.Dim, fontSize = 13.sp, lineHeight = 18.sp)
            Spacer(Modifier.height(12.dp))
            WideButton(if (running) "Uploading…" else "Choose files", Icons.Outlined.CloudUpload, true, Modifier.fillMaxWidth(), enabled = !running) { pick.launch(arrayOf("video/*")) }
            Spacer(Modifier.height(6.dp))
            Text("Keep Nimbus open until the uploads finish.", color = Nimbus.Faint, fontSize = 12.sp, lineHeight = 16.sp)
        }
        if (rows.isNotEmpty()) Group("Files") {
            rows.forEachIndexed { i, r ->
                if (i > 0) Hairline()
                Column(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 10.dp)) {
                    Text(r.name, color = Nimbus.Text, fontSize = 14.sp, maxLines = 1, overflow = TextOverflow.Ellipsis)
                    when {
                        r.error != null -> Text(r.error ?: "", color = Nimbus.Red, fontSize = 12.sp)
                        r.path != null -> Text("Uploaded · ${libSizeText(r.size)}", color = Nimbus.Ok, fontSize = 12.sp)
                        else -> {
                            Text(if (r.size > 0) "${libSizeText(r.sent)} of ${libSizeText(r.size)}" else "Waiting", color = Nimbus.Faint, fontSize = 12.sp, lineHeight = 16.sp)
                            if (r.size > 0) LinearProgressIndicator(progress = { (r.sent.toFloat() / r.size).coerceIn(0f, 1f) }, Modifier.fillMaxWidth().padding(top = 4.dp).height(4.dp).clip(RoundedCornerShape(2.dp)), color = Nimbus.Sky, trackColor = Nimbus.SurfaceHigh)
                        }
                    }
                }
            }
        }
        status?.let { Text(it, Modifier.padding(horizontal = 20.dp, vertical = 12.dp), color = Nimbus.Text, fontSize = 13.sp) }
        if (!running && needsReview > 0) Box(Modifier.padding(horizontal = 16.dp)) { WideButton("Check the $needsReview unsure one${if (needsReview == 1) "" else "s"}", Icons.Outlined.TaskAlt, false, Modifier.fillMaxWidth(), onClick = openReview) }
    }
}

// ================================================================ select and delete

@Composable
fun DeletePickPage(data: BrowseData, onBack: () -> Unit, onChanged: () -> Unit) {
    val own = remember(data.library) { data.library.filter { it.available && !it.id.startsWith("linked:") && it.videoFiles().isNotEmpty() }.sortedBy { it.title.lowercase() } }
    val chosen = remember { mutableStateListOf<String>() }
    var q by rememberSaveable { mutableStateOf("") }
    var sheet by remember { mutableStateOf<List<DeleteItem>?>(null) }
    val shown = remember(own, q) { if (q.isBlank()) own else own.filter { it.title.contains(q.trim(), ignoreCase = true) } }
    SubPage("Select and delete", onBack, scroll = false) {
        Column(Modifier.padding(horizontal = 16.dp)) {
            OutlinedTextField(q, { q = it }, Modifier.tvField().fillMaxWidth(), singleLine = true, placeholder = { Text("Filter by title") }, leadingIcon = { Icon(Icons.Outlined.Search, null) })
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(if (chosen.isEmpty()) "${own.size} titles" else "${chosen.size} selected", Modifier.weight(1f), color = Nimbus.Dim, fontSize = 13.sp, lineHeight = 18.sp)
                val all = shown.isNotEmpty() && shown.all { it.id in chosen }
                TextButton(onClick = { if (all) chosen.removeAll(shown.map { it.id }.toSet()) else shown.forEach { if (it.id !in chosen) chosen.add(it.id) } }) { Text(if (all) "Clear" else "Select all", color = Nimbus.Sky) }
            }
        }
        LazyColumn(Modifier.weight(1f)) {
            items(shown, key = { it.id }) { t ->
                val on = t.id in chosen
                Row(Modifier.fillMaxWidth().clickable { if (on) chosen.remove(t.id) else chosen.add(t.id) }.padding(horizontal = 16.dp, vertical = 6.dp), verticalAlignment = Alignment.CenterVertically) {
                    Checkbox(on, { if (it) chosen.add(t.id) else chosen.remove(t.id) })
                    Box(Modifier.width(42.dp).aspectRatio(2f / 3f).clip(RoundedCornerShape(6.dp)).background(Nimbus.SurfaceHigh)) { AsyncImage(model = app().api?.abs(t.poster), contentDescription = null, contentScale = ContentScale.Crop, modifier = Modifier.fillMaxSize()) }
                    Spacer(Modifier.width(12.dp))
                    Column(Modifier.weight(1f)) {
                        Text(t.title, color = Nimbus.Text, fontSize = 14.sp, maxLines = 1, overflow = TextOverflow.Ellipsis)
                        Text(listOfNotNull(t.year?.toString(), if (t.isShow) "${t.episodes.size} episodes" else "Film").joinToString(" · "), color = Nimbus.Faint, fontSize = 12.sp, lineHeight = 16.sp)
                    }
                }
            }
        }
        Box(Modifier.padding(16.dp).padding(bottom = LocalBarInset.current)) {
            WideButton(if (chosen.isEmpty()) "Select titles to delete" else "Delete ${chosen.size} title${if (chosen.size == 1) "" else "s"}…", Icons.Outlined.Delete, false, Modifier.fillMaxWidth(), enabled = chosen.isNotEmpty()) {
                sheet = chosen.map { DeleteItem(it) }
            }
        }
    }
    sheet?.let { its -> DeleteDialog(its, onDismiss = { sheet = null }, onDone = { chosen.clear(); sheet = null; onChanged() }) }
}

/** "Delete from the server?": the server's plan (what, where, how big), then type the phrase it asks for. */
@Composable
fun DeleteDialog(items: List<DeleteItem>, onDismiss: () -> Unit, onDone: (String) -> Unit) {
    val api = app().api
    val scope = rememberCoroutineScope()
    var plan by remember { mutableStateOf<JsonObject?>(null) }
    var error by remember { mutableStateOf<String?>(null) }
    var notice by remember { mutableStateOf<String?>(null) }
    var typed by remember { mutableStateOf("") }
    var busy by remember { mutableStateOf(false) }
    var failed by remember { mutableStateOf<List<JsonObject>?>(null) }
    LaunchedEffect(items) { try { plan = api?.deletePlan(items) } catch (e: Exception) { error = e.message ?: "Couldn't check what would be removed" } }
    fun norm(s: String) = s.trim().replace(Regex("\\s+"), " ").lowercase()
    Dialog(onDismissRequest = { if (!busy) onDismiss() }, properties = DialogProperties(usePlatformDefaultWidth = false)) {
        Column(Modifier.fillMaxWidth(0.94f).widthIn(max = 560.dp).heightIn(max = 640.dp).clip(RoundedCornerShape(18.dp)).background(Nimbus.SurfaceHigh).padding(20.dp)) {
            Text(if (failed != null) "Some things couldn't be deleted" else "Delete from the server?", style = MaterialTheme.typography.titleLarge, color = Nimbus.Text)
            Spacer(Modifier.height(4.dp))
            Text("Removes it from the server for everyone. Watch history, ratings and lists are kept.", color = Nimbus.Dim, fontSize = 13.sp, lineHeight = 18.sp)
            Spacer(Modifier.height(12.dp))
            val p = plan
            Column(Modifier.weight(1f, fill = false).verticalScroll(rememberScrollState())) {
                when {
                    failed != null -> failed?.forEach { f -> Text("${f.s("title") ?: ""} ${f.s("path") ?: ""}\n${f.s("error") ?: ""}", color = Nimbus.Red, fontSize = 12.sp, modifier = Modifier.padding(vertical = 4.dp)) }
                    error != null -> Text(error ?: "", color = Nimbus.Red, fontSize = 13.sp)
                    p == null -> Row(verticalAlignment = Alignment.CenterVertically) { CircularProgressIndicator(Modifier.size(18.dp), strokeWidth = 2.dp); Spacer(Modifier.width(10.dp)); Text("Checking exactly what would be removed…", color = Nimbus.Dim, fontSize = 13.sp, lineHeight = 18.sp) }
                    else -> {
                        val tot = p["totals"].obj()
                        val bits = listOfNotNull(tot?.get("titles").int()?.takeIf { it > 0 }?.let { "$it title${if (it == 1) "" else "s"}" }, tot?.get("episodes").int()?.takeIf { it > 0 }?.let { "$it episode${if (it == 1) "" else "s"}" },
                            tot?.get("files").int()?.let { "$it file${if (it == 1) "" else "s"}" }, libSizeText(tot?.get("bytes").long()))
                        Text(bits.joinToString(" · "), color = Nimbus.Text, fontSize = 14.sp, fontWeight = FontWeight.SemiBold)
                        notice?.let { Text(it, color = Nimbus.Sky, fontSize = 13.sp, modifier = Modifier.padding(top = 6.dp)) }
                        val perm = tot?.get("permanent").obj()
                        if ((perm?.get("files").int() ?: 0) > 0) Text("${perm?.get("files").int()} files (${libSizeText(perm?.get("bytes").long())}) will be deleted permanently. They live on a remote folder such as Google Drive, which has no Trash here. This can't be undone.",
                            color = Nimbus.Red, fontSize = 13.sp, modifier = Modifier.padding(top = 8.dp))
                        val trash = tot?.get("trash").obj()
                        if ((trash?.get("files").int() ?: 0) > 0) Text("${trash?.get("files").int()} files (${libSizeText(trash?.get("bytes").long())}) on the server's own disks go to its Trash, so they can still be put back until it's emptied.",
                            color = Nimbus.Dim, fontSize = 12.sp, modifier = Modifier.padding(top = 8.dp))
                        Spacer(Modifier.height(10.dp))
                        p["items"].arr().mapNotNull { it.obj() }.forEach { i ->
                            val what = if (i.s("what") == "title") (if (i.s("type") == "show") "Whole show" else "Film") else i.s("label") ?: "${i["episodes"].int() ?: 0} episodes"
                            val where = i["locations"].arr().mapNotNull { it.obj() }.joinToString(", ") { l -> "${l.s("name") ?: ""} · ${if (l.s("mode") == "delete") "deleted for good" else "to the Trash"}" }
                            Column(Modifier.padding(vertical = 5.dp)) {
                                Text("${i.s("title") ?: ""}${i["year"].int()?.let { " ($it)" } ?: ""}", color = Nimbus.Text, fontSize = 14.sp, maxLines = 1, overflow = TextOverflow.Ellipsis)
                                Text("$what · ${i["files"].int() ?: 0} files · ${libSizeText(i["bytes"].long())}", color = Nimbus.Faint, fontSize = 12.sp, lineHeight = 16.sp)
                                if (where.isNotBlank()) Text(where, color = Nimbus.Faint, fontSize = 12.sp, maxLines = 2)
                            }
                        }
                    }
                }
            }
            Spacer(Modifier.height(12.dp))
            if (failed != null) TextButton(onClick = { onDone("Done") }, Modifier.align(Alignment.End)) { Text("Close", color = Nimbus.Sky) }
            else {
                p?.s("phrase")?.let { phrase ->
                    Text("Type “$phrase” to confirm", color = Nimbus.Dim, fontSize = 13.sp, lineHeight = 18.sp)
                    OutlinedTextField(typed, { typed = it }, Modifier.tvField().fillMaxWidth(), singleLine = true, enabled = !busy, placeholder = { Text(phrase) },
                        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Text, autoCorrectEnabled = false))
                }
                Row(Modifier.fillMaxWidth().padding(top = 8.dp), horizontalArrangement = Arrangement.End) {
                    TextButton(onClick = onDismiss, enabled = !busy) { Text("Cancel") }
                    val ready = p != null && !busy && norm(typed) == norm(p.s("phrase") ?: "\u0000")
                    TextButton(enabled = ready, onClick = {
                        val pl = p ?: return@TextButton
                        busy = true
                        scope.launch {
                            try {
                                val r = api!!.deleteRun(items, pl, typed)
                                if (r["changed"].bool() && r["plan"].obj() != null) { plan = r["plan"].obj(); typed = ""; notice = "The library changed while this was open. Check the list again." }
                                else {
                                    val bad = r["failed"].arr().mapNotNull { it.obj() }
                                    if (bad.isNotEmpty()) failed = bad
                                    else onDone("Deleted from the server${r["freed"].long()?.let { " · ${libSizeText(it)} freed" } ?: ""}")
                                }
                            } catch (e: Exception) { notice = e.message ?: "Couldn't delete" }
                            busy = false
                        }
                    }) { Text(if (busy) "Deleting…" else if (((p?.get("totals").obj()?.get("permanent").obj()?.get("files")).int() ?: 0) > 0) "Delete permanently" else "Delete", color = if (ready) Nimbus.Red else Nimbus.Faint) }
                }
            }
        }
    }
}

// ================================================================ manage one title (from its page)

/** The ⋯ Manage sheet on a title's page: fix match, edit, episodes, fetch from TMDB, shrink, delete. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun TitleManageSheet(t: Title, perms: LibPerms, onDismiss: () -> Unit, onChanged: () -> Unit) {
    val api = app().api
    val scope = rememberCoroutineScope()
    var what by remember { mutableStateOf<String?>(null) }
    var toast by remember { mutableStateOf<String?>(null) }
    var fetching by remember { mutableStateOf(false) }
    val files = remember(t.id) { t.videoFiles() }
    if (what == null) ModalBottomSheet(onDismissRequest = onDismiss, containerColor = Nimbus.Surface) {
        Column(Modifier.padding(bottom = 24.dp)) {
            Text("Manage “${t.title}”", Modifier.padding(horizontal = 20.dp, vertical = 8.dp), style = MaterialTheme.typography.titleMedium, color = Nimbus.Text, maxLines = 1, overflow = TextOverflow.Ellipsis)
            toast?.let { Text(it, Modifier.padding(horizontal = 20.dp, vertical = 4.dp), color = Nimbus.Sky, fontSize = 13.sp) }
            if (perms.editLibrary && files.isNotEmpty()) SheetRow(Icons.Outlined.AutoFixHigh, "Fix match", "Pick the right film or show on TMDB") { what = "match" }
            if (perms.editLibrary) SheetRow(Icons.Outlined.Edit, "Edit details", "Title, year, genres, age rating, description") { what = "edit" }
            if (perms.editLibrary && t.isShow) SheetRow(Icons.Outlined.VideoLibrary, "Episodes", "Numbers and names, hide an episode") { what = "episodes" }
            if (perms.editLibrary && t.isShow && t.tmdbId != null) SheetRow(Icons.Outlined.VideoLibrary, "Season layout", "Split one long season into the real ones") { what = "seasons" }
            if (perms.editLibrary) SheetRow(Icons.Outlined.Refresh, if (fetching) "Fetching…" else "Fetch details from TMDB", "Artwork, description, cast and episode names") {
                if (fetching) return@SheetRow
                fetching = true
                scope.launch {
                    toast = try { api?.refreshFromTmdb(t.id); if (t.isShow) try { api?.episodesFromTmdb(t.id) } catch (_: Exception) {}; onChanged(); "Updated from TMDB" } catch (e: Exception) { e.message }
                    fetching = false
                }
            }
            if (perms.convert && files.isNotEmpty()) SheetRow(Icons.Outlined.Compress, "Shrink", "Make the files smaller") { what = "shrink" }
            if (perms.delete && files.isNotEmpty()) SheetRow(Icons.Outlined.Delete, "Delete from the server", "For everyone; asks you to confirm", danger = true) { what = "delete" }
        }
    }
    when (what) {
        "match" -> FixMatchDialog(t, onDismiss = { what = null }) { msg -> toast = msg; what = null; onChanged() }
        "edit" -> EditTitleDialog(t, onDismiss = { what = null }) { msg -> toast = msg; what = null; onChanged() }
        "episodes" -> EpisodeEditorDialog(t, onDismiss = { what = null }) { msg -> toast = msg; what = null; onChanged() }
        "seasons" -> SeasonLayoutDialog(t, onDismiss = { what = null }) { msg -> toast = msg; what = null; onChanged() }
        "shrink" -> ShrinkDialog(t, onDismiss = { what = null }) { msg -> toast = msg; what = null }
        "delete" -> DeleteDialog(listOf(DeleteItem(t.id)), onDismiss = { what = null }) { msg -> what = null; onChanged(); toast = msg; onDismiss() }
    }
}

@Composable
private fun SheetRow(icon: androidx.compose.ui.graphics.vector.ImageVector, title: String, hint: String, danger: Boolean = false, onClick: () -> Unit) {
    Row(Modifier.fillMaxWidth().heightIn(min = 56.dp).clickable(onClick = onClick).padding(horizontal = 20.dp, vertical = 8.dp), verticalAlignment = Alignment.CenterVertically) {
        Icon(icon, null, tint = if (danger) Nimbus.Red else Nimbus.Dim, modifier = Modifier.size(22.dp))
        Spacer(Modifier.width(16.dp))
        Column { Text(title, color = if (danger) Nimbus.Red else Nimbus.Text, fontSize = 15.sp); Text(hint, color = Nimbus.Faint, fontSize = 12.sp, lineHeight = 16.sp) }
    }
}

/** Fix match: search TMDB, pick the right one, and every file of this title is filed as that (undoable on the server). */
@Composable
fun FixMatchDialog(t: Title, onDismiss: () -> Unit, onDone: (String) -> Unit) {
    val api = app().api
    val scope = rememberCoroutineScope()
    var results by remember { mutableStateOf<List<MatchCandidate>>(emptyList()) }
    var picked by remember { mutableStateOf<MatchCandidate?>(null) }
    var busy by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf<String?>(null) }
    val kind = if (t.isShow) "show" else "movie"
    LaunchedEffect(t.id) { results = try { api?.tidySearch(t.title + (if (!t.isShow && t.year != null) " ${t.year}" else ""), kind) ?: emptyList() } catch (e: Exception) { emptyList() } }
    Dialog(onDismissRequest = { if (!busy) onDismiss() }, properties = DialogProperties(usePlatformDefaultWidth = false)) {
        Column(Modifier.fillMaxWidth(0.94f).widthIn(max = 600.dp).clip(RoundedCornerShape(18.dp)).background(Nimbus.SurfaceHigh).padding(20.dp).verticalScroll(rememberScrollState())) {
            Text("Which ${if (t.isShow) "show" else "film"} is this?", style = MaterialTheme.typography.titleLarge, color = Nimbus.Text)
            Text("Currently “${t.title}”${t.year?.let { " ($it)" } ?: ""} · ${t.videoFiles().size} file${if (t.videoFiles().size == 1) "" else "s"}", color = Nimbus.Dim, fontSize = 13.sp, lineHeight = 18.sp)
            Spacer(Modifier.height(12.dp))
            if (results.isNotEmpty()) CandidateRow(results, picked) { picked = it } else Text("Search for the right one below.", color = Nimbus.Dim, fontSize = 13.sp, lineHeight = 18.sp)
            Spacer(Modifier.height(10.dp))
            MatchSearch(t.title, kind) { results = it; picked = null }
            error?.let { Text(it, color = Nimbus.Red, fontSize = 13.sp, modifier = Modifier.padding(top = 8.dp)) }
            Spacer(Modifier.height(12.dp))
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.End) {
                TextButton(onClick = onDismiss, enabled = !busy) { Text("Cancel") }
                TextButton(enabled = picked != null && !busy, onClick = {
                    val pk = picked ?: return@TextButton
                    busy = true; error = null
                    scope.launch {
                        try {
                            val r = api!!.tidyApply(t.videoFiles().map { it to null }, pk)
                            if (r.ok == 0) throw ApiException(400, r.error ?: "Couldn't change the match")
                            onDone("Matched as “${pk.title}”${if (r.failed > 0) " · ${r.failed} files couldn't be changed" else ""}")
                        } catch (e: Exception) { error = e.message; busy = false }
                    }
                }) { Text(if (busy) "Saving…" else "Use this", color = Nimbus.Sky) }
            }
        }
    }
}

@Composable
fun EditTitleDialog(t: Title, onDismiss: () -> Unit, onDone: (String) -> Unit) {
    val api = app().api
    val scope = rememberCoroutineScope()
    var title by remember { mutableStateOf(t.title) }
    var year by remember { mutableStateOf(t.year?.toString() ?: "") }
    var genres by remember { mutableStateOf(t.genres.joinToString(", ")) }
    var maturity by remember { mutableStateOf(t.ageRating ?: "") }
    var description by remember { mutableStateOf(t.description) }
    var busy by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf<String?>(null) }
    AlertDialog(onDismissRequest = { if (!busy) onDismiss() }, containerColor = Nimbus.SurfaceHigh,
        title = { Text(if (t.isShow) "Edit show" else "Edit film") },
        text = {
            Column(Modifier.verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                OutlinedTextField(title, { title = it }, Modifier.tvField().fillMaxWidth(), label = { Text("Title") }, singleLine = true)
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    OutlinedTextField(year, { v -> year = v.filter { it.isDigit() }.take(4) }, Modifier.tvField().weight(1f), label = { Text("Year") }, singleLine = true, keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number))
                    OutlinedTextField(maturity, { maturity = it.take(12) }, Modifier.tvField().weight(1f), label = { Text("Age rating") }, singleLine = true)
                }
                OutlinedTextField(genres, { genres = it }, Modifier.tvField().fillMaxWidth(), label = { Text("Genres (comma separated)") }, singleLine = true)
                OutlinedTextField(description, { description = it }, Modifier.tvField().fillMaxWidth(), label = { Text("Description") }, minLines = 3, maxLines = 8)
                error?.let { Text(it, color = Nimbus.Red, fontSize = 13.sp) }
            }
        },
        confirmButton = {
            TextButton(enabled = !busy && title.isNotBlank(), onClick = {
                busy = true; error = null
                scope.launch {
                    try {
                        api!!.updateTitle(t.id, buildJsonObject {
                            put("title", title.trim())
                            val y = year.toIntOrNull()
                            if (y != null) put("year", y) else put("year", kotlinx.serialization.json.JsonNull)
                            put("genres", kotlinx.serialization.json.JsonArray(genres.split(",").map { it.trim() }.filter { it.isNotEmpty() }.map { kotlinx.serialization.json.JsonPrimitive(it) }))
                            put("maturity", maturity.trim())
                            put("description", description.trim())
                        })
                        onDone("Saved")
                    } catch (e: Exception) { error = e.message; busy = false }
                }
            }) { Text(if (busy) "Saving…" else "Save", color = Nimbus.Sky) }
        },
        dismissButton = { TextButton(onClick = onDismiss, enabled = !busy) { Text("Cancel") } })
}

private data class EpRow(val videoPath: String, val file: String, var season: Int, var episode: Int, var title: String, var description: String, var hidden: Boolean,
                         val o: Triple<Int, Int, String>, val oDesc: String, val oHidden: Boolean) {
    val changed get() = season != o.first || episode != o.second || title != o.third || description != oDesc || hidden != oHidden
}

/** The episode editor: numbers and names; "Remove from Nimbus" hides an episode (the file stays on disk) and Restore brings it back. */
@Composable
fun EpisodeEditorDialog(t: Title, onDismiss: () -> Unit, onDone: (String) -> Unit) {
    val api = app().api
    val scope = rememberCoroutineScope()
    val rows = remember { mutableStateListOf<EpRow>() }
    var loaded by remember { mutableStateOf(false) }
    var busy by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf<String?>(null) }
    LaunchedEffect(t.id) {
        // the library's own entry has the hidden episodes too (the Title model only keeps the visible ones)
        val raw = try { api?.libraryJson()?.get("titles").arr().mapNotNull { it.obj() }.firstOrNull { it.s("id") == t.id } } catch (e: Exception) { null }
        fun add(o: JsonObject, hidden: Boolean) {
            val v = o.s("videoPath") ?: return
            if (rows.any { it.videoPath == v }) return
            val s = o["season"].int() ?: 1; val e = o["episode"].int() ?: 1; val ti = o.s("title") ?: ""; val d = o.s("description") ?: ""
            rows += EpRow(v, o.s("file") ?: v.substringAfterLast('/'), s, e, ti, d, hidden, Triple(s, e, ti), d, hidden)
        }
        if (raw != null) { raw["episodes"].arr().mapNotNull { it.obj() }.forEach { add(it, false) }; raw["hiddenEpisodes"].arr().mapNotNull { it.obj() }.forEach { add(it, true) } }
        else t.episodes.forEach { e -> e.videoPath?.let { v -> if (rows.none { it.videoPath == v }) rows += EpRow(v, v.substringAfterLast('/'), e.season, e.episode, e.title, e.description, false, Triple(e.season, e.episode, e.title), e.description, false) } }
        loaded = true
    }
    fun update(i: Int, f: EpRow.() -> Unit) { rows[i] = rows[i].copy().apply(f) }
    Dialog(onDismissRequest = { if (!busy) onDismiss() }, properties = DialogProperties(usePlatformDefaultWidth = false)) {
        Column(Modifier.fillMaxWidth(0.96f).widthIn(max = 680.dp).fillMaxHeight(0.9f).clip(RoundedCornerShape(18.dp)).background(Nimbus.SurfaceHigh).padding(16.dp)) {
            Text("Episodes of “${t.title}”", style = MaterialTheme.typography.titleLarge, color = Nimbus.Text, maxLines = 1, overflow = TextOverflow.Ellipsis)
            Text("Change numbers and names. Removing an episode hides it in Nimbus; the file stays on the server.", color = Nimbus.Dim, fontSize = 12.sp)
            Spacer(Modifier.height(8.dp))
            if (!loaded) CircularProgressIndicator(Modifier.size(22.dp), strokeWidth = 2.dp)
            val order = rows.indices.sortedWith(compareBy({ rows[it].hidden }, { rows[it].season }, { rows[it].episode }))
            LazyColumn(Modifier.weight(1f)) {
                items(order, key = { rows[it].videoPath }) { i ->
                    val r = rows[i]
                    val dupe = !r.hidden && rows.count { !it.hidden && it.season == r.season && it.episode == r.episode } > 1
                    Column(Modifier.fillMaxWidth().padding(vertical = 6.dp).clip(RoundedCornerShape(10.dp)).background(if (dupe) Nimbus.Red.copy(alpha = 0.12f) else Nimbus.Surface).padding(10.dp)) {
                        if (r.hidden) Row(verticalAlignment = Alignment.CenterVertically) {
                            Text("S${r.season} E${r.episode} · ${r.title.ifBlank { r.file }}", Modifier.weight(1f), color = Nimbus.Faint, fontSize = 13.sp, maxLines = 1, overflow = TextOverflow.Ellipsis)
                            TextButton(onClick = { update(i) { hidden = false } }) { Text("Restore", color = Nimbus.Sky) }
                        } else {
                            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                                OutlinedTextField(r.season.toString(), { v -> update(i) { season = v.filter { it.isDigit() }.take(3).toIntOrNull() ?: 0 } }, Modifier.tvField().width(72.dp), label = { Text("S") }, singleLine = true, keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number))
                                OutlinedTextField(r.episode.toString(), { v -> update(i) { episode = v.filter { it.isDigit() }.take(4).toIntOrNull() ?: 0 } }, Modifier.tvField().width(80.dp), label = { Text("E") }, singleLine = true, keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number))
                                OutlinedTextField(r.title, { v -> update(i) { title = v } }, Modifier.tvField().weight(1f), label = { Text("Title") }, singleLine = true)
                            }
                            Row(verticalAlignment = Alignment.CenterVertically) {
                                Text(r.file, Modifier.weight(1f), color = Nimbus.Faint, fontSize = 11.sp, maxLines = 1, overflow = TextOverflow.Ellipsis)
                                TextButton(onClick = { update(i) { hidden = true } }) { Text("Remove from Nimbus", color = Nimbus.Dim, fontSize = 12.sp) }
                            }
                            if (dupe) Text("Two episodes are both S${r.season} E${r.episode}", color = Nimbus.Red, fontSize = 12.sp)
                        }
                    }
                }
            }
            error?.let { Text(it, color = Nimbus.Red, fontSize = 13.sp) }
            Row(Modifier.fillMaxWidth().padding(top = 8.dp), verticalAlignment = Alignment.CenterVertically) {
                TextButton(enabled = !busy, onClick = {
                    busy = true
                    scope.launch {
                        try { val r = api!!.episodesFromTmdb(t.id); onDone("Episode info updated (${r["updated"].int() ?: 0})") } catch (e: Exception) { error = e.message; busy = false }
                    }
                }) { Text("Fetch names from TMDB", color = Nimbus.Dim) }
                Spacer(Modifier.weight(1f))
                TextButton(onClick = onDismiss, enabled = !busy) { Text("Cancel") }
                val changed = rows.filter { it.changed }
                TextButton(enabled = !busy && changed.isNotEmpty(), onClick = {
                    val vis = rows.filter { !it.hidden }
                    val keys = vis.map { "${it.season}x${it.episode}" }
                    val dup = keys.firstOrNull { k -> keys.count { it == k } > 1 }
                    if (dup != null) { error = "Two episodes are both S${dup.substringBefore('x')} E${dup.substringAfter('x')}. Give one a different number."; return@TextButton }
                    if (vis.any { it.season < 0 || it.episode <= 0 }) { error = "Episode numbers start at 1."; return@TextButton }
                    busy = true; error = null
                    scope.launch {
                        try {
                            api!!.saveEpisodes(t.id, changed.map { EpisodeEdit(it.videoPath, it.season, it.episode, it.title, it.description, it.hidden) })
                            onDone("Saved ${changed.size} episode${if (changed.size == 1) "" else "s"}")
                        } catch (e: Exception) { error = e.message; busy = false }
                    }
                }) { Text(if (busy) "Saving…" else "Save", color = Nimbus.Sky) }
            }
        }
    }
}

/** Approver actions on a request row: Mark available (approved ones) and one-click Download of the attached release. */
@Composable
fun RequestApproverActions(r: JsonObject, onChanged: () -> Unit, onError: (String?) -> Unit) {
    val api = app().api
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    val id = r.s("id") ?: return
    val status = r.s("status") ?: "pending"
    val rel = r["release"].obj()
    var vpnAsk by remember { mutableStateOf(false) }
    var busy by remember { mutableStateOf(false) }
    fun send(anyway: Boolean) {
        busy = true; onError(null)
        scope.launch {
            val res = try { api!!.requestDownload(id, anyway) } catch (e: Exception) { RequestDownload(false, e.message ?: "Couldn't send it") }
            when {
                res.vpn -> vpnAsk = true
                res.magnet != null -> {
                    try { ctx.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(res.magnet)).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)) }
                    catch (e: Exception) { onError("Approved. There's no torrent app on this phone to open the magnet link.") }
                    onChanged()
                }
                res.ok -> { onError(null); onChanged() }
                else -> onError(res.message)
            }
            busy = false
        }
    }
    if (rel != null && (rel.s("magnet") != null || rel["hasFile"].bool()) && (status == "pending" || status == "approved"))
        TextButton(onClick = { send(false) }, enabled = !busy, contentPadding = PaddingValues(horizontal = 8.dp)) { Text(if (busy) "Sending…" else "Download", color = Nimbus.Sky, fontSize = 13.sp) }
    if (status == "approved")
        TextButton(onClick = { busy = true; scope.launch { try { api?.markRequestAvailable(id); onError(null) } catch (e: Exception) { onError(e.message ?: "Couldn't save that") }; busy = false; onChanged() } }, enabled = !busy, contentPadding = PaddingValues(horizontal = 8.dp)) {
            Text("Mark available", color = Nimbus.Dim, fontSize = 13.sp, lineHeight = 18.sp)
        }
    if (vpnAsk) AlertDialog(onDismissRequest = { vpnAsk = false }, containerColor = Nimbus.SurfaceHigh,
        title = { Text("The server's VPN isn't connected") },
        text = { Text("Connect the VPN on the server first, or send it to the torrent app anyway.", color = Nimbus.Dim) },
        confirmButton = { TextButton(onClick = { vpnAsk = false; send(true) }) { Text("Download anyway", color = Nimbus.Red) } },
        dismissButton = { TextButton(onClick = { vpnAsk = false }) { Text("Not now") } })
}

@Composable
private fun SeasonLayoutDialog(t: Title, onDismiss: () -> Unit, onDone: (String) -> Unit) {
    val api = app().api
    val scope = rememberCoroutineScope()
    var data by remember { mutableStateOf<JsonObject?>(null) }
    var error by remember { mutableStateOf<String?>(null) }
    var busy by remember { mutableStateOf(false) }
    LaunchedEffect(t.id) {
        data = try { api?.get("/api/seasonlayout?id=${t.tmdbId}") } catch (e: Exception) { error = "Season layout needs the Rust core (${e.message})"; null }
    }
    AlertDialog(onDismissRequest = { if (!busy) onDismiss() }, containerColor = Nimbus.SurfaceHigh,
        title = { Text("Seasons for “${t.title}”") },
        text = {
            Column(Modifier.heightIn(max = 460.dp).verticalScroll(rememberScrollState())) {
                val d = data
                when {
                    error != null -> Text(error ?: "", color = Nimbus.Red, fontSize = 13.sp)
                    d == null -> CircularProgressIndicator(Modifier.size(22.dp), strokeWidth = 2.dp)
                    else -> {
                        val current = d["current"].str() ?: "auto"
                        val autoName = d["options"].arr().mapNotNull { it.obj() }.firstOrNull { it["id"].str() == d["auto"].str() }?.get("name").str() ?: "TMDB default"
                        val opts = listOf(Triple("auto", "Automatic", "Uses $autoName")) +
                            d["options"].arr().mapNotNull { it.obj() }.map { o ->
                                val n = o["seasons"].int() ?: 0
                                Triple(o["id"].str() ?: "tmdb", o["name"].str() ?: "Layout", "$n season" + (if (n == 1) "" else "s") + (o["episodes"].int()?.let { " · $it episodes" } ?: ""))
                            }
                        Text("Pick how episodes are grouped into seasons. Anime often has one long season on TMDB.", color = Nimbus.Dim, fontSize = 12.sp)
                        Spacer(Modifier.height(8.dp))
                        opts.forEach { (id, name, hint) ->
                            Row(Modifier.fillMaxWidth().clickable(enabled = !busy) {
                                busy = true
                                scope.launch {
                                    try {
                                        api?.post("/api/seasonlayout", buildJsonObject { put("id", t.tmdbId ?: 0); put("layout", id) })
                                        api?.forgetDetails(t.tmdbId)   // the seasons just changed: don't reopen with the old pills
                                        onDone("Seasons updated")
                                    } catch (e: Exception) { error = e.message; busy = false }
                                }
                            }.padding(vertical = 10.dp), verticalAlignment = Alignment.CenterVertically) {
                                RadioButton(selected = id == current, onClick = null)
                                Spacer(Modifier.width(10.dp))
                                Column {
                                    Text(name, fontSize = 14.sp)
                                    Text(hint, color = Nimbus.Dim, fontSize = 12.sp)
                                }
                            }
                        }
                    }
                }
            }
        },
        confirmButton = { TextButton(onClick = onDismiss, enabled = !busy) { Text("Close") } })
}
