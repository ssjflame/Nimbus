// Shared screen helpers (progress, Continue Watching rules, next episode) and the on-device Downloads screen.

package app.nimbus.android.ui.main

import app.nimbus.android.data.ContinueRules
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
import app.nimbus.android.downloads.DownloadQueueBar
import app.nimbus.android.downloads.DownloadRowActions
import app.nimbus.android.data.Episode
import app.nimbus.android.data.Row as MediaRow
import app.nimbus.android.data.Title
import app.nimbus.android.data.dbl
import app.nimbus.android.data.int
import app.nimbus.android.data.obj
import app.nimbus.android.data.s
import app.nimbus.android.ui.LOW_STORAGE_BYTES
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
import app.nimbus.android.ui.tv.*
import coil.compose.AsyncImage
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put

/** 0..1 watched for a film, or for a show's most recently watched episode; null when never started or finished. */
internal fun progressOf(app: NimbusApp, t: Title): Float? {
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

/** In the Continue Watching row: started, more than half really played (ContinueRules), and not switched off. */
internal fun inContinueWatching(app: NimbusApp, t: Title): Boolean {
    val sync = app.sync ?: return false
    if (progressOf(app, t) == null || ContinueRules.hidden(sync.get(ContinueRules.hiddenKey(t.id)))) return false
    val path = if (t.isShow) t.episodes.mapNotNull { e -> sync.get("progress/${e.videoPath}").obj()?.let { e.videoPath to (it["at"].dbl() ?: 0.0) } }.maxByOrNull { it.second }?.first else t.videoPath
    return ContinueRules.halfWatched(sync.get("progress/$path").obj())
}

/** Show in Continue Watching on/off for a title (synced per profile like the web's prefs["cwoff.<id>"]). */
internal fun setContinueShown(app: NimbusApp, t: Title, on: Boolean) {
    app.sync?.set(ContinueRules.hiddenKey(t.id), JsonPrimitive(if (on) "" else "1"))
    app.syncNow()
}

/** The episode to play next: the one in progress, else the first unfinished, else the first. */
internal fun nextEpisode(app: NimbusApp, t: Title): Episode? {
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
    // past a second copy of the same episode and the ones a double episode covered
    val after = eps.getOrNull(lastDone)?.let { done -> eps.drop(lastDone + 1).firstOrNull { !done.covers(it) } } ?: eps.getOrNull(lastDone + 1)
    return after ?: eps.firstOrNull()
}

@Composable
internal fun PageTitle(text: String, layout: Layout) {
    Text(text, Modifier.statusBarsPadding().tvPad(top = 9).padding(start = layout.gutter, end = layout.gutter, top = 18.dp, bottom = 6.dp), style = MaterialTheme.typography.headlineMedium, color = Nimbus.Text)
}

internal fun gb(n: Long): String = if (n >= 1_000_000_000L) "%.1f GB".format(n / 1e9) else "${n / 1_000_000} MB"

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
            if (selecting && list.isNotEmpty()) TextButton(onClick = { picked = if (picked.size == list.size) emptySet() else list.map { it.videoPath }.toSet() }, modifier = Modifier.statusBarsPadding().padding(top = 10.dp)) { Text(if (picked.size == list.size) "Clear" else "Select all", color = Nimbus.Sky) }
            if (list.isNotEmpty()) TextButton(onClick = { selecting = !selecting; picked = emptySet() }, modifier = Modifier.statusBarsPadding().padding(end = 8.dp, top = 10.dp)) { Text(if (selecting) "Done" else "Select", color = Nimbus.Sky) }
        }
        val used = app.downloads.usedBytes(); val free = app.downloads.freeBytes()
        Column(Modifier.padding(horizontal = layout.gutter, vertical = 6.dp)) {
            Box(Modifier.fillMaxWidth().height(6.dp).clip(RoundedCornerShape(50)).background(Nimbus.SurfaceHigh)) {
                Box(Modifier.fillMaxWidth(if (used + free > 0) (used.toFloat() / (used + free)).coerceIn(0.01f, 1f) else 0.01f).height(6.dp).background(Nimbus.Accent))
            }
            Spacer(Modifier.height(6.dp))
            Text("${gb(used)} used by Nimbus  ·  ${gb(free)} free on this device", color = Nimbus.Dim, fontSize = 12.sp)
            val tvBox = LocalContext.current.isTv()
            val warn = when {
                app.session.current.standalone -> "Your films are already on this device, so there's nothing to download here."
                !app.canDownloadHere -> if (tvBox) "TV boxes have little storage, so downloads are off on this device. Turn them on under You → Advanced." else "Downloads are off on this device (You → Advanced)."
                free < LOW_STORAGE_BYTES -> "This device has little free space. Films are large: consider linking a device with more storage."
                else -> null
            }
            if (warn != null) Text(warn, color = if (free < LOW_STORAGE_BYTES && app.canDownloadHere) Nimbus.Red else Nimbus.Faint, fontSize = 12.sp, lineHeight = 16.sp, modifier = Modifier.padding(top = 6.dp))
        }
        if (!selecting) DownloadQueueBar(Modifier.padding(horizontal = layout.gutter))
        if (list.isEmpty()) Text("Nothing downloaded yet. Open a film or episode and tap Download to watch it without a connection.", Modifier.padding(layout.gutter), color = Nimbus.Dim)
        LazyColumn(Modifier.weight(1f), contentPadding = PaddingValues(start = layout.gutter, end = layout.gutter, top = 8.dp, bottom = 8.dp + LocalBarInset.current)) {
            items(list, key = { it.videoPath }) { d ->
                val sel = d.videoPath in picked
                Row(
                    Modifier.fillMaxWidth().padding(vertical = 5.dp).clip(RoundedCornerShape(12.dp)).background(if (sel) Nimbus.SurfaceHigh else Color.Transparent).clickable {
                        if (selecting) picked = if (sel) picked - d.videoPath else picked + d.videoPath
                        else if (d.done) ctx.startActivity(PlayerActivity.intent(ctx, d.videoPath, d.titleId))
                        else if (d.error != null || d.paused) app.downloads.resume(d.videoPath)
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
                            when { d.error != null -> d.error; d.done -> gb(d.bytes); d.paused -> if (d.total > 0) "Paused at ${(d.fraction * 100).toInt()}% of ${gb(d.total)}" else "Paused"; d.total > 0 -> "Downloading ${(d.fraction * 100).toInt()}% of ${gb(d.total)}"; else -> "Waiting…" },
                            color = if (d.error != null) Nimbus.Red else Nimbus.Dim, fontSize = 12.sp,
                        )
                    }
                    if (!selecting) DownloadRowActions(d, first = list.firstOrNull { !it.done }?.videoPath == d.videoPath)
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
                if (picked.size > 6) Text("…and ${picked.size - 6} more", color = Nimbus.Dim, fontSize = 13.sp, lineHeight = 18.sp)
                Spacer(Modifier.height(12.dp))
                OutlinedTextField(value = typed, onValueChange = { typed = it }, singleLine = true, label = { Text("Type  I am sure  to confirm") }, modifier = Modifier.tvField())
            }
        },
        confirmButton = {
            TextButton(enabled = typed.trim().equals("I am sure", ignoreCase = true), onClick = { app.downloads.delete(picked); picked = emptySet(); selecting = false; confirm = false }) { Text("Delete", color = if (typed.trim().equals("I am sure", ignoreCase = true)) Nimbus.Red else Nimbus.Dim) }
        },
        dismissButton = { TextButton(onClick = { confirm = false }) { Text("Cancel") } },
    )
}


private fun qrBitmap(text: String, size: Int = 640): android.graphics.Bitmap? = try {
    val m = com.google.zxing.qrcode.QRCodeWriter().encode(text, com.google.zxing.BarcodeFormat.QR_CODE, size, size)
    val px = IntArray(size * size) { i -> if (m.get(i % size, i / size)) 0xFF000000.toInt() else 0xFFFFFFFF.toInt() }
    android.graphics.Bitmap.createBitmap(px, size, size, android.graphics.Bitmap.Config.ARGB_8888)
} catch (e: Exception) { null }

/** Your signed-in devices (remove any of them) and "Connect a device": the QR code and the pairing code together. */
@Composable
internal fun DevicesCard() {
    val app = app()
    val scope = rememberCoroutineScope()
    var devices by remember { mutableStateOf<List<kotlinx.serialization.json.JsonObject>>(emptyList()) }
    var pair by remember { mutableStateOf<kotlinx.serialization.json.JsonObject?>(null) }
    var error by remember { mutableStateOf<String?>(null) }
    var removing by remember { mutableStateOf<kotlinx.serialization.json.JsonObject?>(null) }
    suspend fun load() { devices = try { (app.api?.get("/api/devices")?.get("devices") as? kotlinx.serialization.json.JsonArray)?.mapNotNull { it.obj() } ?: emptyList() } catch (e: Exception) { emptyList() } }
    LaunchedEffect(Unit) { load() }
    Column(Modifier.fillMaxWidth().clip(RoundedCornerShape(18.dp)).background(Nimbus.Surface).padding(18.dp)) {
        Text("Devices", color = Nimbus.Dim, fontSize = 12.sp, fontWeight = FontWeight.Bold)
        devices.forEach { d ->
            Row(Modifier.fillMaxWidth().padding(top = 10.dp), verticalAlignment = Alignment.CenterVertically) {
                Column(Modifier.weight(1f)) {
                    Text(d.s("name") ?: "Device", color = Nimbus.Text, fontWeight = FontWeight.SemiBold, maxLines = 1, overflow = androidx.compose.ui.text.style.TextOverflow.Ellipsis)
                    Text(if (d["current"]?.toString() == "true") "This device" else (d.s("platform") ?: ""), color = Nimbus.Dim, fontSize = 12.sp, maxLines = 2, overflow = androidx.compose.ui.text.style.TextOverflow.Ellipsis)
                }
                if (d["current"]?.toString() != "true") TextButton(onClick = { removing = d }) { Text("Remove", color = Nimbus.Red) }
            }
        }
        removing?.let { d ->      // removing signs that device out: ask first
            androidx.compose.material3.AlertDialog(
                onDismissRequest = { removing = null }, containerColor = Nimbus.SurfaceHigh, title = { Text("Remove ${d.s("name") ?: "this device"}?") },
                text = { Text("It is signed out and needs a new pairing code to come back.") },
                dismissButton = { TextButton(onClick = { removing = null }) { Text("Cancel") } },
                confirmButton = { TextButton(onClick = { removing = null
                    scope.launch {
                        try {
                            val api = app.api ?: return@launch
                            kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.IO) {
                                api.client.newCall(okhttp3.Request.Builder().url(api.baseUrl + "/api/devices/" + (d.s("id") ?: "")).delete().build()).execute().close()
                            }
                        } catch (e: Exception) { }
                        load()
                    }
                }) { Text("Remove", color = Nimbus.Red) } },
            )
        }
        Spacer(Modifier.height(12.dp))
        QuietButton("Connect a device") {
            scope.launch {
                try { pair = app.api?.post("/api/pair/start", kotlinx.serialization.json.JsonObject(emptyMap())); error = null } catch (e: Exception) { error = e.message }
            }
        }
        if (error != null) Text(error ?: "", color = Nimbus.Red, fontSize = 13.sp, modifier = Modifier.padding(top = 8.dp))
    }
    val p = pair
    if (p != null) AlertDialog(
        onDismissRequest = { pair = null; scope.launch { load() } }, containerColor = Nimbus.SurfaceHigh,
        title = { Text("Connect a device") },
        text = {
            Column(Modifier.fillMaxWidth(), horizontalAlignment = Alignment.CenterHorizontally) {
                val bmp = remember(p) { p.s("qr")?.let { qrBitmap(it) } }
                if (bmp != null) Image(bmp.asImageBitmap(), "Pairing QR code", Modifier.size(220.dp).clip(RoundedCornerShape(12.dp)))
                Spacer(Modifier.height(14.dp))
                Text(p.s("code") ?: "", color = Nimbus.Text, fontSize = 34.sp, fontWeight = FontWeight.Black, letterSpacing = 4.sp)
                Spacer(Modifier.height(8.dp))
                Text("On the new device open Nimbus → Connect to a server and type the code (or scan this). Any Wi-Fi or mobile data works. It works once, for 5 minutes, and signs that device in to your account.", color = Nimbus.Dim, fontSize = 13.sp, lineHeight = 18.sp)
            }
        },
        confirmButton = { TextButton(onClick = { pair = null; scope.launch { load() } }) { Text("Done") } },
    )
}
