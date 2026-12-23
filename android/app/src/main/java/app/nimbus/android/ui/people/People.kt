// You -> People, All devices and Servers pages (owners and admins): accounts, device limits, saved servers.

package app.nimbus.android.ui.people

import app.nimbus.android.ui.tv.tvField
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.outlined.Devices
import androidx.compose.material.icons.outlined.Lock
import androidx.compose.material.icons.outlined.Person
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.text.font.FontWeight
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
import kotlinx.coroutines.launch

@Composable
private fun Note(text: String, red: Boolean = false) =
    Text(text, Modifier.padding(horizontal = 20.dp, vertical = 8.dp), color = if (red) Nimbus.Red else Nimbus.Faint, fontSize = 12.sp, lineHeight = 17.sp)

/** A scrolling dialog for one person or one device. */
@Composable
private fun Sheet(title: String, subtitle: String?, onClose: () -> Unit, content: @Composable ColumnScope.() -> Unit) {
    AlertDialog(
        onDismissRequest = onClose, containerColor = Nimbus.SurfaceHigh,
        title = { Column { Text(title); if (subtitle != null) Text(subtitle, color = Nimbus.Dim, fontSize = 13.sp) } },
        text = { Column(Modifier.verticalScroll(rememberScrollState()), content = content) },
        confirmButton = { TextButton(onClick = onClose) { Text("Done") } },
    )
}

/** You → People (owners and admins): who has an account, their role, and what each member may do. */
@Composable
fun PeoplePage(onBack: () -> Unit) {
    val app = app()
    val scope = rememberCoroutineScope()
    var people by remember { mutableStateOf<List<Member>?>(null) }
    var error by remember { mutableStateOf<String?>(null) }
    var openId by remember { mutableStateOf<String?>(null) }
    var inviting by remember { mutableStateOf(false) }
    var code by remember { mutableStateOf<Pair<String, String>?>(null) }      // name, invite code
    var removing by remember { mutableStateOf<Member?>(null) }

    suspend fun load() { try { people = app.api?.members(); error = null } catch (e: Exception) { error = e.message } }
    fun act(work: suspend () -> Unit) { scope.launch { try { work(); error = null } catch (e: Exception) { error = e.message }; load() } }
    LaunchedEffect(Unit) { load() }

    SubPage("People", onBack) {
        Group {
            people?.forEachIndexed { i, m ->
                if (i > 0) Hairline()
                Item(Icons.Outlined.Person, m.name.ifBlank { "Someone" } + (if (m.pending) "  (invited)" else ""), PermLabels.summary(m)) { openId = m.id }
            }
            if (people == null && error == null) Text("Loading…", Modifier.padding(16.dp), color = Nimbus.Dim)
        }
        Group { Item(Icons.Filled.Add, "Invite someone") { inviting = true } }
        if (error != null) Note(error ?: "", red = true)
        Note("Owner: everything. Admin: everything except removing the owner or the server. Member: watches, and only does the extra things you switch on for them.")
    }

    people?.firstOrNull { it.id == openId }?.let { m ->
        Sheet(m.name.ifBlank { "Someone" }, if (m.isOwner) "Owner" else if (m.isAdmin) "Admin" else "Member", { openId = null }) {
            if (m.isOwner || !m.canEdit) Text(if (m.isOwner) "The owner can do everything on this server." else "You can't change this person.", color = Nimbus.Dim, fontSize = 14.sp)
            else {
                Choice("Role", listOf("member" to "Member", "admin" to "Admin"), if (m.isAdmin) "admin" else "member") { r -> act { app.api?.setRole(m.id, r == "admin") } }
                if (m.isAdmin) Text("Admins can do everything except remove the owner or the server.", Modifier.padding(horizontal = 16.dp), color = Nimbus.Faint, fontSize = 12.sp)
                else {
                    val switches = PermLabels.switches(m.perms)
                    if (switches.isNotEmpty()) Text("MAY ALSO", Modifier.padding(start = 16.dp, top = 10.dp), color = Nimbus.Faint, fontSize = 11.sp, fontWeight = FontWeight.Bold)
                    switches.forEach { (key, label, on) -> Toggle(label, null, on) { v -> act { app.api?.setPerm(m.id, key, v) } } }
                }
                Spacer(Modifier.height(8.dp))
                if (m.pending || m.devices == 0) TextButton(onClick = { act { app.api?.newInvite(m.id)?.let { code = m.name to it } } }) { Text("New invite code", color = Nimbus.Sky) }
                TextButton(onClick = { removing = m }) { Text("Remove from this server", color = Nimbus.Red) }
            }
        }
    }
    if (inviting) {
        var name by remember { mutableStateOf("") }
        var admin by remember { mutableStateOf(false) }
        AlertDialog(
            onDismissRequest = { inviting = false }, containerColor = Nimbus.SurfaceHigh, title = { Text("Invite someone") },
            text = {
                Column {
                    OutlinedTextField(modifier = Modifier.tvField(), value = name, onValueChange = { name = it.take(30) }, singleLine = true, label = { Text("Their name") })
                    Toggle("Admin", "Can manage the server and its people", admin) { admin = it }
                    Text("They start with no profile: on their device they bring their own or start fresh.", color = Nimbus.Faint, fontSize = 12.sp)
                }
            },
            confirmButton = { TextButton(enabled = name.isNotBlank(), onClick = { val n = name.trim(); inviting = false; act { app.api?.invite(n, admin)?.second?.let { code = n to it } } }) { Text("Create invite") } },
            dismissButton = { TextButton(onClick = { inviting = false }) { Text("Cancel") } },
        )
    }
    code?.let { (name, c) ->
        AlertDialog(
            onDismissRequest = { code = null }, containerColor = Nimbus.SurfaceHigh, title = { Text("Invite for $name") },
            text = { Column { Text(c, fontSize = 30.sp, fontWeight = FontWeight.Bold, color = Nimbus.Text, letterSpacing = 3.sp); Spacer(Modifier.height(8.dp)); Text("They enter this code in Nimbus, under “I have an invite”. It works once.", color = Nimbus.Dim, fontSize = 13.sp) } },
            confirmButton = { TextButton(onClick = { code = null }) { Text("Done") } },
        )
    }
    removing?.let { m ->
        AlertDialog(
            onDismissRequest = { removing = null }, containerColor = Nimbus.SurfaceHigh, title = { Text("Remove ${m.name}?") },
            text = { Text("Their account, profiles, progress and lists on this server are deleted, and their devices are signed out. This can't be undone.") },
            confirmButton = { TextButton(onClick = { removing = null; openId = null; act { app.api?.removeMember(m.id) } }) { Text("Remove", color = Nimbus.Red) } },
            dismissButton = { TextButton(onClick = { removing = null }) { Text("Cancel") } },
        )
    }
}

/** A lock and plain words when the device in hand is limited. Shown at the top of You → Devices. */
@Composable
fun ThisDeviceCard(onAllDevices: (() -> Unit)?) {
    val app = app()
    val s = app.session.state.collectAsState().value
    var st by remember { mutableStateOf<DeviceStanding?>(null) }
    var names by remember { mutableStateOf<Map<String, String>>(emptyMap()) }
    LaunchedEffect(s.serverId, s.token) {
        try { st = app.api?.standing(); names = app.api?.profileCards()?.associate { it.id to it.name } ?: emptyMap() } catch (e: Exception) { }
    }
    val lines = st?.limits?.describe(names) ?: emptyList()
    Group("This device") {
        Row(Modifier.fillMaxWidth().padding(16.dp), verticalAlignment = Alignment.Top) {
            if (lines.isNotEmpty()) { Icon(Icons.Outlined.Lock, "Limited", tint = Nimbus.Sky, modifier = Modifier.size(20.dp)); Spacer(Modifier.width(12.dp)) }
            Column(Modifier.weight(1f)) {
                Text(app.deviceName + (if (lines.isNotEmpty()) "  ·  Limited" else ""), color = Nimbus.Text, fontSize = 15.sp, fontWeight = FontWeight.SemiBold)
                if (lines.isEmpty()) Text(if (st?.trusted == true && st?.pins != false) "Your personal device: no PIN is asked here." else "No limits on this device.", color = Nimbus.Dim, fontSize = 13.sp)
                else {
                    lines.forEach { Text("•  $it", color = Nimbus.Dim, fontSize = 13.sp, lineHeight = 18.sp) }
                    Text("The server's owner or an admin set this, and only they can change it.", Modifier.padding(top = 6.dp), color = Nimbus.Faint, fontSize = 12.sp)
                }
            }
        }
        if (onAllDevices != null) { Hairline(); Item(Icons.Outlined.Devices, "All devices", "Limits and profiles", onClick = onAllDevices) }
    }
}

/** You → Devices → All devices (owners and admins): every device, what it is limited to, which profiles it shows. */
@Composable
fun AllDevicesPage(onBack: () -> Unit) {
    val app = app()
    val scope = rememberCoroutineScope()
    var devices by remember { mutableStateOf<List<DeviceInfo>?>(null) }
    var profiles by remember { mutableStateOf<List<ProfileRef>>(emptyList()) }
    var error by remember { mutableStateOf<String?>(null) }
    var openId by remember { mutableStateOf<String?>(null) }
    var retry by remember { mutableStateOf<(suspend (String?) -> Unit)?>(null) }      // waiting for the password
    var pwError by remember { mutableStateOf<String?>(null) }
    var removing by remember { mutableStateOf<DeviceInfo?>(null) }

    suspend fun load() { try { val r = app.api?.deviceList(true); devices = r?.first; profiles = r?.second ?: emptyList(); error = null } catch (e: Exception) { error = e.message } }
    /** Runs a change; when the server wants the password first, asks for it and runs the change again. */
    fun act(work: suspend (String?) -> Unit) {
        scope.launch {
            try { work(null); error = null }
            catch (e: ApiError) { if (e.needsPassword) { pwError = null; retry = work } else error = e.message }
            catch (e: Exception) { error = e.message }
            load()
        }
    }
    LaunchedEffect(Unit) { load() }
    val names = profiles.associate { it.id to it.name }

    SubPage("All devices", onBack) {
        val by = devices?.groupBy { it.userName ?: "Yours" } ?: emptyMap()
        by.forEach { (who, list) ->
            Group(who) {
                list.forEachIndexed { i, d ->
                    if (i > 0) Hairline()
                    Item(if (d.limits.any || d.profiles != null) Icons.Outlined.Lock else Icons.Outlined.Devices, d.name + (if (d.current) "  (this one)" else ""),
                        when { d.limits.any -> "Limited"; d.profiles != null -> "${d.profiles.size} profile" + (if (d.profiles.size == 1) "" else "s"); d.trusted -> "Personal"; else -> null }) { openId = d.id }
                }
            }
        }
        if (devices == null && error == null) Note("Loading…")
        if (error != null) Note(error ?: "", red = true)
        Note("Limits can only take things away from a device: it never gets more than its person may do.")
    }

    devices?.firstOrNull { it.id == openId }?.let { d ->
        Sheet(d.name, listOfNotNull(d.userName, d.platform.ifBlank { null }).joinToString("  ·  ").ifBlank { null }, { openId = null }) {
            val l = d.limits
            Text("LIMITS", Modifier.padding(start = 16.dp, top = 4.dp), color = Nimbus.Faint, fontSize = 11.sp, fontWeight = FontWeight.Bold)
            Toggle("Can't add to or change the library", "No downloads to the server, uploads, edits or deletes from this device", l.noAdd) { v -> act { pw -> app.api?.setDeviceLimits(d.id, l.copy(noAdd = v), pw) } }
            Toggle("Can't change settings", "No server settings, people or devices from this device", l.noSettings) { v -> act { pw -> app.api?.setDeviceLimits(d.id, l.copy(noSettings = v), pw) } }
            Toggle("Kids device", "Only shows Kids profiles", l.kids) { v -> act { pw -> app.api?.setDeviceLimits(d.id, l.copy(kids = v), pw) } }
            Text("PROFILES ON THIS DEVICE", Modifier.padding(start = 16.dp, top = 12.dp), color = Nimbus.Faint, fontSize = 11.sp, fontWeight = FontWeight.Bold)
            val mine = profiles.filter { it.owner == null || d.userId == null || it.owner == d.userId || d.profiles?.contains(it.id) == true }
            Toggle("All of this person's profiles", null, d.profiles == null) { v -> act { pw -> app.api?.setDeviceProfiles(d.id, if (v) null else mine.map { it.id }, pw) } }
            if (d.profiles != null) profiles.forEach { p ->
                val on = p.id in d.profiles
                Toggle(p.name + (if (p.kids) "  (Kids)" else ""), null, on) { v -> act { pw -> app.api?.setDeviceProfiles(d.id, if (v) d.profiles + p.id else d.profiles - p.id, pw) } }
            }
            if (d.profiles != null && d.profiles.isEmpty()) Text("No profile yet. Its person can ask for one from the device (“Add my profile to this device”).", Modifier.padding(horizontal = 16.dp), color = Nimbus.Faint, fontSize = 12.sp)
            if (!d.current) TextButton(onClick = { removing = d }) { Text("Sign this device out", color = Nimbus.Red) }
        }
    }
    retry?.let { work ->
        PasswordDialog("Confirm it's you", "Changing what a device may do needs your account password.", "Confirm", false, false, pwError,
            onSubmit = { pw -> scope.launch { try { work(pw); retry = null; error = null } catch (e: Exception) { pwError = e.message }; load() } }, onCancel = { retry = null })
    }
    removing?.let { d ->
        AlertDialog(
            onDismissRequest = { removing = null }, containerColor = Nimbus.SurfaceHigh, title = { Text("Sign ${d.name} out?") },
            text = { Text("It will need a code or the password to connect again.") },
            confirmButton = { TextButton(onClick = { removing = null; openId = null; act { app.api?.removeDevice(d.id) } }) { Text("Sign out", color = Nimbus.Red) } },
            dismissButton = { TextButton(onClick = { removing = null }) { Text("Cancel") } },
        )
    }
}

/** You → Servers: every server this app is signed in to. Tap to switch; the profile's ratings and lists follow along. */
@Composable
fun ServersPage(onBack: () -> Unit) {
    val app = app()
    val s = app.session.state.collectAsState().value
    var tick by remember { mutableStateOf(0) }
    var forget by remember { mutableStateOf<SavedServer?>(null) }
    val others = remember(tick, s.serverId, s.baseUrl) { app.servers.others(s) }
    val uuid = remember(tick, s.serverId, s.profileId) { app.servers.get(SavedServer.keyOf(s))?.profileUuid }
    LaunchedEffect(s.serverId, s.profileId) { app.servers.remember(s); tick++ }

    SubPage("Servers", onBack) {
        Group("In use") {
            Row(Modifier.fillMaxWidth().padding(16.dp), verticalAlignment = Alignment.CenterVertically) {
                Column(Modifier.weight(1f)) {
                    Text(s.serverName ?: "Your server", color = Nimbus.Text, fontSize = 15.sp, fontWeight = FontWeight.SemiBold)
                    Text(listOfNotNull(s.userName?.ifBlank { null }, s.role?.replaceFirstChar { it.uppercase() }, s.profileName?.let { "Profile: $it" }).joinToString("  ·  "), color = Nimbus.Dim, fontSize = 13.sp)
                }
                Text("Connected", Modifier.clip(RoundedCornerShape(50)).background(Nimbus.Ok.copy(alpha = 0.15f)).padding(horizontal = 10.dp, vertical = 4.dp), color = Nimbus.Ok, fontSize = 12.sp, fontWeight = FontWeight.SemiBold)
            }
        }
        if (others.isNotEmpty()) Group("Also signed in to") {
            others.forEachIndexed { i, o ->
                if (i > 0) Hairline()
                Row(Modifier.fillMaxWidth().clickable { app.switchServer(o.key) }.padding(start = 16.dp, top = 10.dp, bottom = 10.dp, end = 4.dp), verticalAlignment = Alignment.CenterVertically) {
                    Column(Modifier.weight(1f)) {
                        Text(o.serverName ?: o.baseUrl, color = Nimbus.Text, fontSize = 15.sp)
                        Text(
                            when { o.profileId == null -> "No profile chosen yet"; uuid != null && o.profileUuid == uuid -> "Same profile: ratings and lists stay in step"; else -> "Profile: ${o.profileName ?: "another one"}" },
                            color = Nimbus.Faint, fontSize = 12.sp,
                        )
                    }
                    Text("Switch", color = Nimbus.Sky, fontSize = 13.sp, fontWeight = FontWeight.SemiBold)
                    IconButton(onClick = { forget = o }) { Icon(Icons.Filled.Close, "Remove ${o.serverName ?: "server"}", tint = Nimbus.Faint, modifier = Modifier.size(18.dp)) }
                }
            }
        }
        Group { Item(Icons.Filled.Add, "Add a server") { app.addServer() } }
        Note("Your profile can live on several servers. Ratings, lists and the profile's look travel between them through this app; what you were watching stays with each server, because their files differ.")
    }
    forget?.let { o ->
        AlertDialog(
            onDismissRequest = { forget = null }, containerColor = Nimbus.SurfaceHigh, title = { Text("Remove ${o.serverName ?: "this server"}?") },
            text = { Text("This device signs out of it. Your account and profiles stay on that server.") },
            confirmButton = { TextButton(onClick = { app.forgetServer(o.key); forget = null; tick++ }) { Text("Remove", color = Nimbus.Red) } },
            dismissButton = { TextButton(onClick = { forget = null }) { Text("Cancel") } },
        )
    }
}
