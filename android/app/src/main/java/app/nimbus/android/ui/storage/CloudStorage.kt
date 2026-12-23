// Settings -> Storage page: places, copy jobs and adding a destination. Data comes from StorageApi.kt.

package app.nimbus.android.ui.storage

import app.nimbus.android.ui.tv.tvField
import android.content.Intent
import android.net.Uri
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.IntentSenderRequest
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.Add
import androidx.compose.material.icons.outlined.Cloud
import androidx.compose.material.icons.outlined.CloudUpload
import androidx.compose.material.icons.outlined.Computer
import androidx.compose.material.icons.outlined.Folder
import androidx.compose.material.icons.outlined.Sd
import androidx.compose.material.icons.outlined.Usb
import androidx.compose.material.icons.outlined.VideoLibrary
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateMapOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import app.nimbus.android.data.ApiException
import app.nimbus.android.data.DeleteItem
import app.nimbus.android.data.NimbusApi
import app.nimbus.android.data.StorageDest
import app.nimbus.android.data.StorageJob
import app.nimbus.android.data.StoragePlan
import app.nimbus.android.data.StorageProvider
import app.nimbus.android.data.StorageState
import app.nimbus.android.data.Title
import app.nimbus.android.data.storage
import app.nimbus.android.data.storageConnect
import app.nimbus.android.data.storageConnectState
import app.nimbus.android.data.storageDestination
import app.nimbus.android.data.storageJob
import app.nimbus.android.data.storagePlan
import app.nimbus.android.data.storageProviders
import app.nimbus.android.data.storageSettings
import app.nimbus.android.data.storageSize
import app.nimbus.android.data.storageSpace
import app.nimbus.android.data.storageStart
import app.nimbus.android.local.Drive
import app.nimbus.android.ui.PrimaryButton
import app.nimbus.android.ui.QuietButton
import app.nimbus.android.ui.app
import app.nimbus.android.ui.main.Choice
import app.nimbus.android.ui.main.Group
import app.nimbus.android.ui.main.Hairline
import app.nimbus.android.ui.main.Item
import app.nimbus.android.ui.main.SubPage
import app.nimbus.android.ui.main.Toggle
import app.nimbus.android.ui.theme.Nimbus
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put

/** Whether this person may use Storage on the server in use: everything on their own phone; owner/admin on a computer. */
fun canUseStorage(standalone: Boolean, role: String?): Boolean = standalone || role == null || role == "owner" || role == "admin" || role == "coowner"

private fun iconFor(d: StorageDest): ImageVector = when {
    d.isLibrary -> Icons.Outlined.VideoLibrary
    d.provider == "external" -> Icons.Outlined.Sd
    d.provider == "local" -> Icons.Outlined.Folder
    d.provider == "network" || d.provider == "smb" -> Icons.Outlined.Computer
    d.kind == "folder" -> Icons.Outlined.Usb
    else -> Icons.Outlined.Cloud
}

/**
 * Settings → Library → Storage: where things can be copied to, what's copying now, and the options. Works against the
 * server in use, or [other] (a computer this phone is also signed in to: "Do this on <computer>").
 */
@Composable
fun StoragePage(onBack: () -> Unit, other: NimbusApi? = null, otherName: String? = null) {
    val app = app()
    val scope = rememberCoroutineScope()
    val api = other ?: app.api
    val standalone = other == null && app.session.current.standalone
    var state by remember { mutableStateOf<StorageState?>(null) }
    var problem by remember { mutableStateOf<String?>(null) }
    var missing by remember { mutableStateOf(false) }
    var adding by remember { mutableStateOf(false) }
    var editing by remember { mutableStateOf<StorageDest?>(null) }
    var computer by remember { mutableStateOf<Pair<NimbusApi, String>?>(null) }
    var tick by remember { mutableStateOf(0) }
    val space = remember { mutableStateMapOf<String, Pair<Long?, Long?>>() }

    computer?.let { (a, n) -> StoragePage(onBack = { computer = null }, other = a, otherName = n); return }

    LaunchedEffect(api, tick) {
        while (true) {
            try { state = api?.storage(); problem = null; missing = false }
            catch (e: ApiException) { if (e.code == 404) missing = true else problem = e.message }
            catch (e: Exception) { problem = e.message }
            val busy = state?.let { s -> s.running != null || s.queue.any { it.active } } == true
            delay(if (busy) 1500 else 6000)
        }
    }
    LaunchedEffect(state?.destinations?.map { it.id }) {
        state?.destinations?.filter { it.id !in space }?.forEach { d -> launch { space[d.id] = try { api?.storageSpace(d.id) ?: (null to null) } catch (e: Exception) { null to null } } }
    }
    fun act(block: suspend () -> Unit) { scope.launch { try { block(); tick++ } catch (e: Exception) { problem = e.message } } }

    SubPage(otherName?.let { "Storage on $it" } ?: "Storage", onBack, ready = state != null || missing) {
        if (missing) {
            Text("${otherName ?: "This server"} doesn't have Storage yet. Update Nimbus on it, then come back here.", Modifier.padding(20.dp), color = Nimbus.Dim, fontSize = 14.sp, lineHeight = 20.sp)
            return@SubPage
        }
        problem?.let { Text(it, Modifier.padding(horizontal = 20.dp, vertical = 8.dp), color = Nimbus.Red, fontSize = 13.sp) }
        val s = state ?: return@SubPage
        Text(if (standalone) "Copy or move films and shows to Google Drive, an SD card, a USB drive or another app — straight from this phone. Moving checks every copy before anything is removed."
             else "Copy or move films and shows to cloud storage and drives. ${otherName ?: "The server"} does the copying, so you can close the app. Moving checks every copy before anything is removed.",
            Modifier.padding(horizontal = 20.dp, vertical = 6.dp), color = Nimbus.Faint, fontSize = 12.sp, lineHeight = 16.sp)
        if (s.engineMissing) Text("Cloud copies need rclone on ${otherName ?: "the server"}. Folders and drives still work.", Modifier.padding(horizontal = 20.dp, vertical = 4.dp), color = Nimbus.Dim, fontSize = 12.sp)

        // ---- what's copying
        val now = listOfNotNull(s.running) + s.queue
        if (now.isNotEmpty()) Group("Copying now") {
            now.forEachIndexed { i, j -> if (i > 0) Hairline(); JobRow(j) { action -> act { api?.storageJob(action, j.id) } } }
        }
        if (now.size > 1 || s.paused) Row(Modifier.padding(horizontal = 20.dp, vertical = 6.dp)) {
            QuietButton(if (s.paused) "Resume everything" else "Pause everything") { act { api?.storageJob(if (s.paused) "resumeAll" else "pauseAll") } }
        }

        // ---- places
        val library = s.destinations.filter { it.isLibrary }
        val places = s.destinations.filter { !it.isLibrary }
        Group("Places") {
            if (places.isEmpty()) Text("Nothing added yet. Add Google Drive or another place below.", Modifier.padding(16.dp), color = Nimbus.Faint, fontSize = 13.sp)
            places.forEachIndexed { i, d ->
                if (i > 0) Hairline()
                PlaceRow(d, space[d.id]) { editing = d }
            }
            Hairline()
            Item(Icons.Outlined.Add, "Add a place", if (standalone) "Google Drive, a folder, SD card, USB drive or another app" else "Google Drive, OneDrive, Dropbox, S3, a drive…") { adding = true }
        }
        if (library.isNotEmpty()) Group("Your library folders") {
            library.forEachIndexed { i, d -> if (i > 0) Hairline(); PlaceRow(d, space[d.id], onClick = null) }
        }
        Text("To copy something, open it and choose Copy or move.", Modifier.padding(horizontal = 20.dp, vertical = 8.dp), color = Nimbus.Faint, fontSize = 12.sp)

        // ---- options
        Group("Options") {
            if (s.onPhone) {
                Toggle("Only on Wi-Fi", "Copies to the cloud wait for Wi-Fi", s.wifiOnly == true) { v -> act { api?.storageSettings(buildJsonObject { put("wifiOnly", v) }) } }
                Hairline()
                Toggle("Only while charging", "Big copies wait until the phone is plugged in", s.chargingOnly == true) { v -> act { api?.storageSettings(buildJsonObject { put("chargingOnly", v) }) } }
            } else {
                Choice("Speed limit", listOf("0" to "No limit", "2M" to "2 MB/s", "5M" to "5 MB/s", "10M" to "10 MB/s", "25M" to "25 MB/s"), s.bwlimit,
                    "Leave room for streaming while big copies run") { v -> act { api?.storageSettings(buildJsonObject { put("bwlimit", v) }) } }
            }
        }

        if (s.history.isNotEmpty()) {
            Group("Finished") { s.history.take(15).forEachIndexed { i, j -> if (i > 0) Hairline(); JobRow(j) { action -> act { api?.storageJob(action, j.id) } } } }
            Row(Modifier.padding(horizontal = 20.dp, vertical = 6.dp)) { QuietButton("Clear finished") { act { api?.storageJob("clearHistory") } } }
        }

        // ---- the same on a computer this phone knows
        if (other == null) {
            val computers = app.servers.all().filter { it.baseUrl != app.session.current.baseUrl && canUseStorage(false, it.role) }
            if (computers.isNotEmpty()) Group("Your computers") {
                computers.forEachIndexed { i, c ->
                    if (i > 0) Hairline()
                    Item(Icons.Outlined.Computer, "Do this on ${c.serverName ?: "your computer"}", "Copies the films that are on it; it keeps going with this phone switched off") {
                        computer = app.apiOf(c) to (c.serverName ?: "your computer")
                    }
                }
            }
        }
        if (standalone) DriveSetupHelp()
    }

    if (adding) AddPlaceSheet(api, standalone, onDismiss = { adding = false }) { adding = false; tick++ }
    editing?.let { d -> EditPlaceDialog(api, d, standalone, onDismiss = { editing = null }) { editing = null; space.remove(d.id); tick++ } }
}

@Composable
private fun JobRow(j: StorageJob, act: (String) -> Unit) {
    Column(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 12.dp)) {
        Text(j.title, color = Nimbus.Text, fontSize = 15.sp, maxLines = 2, overflow = TextOverflow.Ellipsis)
        Text(j.line(), Modifier.padding(top = 2.dp), color = if (j.state == "failed") Nimbus.Red else Nimbus.Faint, fontSize = 12.sp, lineHeight = 16.sp)
        if (j.state == "running" || j.state == "verifying" || (j.state == "paused" && j.bytesDone > 0)) {
            Spacer(Modifier.height(8.dp))
            LinearProgressIndicator(progress = { j.fraction }, modifier = Modifier.fillMaxWidth().height(4.dp).clip(RoundedCornerShape(2.dp)), color = Nimbus.Sky, trackColor = Nimbus.SurfaceHigh)
        }
        val buttons = when (j.state) {
            "running", "queued", "waiting" -> listOf("pause" to "Pause", "cancel" to "Cancel")
            "verifying" -> emptyList()
            "paused" -> listOf("resume" to "Resume", "cancel" to "Cancel")
            "failed", "cancelled" -> listOf("retry" to "Try again", "remove" to "Remove")
            "done" -> listOf("remove" to "Remove")
            else -> emptyList()
        }
        var confirm by remember { mutableStateOf(false) }
        if (buttons.isNotEmpty()) Row(Modifier.padding(top = 6.dp), horizontalArrangement = Arrangement.spacedBy(4.dp)) {
            buttons.forEach { (a, label) -> TextButton(onClick = { if (a == "cancel") confirm = true else act(a) }) { Text(label, color = if (a == "cancel") Nimbus.Dim else Nimbus.Sky, fontSize = 13.sp) } }
        }
        if (confirm) AlertDialog(
            onDismissRequest = { confirm = false }, containerColor = Nimbus.SurfaceHigh,
            title = { Text("Cancel this copy?") },
            text = { Text("Files already copied stay where they were copied to. The originals aren't touched.") },
            confirmButton = { TextButton(onClick = { confirm = false; act("cancel") }) { Text("Cancel copy", color = Nimbus.Red) } },
            dismissButton = { TextButton(onClick = { confirm = false }) { Text("Keep going") } },
        )
    }
}

@Composable
private fun PlaceRow(d: StorageDest, space: Pair<Long?, Long?>?, onClick: (() -> Unit)?) {
    Row(Modifier.fillMaxWidth().heightIn(min = 60.dp).let { if (onClick != null) it.clickable(onClick = onClick) else it }.padding(horizontal = 16.dp, vertical = 8.dp), verticalAlignment = Alignment.CenterVertically) {
        Icon(iconFor(d), null, tint = Nimbus.Dim, modifier = Modifier.size(22.dp))
        Spacer(Modifier.width(16.dp))
        Column(Modifier.weight(1f)) {
            Text(d.name, color = Nimbus.Text, fontSize = 15.sp, maxLines = 1, overflow = TextOverflow.Ellipsis)
            val bits = listOfNotNull(
                d.account ?: d.target.takeIf { it.isNotBlank() && it != d.name && !it.startsWith("content://") },
                space?.first?.let { "${storageSize(it)} free" },
                if (d.showInLibrary || d.libraryRoot != null && !d.isLibrary) "shown in your library" else null,
                if (d.detected) "found on the server, not added yet" else null,
            )
            if (bits.isNotEmpty()) Text(bits.joinToString(" · "), color = Nimbus.Faint, fontSize = 12.sp, maxLines = 2, overflow = TextOverflow.Ellipsis)
            d.note?.let { Text(it, color = Nimbus.Dim, fontSize = 12.sp, lineHeight = 16.sp) }
        }
    }
}

/** "Add a place": on the phone, Google's sign-in or the Android picker; on a computer, the server's providers. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun AddPlaceSheet(api: NimbusApi?, standalone: Boolean, onDismiss: () -> Unit, onAdded: () -> Unit) {
    val app = app()
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    var providers by remember { mutableStateOf<List<StorageProvider>?>(null) }
    var note by remember { mutableStateOf<String?>(null) }
    var busy by remember { mutableStateOf(false) }
    var form by remember { mutableStateOf<StorageProvider?>(null) }
    var pickAs by remember { mutableStateOf("folder") }
    LaunchedEffect(api) { providers = try { api?.storageProviders() } catch (e: Exception) { emptyList() } }

    suspend fun addDrive() {
        api?.storageDestination(buildJsonObject { put("action", "add"); put("provider", "drive"); put("name", "Google Drive"); put("target", "Nimbus") })
        onAdded()
    }
    val signIn = rememberLauncherForActivityResult(ActivityResultContracts.StartIntentSenderForResult()) { r ->
        if (app.storage.drive.accept(r.data)) scope.launch { try { addDrive() } catch (e: Exception) { note = e.message } finally { busy = false } }
        else { busy = false; note = "Google sign-in didn't finish." }
    }
    // Tries a silent Google authorization first. If Google needs the person (NeedsSignIn), the sign-in sheet is launched and
    // the place is added from its result; NotSetUp means the app isn't registered in Google Cloud yet (see DriveSetupHelp).
    fun connectDrive() {
        busy = true; note = null
        scope.launch {
            try { withContext(Dispatchers.IO) { app.storage.drive.authorize(force = true) }; addDrive(); busy = false }
            catch (e: Drive.NeedsSignIn) {
                val pi = e.intent
                if (pi != null) signIn.launch(IntentSenderRequest.Builder(pi.intentSender).build()) else { busy = false; note = "Google didn't offer a sign-in. Is a Google account added to this phone?" }
            }
            catch (e: Drive.NotSetUp) { busy = false; note = e.message }
            catch (e: Exception) { busy = false; note = e.message ?: "Couldn't reach Google" }
        }
    }
    val pick = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocumentTree()) { uri: Uri? ->
        if (uri == null) return@rememberLauncherForActivityResult
        try { ctx.contentResolver.takePersistableUriPermission(uri, Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_GRANT_WRITE_URI_PERMISSION) } catch (e: Exception) { }
        scope.launch {
            try { api?.storageDestination(buildJsonObject { put("action", "add"); put("tree", uri.toString()); put("subfolders", pickAs != "folder") }); onAdded() }
            catch (e: Exception) { note = e.message }
        }
    }

    form?.let { p -> ConnectDialog(api, p, onDismiss = { form = null }) { form = null; onAdded() }; return }

    ModalBottomSheet(onDismissRequest = onDismiss, containerColor = Nimbus.Surface) {
        Column(Modifier.padding(bottom = 24.dp).verticalScroll(rememberScrollState())) {
            Text("Add a place", Modifier.padding(horizontal = 20.dp, vertical = 8.dp), style = MaterialTheme.typography.titleMedium, color = Nimbus.Text)
            note?.let { Text(it, Modifier.padding(horizontal = 20.dp, vertical = 4.dp), color = Nimbus.Red, fontSize = 13.sp, lineHeight = 18.sp) }
            val list = providers
            if (list == null) Text("Loading…", Modifier.padding(20.dp), color = Nimbus.Faint)
            else list.forEach { p ->
                val hint = when {
                    standalone && p.id == "drive" -> "Sign in with Google on this phone. Films go to Nimbus/movies, shows to Nimbus/shows"
                    p.picker && p.id == "folder" -> "Pick a folder on this phone, an SD card or a USB drive"
                    p.picker -> "Any app that shows up in the Android file picker"
                    p.oauth -> "Sign in in your browser"
                    else -> "Enter the details once"
                }
                SheetRow(if (p.id == "drive" || p.oauth || p.id == "other") Icons.Outlined.Cloud else Icons.Outlined.Folder, if (busy && p.id == "drive") "Signing in…" else p.name, hint) {
                    when {
                        standalone && p.native && p.id == "drive" -> if (!busy) connectDrive()
                        p.picker -> { pickAs = p.id; try { pick.launch(null) } catch (e: Exception) { note = "This device has no folder picker." } }
                        else -> form = p
                    }
                }
            }
            if (list != null && list.isEmpty()) Text("This server can't add places from here. Update Nimbus on it.", Modifier.padding(20.dp), color = Nimbus.Faint, fontSize = 13.sp)
        }
    }
}

@Composable
private fun SheetRow(icon: ImageVector, title: String, hint: String, onClick: () -> Unit) {
    Row(Modifier.fillMaxWidth().heightIn(min = 56.dp).clickable(onClick = onClick).padding(horizontal = 20.dp, vertical = 8.dp), verticalAlignment = Alignment.CenterVertically) {
        Icon(icon, null, tint = Nimbus.Dim, modifier = Modifier.size(22.dp))
        Spacer(Modifier.width(16.dp))
        Column { Text(title, color = Nimbus.Text, fontSize = 15.sp); Text(hint, color = Nimbus.Faint, fontSize = 12.sp, lineHeight = 16.sp) }
    }
}

/** A computer's provider: a form for keys (S3, WebDAV…), or browser sign-in that the server finishes (OAuth). */
@Composable
private fun ConnectDialog(api: NimbusApi?, p: StorageProvider, onDismiss: () -> Unit, onDone: () -> Unit) {
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    var name by remember { mutableStateOf(p.name) }
    val values = remember { mutableStateMapOf<String, String>() }
    var session by remember { mutableStateOf<String?>(null) }
    var here by remember { mutableStateOf(false) }
    var address by remember { mutableStateOf("") }
    var note by remember { mutableStateOf<String?>(null) }
    var busy by remember { mutableStateOf(false) }
    LaunchedEffect(session, here) {
        val sid = session ?: return@LaunchedEffect
        if (!here) return@LaunchedEffect
        while (true) {
            delay(2000)
            val st = try { api?.storageConnectState(sid) } catch (e: Exception) { null } ?: continue
            when (st["state"]?.let { (it as? kotlinx.serialization.json.JsonPrimitive)?.content }) { "done" -> { onDone(); return@LaunchedEffect }; "failed" -> { note = st["error"]?.toString()?.trim('"') ?: "Signing in didn't work"; session = null; return@LaunchedEffect } }
        }
    }
    AlertDialog(
        onDismissRequest = { if (session != null) scope.launch { try { api?.storageConnect(buildJsonObject { put("action", "cancel"); put("session", session) }) } catch (e: Exception) { } }; onDismiss() },
        containerColor = Nimbus.SurfaceHigh,
        title = { Text("Add ${p.name}") },
        text = {
            Column(Modifier.verticalScroll(rememberScrollState())) {
                if (session == null) {
                    OutlinedTextField(name, { name = it }, label = { Text("Name it") }, singleLine = true, modifier = Modifier.tvField().fillMaxWidth())
                    p.fields.forEach { f ->
                        Spacer(Modifier.height(8.dp))
                        OutlinedTextField(values[f.key] ?: "", { values[f.key] = it }, label = { Text(f.label + if (f.optional) " (optional)" else "") }, singleLine = true, modifier = Modifier.tvField().fillMaxWidth(),
                            visualTransformation = if (f.secret) androidx.compose.ui.text.input.PasswordVisualTransformation() else androidx.compose.ui.text.input.VisualTransformation.None)
                    }
                    if (p.oauth) Text("You'll sign in to ${p.name} in your browser.", Modifier.padding(top = 10.dp), color = Nimbus.Faint, fontSize = 12.sp)
                } else if (here) {
                    Text("Finish signing in in the browser on the server computer. This closes by itself when it's done.", color = Nimbus.Dim, fontSize = 14.sp, lineHeight = 20.sp)
                } else {
                    Text("1. Sign in in the browser that just opened.\n2. It ends on a page that won't load — that's expected.\n3. Copy that page's address and paste it here.", color = Nimbus.Dim, fontSize = 14.sp, lineHeight = 20.sp)
                    Spacer(Modifier.height(10.dp))
                    OutlinedTextField(address, { address = it }, label = { Text("Address of the page that didn't load") }, singleLine = true, modifier = Modifier.tvField().fillMaxWidth())
                }
                note?.let { Text(it, Modifier.padding(top = 8.dp), color = Nimbus.Red, fontSize = 13.sp) }
            }
        },
        confirmButton = {
            TextButton(enabled = !busy && !(session != null && here), onClick = {
                busy = true; note = null
                scope.launch {
                    try {
                        if (session == null) {
                            val r = api?.storageConnect(buildJsonObject {
                                put("action", "start"); put("provider", p.id); put("name", name.trim().ifEmpty { p.name })
                                put("fields", buildJsonObject { values.forEach { (k, v) -> if (v.isNotBlank()) put(k, v.trim()) } })
                            })
                            val done = r?.get("done")?.let { (it as? kotlinx.serialization.json.JsonPrimitive)?.content == "true" } == true
                            if (done) onDone() else {
                                session = (r?.get("session") as? kotlinx.serialization.json.JsonPrimitive)?.content
                                here = (r?.get("here") as? kotlinx.serialization.json.JsonPrimitive)?.content == "true"
                                (r?.get("url") as? kotlinx.serialization.json.JsonPrimitive)?.content?.let { url -> if (!here) try { ctx.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(url))) } catch (e: Exception) { note = "Open this in a browser: $url" } }
                            }
                        } else {
                            api?.storageConnect(buildJsonObject { put("action", "finish"); put("session", session); put("address", address.trim()) })
                            onDone()
                        }
                    } catch (e: Exception) { note = e.message }
                    busy = false
                }
            }) { Text(if (session == null) (if (p.oauth) "Sign in" else "Add") else "Finish", color = Nimbus.Sky) }
        },
        dismissButton = { TextButton(onClick = onDismiss) { Text("Cancel") } },
    )
}

@Composable
private fun EditPlaceDialog(api: NimbusApi?, d: StorageDest, standalone: Boolean, onDismiss: () -> Unit, onDone: () -> Unit) {
    val scope = rememberCoroutineScope()
    var name by remember { mutableStateOf(d.name) }
    var shown by remember { mutableStateOf(d.showInLibrary || (d.libraryRoot != null && !d.isLibrary)) }
    var remove by remember { mutableStateOf(false) }
    var note by remember { mutableStateOf<String?>(null) }
    fun save(body: kotlinx.serialization.json.JsonObject) = scope.launch { try { api?.storageDestination(body); onDone() } catch (e: Exception) { note = e.message } }
    if (remove) AlertDialog(
        onDismissRequest = { remove = false }, containerColor = Nimbus.SurfaceHigh,
        title = { Text("Remove ${d.name}?") },
        text = { Text("Nimbus forgets this place. Nothing stored there is deleted.") },
        confirmButton = { TextButton(onClick = { save(buildJsonObject { put("action", "remove"); put("id", d.id) }) }) { Text("Remove", color = Nimbus.Red) } },
        dismissButton = { TextButton(onClick = { remove = false }) { Text("Keep") } },
    ) else AlertDialog(
        onDismissRequest = onDismiss, containerColor = Nimbus.SurfaceHigh,
        title = { Text(d.name) },
        text = {
            Column {
                OutlinedTextField(name, { name = it }, label = { Text("Name") }, singleLine = true, modifier = Modifier.tvField().fillMaxWidth())
                if (standalone && d.isNativeDrive) {
                    Spacer(Modifier.height(8.dp))
                    Toggle("Show what's on it in my library", "Films and shows in ${d.target.substringBefore(" (")}/movies and /shows play straight from Google Drive", shown) { shown = it }
                }
                note?.let { Text(it, Modifier.padding(top = 8.dp), color = Nimbus.Red, fontSize = 13.sp) }
            }
        },
        confirmButton = {
            TextButton(onClick = { save(buildJsonObject { put("action", "update"); put("id", d.id); put("name", name.trim()); if (standalone && d.isNativeDrive) put("showInLibrary", shown) }) }) { Text("Save", color = Nimbus.Sky) }
        },
        dismissButton = { Row { TextButton(onClick = { remove = true }) { Text("Remove", color = Nimbus.Red) }; TextButton(onClick = onDismiss) { Text("Cancel") } } },
    )
}

/** For the owner of this copy of Nimbus: what Google needs once before "Sign in with Google" works. */
@Composable
private fun DriveSetupHelp() {
    var open by remember { mutableStateOf(false) }
    Group {
        Item(Icons.Outlined.Cloud, "Set up Google Drive", if (open) null else "Only needed once, if Google sign-in says it isn't set up") { open = !open }
        if (open) Text(
            "Google only lets apps it knows ask for Drive. In console.cloud.google.com: make a project, turn on the Google Drive API, set up the OAuth consent screen (add your Google account as a test user), " +
            "then create an OAuth client of type Android with this app's package name and the SHA-1 of the key it was signed with. Nothing needs to be typed into Nimbus. Details: docs/android-google-drive.md in the Nimbus repository.",
            Modifier.padding(16.dp), color = Nimbus.Faint, fontSize = 12.sp, lineHeight = 17.sp)
    }
}

/**
 * Copy or move a title (or some of its episodes) somewhere: choose the place, see how big it is and whether it fits,
 * then it runs in the background. Used from a title's page.
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun CopyToSheet(t: Title, onDismiss: () -> Unit, onStarted: (String) -> Unit) {
    val app = app()
    val api = app.api
    val scope = rememberCoroutineScope()
    var state by remember { mutableStateOf<StorageState?>(null) }
    var dest by remember { mutableStateOf<StorageDest?>(null) }
    var op by remember { mutableStateOf("copy") }
    var season by remember { mutableStateOf<Int?>(null) }
    var plan by remember { mutableStateOf<StoragePlan?>(null) }
    var keep by remember { mutableStateOf(true) }
    var note by remember { mutableStateOf<String?>(null) }
    var busy by remember { mutableStateOf(false) }
    var manage by remember { mutableStateOf(false) }
    val seasons = remember(t.id) { t.episodes.map { it.season }.distinct().sorted() }
    val items = remember(t.id, season) {
        listOf(DeleteItem(t.id, season?.let { s -> t.episodes.filter { it.season == s }.mapNotNull { it.videoPath } }))
    }
    LaunchedEffect(Unit) { state = try { api?.storage() } catch (e: Exception) { note = if (e is ApiException && e.code == 404) "This server doesn't have Storage yet. Update Nimbus on it." else e.message; null } }
    LaunchedEffect(dest?.id, op, season) {
        val d = dest ?: return@LaunchedEffect
        plan = null
        plan = try { api?.storagePlan(items, d.id, op) } catch (e: Exception) { note = e.message; null }
    }
    if (manage) { StorageFullScreen { manage = false }; return }

    ModalBottomSheet(onDismissRequest = onDismiss, containerColor = Nimbus.Surface) {
        Column(Modifier.padding(horizontal = 20.dp).padding(bottom = 24.dp).verticalScroll(rememberScrollState())) {
            Text("Copy or move “${t.title}”", style = MaterialTheme.typography.titleMedium, color = Nimbus.Text, maxLines = 2, overflow = TextOverflow.Ellipsis)
            note?.let { Text(it, Modifier.padding(top = 6.dp), color = Nimbus.Red, fontSize = 13.sp) }
            val s = state
            if (s == null) { if (note == null) Text("Loading…", Modifier.padding(vertical = 16.dp), color = Nimbus.Faint); return@Column }
            val places = s.destinations.filter { !it.detected && it.writable }
            if (places.isEmpty() || places.all { it.isLibrary }) {
                Text("Add Google Drive or another place first.", Modifier.padding(vertical = 12.dp), color = Nimbus.Dim, fontSize = 14.sp)
                PrimaryButton("Set up Storage", Modifier.fillMaxWidth()) { manage = true }
                return@Column
            }
            Spacer(Modifier.height(12.dp))
            Text("To", color = Nimbus.Faint, fontSize = 12.sp)
            places.forEach { d ->
                val sel = dest?.id == d.id
                Row(Modifier.fillMaxWidth().padding(vertical = 3.dp).clip(RoundedCornerShape(12.dp)).background(if (sel) Nimbus.SurfaceHigh else Color.Transparent).clickable { dest = d }.padding(horizontal = 12.dp, vertical = 10.dp), verticalAlignment = Alignment.CenterVertically) {
                    Icon(iconFor(d), null, tint = if (sel) Nimbus.Sky else Nimbus.Dim, modifier = Modifier.size(20.dp))
                    Spacer(Modifier.width(12.dp))
                    Text(d.name, color = Nimbus.Text, fontSize = 15.sp, modifier = Modifier.weight(1f), maxLines = 1, overflow = TextOverflow.Ellipsis)
                    if (d.isLibrary) Text("library", color = Nimbus.Faint, fontSize = 12.sp)
                }
            }
            if (t.isShow && seasons.size > 1) {
                Spacer(Modifier.height(12.dp))
                Text("What", color = Nimbus.Faint, fontSize = 12.sp)
                Row(Modifier.padding(top = 6.dp).horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    (listOf<Int?>(null) + seasons).forEach { sn ->
                        val sel = season == sn
                        Text(sn?.let { if (it == 0) "Specials" else "Season $it" } ?: "Whole show", color = if (sel) Color(0xFF0F1218) else Nimbus.Text, fontSize = 13.sp, fontWeight = FontWeight.SemiBold,
                            modifier = Modifier.clip(RoundedCornerShape(50)).background(if (sel) Color.White else Nimbus.SurfaceHigh).clickable { season = sn }.padding(horizontal = 14.dp, vertical = 8.dp))
                    }
                }
            }
            Spacer(Modifier.height(12.dp))
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                listOf("copy" to "Copy", "move" to "Move").forEach { (id, label) ->
                    val sel = op == id
                    Text(label, color = if (sel) Color(0xFF0F1218) else Nimbus.Text, fontSize = 14.sp, fontWeight = FontWeight.SemiBold,
                        modifier = Modifier.clip(RoundedCornerShape(50)).background(if (sel) Color.White else Nimbus.SurfaceHigh).clickable { op = id }.padding(horizontal = 18.dp, vertical = 9.dp))
                }
            }
            Text(if (op == "move") "Moving copies everything, checks each copy, and only then removes the originals here." else "The originals stay where they are.",
                Modifier.padding(top = 6.dp), color = Nimbus.Faint, fontSize = 12.sp, lineHeight = 16.sp)
            val p = plan
            if (dest != null) {
                Spacer(Modifier.height(12.dp))
                if (p == null) Text("Working out the size…", color = Nimbus.Faint, fontSize = 13.sp)
                else {
                    Text("${p.files} file${if (p.files == 1) "" else "s"} · ${storageSize(p.bytes)}" + (p.free?.let { " · ${storageSize(it)} free there" } ?: ""), color = Nimbus.Text, fontSize = 14.sp)
                    if (p.where.isNotBlank()) Text("Goes to ${p.where}", color = Nimbus.Faint, fontSize = 12.sp)
                    if (p.fits == false) Text("There isn't enough room there.", color = Nimbus.Red, fontSize = 13.sp)
                    p.note?.let { Text(it, Modifier.padding(top = 4.dp), color = Nimbus.Dim, fontSize = 12.sp, lineHeight = 16.sp) }
                    if (op == "move" && p.canKeepInLibrary) Toggle("Keep it in my library", "It plays from ${dest?.name} after the move", keep) { keep = it }
                }
            }
            Spacer(Modifier.height(16.dp))
            PrimaryButton(if (op == "move") "Move" else "Copy", Modifier.fillMaxWidth(), enabled = dest != null && p != null && p.fits != false && !busy, busy = busy) {
                val d = dest ?: return@PrimaryButton
                busy = true
                scope.launch {
                    try { api?.storageStart(items, d.id, op, keep && op == "move" && p?.canKeepInLibrary == true); onStarted(if (op == "move") "Moving to ${d.name} — see Storage for progress" else "Copying to ${d.name} — see Storage for progress"); onDismiss() }
                    catch (e: Exception) { note = e.message }
                    busy = false
                }
            }
        }
    }
}

/** Storage as a full page over the title (from the copy sheet's "Set up Storage"). */
@Composable
private fun StorageFullScreen(onBack: () -> Unit) {
    androidx.compose.ui.window.Dialog(onDismissRequest = onBack, properties = androidx.compose.ui.window.DialogProperties(usePlatformDefaultWidth = false)) {
        androidx.compose.foundation.layout.Box(Modifier.fillMaxSize().background(Nimbus.Bg)) { StoragePage(onBack) }
    }
}
