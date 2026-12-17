// Confirmation sheet shown before a download starts (sizes, free space) and the queue bar/row actions.

package app.nimbus.android.downloads

import android.content.Context
import android.net.ConnectivityManager
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.systemBarsPadding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Check
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.KeyboardArrowUp
import androidx.compose.material.icons.filled.Pause
import androidx.compose.material.icons.filled.PlayArrow
import androidx.compose.material.icons.outlined.FileDownload
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateMapOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import app.nimbus.android.NimbusApp
import app.nimbus.android.ui.WideButton
import app.nimbus.android.ui.theme.Nimbus

private fun gbShort(n: Long): String = if (n >= 1_000_000_000L) "%.1f GB".format(n / 1e9) else "${(n / 1_000_000L).coerceAtLeast(1)} MB"

/**
 * The "Download X?" confirmation: what, how big, how much room is left, and a warning when it won't fit or would use
 * mobile data. With several items (a season) each one can be ticked or unticked, with Select all / Clear.
 * Pure UI: the sheet below feeds it.
 */
@Composable
fun DownloadConfirmContent(
    title: String, show: Boolean, items: List<DownloadItem>, picked: Set<String>, sizes: Map<String, Long?>, sizing: Boolean,
    free: Long, metered: Boolean, wifiOnly: Boolean,
    onToggle: (String) -> Unit, onAll: (Boolean) -> Unit, onConfirm: () -> Unit, onCancel: () -> Unit, modifier: Modifier = Modifier,
) {
    val chosen = items.filter { it.videoPath in picked }
    val bytes = chosen.sumOf { sizes[it.videoPath] ?: 0L }
    val unknown = chosen.count { sizes[it.videoPath] == null }
    val plan = DownloadPlan.of(title, show, chosen.size, items.size, bytes, unknown, sizing, free, metered, wifiOnly)
    Column(modifier.fillMaxWidth().padding(start = 20.dp, end = 20.dp, bottom = 20.dp)) {
        Text(plan.headline, style = MaterialTheme.typography.titleLarge, color = Nimbus.Text, maxLines = 2, overflow = TextOverflow.Ellipsis)
        Spacer(Modifier.height(6.dp))
        Text(plan.sizeLine, color = Nimbus.Dim, fontSize = 14.sp)
        if (items.size > 1) {
            Spacer(Modifier.height(10.dp))
            Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                Text("${chosen.size} of ${items.size} selected", Modifier.weight(1f), color = Nimbus.Faint, fontSize = 13.sp)
                val all = chosen.size == items.size
                TextButton(onClick = { onAll(!all) }) { Text(if (all) "Clear" else "Select all", color = Nimbus.Sky, fontWeight = FontWeight.SemiBold) }
            }
            LazyColumn(Modifier.fillMaxWidth().heightIn(max = 300.dp)) {
                items(items, key = { it.videoPath }) { it ->
                    val on = it.videoPath in picked
                    Row(
                        Modifier.fillMaxWidth().clip(RoundedCornerShape(10.dp)).clickable { onToggle(it.videoPath) }.padding(vertical = 9.dp, horizontal = 4.dp),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Box(Modifier.size(22.dp).clip(CircleShape).background(if (on) Nimbus.Blue else Nimbus.SurfaceHigh), contentAlignment = Alignment.Center) {
                            if (on) Icon(Icons.Filled.Check, null, tint = Color.White, modifier = Modifier.size(15.dp))
                        }
                        Spacer(Modifier.width(12.dp))
                        Column(Modifier.weight(1f)) {
                            Text(it.label, color = if (on) Nimbus.Text else Nimbus.Dim, fontSize = 14.sp, fontWeight = FontWeight.SemiBold, maxLines = 1, overflow = TextOverflow.Ellipsis)
                            if (it.detail.isNotBlank()) Text(it.detail, color = Nimbus.Faint, fontSize = 12.sp, maxLines = 1, overflow = TextOverflow.Ellipsis)
                        }
                        Text(sizes[it.videoPath]?.let { n -> gbShort(n) } ?: if (sizing) "…" else "", color = Nimbus.Faint, fontSize = 12.sp)
                    }
                }
            }
        }
        if (plan.warning != null) {
            Spacer(Modifier.height(10.dp))
            Text(plan.warning, color = if (plan.blocked) Nimbus.Red else Nimbus.Dim, fontSize = 13.sp, lineHeight = 18.sp)
        }
        Spacer(Modifier.height(16.dp))
        WideButton(plan.button, Icons.Outlined.FileDownload, true, Modifier.fillMaxWidth(), enabled = !plan.blocked, onClick = onConfirm)
        Spacer(Modifier.height(4.dp))
        TextButton(onClick = onCancel, modifier = Modifier.fillMaxWidth()) { Text("Not now", color = Nimbus.Dim) }
    }
}

/** Always shown before a download starts. Sizes come from the server; nothing is queued until Download is pressed. */
@Composable
fun DownloadConfirmSheet(title: String, titleId: String, show: Boolean, art: String?, items: List<DownloadItem>, onDismiss: () -> Unit) {
    val ctx = LocalContext.current
    val app = ctx.applicationContext as NimbusApp
    var picked by remember(items) { mutableStateOf(items.map { it.videoPath }.toSet()) }
    val sizes = remember(items) { mutableStateMapOf<String, Long?>() }
    var sizing by remember(items) { mutableStateOf(true) }
    val metered = remember { try { (ctx.getSystemService(Context.CONNECTIVITY_SERVICE) as ConnectivityManager).isActiveNetworkMetered } catch (e: Exception) { false } }
    LaunchedEffect(items) {
        val api = app.api
        items.forEach { sizes[it.videoPath] = try { api?.mediaSize(it.videoPath) } catch (e: Exception) { null } }
        sizing = false
    }
    // a centred card: a bottom sheet got cut off by the bottom of the screen on some phones
    androidx.compose.ui.window.Dialog(onDismissRequest = onDismiss, properties = androidx.compose.ui.window.DialogProperties(usePlatformDefaultWidth = false)) {
      androidx.compose.foundation.layout.BoxWithConstraints(
        Modifier.fillMaxSize().clickable(interactionSource = remember { androidx.compose.foundation.interaction.MutableInteractionSource() }, indication = null, onClick = onDismiss)
            .systemBarsPadding().padding(horizontal = 20.dp, vertical = 16.dp),
        contentAlignment = Alignment.Center,
      ) {
        val shape = RoundedCornerShape(20.dp)
        Box(
            Modifier.widthIn(max = if (maxWidth >= 600.dp) 480.dp else 420.dp).fillMaxWidth().heightIn(max = maxHeight * 0.8f).clip(shape).background(Nimbus.Surface).border(1.dp, Nimbus.Line, shape)
                .clickable(interactionSource = remember { androidx.compose.foundation.interaction.MutableInteractionSource() }, indication = null) { }
                .verticalScroll(rememberScrollState()).padding(top = 20.dp),
        ) {
        DownloadConfirmContent(
            title = title, show = show, items = items, picked = picked, sizes = sizes, sizing = sizing,
            free = app.downloads.freeBytes(), metered = metered, wifiOnly = app.session.current.flag("wifiOnly", true),
            onToggle = { p -> picked = if (p in picked) picked - p else picked + p },
            onAll = { all -> picked = if (all) items.map { it.videoPath }.toSet() else emptySet() },
            onConfirm = {
                items.filter { it.videoPath in picked }.forEach { app.downloads.start(it.videoPath, titleId, title, it.subtitle, art) }
                onDismiss()
            },
            onCancel = onDismiss,
        )
        }
      }
    }
}

/** Pause / resume / cancel / move up for one unfinished download on the Downloads page. */
@Composable
fun DownloadRowActions(d: Download, first: Boolean) {
    val app = LocalContext.current.applicationContext as NimbusApp
    if (d.done) return
    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(0.dp)) {
        if (!first) IconButton(onClick = { app.downloads.move(d.videoPath, true) }, modifier = Modifier.size(40.dp)) { Icon(Icons.Filled.KeyboardArrowUp, "Move up", tint = Nimbus.Faint, modifier = Modifier.size(22.dp)) }
        if (d.paused || d.error != null) IconButton(onClick = { app.downloads.resume(d.videoPath) }, modifier = Modifier.size(40.dp)) { Icon(Icons.Filled.PlayArrow, if (d.error != null) "Try again" else "Resume", tint = Nimbus.Text, modifier = Modifier.size(22.dp)) }
        else IconButton(onClick = { app.downloads.pause(d.videoPath) }, modifier = Modifier.size(40.dp)) { Icon(Icons.Filled.Pause, "Pause", tint = Nimbus.Text, modifier = Modifier.size(22.dp)) }
        IconButton(onClick = { app.downloads.delete(listOf(d.videoPath)) }, modifier = Modifier.size(40.dp)) { Icon(Icons.Filled.Close, "Cancel download", tint = Nimbus.Faint, modifier = Modifier.size(20.dp)) }
    }
}

/** "3 downloading · Pause all" above the list, when anything is unfinished. */
@Composable
fun DownloadQueueBar(modifier: Modifier = Modifier) {
    val app = LocalContext.current.applicationContext as NimbusApp
    val queue = app.downloads.items.value.filter { !it.done }
    if (queue.isEmpty()) return
    val running = queue.count { !it.paused && it.error == null }
    Row(modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
        Text(
            if (running > 0) "$running downloading" + (if (queue.size > running) "  ·  ${queue.size - running} paused" else "") else "${queue.size} paused",
            Modifier.weight(1f), color = Nimbus.Dim, fontSize = 13.sp,
        )
        if (running > 0) TextButton(onClick = { app.downloads.pauseAll() }) { Text("Pause all", color = Nimbus.Sky) }
        else TextButton(onClick = { app.downloads.resumeAll() }) { Text("Resume all", color = Nimbus.Sky) }
    }
}
