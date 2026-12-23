// You -> Linked devices and other owner/admin pages; talks to /api/link/* and related admin endpoints.

package app.nimbus.android.ui.admin

import app.nimbus.android.ui.tv.tvField
import android.content.Intent
import android.net.Uri
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.outlined.Devices
import androidx.compose.material.icons.outlined.Lock
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.platform.LocalClipboardManager
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import app.nimbus.android.data.*
import app.nimbus.android.ui.app
import app.nimbus.android.ui.main.Choice
import app.nimbus.android.ui.main.Group
import app.nimbus.android.ui.main.Hairline
import app.nimbus.android.ui.main.Item
import app.nimbus.android.ui.main.SubPage
import app.nimbus.android.ui.main.Toggle
import app.nimbus.android.ui.pin.PasswordDialog
import app.nimbus.android.ui.theme.Nimbus
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.*
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody

/* Owner / admin pages for running the server from the phone or tablet, matching the web's Settings cards:
   linked devices, parental limits, sign-in security, backups, server status, Prowlarr + VPN, remote access.
   Each one uses the same endpoints as the web, so the server's own permission checks decide what works. */

@Composable
private fun Note(text: String, red: Boolean = false) =
    Text(text, Modifier.padding(horizontal = 20.dp, vertical = 8.dp), color = if (red) Nimbus.Red else Nimbus.Faint, fontSize = 12.sp, lineHeight = 17.sp)

@Composable
private fun Line(title: String, detail: String? = null, red: Boolean = false) {
    Column(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 10.dp)) {
        Text(title, color = if (red) Nimbus.Red else Nimbus.Text, fontSize = 15.sp)
        if (!detail.isNullOrBlank()) Text(detail, color = Nimbus.Faint, fontSize = 13.sp, lineHeight = 17.sp)
    }
}

@Composable
private fun Pill(text: String, primary: Boolean = false, danger: Boolean = false, enabled: Boolean = true, onClick: () -> Unit) {
    Text(text, color = when { !enabled -> Nimbus.Faint; primary -> Color(0xFF0F1218); danger -> Nimbus.Red; else -> Nimbus.Text },
        fontSize = 13.sp, fontWeight = FontWeight.SemiBold,
        modifier = Modifier.clip(RoundedCornerShape(50)).background(if (primary && enabled) Color.White else Nimbus.SurfaceHigh)
            .clickable(enabled = enabled, onClick = onClick).padding(horizontal = 14.dp, vertical = 8.dp))
}

@Composable
private fun Pills(content: @Composable RowScope.() -> Unit) =
    Row(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 8.dp), horizontalArrangement = Arrangement.spacedBy(8.dp), content = content)

@Composable
private fun Sheet(title: String, subtitle: String? = null, done: String = "Done", onClose: () -> Unit, confirm: (@Composable () -> Unit)? = null, content: @Composable ColumnScope.() -> Unit) {
    AlertDialog(
        onDismissRequest = onClose, containerColor = Nimbus.SurfaceHigh,
        title = { Column { Text(title); if (subtitle != null) Text(subtitle, color = Nimbus.Dim, fontSize = 13.sp, lineHeight = 18.sp) } },
        text = { Column(Modifier.verticalScroll(rememberScrollState()), content = content) },
        confirmButton = { if (confirm != null) confirm() else TextButton(onClick = onClose) { Text(done) } },
        dismissButton = { if (confirm != null) TextButton(onClick = onClose) { Text("Cancel") } },
    )
}

@Composable
private fun Confirm(title: String, text: String, yes: String, danger: Boolean = true, onYes: () -> Unit, onNo: () -> Unit) {
    AlertDialog(onDismissRequest = onNo, containerColor = Nimbus.SurfaceHigh, title = { Text(title) }, text = { Text(text, color = Nimbus.Dim) },
        confirmButton = { TextButton(onClick = onYes) { Text(yes, color = if (danger) Nimbus.Red else Nimbus.Text) } },
        dismissButton = { TextButton(onClick = onNo) { Text("Cancel") } })
}

// Plain black on white (not themed) so any scanner reads it; null if the text can't be encoded.
private fun qrBitmap(text: String, size: Int = 560): android.graphics.Bitmap? = try {
    val m = com.google.zxing.qrcode.QRCodeWriter().encode(text, com.google.zxing.BarcodeFormat.QR_CODE, size, size)
    val px = IntArray(size * size) { i -> if (m.get(i % size, i / size)) 0xFF000000.toInt() else 0xFFFFFFFF.toInt() }
    android.graphics.Bitmap.createBitmap(px, size, size, android.graphics.Bitmap.Config.ARGB_8888)
} catch (e: Exception) { null }

@Composable
private fun Qr(text: String, sizeDp: Int = 200) {
    val bmp = remember(text) { qrBitmap(text) } ?: return
    Image(bmp.asImageBitmap(), "QR code", Modifier.size(sizeDp.dp).clip(RoundedCornerShape(12.dp)))
}

private fun size(b: Long?): String = when {
    b == null -> ""
    b >= 1_000_000_000_000L -> "%.1f TB".format(b / 1e12)
    b >= 1_000_000_000L -> if (b >= 10_000_000_000L) "${(b / 1e9).toInt()} GB" else "%.1f GB".format(b / 1e9)
    else -> "${maxOf(1L, b / 1_000_000L)} MB"
}

// Relative time for a server timestamp in seconds; older than a day shows the date instead.
private fun ago(t: Double?): String {
    if (t == null || t <= 0) return ""
    val s = maxOf(0.0, System.currentTimeMillis() / 1000.0 - t)
    return when {
        s < 90 -> "just now"; s < 3600 -> "${(s / 60).toInt()} min ago"; s < 86400 -> "${(s / 3600).toInt()} h ago"
        else -> java.text.SimpleDateFormat("d MMM", java.util.Locale.getDefault()).format(java.util.Date((t * 1000).toLong()))
    }
}

private fun JsonObject.objs(k: String): List<JsonObject> = this[k].arr().mapNotNull { it.obj() }

/* ------------------------------------------------------------------ Linked devices */

private fun counts(d: JsonObject): String {
    val f = d["films"].int() ?: 0; val s = d["shows"].int() ?: 0
    return listOfNotNull(if (f > 0) "$f film${if (f == 1) "" else "s"}" else null, if (s > 0) "$s show${if (s == 1) "" else "s"}" else null)
        .joinToString(" · ").ifEmpty { "Nothing shared yet" }
}

/** People & devices → Combine libraries: pool several Nimbus libraries into one (server: linked.py / linked.rs). */
@Composable
fun LinkedDevicesPage(onBack: () -> Unit) {
    val app = app()
    val scope = rememberCoroutineScope()
    var st by remember { mutableStateOf<JsonObject?>(null) }
    var msg by remember { mutableStateOf<Pair<String, Boolean>?>(null) }
    var code by remember { mutableStateOf("") }
    var shown by remember { mutableStateOf<JsonObject?>(null) }
    var unlinking by remember { mutableStateOf<JsonObject?>(null) }
    var granting by remember { mutableStateOf<JsonObject?>(null) }
    var sheet by remember { mutableStateOf<String?>(null) }     // sharing | hidden | downloads | selftest
    var busy by remember { mutableStateOf(false) }

    suspend fun load() { try { st = app.api?.get("/api/link/status"); if (msg?.second == true && msg?.first?.startsWith("Couldn") == true) msg = null } catch (e: Exception) { msg = (e.message ?: "Couldn't reach Nimbus") to true } }
    fun act(ok: String? = null, work: suspend () -> Unit) { scope.launch { busy = true; try { work(); if (ok != null) msg = ok to false } catch (e: Exception) { msg = (e.message ?: "That didn't work") to true }; busy = false; load() } }
    LaunchedEffect(Unit) { while (true) { if (unlinking == null && granting == null && sheet == null) load(); delay(4000) } }

    SubPage("Combine libraries", onBack, ready = st != null) {
        Note("Link Nimbus servers to pool their libraries, even across cities. Everything shows up as one library and each film plays from whichever device has it. Nothing is copied or moved.")
        val s = st
        if (s == null) { Text(if (msg == null) "Loading…" else "", Modifier.padding(20.dp), color = Nimbus.Dim) }
        else {
            val me = s["me"].obj()
            Group("This device") {
                Line(me?.s("name") ?: "This device", counts(me ?: JsonObject(emptyMap())) + (me?.get("free").long()?.let { " · ${size(it)} free" } ?: ""))
            }
            val reqs = s.objs("requests")
            if (reqs.isNotEmpty()) Group("Wants to link") {
                reqs.forEachIndexed { i, p ->
                    if (i > 0) Hairline()
                    Line(p.s("name") ?: "A device", "You'll each see the other's films and shows. You can unlink at any time." +
                        (p.s("check")?.let { "\nCheck that it shows $it too. If the numbers differ, decline." } ?: ""))
                    Pills {
                        Pill("Approve", primary = true, enabled = !busy) { act("Linked with ${p.s("name")}.") { app.api?.post("/api/link/approve", buildJsonObject { put("id", p.s("id") ?: "") }) } }
                        Pill("Decline", enabled = !busy) { act { app.api?.post("/api/link/decline", buildJsonObject { put("id", p.s("id") ?: "") }) } }
                    }
                }
            }
            val peers = s.objs("peers")
            Group("Linked") {
                if (peers.isEmpty()) Line("None yet", "Link with a code below, or pick a device found on your Wi-Fi.")
                peers.forEachIndexed { i, p ->
                    if (i > 0) Hairline()
                    val pend = p.s("status") != "active"
                    val via = when (p.s("via")) { "lan" -> "Same Wi-Fi"; "tailscale" -> "Tailscale"; "internet" -> "Internet"; else -> "Offline" }
                    Line("${p.s("name") ?: "Device"}  ·  ${if (pend) "Waiting for approval" else via}",
                        if (pend) "Open Nimbus there and press Approve." + (p.s("check")?.let { " It should show the number $it." } ?: "")
                        else counts(p) + (p["free"].long()?.let { " · ${size(it)} free" } ?: ""))
                    Pills {
                        if (!pend) {
                            Pill("Who may save here") { granting = p }
                            Pill("Hide its library") { act("Hidden. Restore it under Hidden from this library.") { app.api?.post("/api/link/hide", buildJsonObject { put("peer", p.s("id") ?: "") }) } }
                        }
                        Pill(if (pend) "Cancel" else "Unlink", danger = !pend) { unlinking = p }
                    }
                }
            }
            val nearby = s.objs("nearby")
            if (nearby.isNotEmpty()) Group("Found on your Wi-Fi") {
                nearby.forEachIndexed { i, p ->
                    if (i > 0) Hairline()
                    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                        Box(Modifier.weight(1f)) { Line(p.s("name") ?: "Device", "Not linked yet") }
                        Box(Modifier.padding(end = 12.dp)) { Pill("Link", primary = true, enabled = !busy) { act("Asked ${p.s("name")}. Open Nimbus there and press Approve.") { app.api?.post("/api/link/connect", buildJsonObject { put("id", p.s("id") ?: "") }) } } }
                    }
                }
            }
            Group("Add a device") {
                Column(Modifier.padding(16.dp)) {
                    OutlinedTextField(value = code, onValueChange = { code = it.take(120) }, singleLine = true, label = { Text("6-digit code or link from the other device") },
                        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Ascii), modifier = Modifier.tvField().fillMaxWidth())
                    Spacer(Modifier.height(10.dp))
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        Pill("Link", primary = true, enabled = code.isNotBlank() && !busy) {
                            msg = "Looking for the other device…" to false
                            act { val r = app.api?.post("/api/link/join", buildJsonObject { put("code", code.trim()) }); code = ""; msg = "Linked with ${r?.get("peer").obj()?.s("name") ?: "it"}. Its films and shows are joining your library now." to false }
                        }
                        Pill("Show this device's code") { act { shown = app.api?.post("/api/link/code", JsonObject(emptyMap())) } }
                    }
                }
            }
            Group("More") {
                Item(Icons.Outlined.Devices, "What this device shares", "Leave titles or folders out") { sheet = "sharing" }
                Hairline(); Item(Icons.Outlined.Devices, "Hidden from this library") { sheet = "hidden" }
                Hairline(); Item(Icons.Outlined.Devices, "Downloads", "Where new downloads are saved") { sheet = "downloads" }
                Hairline(); Item(Icons.Outlined.Devices, "Can't see your other device?", "Check this device") { sheet = "selftest" }
            }
        }
        msg?.let { Note(it.first, red = it.second) }
    }

    shown?.let { c -> LinkCodeSheet(c) { shown = null } }
    unlinking?.let { p ->
        val pend = p.s("status") != "active"
        Confirm(if (pend) "Cancel the link?" else "Unlink ${p.s("name")}?", if (pend) "The request to ${p.s("name")} is withdrawn." else "Its films and shows are no longer listed here. Nothing is deleted on either device.",
            if (pend) "Cancel link" else "Unlink", onYes = { unlinking = null; act(if (pend) null else "Unlinked ${p.s("name")}.") { app.api?.post("/api/link/remove", buildJsonObject { put("id", p.s("id") ?: "") }) } }, onNo = { unlinking = null })
    }
    granting?.let { p ->
        var users by remember(p) { mutableStateOf((p["grants"].obj()?.get("users").arr().mapNotNull { it.str() }).joinToString(", ")) }
        Sheet("Who may save here", "People on ${p.s("name")} who may save new downloads to this device", onClose = { granting = null }, confirm = {
            TextButton(onClick = {
                val list = users.split(",").map { it.trim() }.filter { it.isNotEmpty() }
                granting = null
                act(if (list.isEmpty()) "Nobody from that device can save downloads here." else "${list.joinToString(", ")} can now save downloads here.") {
                    app.api?.post("/api/link/grant", buildJsonObject { put("id", p.s("id") ?: ""); put("users", JsonArray(list.map { JsonPrimitive(it) })) })
                }
            }) { Text("Save") }
        }) {
            OutlinedTextField(value = users, onValueChange = { users = it }, label = { Text("Nimbus names, separated by commas") }, modifier = Modifier.tvField().fillMaxWidth())
            Spacer(Modifier.height(8.dp))
            Text("Everyone on ${p.s("name")} can watch and download what you share. Nobody there can delete or change your files.", color = Nimbus.Dim, fontSize = 13.sp, lineHeight = 18.sp)
        }
    }
    when (sheet) {
        "sharing" -> SharingSheet(st) { sheet = null }
        "hidden" -> HiddenSheet { sheet = null }
        "downloads" -> st?.let { LinkDownloadsSheet(it) { sheet = null; scope.launch { load() } } }
        "selftest" -> SelfTestSheet { sheet = null }
    }
}

@Composable
private fun LinkCodeSheet(c: JsonObject, onClose: () -> Unit) {
    val clip = LocalClipboardManager.current
    var left by remember { mutableStateOf(0L) }
    LaunchedEffect(c) { while (true) { left = maxOf(0L, (c["expires"].long() ?: 0L) - System.currentTimeMillis() / 1000); if (left == 0L) break; delay(1000) } }
    Sheet("Link another device", onClose = onClose) {
        Text("On the other device open Settings → People & devices → Combine libraries and type", color = Nimbus.Dim, fontSize = 13.sp, lineHeight = 18.sp)
        Spacer(Modifier.height(10.dp))
        Text(c.s("code") ?: "", color = Nimbus.Text, fontSize = 34.sp, fontWeight = FontWeight.Black, letterSpacing = 4.sp)
        Text(if (left > 0) "Good for ${left / 60}:${"%02d".format(left % 60)}" else "Run out. Close this and ask for a new code.", color = Nimbus.Faint, fontSize = 12.sp, lineHeight = 16.sp)
        c.s("link")?.let { link ->
            Spacer(Modifier.height(12.dp))
            Box(Modifier.fillMaxWidth(), contentAlignment = Alignment.Center) { Qr(link) }
            Spacer(Modifier.height(8.dp))
            TextButton(onClick = { clip.setText(AnnotatedString(link)) }) { Text("Copy link instead") }
        }
        if (c["openedLan"].bool()) Text("Turned on home Wi-Fi access so the other device can reach this one.", color = Nimbus.Faint, fontSize = 12.sp, lineHeight = 16.sp)
    }
}

@Composable
private fun SharingSheet(st: JsonObject?, onClose: () -> Unit) {
    val app = app()
    val scope = rememberCoroutineScope()
    var v by remember { mutableStateOf<JsonObject?>(null) }
    var err by remember { mutableStateOf<String?>(null) }
    var picking by remember { mutableStateOf<String?>(null) }   // scope id
    suspend fun load() { try { v = app.api?.get("/api/link/sharing"); err = null } catch (e: Exception) { err = e.message } }
    fun post(body: JsonObject) { scope.launch { try { app.api?.post("/api/link/sharing", body) } catch (e: Exception) { err = e.message }; load() } }
    LaunchedEffect(Unit) { load() }
    Sheet("What this device shares", "Left-out titles never appear on the other device and can't be played from it.", onClose = onClose) {
        val x = v
        if (x == null) Text(err ?: "Loading…", color = if (err != null) Nimbus.Red else Nimbus.Dim)
        else {
            val active = st?.objs("peers")?.filter { it.s("status") == "active" } ?: emptyList()
            val scopes = listOf(Triple("all", "Every linked device", x["all"].obj())) +
                active.map { p -> Triple(p.s("id") ?: "", "Only ${p.s("name")}", x["peers"].obj()?.get(p.s("id") ?: "").obj()) }
            scopes.forEach { (id, label, sc0) ->
                val sc = sc0 ?: buildJsonObject { put("mode", "all") }
                val only = sc.s("mode") == "only"
                val list = sc.objs(if (only) "only" else "exclude")
                Spacer(Modifier.height(12.dp))
                Text(label, color = Nimbus.Text, fontWeight = FontWeight.SemiBold)
                Choice("", listOf("all" to "Everything except…", "only" to "Only…"), if (only) "only" else "all") { m -> post(buildJsonObject { put("scope", id); put("mode", m) }) }
                if (list.isEmpty()) Text(if (only) "Nothing picked yet, so nothing is shared." else "Nothing left out.", color = Nimbus.Faint, fontSize = 13.sp)
                list.forEach { it2 ->
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Text((it2.s("title") ?: "") + when (it2.s("type")) { "folder" -> "  · folder"; "show" -> "  · show"; else -> "" }, Modifier.weight(1f), color = Nimbus.Text, fontSize = 14.sp)
                        TextButton(onClick = { post(buildJsonObject { put("scope", id); put("remove", it2.s("id") ?: "") }) }) { Text(if (only) "Remove" else "Share again") }
                    }
                }
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Pill(if (only) "Add a title or folder" else "Leave something out") { picking = id }
                    if (list.isNotEmpty() || only) Pill("Share everything again") { post(buildJsonObject { put("scope", id); put("reset", true) }) }
                }
            }
        }
    }
    picking?.let { id ->
        val x = v
        var q by remember { mutableStateOf("") }
        val opts = remember(x) {
            (x?.objs("folders")?.map { (it.s("id") ?: "") to "Folder: ${it.s("title")}" } ?: emptyList()) +
                (x?.objs("titles")?.map { (it.s("id") ?: "") to ((it.s("title") ?: "") + (it["year"].int()?.let { y -> " ($y)" } ?: "") + if (it.s("type") == "show") " — show" else "") } ?: emptyList())
        }
        Sheet("Pick a title or folder", onClose = { picking = null }) {
            OutlinedTextField(value = q, onValueChange = { q = it }, singleLine = true, label = { Text("Search") }, modifier = Modifier.tvField().fillMaxWidth())
            opts.filter { q.isBlank() || it.second.contains(q, ignoreCase = true) }.take(60).forEach { (oid, label) ->
                Text(label, Modifier.fillMaxWidth().clickable { picking = null; post(buildJsonObject { put("scope", id); put("add", oid) }) }.padding(vertical = 10.dp), color = Nimbus.Text)
            }
        }
    }
}

@Composable
private fun HiddenSheet(onClose: () -> Unit) {
    val app = app()
    val scope = rememberCoroutineScope()
    var v by remember { mutableStateOf<JsonObject?>(null) }
    var err by remember { mutableStateOf<String?>(null) }
    suspend fun load() { try { v = app.api?.get("/api/link/hidden"); err = null } catch (e: Exception) { err = e.message } }
    fun restore(body: JsonObject) { scope.launch { try { app.api?.post("/api/link/unhide", body) } catch (e: Exception) { err = e.message }; load() } }
    LaunchedEffect(Unit) { load() }
    Sheet("Hidden from this library", "Titles from linked devices hidden with “Hide from my library”. Nothing is deleted.", onClose = onClose) {
        val x = v
        if (x == null) Text(err ?: "Loading…", color = if (err != null) Nimbus.Red else Nimbus.Dim)
        else {
            val rows = x.objs("mine").map { it to false } + x.objs("everyone").map { it to true }
            if (rows.isEmpty()) Text("Nothing hidden.", color = Nimbus.Faint)
            rows.forEach { (h, every) ->
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text((h.s("title") ?: "") + (h.s("device")?.let { "  · $it" } ?: "") + if (every) "  · for everyone" else "", Modifier.weight(1f), color = Nimbus.Text, fontSize = 14.sp)
                    TextButton(onClick = { restore(buildJsonObject { if (h.s("peer") != null) put("peer", h.s("peer")!!) else put("id", h.s("id") ?: ""); if (every) put("everyone", true) }) }) { Text("Restore") }
                }
            }
            if (rows.isNotEmpty()) TextButton(onClick = { scope.launch { try { app.api?.post("/api/link/unhide", buildJsonObject { put("all", true) }); try { app.api?.post("/api/link/unhide", buildJsonObject { put("all", true); put("everyone", true) }) } catch (_: Exception) {} } catch (e: Exception) { err = e.message }; load() } }) { Text("Restore everything") }
            err?.let { Text(it, color = Nimbus.Red, fontSize = 13.sp) }
        }
    }
}

@Composable
private fun LinkDownloadsSheet(st: JsonObject, onClose: () -> Unit) {
    val app = app()
    val scope = rememberCoroutineScope()
    val set0 = st["settings"].obj()
    var noDl by remember { mutableStateOf(set0?.get("noDownloads").bool()) }
    var hideOff by remember { mutableStateOf(set0?.get("hideOffline").bool()) }
    var targets by remember { mutableStateOf<JsonObject?>(null) }
    var err by remember { mutableStateOf<String?>(null) }
    fun save(body: JsonObject) { scope.launch { try { app.api?.post("/api/link/settings", body); err = null } catch (e: Exception) { err = e.message } } }
    LaunchedEffect(Unit) { targets = try { app.api?.get("/api/link/targets") } catch (e: Exception) { null } }
    Sheet("Downloads", onClose = onClose) {
        Toggle("Don't store downloads on this device", null, noDl) { noDl = it; save(buildJsonObject { put("noDownloads", it) }) }
        Toggle("Hide titles from devices that are offline", null, hideOff) { hideOff = it; save(buildJsonObject { put("hideOffline", it) }) }
        targets?.let { t ->
            val list = t.objs("targets")
            var cur by remember(t) { mutableStateOf(t.s("default") ?: "") }
            if (list.size >= 2) Choice("Save new downloads to", list.map { (it.s("id") ?: "") to ((it.s("name") ?: "") + if (it["here"].bool()) " (this device)" else "") }, cur) { id ->
                cur = id; save(buildJsonObject { put("defaultTarget", id) })
            }
        }
        st.objs("activity").take(6).forEach { a ->
            Text(when (a.s("kind")) {
                "sent" -> "Sent “${a.s("title") ?: "a download"}” to ${a.s("device")}"
                "add" -> "${a.s("user")} on ${a.s("device")} saved “${a.s("title") ?: "a download"}” here"
                else -> "Refused a download from ${a.s("user")} on ${a.s("device")}"
            }, color = Nimbus.Faint, fontSize = 12.sp, lineHeight = 16.sp)
        }
        err?.let { Text(it, color = Nimbus.Red, fontSize = 13.sp) }
    }
}

@Composable
private fun SelfTestSheet(onClose: () -> Unit) {
    val app = app()
    var v by remember { mutableStateOf<JsonObject?>(null) }
    var err by remember { mutableStateOf<String?>(null) }
    var run by remember { mutableStateOf(0) }
    LaunchedEffect(run) { v = null; err = null; try { v = app.api?.get("/api/link/selftest") } catch (e: Exception) { err = e.message } }
    Sheet("Can't see your other device?", onClose = onClose) {
        val x = v
        if (x == null) Text(err ?: "Checking this device…", color = if (err != null) Nimbus.Red else Nimbus.Dim)
        else {
            x.objs("checks").forEach { c ->
                Text((if (c["ok"].bool()) "✓ " else "✕ ") + (c.s("title") ?: ""), color = if (c["ok"].bool()) Nimbus.Text else Nimbus.Red, fontSize = 14.sp)
                c.s("fix")?.let { Text(it, Modifier.padding(start = 18.dp, bottom = 4.dp), color = Nimbus.Faint, fontSize = 12.sp, lineHeight = 16.sp) }
            }
            Spacer(Modifier.height(8.dp))
            Text(if (x["ok"].bool()) "This device looks fine. Run the same check on the other device, or link with a code." else "Fix the lines marked ✕, then check again.", color = Nimbus.Dim, fontSize = 13.sp, lineHeight = 18.sp)
            TextButton(onClick = { run++ }) { Text("Check again") }
        }
    }
}

/* ------------------------------------------------------------------ Parental limits */

private val LADDER = listOf("U" to "Suitable for all", "PG" to "Parental guidance", "12" to "12 and over", "15" to "15 and over", "18" to "Adults only")

// One-word summary for the list: a max rating (or PG when only kids mode is on) wins; a block list or hide-unrated shows as Custom.
private fun limitLabel(rules: JsonObject?): String {
    if (rules == null) return "No limits"
    val lim = rules.s("maxRating") ?: if (rules["kids"].bool()) "PG" else null
    return when {
        lim != null -> "Up to $lim"
        rules["block"].arr().isNotEmpty() || rules["hideUnrated"].bool() -> "Custom"
        else -> "No limits"
    }
}

private class Target(val label: String, val profileId: String?, val userId: String?, val rules: JsonObject?, val isProfile: Boolean)

/** People & devices → Parental controls: age-rating limits, kids mode, always-allowed / always-blocked titles and
    profile PINs, for your own profiles and for everyone ranked below you (server: parental.py / parental.rs). */
@Composable
fun ParentalLimitsPage(onBack: () -> Unit) {
    val app = app()
    var mine by remember { mutableStateOf<JsonObject?>(null) }
    var others by remember { mutableStateOf<List<Pair<Member, JsonObject>>>(emptyList()) }
    var err by remember { mutableStateOf<String?>(null) }
    var editing by remember { mutableStateOf<Target?>(null) }
    var reload by remember { mutableStateOf(0) }
    LaunchedEffect(reload) {
        try { mine = app.api?.get("/api/parental"); err = null } catch (e: Exception) { err = e.message }
        val me = mine?.get("user").obj()?.s("id")
        val people = try { app.api?.members() ?: emptyList() } catch (e: Exception) { emptyList() }
        others = people.filter { it.id != me && !it.pending }.mapNotNull { m ->
            try { app.api?.get("/api/parental?user=${enc(m.id)}")?.let { m to it } } catch (e: Exception) { null }     // 403 = ranked above you
        }
    }
    SubPage("Parental controls", onBack, ready = mine != null || err != null) {
        Note("Limits hide titles everywhere: rows, search, links and downloads. A profile PIN is needed to leave a limited profile or change its limits.")
        mine?.let { m ->
            Group("Your profiles") {
                val ps = m.objs("profiles")
                if (ps.isEmpty()) Line("No profiles yet")
                ps.forEachIndexed { i, p ->
                    if (i > 0) Hairline()
                    Item(Icons.Outlined.Lock, p.s("name") ?: "Profile", limitLabel(p["rules"].obj())) { editing = Target(p.s("name") ?: "Profile", p.s("id"), null, p["rules"].obj(), true) }
                }
            }
        }
        others.forEach { (mem, j) ->
            Group(mem.name.ifBlank { "Someone" }) {
                if (j["canEditAccount"].bool()) {
                    val r = j["user"].obj()?.get("rules").obj()
                    Item(Icons.Outlined.Lock, "Whole account", limitLabel(r)) { editing = Target(mem.name, null, mem.id, r, false) }
                    Hairline()
                }
                val ps = j.objs("profiles")
                if (ps.isEmpty()) Line("No profiles yet")
                ps.forEachIndexed { i, p ->
                    if (i > 0) Hairline()
                    Item(Icons.Outlined.Lock, p.s("name") ?: "Profile", limitLabel(p["rules"].obj())) { editing = Target(p.s("name") ?: "Profile", p.s("id"), null, p["rules"].obj(), true) }
                }
            }
        }
        if (mine == null && err == null) Text("Loading…", Modifier.padding(20.dp), color = Nimbus.Dim)
        err?.let { Note(it, red = true) }
    }
    editing?.let { t -> ParentalEditor(t, onClose = { editing = null }, onSaved = { editing = null; reload++ }) }
}

// Edits one profile's or account's limits. Changing a profile that has a PIN makes the server answer 403 about the PIN;
// then askPin collects the current PIN and save() is run again with it.
@Composable
private fun ParentalEditor(t: Target, onClose: () -> Unit, onSaved: () -> Unit) {
    val app = app()
    val scope = rememberCoroutineScope()
    val r = t.rules
    var maxRating by remember { mutableStateOf(r?.s("maxRating")) }
    var kids by remember { mutableStateOf(r?.get("kids").bool()) }
    var hideUnrated by remember { mutableStateOf<Boolean?>(r?.get("hideUnrated")?.let { if (it is JsonNull) null else it.bool() }) }
    val allow = remember { mutableStateListOf<JsonObject>().apply { addAll(r?.objs("allow") ?: emptyList()) } }
    val block = remember { mutableStateListOf<JsonObject>().apply { addAll(r?.objs("block") ?: emptyList()) } }
    var pin by remember { mutableStateOf("") }
    var clearPin by remember { mutableStateOf(false) }
    var err by remember { mutableStateOf<String?>(null) }
    var askPin by remember { mutableStateOf(false) }
    var picker by remember { mutableStateOf<String?>(null) }   // allow | block
    var saving by remember { mutableStateOf(false) }

    fun body(currentPin: String?): JsonObject = buildJsonObject {
        if (t.isProfile) put("profile", t.profileId ?: "") else put("user", t.userId ?: "")
        if (maxRating != null) put("maxRating", maxRating) else put("maxRating", JsonNull)
        put("kids", kids)
        if (hideUnrated != null) put("hideUnrated", hideUnrated!!) else put("hideUnrated", JsonNull)
        put("allow", JsonArray(allow.toList())); put("block", JsonArray(block.toList()))
        if (t.isProfile) { if (pin.isNotBlank()) put("pin", pin.trim()); if (clearPin) put("clearPin", true); if (currentPin != null) put("currentPin", currentPin) }
    }
    fun save(currentPin: String? = null) {
        if (t.isProfile && pin.isNotBlank() && !Regex("^\\d{4,8}$").matches(pin.trim())) { err = "A PIN is 4 to 8 digits"; return }
        saving = true; err = null
        scope.launch {
            try { app.api?.post(if (t.isProfile) "/api/parental/profile" else "/api/parental/user", body(currentPin)); onSaved() }
            catch (e: ApiException) { if (t.isProfile && e.code == 403 && (e.message ?: "").contains("pin", true) && currentPin == null) askPin = true else err = e.message }
            catch (e: Exception) { err = e.message }
            saving = false
        }
    }
    Sheet("Parental controls", if (t.isProfile) "Profile: ${t.label}" else "Account: ${t.label} — applies to all of their profiles", onClose = onClose,
        confirm = { TextButton(enabled = !saving, onClick = { save() }) { Text("Save") } }) {
        Text("Highest age rating", color = Nimbus.Text, fontWeight = FontWeight.SemiBold)
        Text("Anything rated above this is hidden everywhere and can't be opened, even from a link.", color = Nimbus.Faint, fontSize = 12.sp, lineHeight = 16.sp)
        Choice("", LADDER.map { it.first to it.first } + ("" to "No limit"), maxRating ?: "") { maxRating = it.ifEmpty { null } }
        LADDER.firstOrNull { it.first == maxRating }?.let { Text(it.second, color = Nimbus.Faint, fontSize = 12.sp, lineHeight = 16.sp) }
        Toggle("Kids mode", "Limits to PG unless you pick a rating above, and hides unrated titles.", kids) { kids = it }
        Toggle("Hide titles with no age rating", "Home videos and anything TMDB has no certificate for.", hideUnrated ?: kids) { hideUnrated = it }
        listOf("allow" to (allow to "Always allowed"), "block" to (block to "Always blocked")).forEach { (k, v) ->
            val (list, label) = v
            Spacer(Modifier.height(10.dp))
            Text(label, color = Nimbus.Text, fontWeight = FontWeight.SemiBold)
            Text(if (k == "allow") "Shown even if their rating is above the limit." else "Hidden whatever their rating.", color = Nimbus.Faint, fontSize = 12.sp, lineHeight = 16.sp)
            list.forEach { e ->
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text((e.s("title") ?: e.s("key") ?: "") + (e["year"].int()?.let { "  ($it)" } ?: ""), Modifier.weight(1f), color = Nimbus.Text, fontSize = 14.sp)
                    TextButton(onClick = { list.remove(e) }) { Text("Remove") }
                }
            }
            TextButton(onClick = { picker = k }) { Text(if (k == "allow") "Add a title to allow" else "Add a title to block") }
        }
        if (t.isProfile) {
            Spacer(Modifier.height(10.dp))
            Text("Profile PIN", color = Nimbus.Text, fontWeight = FontWeight.SemiBold)
            val has = r?.get("hasPin").bool()
            Text("Needed to leave this profile or change these controls. " + if (has) "A PIN is set." else "No PIN yet — without one, anyone can switch to another profile.", color = Nimbus.Faint, fontSize = 12.sp, lineHeight = 16.sp)
            OutlinedTextField(value = pin, onValueChange = { pin = it.filter(Char::isDigit).take(8) }, singleLine = true, label = { Text(if (has) "New PIN" else "Set a PIN (4–8 digits)") },
                visualTransformation = PasswordVisualTransformation(), keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.NumberPassword), modifier = Modifier.tvField().fillMaxWidth())
            if (has) Toggle("Remove the PIN", null, clearPin) { clearPin = it }
        }
        err?.let { Text(it, color = Nimbus.Red, fontSize = 13.sp, modifier = Modifier.padding(top = 8.dp)) }
    }
    if (askPin) {
        var cur by remember { mutableStateOf("") }
        AlertDialog(onDismissRequest = { askPin = false }, containerColor = Nimbus.SurfaceHigh, title = { Text("Enter the current PIN") },
            text = { Column { Text("Changing the controls on ${t.label} needs its PIN.", color = Nimbus.Dim)
                OutlinedTextField(modifier = Modifier.tvField(), value = cur, onValueChange = { cur = it.filter(Char::isDigit).take(8) }, singleLine = true, visualTransformation = PasswordVisualTransformation(),
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.NumberPassword)) } },
            confirmButton = { TextButton(onClick = { askPin = false; save(cur) }) { Text("Save") } },
            dismissButton = { TextButton(onClick = { askPin = false }) { Text("Cancel") } })
    }
    picker?.let { k ->
        TitlePicker(onPick = { o -> val list = if (k == "allow") allow else block; if (list.none { it.s("key") == o.s("key") }) list.add(o); picker = null }, onClose = { picker = null })
    }
}

@Composable
private fun TitlePicker(onPick: (JsonObject) -> Unit, onClose: () -> Unit) {
    val app = app()
    var q by remember { mutableStateOf("") }
    var results by remember { mutableStateOf<List<JsonObject>>(emptyList()) }
    LaunchedEffect(q) {
        if (q.trim().length < 2) { results = emptyList(); return@LaunchedEffect }
        delay(250)
        results = try { app.api?.get("/api/catalog/search?q=${enc(q.trim())}")?.objs("results")?.take(12) ?: emptyList() } catch (e: Exception) { emptyList() }
    }
    Sheet("Find a title", onClose = onClose) {
        OutlinedTextField(value = q, onValueChange = { q = it }, singleLine = true, label = { Text("Title") }, modifier = Modifier.tvField().fillMaxWidth())
        results.forEach { t ->
            val tmdb = t["tmdbId"].int()
            val show = t.s("type") == "show"
            val key = if (tmdb != null) "${if (show) "show" else "movie"}:$tmdb" else "lib:${t.s("id")}"
            Text("${t.s("title")}  ${t["year"].int() ?: ""} · ${if (show) "Show" else "Film"}", Modifier.fillMaxWidth().clickable {
                onPick(buildJsonObject { put("key", key); put("title", t.s("title") ?: ""); t["year"].int()?.let { put("year", it) } })
            }.padding(vertical = 10.dp), color = Nimbus.Text)
        }
        if (q.trim().length >= 2 && results.isEmpty()) Text("Nothing found yet", color = Nimbus.Faint)
    }
}

/* ------------------------------------------------------------------ Sign-in security (every signed-in person) */

/** You → Sign-in security: two-factor sign-in with an authenticator app, recovery codes, and recent sign-ins to your
    account with "Not you? Sign it out" (server: security.py / security.rs). */
@Composable
fun SecurityPage(onBack: () -> Unit) {
    val app = app()
    val ctx = LocalContext.current
    val clip = LocalClipboardManager.current
    val scope = rememberCoroutineScope()
    var tfa by remember { mutableStateOf<JsonObject?>(null) }
    var notices by remember { mutableStateOf<List<JsonObject>?>(null) }
    var msg by remember { mutableStateOf<Pair<String, Boolean>?>(null) }
    var pw by remember { mutableStateOf<String?>(null) }        // on | off | recovery
    var pwErr by remember { mutableStateOf<String?>(null) }
    var busy by remember { mutableStateOf(false) }
    var enrol by remember { mutableStateOf<JsonObject?>(null) }
    var codes by remember { mutableStateOf<List<String>?>(null) }
    var revoking by remember { mutableStateOf<JsonObject?>(null) }

    suspend fun load() {
        try { tfa = app.api?.get("/api/auth/2fa") } catch (e: Exception) { msg = (e.message ?: "") to true }
        try {
            val nj = app.api?.get("/api/auth/notices"); notices = nj?.objs("notices") ?: emptyList()
            if ((nj?.get("unseen").int() ?: 0) > 0 || nj?.get("unseen").bool() == true) try { app.api?.post("/api/auth/notices/seen", JsonObject(emptyMap())) } catch (_: Exception) {}
        } catch (e: Exception) { notices = emptyList() }
    }
    LaunchedEffect(Unit) { load() }

    SubPage("Sign-in security", onBack, ready = tfa != null) {
        val t = tfa
        Group("Two-factor sign-in") {
            if (t == null) Line("Loading…")
            else if (t["enabled"].bool()) {
                val left = t["recoveryLeft"].int() ?: 0
                Line("On", "Signing in with your password also asks for a 6-digit code from your authenticator app. $left recovery code${if (left == 1) "" else "s"} left.")
                Pills { Pill("New recovery codes") { pwErr = null; pw = "recovery" }; Pill("Turn off", danger = true) { pwErr = null; pw = "off" } }
            } else {
                Line("Off", "Add a second step when signing in with your password: a 6-digit code from an authenticator app (Google Authenticator, 1Password, Aegis…). Recommended if this server is reachable from the internet.")
                Pills { Pill("Turn on two-factor", primary = true) { pwErr = null; pw = "on" } }
            }
            if (t != null && t["canRequire"].bool()) {
                Hairline()
                Toggle("Require two-factor from the internet", "For everyone who signs in from outside your home network. Pairing with a code still works.", t["requireInternet"].bool()) { on ->
                    scope.launch { try { tfa = app.api?.post("/api/auth/2fa/policy", buildJsonObject { put("requireInternet", on) }); msg = "Saved." to false } catch (e: Exception) { msg = (e.message ?: "") to true } }
                }
            }
        }
        Group("Recent sign-ins") {
            val ns = notices
            if (ns == null) Line("Loading…")
            else if (ns.isEmpty()) Line("Nothing yet", "New sign-ins to your account show up here and on your other devices.")
            ns?.take(12)?.forEachIndexed { i, n ->
                if (i > 0) Hairline()
                val via = when (n.s("via")) { "local" -> "this computer"; "lan" -> "home network"; "tailscale" -> "Tailscale"; "internet" -> "internet"; else -> n.s("via") ?: "" }
                val how = when (n.s("how")) { "password" -> "signed in with the password"; "code" -> "paired with a code"; "invite" -> "joined with an invite"; "setup" -> "set up the server"; else -> "signed in" }
                Line((n.s("name") ?: "Device") + (if (n["thisDevice"].bool()) "  · this device" else "") + (if (n["new"].bool()) "  · new" else ""),
                    listOf(n.s("platform") ?: "", how, via, ago(n["t"].dbl())).filter { it.isNotBlank() }.joinToString(" · ") + if (!n["active"].bool()) " · signed out" else "")
                if (n["active"].bool() && !n["thisDevice"].bool()) Pills { Pill("Not you? Sign it out", danger = true) { revoking = n } }
            }
        }
        msg?.let { Note(it.first, red = it.second) }
    }

    pw?.let { which ->
        val (title, text, cta) = when (which) {
            "on" -> Triple("Turn on two-factor sign-in", "First, confirm it's you.", "Continue")
            "off" -> Triple("Turn off two-factor sign-in", "Your password alone will be enough to sign in again.", "Turn off")
            else -> Triple("New recovery codes", "Your old recovery codes stop working.", "Make new codes")
        }
        PasswordDialog(title, text, cta, danger = which == "off", busy = busy, error = pwErr, onSubmit = { p ->
            busy = true; pwErr = null
            scope.launch {
                try {
                    when (which) {
                        "on" -> { enrol = app.api?.post("/api/auth/2fa/begin", buildJsonObject { put("password", p) }); pw = null }
                        "off" -> { tfa = app.api?.post("/api/auth/2fa/disable", buildJsonObject { put("password", p) }); pw = null; msg = "Two-factor sign-in is off." to false }
                        else -> { val r = app.api?.post("/api/auth/2fa/recovery", buildJsonObject { put("password", p) }); tfa = r; codes = r?.get("recoveryCodes").arr().mapNotNull { it.str() }; pw = null }
                    }
                } catch (e: Exception) { pwErr = e.message }
                busy = false
            }
        }, onCancel = { pw = null })
    }
    enrol?.let { b ->
        var code by remember { mutableStateOf("") }
        var err by remember { mutableStateOf<String?>(null) }
        Sheet("Scan with your authenticator app", onClose = { enrol = null }, confirm = {
            TextButton(enabled = code.filter(Char::isDigit).length == 6, onClick = {
                scope.launch {
                    try { val r = app.api?.post("/api/auth/2fa/enable", buildJsonObject { put("code", code) }); tfa = r; codes = r?.get("recoveryCodes").arr().mapNotNull { it.str() }; enrol = null; msg = "Two-factor sign-in is on." to false }
                    catch (e: Exception) { err = e.message }
                }
            }) { Text("Turn on") }
        }) {
            b.s("uri")?.let { uri ->
                Box(Modifier.fillMaxWidth(), contentAlignment = Alignment.Center) { Qr(uri) }
                TextButton(onClick = { try { ctx.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(uri))) } catch (e: Exception) { err = "No authenticator app on this device handles the link. Scan the code or type the key." } }) { Text("Open in an authenticator app on this device") }
            }
            Text("Can't scan? Enter this key by hand:", color = Nimbus.Dim, fontSize = 13.sp, lineHeight = 18.sp)
            Text(b.s("secretPretty") ?: "", Modifier.clickable { clip.setText(AnnotatedString(b.s("secret") ?: "")) }.padding(vertical = 6.dp), color = Nimbus.Text, fontFamily = FontFamily.Monospace, fontSize = 15.sp)
            OutlinedTextField(value = code, onValueChange = { code = it.filter { c -> c.isDigit() || c == ' ' }.take(7) }, singleLine = true, label = { Text("6-digit code from the app") },
                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number), modifier = Modifier.tvField().fillMaxWidth())
            err?.let { Text(it, color = Nimbus.Red, fontSize = 13.sp) }
        }
    }
    codes?.let { cs ->
        Sheet("Save your recovery codes", "If you lose your phone, each of these signs you in once instead of the 6-digit code. They won't be shown again.", done = "I've saved them", onClose = { codes = null }) {
            cs.forEach { Text(it, color = Nimbus.Text, fontFamily = FontFamily.Monospace, fontSize = 15.sp, modifier = Modifier.padding(vertical = 2.dp)) }
            TextButton(onClick = { clip.setText(AnnotatedString(cs.joinToString("\n"))) }) { Text("Copy") }
        }
    }
    revoking?.let { n ->
        Confirm("Sign ${n.s("name") ?: "that device"} out?", "It will need to pair or sign in again.", "Sign out", onYes = {
            revoking = null
            scope.launch { try { app.api?.delete("/api/devices/" + enc(n.s("device") ?: "")); msg = "${n.s("name") ?: "That device"} was signed out." to false } catch (e: Exception) { msg = (e.message ?: "") to true }; load() }
        }, onNo = { revoking = null })
    }
}

/* ------------------------------------------------------------------ Backups */

/** This server → Backups: export a backup of profiles, progress and settings to this phone, restore one, and see the
    automatic backups kept on the server (server: backup.py / backup.rs). Owner and admins. */
@Composable
fun BackupsPage(onBack: () -> Unit) {
    val app = app()
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    var list by remember { mutableStateOf<JsonObject?>(null) }
    var msg by remember { mutableStateOf<Pair<String, Boolean>?>(null) }
    var keys by remember { mutableStateOf(false) }
    var busy by remember { mutableStateOf(false) }
    var restoring by remember { mutableStateOf<Uri?>(null) }
    LaunchedEffect(Unit) { list = try { app.api?.get("/api/backups") } catch (e: Exception) { msg = (e.message ?: "") to true; null } }

    val exportTo = rememberLauncherForActivityResult(ActivityResultContracts.CreateDocument("application/zip")) { uri ->
        if (uri == null) return@rememberLauncherForActivityResult
        val api = app.api ?: return@rememberLauncherForActivityResult
        busy = true; msg = "Making the backup…" to false
        scope.launch {
            try {
                withContext(Dispatchers.IO) {
                    api.client.newCall(Request.Builder().url(api.baseUrl + "/api/backup?keys=" + (if (keys) "1" else "0")).build()).execute().use { res ->
                        if (!res.isSuccessful) throw Exception(if (res.code == 403) "Only the owner or an admin can export backups." else "Couldn't create the backup (${res.code}).")
                        ctx.contentResolver.openOutputStream(uri)?.use { out -> res.body?.byteStream()?.copyTo(out) } ?: throw Exception("Couldn't write the file.")
                    }
                }
                msg = "Backup saved." to false
            } catch (e: Exception) { msg = (e.message ?: "Couldn't create the backup.") to true }
            busy = false
        }
    }
    val pick = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { uri -> if (uri != null) restoring = uri }

    SubPage("Backups", onBack) {
        Group("Export") {
            Line("Save a backup to this device", "Profiles, watch progress, lists, ratings, people and settings. Your films and shows themselves aren't included.")
            Toggle("Include API keys", "TMDB, Prowlarr and other keys. Keep that file private.", keys) { keys = it }
            Pills { Pill("Export backup", primary = true, enabled = !busy) { exportTo.launch("Nimbus-backup-${java.text.SimpleDateFormat("yyyy-MM-dd", java.util.Locale.ROOT).format(java.util.Date())}.zip") } }
        }
        Group("Restore") {
            Line("Restore from a backup file", "Your current profiles, progress and settings are replaced. The server saves a backup of them first.")
            Pills { Pill("Choose backup file…", enabled = !busy) { pick.launch(arrayOf("application/zip", "application/octet-stream", "*/*")) } }
        }
        list?.let { l ->
            Group("Kept on the server") {
                val bs = l.objs("backups")
                if (bs.isEmpty()) Line("None yet", "Nimbus keeps automatic and safety backups on the computer running it.")
                bs.take(20).forEachIndexed { i, b -> if (i > 0) Hairline(); Line(b.s("name") ?: "", listOf(size(b["size"].long()), ago(b["at"].dbl())).filter { it.isNotBlank() }.joinToString(" · ")) }
            }
            if (l.objs("backups").isNotEmpty()) Note("To restore one of these, open Nimbus on the computer running it, or copy the file here and choose it above.")
        }
        msg?.let { Note(it.first, red = it.second) }
    }
    restoring?.let { uri ->
        Confirm("Restore this backup?", "Your current profiles, progress and settings will be replaced. A backup of them is saved first.", "Restore", onYes = {
            restoring = null; busy = true; msg = "Restoring…" to false
            val api = app.api
            scope.launch {
                try {
                    if (api == null) throw Exception("Not connected")
                    withContext(Dispatchers.IO) {
                        val bytes = ctx.contentResolver.openInputStream(uri)?.use { it.readBytes() } ?: throw Exception("Couldn't read the file.")
                        api.client.newCall(Request.Builder().url(api.baseUrl + "/api/backup/import").post(bytes.toRequestBody("application/zip".toMediaType())).build()).execute().use { res ->
                            if (!res.isSuccessful) {
                                val e = try { Http.json.parseToJsonElement(res.body?.string() ?: "").obj()?.s("error") } catch (_: Exception) { null }
                                throw Exception(e ?: "Couldn't restore that backup (${res.code}).")
                            }
                        }
                    }
                    msg = "Restored. Reopen Nimbus on your devices to see the restored profiles." to false
                } catch (e: Exception) { msg = (e.message ?: "Couldn't restore that backup.") to true }
                busy = false
            }
        }, onNo = { restoring = null })
    }
}

/* ------------------------------------------------------------------ Server status (diagnostics) */

/** This server → Server status: which Nimbus and core answer, what it can do (ffmpeg, TMDB, fanart), who is
    connected now. The full self-check (Python/TLS/tools) is only shown on the computer running Nimbus. */
@Composable
fun ServerStatusPage(onBack: () -> Unit) {
    val app = app()
    var st by remember { mutableStateOf<JsonObject?>(null) }
    var presence by remember { mutableStateOf<JsonObject?>(null) }
    var err by remember { mutableStateOf<String?>(null) }
    LaunchedEffect(Unit) {
        while (true) {
            try { st = app.api?.get("/api/status"); err = null } catch (e: Exception) { err = e.message }
            presence = try { app.api?.get("/api/presence") } catch (e: Exception) { null }
            delay(5000)
        }
    }
    SubPage("Server status", onBack, ready = st != null || err != null) {
        st?.let { s ->
            Group("Nimbus") {
                val core = when (s.s("server")) { "rust" -> "Rust core"; "python" -> "Python core"; else -> "Unknown core" }
                Line("Release", listOfNotNull(s.s("release") ?: s.s("version"), core).joinToString(" · "))
                s.s("build")?.let { Hairline(); Line("Build", it) }
                s.s("fallback")?.let { Hairline(); Line("Running on the Python fallback", it, red = true) }
            }
            Group("What it can do") {
                fun yn(b: Boolean) = if (b) "Yes" else "No"
                Line("Internet", if (s["online"].bool()) "Online" else "Offline — rows and artwork from TMDB wait until it's back", red = !s["online"].bool())
                Hairline(); Line("TMDB key", if (s["tmdb"].bool()) "Set" else "Missing — add one on the computer running Nimbus (Settings → Library)", red = !s["tmdb"].bool())
                Hairline(); Line("ffmpeg", if (s["ffmpeg"].bool()) "Found — conversion, thumbnails and intro detection work" else "Not found — conversion, thumbnails and intro detection are off", red = !s["ffmpeg"].bool())
                Hairline(); Line("Fanart artwork", yn(s["fanart"].bool()))
            }
        }
        presence?.let { p ->
            Group("Right now") {
                Line(p.s("summary") ?: "", null)
                p.objs("devices").take(20).forEach { d ->
                    Hairline()
                    Line(d.s("name") ?: "Device", listOfNotNull(d.s("user"), d.s("platform"), d.s("via"), d.s("activity")).joinToString(" · "))
                }
            }
        }
        if (st == null && err == null) Text("Loading…", Modifier.padding(20.dp), color = Nimbus.Dim)
        err?.let { Note(it, red = true) }
        Note("The full self-check (TLS, tools, recent errors) is under Settings → This server → Diagnostics on the computer running Nimbus.")
    }
}

/* ------------------------------------------------------------------ Prowlarr + VPN */

/** Downloads → Prowlarr & VPN: connect Prowlarr (address + API key), pick indexers, and see / switch on the server's
    VPN before a download. The torrent app (qBittorrent) and which VPN to use are set on the computer running Nimbus. */
@Composable
fun DownloadSetupPage(onBack: () -> Unit) {
    val app = app()
    val scope = rememberCoroutineScope()
    var cfg by remember { mutableStateOf<JsonObject?>(null) }
    var url by remember { mutableStateOf("") }
    var key by remember { mutableStateOf("") }
    var idx by remember { mutableStateOf<JsonObject?>(null) }
    var vpn by remember { mutableStateOf<JsonObject?>(null) }
    var msg by remember { mutableStateOf<Pair<String, Boolean>?>(null) }
    var busy by remember { mutableStateOf(false) }
    var clearing by remember { mutableStateOf(false) }
    suspend fun load() {
        try { cfg = app.api?.get("/api/prowlarr/config"); url = cfg?.s("url") ?: url } catch (e: Exception) { msg = (e.message ?: "") to true }
        idx = if (cfg?.get("configured").bool()) (try { app.api?.get("/api/prowlarr/indexers") } catch (e: Exception) { null }) else null
        vpn = try { app.api?.get("/api/vpn/status") } catch (e: Exception) { null }
    }
    LaunchedEffect(Unit) { load() }
    fun act(ok: String?, work: suspend () -> Unit) { scope.launch { busy = true; try { work(); if (ok != null) msg = ok to false } catch (e: Exception) { msg = (e.message ?: "That didn't work") to true }; busy = false; load() } }

    SubPage("Prowlarr & VPN", onBack, ready = cfg != null) {
        Group("Prowlarr") {
            Line(if (cfg?.get("configured").bool()) "Connected" else "Not connected", "Prowlarr searches your indexers so you can find a film or show that isn't on the server.")
            Column(Modifier.padding(horizontal = 16.dp, vertical = 6.dp)) {
                OutlinedTextField(value = url, onValueChange = { url = it.trim() }, singleLine = true, label = { Text("Prowlarr address, e.g. http://192.168.1.10:9696") },
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri), modifier = Modifier.tvField().fillMaxWidth())
                Spacer(Modifier.height(8.dp))
                OutlinedTextField(value = key, onValueChange = { key = it.trim() }, singleLine = true, label = { Text(if (cfg?.get("configured").bool()) "API key (leave empty to keep it)" else "API key") },
                    visualTransformation = PasswordVisualTransformation(), modifier = Modifier.tvField().fillMaxWidth())
            }
            Pills {
                Pill("Save", primary = true, enabled = url.isNotBlank() && !busy) { act("Prowlarr is connected.") { app.api?.post("/api/prowlarr/config", buildJsonObject { put("url", url); put("key", key) }); key = "" } }
                if (cfg?.get("configured").bool()) Pill("Disconnect", danger = true, enabled = !busy) { clearing = true }
            }
        }
        // Minimum seeders: one number per server, applied by the server to every Prowlarr search (Rust core)
        cfg?.get("minSeeders")?.int()?.let { cur ->
            Group("Minimum seeders") {
                var typed by remember(cur) { mutableStateOf(cur.toString()) }
                Note("Every search (Find, Get, the season finder, Complete the series) leaves out torrents with fewer seeders. 0 shows everything. Usenet isn't affected.")
                Column(Modifier.padding(horizontal = 16.dp, vertical = 6.dp)) {
                    OutlinedTextField(value = typed, onValueChange = { v -> typed = v.filter { it.isDigit() }.take(6) }, singleLine = true, label = { Text("Minimum seeders") },
                        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number), modifier = Modifier.tvField().fillMaxWidth())
                }
                Pills { Pill("Save", enabled = !busy && typed.toIntOrNull() != null && typed.toIntOrNull() != cur) {
                    act("Saved.") { app.api?.post("/api/prowlarr/minseeders", buildJsonObject { put("value", typed.toInt()) }) }
                } }
            }
        }
        idx?.let { ix ->
            val all = ix.objs("indexers")
            if (all.isNotEmpty()) Group("Indexers to search") {
                val sel = remember(ix) { mutableStateListOf<Int>().apply { addAll(ix["selected"].arr().mapNotNull { it.int() }) } }
                Note("None ticked = search them all.")
                all.forEach { i ->
                    val id = i["id"].int() ?: return@forEach
                    Toggle(i.s("name") ?: "Indexer $id", null, id in sel) { on -> if (on) sel.add(id) else sel.remove(id) }
                }
                Pills { Pill("Save indexers", enabled = !busy) { act("Saved.") { app.api?.post("/api/prowlarr/indexers", buildJsonObject { put("ids", JsonArray(sel.map { JsonPrimitive(it) })) }) } } }
            }
        }
        Group("VPN for downloads") {
            val v = vpn
            if (v == null) Line("Not available", "The VPN check is for people who can add to the server.")
            else {
                Line(if (v["active"].bool()) "On" + (v.s("name")?.let { " · $it" } ?: "") else "Off" + (v.s("name")?.let { " · $it" } ?: ""),
                    "Downloads wait for the VPN on the computer running Nimbus when it's set to protect them.", red = !v["active"].bool() && v.s("mode") == "required")
                if (!v["active"].bool() && v["canConnect"].bool()) Pills { Pill("Connect now", primary = true, enabled = !busy) {
                    act(null) { val r = app.api?.post("/api/vpn/ensure", buildJsonObject { put("kind", "grab"); put("connect", true) }); msg = (if (r?.get("active").bool()) "The VPN is on." else "Asked the server to connect. It can take a few seconds.") to false }
                } }
            }
        }
        Note("Which VPN to use, and the torrent app (qBittorrent), are set under Settings → Downloads on the computer running Nimbus, because they live on that computer.")
        msg?.let { Note(it.first, red = it.second) }
    }
    if (clearing) Confirm("Disconnect Prowlarr?", "Searching for titles that aren't on the server stops until you connect it again.", "Disconnect",
        onYes = { clearing = false; act("Prowlarr is disconnected.") { app.api?.post("/api/prowlarr/config", buildJsonObject { put("clear", true) }); url = "" } }, onNo = { clearing = false })
}

/* ------------------------------------------------------------------ Remote access */

/** People & devices → Remote access: the "Works anywhere" switch (zero-setup connections on mobile data or any Wi-Fi),
    who is connected that way, and how the server is reachable. Router / Tailscale modes are set on the computer itself. */
@Composable
fun RemoteAccessPage(onBack: () -> Unit) {
    val app = app()
    val scope = rememberCoroutineScope()
    var rs by remember { mutableStateOf<JsonObject?>(null) }
    var p2p by remember { mutableStateOf<JsonObject?>(null) }
    var msg by remember { mutableStateOf<Pair<String, Boolean>?>(null) }
    var turningOff by remember { mutableStateOf(false) }
    suspend fun load() {
        rs = try { app.api?.get("/api/remote/status") } catch (e: Exception) { null }
        p2p = try { app.api?.get("/api/p2p/status") } catch (e: Exception) { msg = (e.message ?: "") to true; null }
    }
    LaunchedEffect(Unit) { while (true) { load(); delay(5000) } }
    fun setP2p(on: Boolean) { scope.launch { try { app.api?.post("/api/p2p/settings", buildJsonObject { put("enabled", on) }); msg = (if (on) "Works anywhere is on." else "Works anywhere is off.") to false } catch (e: Exception) { msg = (e.message ?: "") to true }; load() } }

    SubPage("Remote access", onBack, ready = p2p != null || msg != null) {
        p2p?.let { p ->
            Group("Works anywhere") {
                Toggle("Works anywhere", "Paired phones and computers reach this server on mobile data or any Wi-Fi, with nothing to set up.", p["enabled"].bool()) { on -> if (on) setP2p(true) else turningOff = true }
                val err = p.s("error")
                if (!err.isNullOrBlank()) { Hairline(); Line("Not running", err, red = true) }
                else if (p["running"].bool()) { Hairline(); Line("Running", "Connections are end-to-end encrypted and go direct when they can, through a relay when they can't.") }
                p.objs("clients").forEach { c ->
                    Hairline()
                    Line("Connected device", listOfNotNull(if (c.s("path") == "direct") "direct" else if (c.s("path") == "relay") "via a Nimbus relay" else c.s("path"), c["rttMs"].int()?.let { "$it ms" }).joinToString(" · "))
                }
            }
        }
        rs?.let { r ->
            Group("How the server is reachable") {
                val mode = when (r.s("mode")) { "tailscale" -> "Tailscale"; "portforward" -> "Port forwarding"; "off" -> "Off"; else -> r.s("mode") ?: "" }
                Line("Remote access mode", mode)
                Hairline(); Line("Home Wi-Fi", if (r["lan"].bool()) "Allowed" else "Not allowed")
                r["tailscale"].obj()?.s("ip")?.let { Hairline(); Line("Tailscale address", it) }
                r.s("publicHost")?.let { Hairline(); Line("Public address", it + (r["port"].int()?.let { p -> ":$p" } ?: "")) }
            }
        }
        Note("Tailscale, port forwarding and home Wi-Fi access are switched under Settings → People & devices → Remote access on the computer running Nimbus.")
        msg?.let { Note(it.first, red = it.second) }
    }
    if (turningOff) Confirm("Turn off Works anywhere?", "Phones and computers away from home stop reaching this server unless Tailscale or port forwarding is set up.", "Turn off",
        onYes = { turningOff = false; setP2p(false) }, onNo = { turningOff = false })
}
