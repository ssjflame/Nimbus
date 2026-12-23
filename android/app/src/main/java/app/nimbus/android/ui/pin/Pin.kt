// Dialogs and settings sections for profile PINs and the account-password prompt.

package app.nimbus.android.ui.pin

import app.nimbus.android.ui.tv.tvField
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.Lock
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import app.nimbus.android.data.*
import app.nimbus.android.ui.app
import app.nimbus.android.ui.main.Group
import app.nimbus.android.ui.main.Hairline
import app.nimbus.android.ui.main.Item
import app.nimbus.android.ui.main.NumberPad
import app.nimbus.android.ui.main.PinDialog
import app.nimbus.android.ui.main.Toggle
import app.nimbus.android.ui.theme.Nimbus
import kotlinx.coroutines.launch

/** Choosing a new PIN: type it, then type it again. 4 to 8 digits; works with a finger and a TV remote. */
@Composable
fun SetPinDialog(profileName: String, why: String?, busy: Boolean, error: String?, onSet: (String) -> Unit, onCancel: () -> Unit) {
    var first by remember { mutableStateOf<String?>(null) }
    var pin by remember { mutableStateOf("") }
    var mismatch by remember { mutableStateOf(false) }
    AlertDialog(
        onDismissRequest = onCancel, containerColor = Nimbus.SurfaceHigh,
        title = { Text(if (first == null) "Choose a PIN for $profileName" else "Type it once more", textAlign = TextAlign.Center, modifier = Modifier.fillMaxWidth()) },
        text = {
            Column(Modifier.fillMaxWidth(), horizontalAlignment = Alignment.CenterHorizontally) {
                Text(why ?: "4 to 8 digits. You'll enter it when you open this profile.", color = Nimbus.Dim, textAlign = TextAlign.Center, fontSize = 13.sp)
                Spacer(Modifier.height(14.dp))
                Row(horizontalArrangement = Arrangement.spacedBy(10.dp), modifier = Modifier.height(18.dp), verticalAlignment = Alignment.CenterVertically) {
                    repeat(pin.length.coerceAtLeast(4)) { i -> Box(Modifier.size(12.dp).clip(CircleShape).background(if (i < pin.length) Nimbus.Text else Nimbus.Line)) }
                }
                val msg = if (mismatch) "Those two didn't match. Start again." else error
                if (msg != null) Text(msg, color = Nimbus.Red, fontSize = 13.sp, textAlign = TextAlign.Center, modifier = Modifier.padding(top = 10.dp))
                Spacer(Modifier.height(14.dp))
                NumberPad(
                    onDigit = { if (pin.length < 8 && !busy) { pin += it; mismatch = false } }, onDelete = { pin = pin.dropLast(1) },
                    onDone = if (pin.length >= 4 && !busy) ({
                        val a = first
                        if (a == null) { first = pin; pin = "" }
                        else if (a == pin) onSet(pin)
                        else { first = null; pin = ""; mismatch = true }
                    }) else null, keySize = 52,
                )
            }
        },
        confirmButton = {}, dismissButton = { TextButton(onClick = onCancel) { Text("Cancel") } },
    )
}

/** Asks for the account password (changing a device's limits, switching a safety rule off). */
@Composable
fun PasswordDialog(title: String, message: String, confirm: String, danger: Boolean, busy: Boolean, error: String?, onSubmit: (String) -> Unit, onCancel: () -> Unit) {
    var password by remember { mutableStateOf("") }
    AlertDialog(
        onDismissRequest = onCancel, containerColor = Nimbus.SurfaceHigh,
        title = { Text(title) },
        text = {
            Column {
                Text(message, color = Nimbus.Dim, fontSize = 14.sp)
                Spacer(Modifier.height(12.dp))
                OutlinedTextField(modifier = Modifier.tvField(), value = password, onValueChange = { password = it }, singleLine = true, label = { Text("Account password") },
                    visualTransformation = PasswordVisualTransformation(), keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password))
                if (error != null) Text(error, color = Nimbus.Red, fontSize = 13.sp, modifier = Modifier.padding(top = 8.dp))
            }
        },
        confirmButton = { TextButton(enabled = password.isNotEmpty() && !busy, onClick = { onSubmit(password) }) { Text(if (busy) "Working…" else confirm, color = if (danger) Nimbus.Red else Nimbus.Sky) } },
        dismissButton = { TextButton(onClick = onCancel) { Text("Cancel") } },
    )
}

/** Edit profile → PIN: set, change or remove the PIN on the profile in use. Proof is the current PIN, or the account password for a first PIN. */
@Composable
fun PinSection() {
    val app = app()
    val scope = rememberCoroutineScope()
    val s = app.session.state.collectAsState().value
    val pid = s.profileId ?: return
    if (s.standalone) return
    var hasPin by remember { mutableStateOf<Boolean?>(null) }
    var step by remember { mutableStateOf("") }          // "", current, new, password, remove, forgot
    var current by remember { mutableStateOf<String?>(null) }
    var fresh by remember { mutableStateOf("") }
    var busy by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf<String?>(null) }
    val name = s.profileName ?: "this profile"

    suspend fun load() { hasPin = try { app.api?.standing()?.takeIf { it.pins }?.hasPin?.get(pid) } catch (e: Exception) { null } }
    LaunchedEffect(pid) { load() }
    val has = hasPin ?: return           // older server or offline: no PIN controls
    fun go(work: suspend () -> Unit) {
        busy = true
        scope.launch {
            try { work(); step = ""; current = null; fresh = ""; error = null; load() }
            catch (e: ApiError) { error = if (e.pin == "required-for-admins") "Owners and admins keep a PIN on their profiles. Switch that rule off under Account first." else e.message }
            catch (e: Exception) { error = e.message } finally { busy = false }
        }
    }

    Group("Profile PIN") {
        Item(Icons.Outlined.Lock, if (has) "Change PIN" else "Set a PIN", if (has) "On" else "Off") { error = null; step = if (has) "current" else "new" }
        if (has) {
            Hairline(); Item(Icons.Outlined.Lock, "Remove PIN", danger = true) { error = null; step = "remove" }
            Hairline(); Item(Icons.Outlined.Lock, "Forgot the PIN") { error = null; step = "forgot" }
        }
    }
    Text(
        if (has) "$name asks for its PIN when it is opened, on every device that isn't marked as personal." else "With a PIN, nobody else can open $name, on any device.",
        Modifier.padding(horizontal = 20.dp, vertical = 8.dp), color = Nimbus.Faint, fontSize = 12.sp,
    )
    when (step) {
        "current" -> PinDialog("Current PIN", "Enter the PIN $name has now.", error, busy, onSubmit = { current = it; error = null; step = "new" }, onCancel = { step = "" })
        "new" -> SetPinDialog(name, null, busy, error, onSet = { pin ->
            fresh = pin
            if (current != null) go { app.api?.setProfilePin(pid, pin, current, null) } else { error = null; step = "password" }
        }, onCancel = { step = ""; current = null })
        "password" -> PasswordDialog("Confirm it's you", "Enter your account password to put a PIN on $name.", "Set PIN", false, busy, error,
            onSubmit = { pw -> go { app.api?.setProfilePin(pid, fresh, null, pw) } }, onCancel = { step = "" })
        "remove" -> PinDialog("Remove the PIN?", "Enter the current PIN for $name to remove it.", error, busy, onSubmit = { pin -> go { app.api?.clearProfilePin(pid, pin, null) } }, onCancel = { step = "" })
        "forgot" -> PasswordDialog("Forgot the PIN", "Your account password removes the PIN from $name. You can set a new one afterwards.", "Remove PIN", true, busy, error,
            onSubmit = { pw -> go { app.api?.resetProfilePin(pid, pw) } }, onCancel = { step = "" })
    }
}

/**
 * Account → safety. "This is my personal device" skips PIN prompts here. Owners and admins also see the rule that
 * their profiles need a PIN; switching it off is allowed, behind a plain warning and the account password.
 */
@Composable
fun PinRuleSection() {
    val app = app()
    val scope = rememberCoroutineScope()
    val s = app.session.state.collectAsState().value
    if (s.standalone) return
    var st by remember { mutableStateOf<DeviceStanding?>(null) }
    var manager by remember { mutableStateOf(false) }
    var warn by remember { mutableStateOf(false) }
    var askPassword by remember { mutableStateOf(false) }
    var busy by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf<String?>(null) }
    var note by remember { mutableStateOf<String?>(null) }

    suspend fun load() { try { st = app.api?.standing(); manager = app.api?.rights()?.manager == true } catch (e: Exception) { } }
    LaunchedEffect(s.serverId, s.token) { load() }
    val now = st ?: return
    if (!now.pins) return                // profile PINs are switched off on this server
    val rule = if (manager) now.requirePin else null
    val id = now.deviceId
    if (rule == null && id == null) return

    Group("Profile safety") {
        if (rule != null) Toggle("Ask for a PIN on my profiles", "Owners and admins: on every device that isn't marked as personal", rule) { on ->
            note = null
            if (on) scope.launch { try { app.api?.requirePins(true); load() } catch (e: Exception) { note = e.message } } else warn = true
        }
        if (rule != null && id != null) Hairline()
        if (id != null) Toggle("This is my personal device", "No PIN is asked here. Only for a device nobody else uses", now.trusted) { on ->
            note = null
            scope.launch {
                try { app.api?.trustDevice(id, on); load() }
                catch (e: ApiError) { note = if (e.code == 403) "This can only be switched on from a device that is already marked as personal, or on the server itself." else e.message }
                catch (e: Exception) { note = e.message }
            }
        }
    }
    if (note != null) Text(note ?: "", Modifier.padding(horizontal = 20.dp, vertical = 8.dp), color = Nimbus.Red, fontSize = 12.sp)

    if (warn) AlertDialog(
        onDismissRequest = { warn = false }, containerColor = Nimbus.SurfaceHigh,
        title = { Text("This is a highly risky idea") },
        text = {
            Column {
                Text("Without PINs, anyone holding one of your devices can:", color = Nimbus.Text, fontSize = 14.sp, fontWeight = FontWeight.SemiBold)
                Spacer(Modifier.height(8.dp))
                listOf("open your profiles and see what you watch", "change the server's settings and its library",
                    "invite people, remove people and change what they may do", "delete films and shows from the server").forEach {
                    Text("•  $it", color = Nimbus.Dim, fontSize = 13.sp, modifier = Modifier.padding(vertical = 2.dp))
                }
                Spacer(Modifier.height(10.dp))
                Text("Marking only your own phone as personal is the safer way to skip the PIN.", color = Nimbus.Dim, fontSize = 13.sp)
            }
        },
        confirmButton = { TextButton(onClick = { warn = false; error = null; askPassword = true }) { Text("Turn off anyway", color = Nimbus.Red) } },
        dismissButton = { TextButton(onClick = { warn = false }) { Text("Keep PINs on") } },
    )
    if (askPassword) PasswordDialog("Turn off profile PINs", "Enter your account password to confirm. This is written to the server's activity log.", "Turn off", true, busy, error,
        onSubmit = { pw ->
            busy = true
            scope.launch {
                try { app.api?.requirePins(false, pw); askPassword = false; load() }
                catch (e: Exception) { error = e.message } finally { busy = false }
            }
        }, onCancel = { askPassword = false })
}
