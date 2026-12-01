package app.nimbus.android.ui.onboarding

import androidx.activity.compose.BackHandler
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.compose.animation.core.LinearEasing
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.systemBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.filled.QrCodeScanner
import androidx.compose.material.icons.filled.Wifi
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
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import app.nimbus.android.NimbusApp
import app.nimbus.android.data.ApiException
import app.nimbus.android.data.AuthResult
import app.nimbus.android.data.Discovery
import app.nimbus.android.data.FoundServer
import app.nimbus.android.data.PairLink
import app.nimbus.android.data.Profile
import app.nimbus.android.ui.ErrorText
import app.nimbus.android.ui.Loading
import app.nimbus.android.ui.PrimaryButton
import app.nimbus.android.ui.QuietButton
import app.nimbus.android.ui.Wordmark
import app.nimbus.android.ui.app
import app.nimbus.android.ui.theme.Nimbus
import com.journeyapps.barcodescanner.ScanContract
import com.journeyapps.barcodescanner.ScanOptions
import kotlinx.coroutines.launch

private enum class Step { Welcome, Connect, SignIn }

/** Soft glow behind the onboarding screens (two blurred-looking radial gradients, no bitmap needed). */
@Composable
private fun Backdrop(content: @Composable () -> Unit) {
    // the two glows drift very slowly, so the screen feels alive without drawing attention
    val drift = rememberInfiniteTransition(label = "drift")
    val a by drift.animateFloat(0f, 1f, infiniteRepeatable(tween(16000, easing = LinearEasing), RepeatMode.Reverse), label = "a")
    Box(
        Modifier.fillMaxSize().background(Nimbus.Bg)
            .background(Brush.radialGradient(listOf(Nimbus.Blue.copy(alpha = 0.28f), Color.Transparent), center = androidx.compose.ui.geometry.Offset(a * 500f, a * 260f), radius = 1400f))
            .background(Brush.radialGradient(listOf(Nimbus.Violet.copy(alpha = 0.20f), Color.Transparent), center = androidx.compose.ui.geometry.Offset(1400f - a * 420f, 2600f - a * 300f), radius = 1600f)),
    ) { content() }
}

/** Saves the sign-in and remembers which address worked. */
private fun finish(app: NimbusApp, baseUrl: String, fingerprint: String?, r: AuthResult) {
    app.session.update {
        it.copy(
            baseUrl = baseUrl, token = r.token,
            fingerprint = if (baseUrl.startsWith("https://")) (fingerprint ?: r.server?.fingerprint) else null,
            serverName = r.server?.name, serverId = r.server?.id, userName = r.userName, role = r.role, profileId = null, profileName = null,
        )
    }
}

/** Tries each address the QR / discovery gave us until one answers. */
private suspend fun tryServers(app: NimbusApp, urls: List<String>, fingerprint: String?, call: suspend (app.nimbus.android.data.NimbusApi) -> AuthResult): String? {
    var last: String? = "Couldn't find the server"
    // plain LAN addresses first (fast), then pinned https ones
    for (u in urls.sortedBy { if (it.startsWith("https://")) 1 else 0 }) {
        if (u.startsWith("https://") && fingerprint == null) { last = "Scan the QR code on the server to connect securely"; continue }
        try {
            val r = call(app.clientFor(u, if (u.startsWith("https://")) fingerprint else null) { null })
            finish(app, u, fingerprint, r)
            return null
        } catch (e: ApiException) {
            last = e.message
            if (e.code > 0) return last      // the server answered (wrong code, locked out…): other addresses won't differ
        }
    }
    return last
}

@Composable
fun Onboarding(pendingLink: PairLink?, onLinkUsed: () -> Unit) {
    val app = app()
    var step by rememberSaveable { mutableStateOf(Step.Welcome) }
    var address by rememberSaveable { mutableStateOf("") }
    val scope = rememberCoroutineScope()
    var busy by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf<String?>(null) }

    fun claim(link: PairLink) {
        busy = true; error = null
        scope.launch {
            error = tryServers(app, link.urls, link.fingerprint) { it.claim(link.code, app.deviceName) }
            busy = false
        }
    }
    LaunchedEffect(pendingLink) { if (pendingLink != null) { step = Step.Connect; onLinkUsed(); claim(pendingLink) } }
    BackHandler(step != Step.Welcome) { step = if (step == Step.SignIn) Step.Connect else Step.Welcome; error = null }

    Backdrop {
        Box(Modifier.fillMaxSize().systemBarsPadding().imePadding(), contentAlignment = Alignment.Center) {
            Column(
                Modifier.widthIn(max = 460.dp).fillMaxWidth().verticalScroll(rememberScrollState()).padding(horizontal = 28.dp, vertical = 24.dp),
                horizontalAlignment = Alignment.CenterHorizontally,
            ) {
                when (step) {
                    Step.Welcome -> Welcome(onConnect = { step = Step.Connect })
                    Step.Connect -> Connect(
                        busy = busy, error = error, address = address, onAddress = { address = it },
                        onBack = { step = Step.Welcome; error = null }, onClaim = ::claim, onError = { error = it },
                        onSignIn = { step = Step.SignIn; error = null },
                    )
                    Step.SignIn -> SignIn(address = address, onAddress = { address = it }, onBack = { step = Step.Connect; error = null })
                }
            }
        }
    }
}

@Composable
private fun Welcome(onConnect: () -> Unit) {
    var shown by remember { mutableStateOf(false) }
    LaunchedEffect(Unit) { shown = true }
    val fade by animateFloatAsState(if (shown) 1f else 0f, tween(900), label = "fade")
    val grow by animateFloatAsState(if (shown) 1f else 0.9f, tween(900), label = "grow")
    Wordmark(56, Modifier.graphicsLayer { alpha = fade; scaleX = grow; scaleY = grow })
    Spacer(Modifier.height(18.dp))
    Text("Your films and shows,\nfrom your own server.", style = MaterialTheme.typography.headlineMedium, color = Nimbus.Text, textAlign = TextAlign.Center)
    Spacer(Modifier.height(12.dp))
    Text("Connect this device to the Nimbus server on your Mac or NAS. Nothing is stored anywhere else.", color = Nimbus.Dim, textAlign = TextAlign.Center, style = MaterialTheme.typography.bodyLarge)
    Spacer(Modifier.height(40.dp))
    PrimaryButton("Connect to a server", Modifier.fillMaxWidth(), onClick = onConnect)
    Spacer(Modifier.height(14.dp))
    Text("No server yet? Install Nimbus on a computer first and choose “Set up this device as a server”.", color = Nimbus.Dim, textAlign = TextAlign.Center, style = MaterialTheme.typography.bodySmall)
}

@Composable
private fun Header(title: String, sub: String, onBack: () -> Unit) {
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
        IconButton(onClick = onBack) { Icon(Icons.AutoMirrored.Filled.ArrowBack, "Back", tint = Nimbus.Text) }
    }
    Text(title, style = MaterialTheme.typography.headlineMedium, color = Nimbus.Text, textAlign = TextAlign.Center)
    Spacer(Modifier.height(8.dp))
    Text(sub, color = Nimbus.Dim, textAlign = TextAlign.Center, style = MaterialTheme.typography.bodyMedium)
    Spacer(Modifier.height(26.dp))
}

/** Six big boxes backed by one hidden text field: paste works, the keyboard stays numeric, boxes fill as you type. */
@Composable
fun CodeBoxes(code: String, onCode: (String) -> Unit, onDone: () -> Unit) {
    val focus = remember { FocusRequester() }
    BasicTextField(
        value = code,
        onValueChange = { v -> val d = v.filter { it.isDigit() }.take(6); onCode(d); if (d.length == 6 && code.length < 6) onDone() },
        modifier = Modifier.focusRequester(focus),
        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.NumberPassword, imeAction = ImeAction.Done),
        keyboardActions = KeyboardActions(onDone = { onDone() }),
        textStyle = TextStyle(color = Color.Transparent), cursorBrush = SolidColor(Color.Transparent),
        decorationBox = {
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
                for (i in 0 until 6) {
                    if (i == 3) Spacer(Modifier.width(6.dp))
                    val active = i == code.length.coerceAtMost(5)
                    Box(
                        Modifier.size(width = 46.dp, height = 58.dp).clip(RoundedCornerShape(14.dp)).background(Nimbus.Surface)
                            .border(if (active) 2.dp else 1.dp, if (active) Nimbus.Blue else Nimbus.Line, RoundedCornerShape(14.dp)),
                        contentAlignment = Alignment.Center,
                    ) { Text(code.getOrNull(i)?.toString() ?: "", color = Nimbus.Text, fontSize = 26.sp, fontWeight = FontWeight.Bold) }
                }
            }
        },
    )
    LaunchedEffect(Unit) { try { focus.requestFocus() } catch (e: Exception) { } }
}

@Composable
private fun Field(value: String, onValue: (String) -> Unit, label: String, password: Boolean = false, keyboard: KeyboardType = KeyboardType.Text, imeAction: ImeAction = ImeAction.Next, onDone: () -> Unit = {}) {
    OutlinedTextField(
        value = value, onValueChange = onValue, label = { Text(label) }, singleLine = true, modifier = Modifier.fillMaxWidth(),
        shape = RoundedCornerShape(14.dp),
        visualTransformation = if (password) PasswordVisualTransformation() else androidx.compose.ui.text.input.VisualTransformation.None,
        keyboardOptions = KeyboardOptions(keyboardType = if (password) KeyboardType.Password else keyboard, imeAction = imeAction, autoCorrectEnabled = false),
        keyboardActions = KeyboardActions(onDone = { onDone() }),
        colors = OutlinedTextFieldDefaults.colors(focusedBorderColor = Nimbus.Blue, unfocusedBorderColor = Nimbus.Line, focusedContainerColor = Nimbus.Surface, unfocusedContainerColor = Nimbus.Surface),
    )
}

@Composable
private fun Connect(
    busy: Boolean, error: String?, address: String, onAddress: (String) -> Unit, onBack: () -> Unit,
    onClaim: (PairLink) -> Unit, onError: (String?) -> Unit, onSignIn: () -> Unit,
) {
    val ctx = LocalContext.current
    var code by rememberSaveable { mutableStateOf("") }
    var picked by remember { mutableStateOf<FoundServer?>(null) }
    val found by remember { Discovery.servers(ctx) }.collectAsState(initial = emptyList())
    val hasCamera = remember { ctx.packageManager.hasSystemFeature(android.content.pm.PackageManager.FEATURE_CAMERA_ANY) }
    val scanner = rememberLauncherForActivityResult(ScanContract()) { res ->
        val link = res.contents?.let { PairLink.parse(it) }
        if (res.contents != null && link == null) onError("That isn't a Nimbus pairing code") else if (link != null) onClaim(link)
    }
    LaunchedEffect(found) { if (picked == null && found.size == 1) picked = found[0] }

    fun submit() {
        val c = PairLink.normalizeCode(code) ?: return onError("Enter the 6-digit code shown on the server")
        val urls = picked?.urls ?: PairLink.normalizeAddress(address)?.let { listOf(it) }
        if (urls == null) return onError(if (found.isEmpty()) "No server found on this Wi-Fi. Type its address below, or scan the QR code" else "Pick your server first")
        onClaim(PairLink(urls, c, picked?.id, null))
    }

    Header("Connect to your server", "On the server open Settings → Account → Add a device. Scan its QR code or type the 6-digit code.", onBack)
    if (hasCamera) {
        PrimaryButton("Scan QR code", Modifier.fillMaxWidth(), busy = busy) {
            scanner.launch(ScanOptions().setDesiredBarcodeFormats(ScanOptions.QR_CODE).setPrompt("Point at the QR code on your server").setBeepEnabled(false).setOrientationLocked(false))
        }
        Spacer(Modifier.height(22.dp))
        Text("or type the code", color = Nimbus.Dim, style = MaterialTheme.typography.bodySmall)
        Spacer(Modifier.height(12.dp))
    }
    CodeBoxes(code, { code = it; onError(null) }, ::submit)
    Spacer(Modifier.height(22.dp))
    if (found.isNotEmpty()) {
        found.forEach { s ->
            val sel = picked == s
            Row(
                Modifier.fillMaxWidth().padding(bottom = 8.dp).clip(RoundedCornerShape(14.dp)).background(Nimbus.Surface)
                    .border(if (sel) 2.dp else 1.dp, if (sel) Nimbus.Blue else Nimbus.Line, RoundedCornerShape(14.dp))
                    .clickable { picked = s }.padding(14.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Icon(Icons.Filled.Wifi, null, tint = if (sel) Nimbus.Sky else Nimbus.Dim)
                Spacer(Modifier.width(12.dp))
                Column { Text(s.name, color = Nimbus.Text, fontWeight = FontWeight.SemiBold); Text("Found on this Wi-Fi", color = Nimbus.Dim, fontSize = 12.sp) }
            }
        }
    } else {
        Field(address, { onAddress(it); onError(null) }, "Server address (e.g. 192.168.1.20)", keyboard = KeyboardType.Uri, imeAction = ImeAction.Done, onDone = ::submit)
        Spacer(Modifier.height(6.dp))
        Text("Looking for servers on this Wi-Fi…", color = Nimbus.Dim, fontSize = 12.sp)
    }
    ErrorText(error)
    Spacer(Modifier.height(18.dp))
    if (!hasCamera || code.length == 6) PrimaryButton("Connect", Modifier.fillMaxWidth(), busy = busy, onClick = ::submit)
    TextButton(onClick = onSignIn) { Text("Sign in with a name and password instead", color = Nimbus.Sky) }
}

@Composable
private fun SignIn(address: String, onAddress: (String) -> Unit, onBack: () -> Unit) {
    val app = app()
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    var name by rememberSaveable { mutableStateOf("") }
    var password by remember { mutableStateOf("") }
    var invite by rememberSaveable { mutableStateOf("") }
    var useInvite by rememberSaveable { mutableStateOf(false) }
    var busy by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf<String?>(null) }
    val found by remember { Discovery.servers(ctx) }.collectAsState(initial = emptyList())

    fun submit() {
        val urls = PairLink.normalizeAddress(address)?.let { listOf(it) } ?: found.firstOrNull()?.urls
        if (urls == null) { error = "Type the server's address"; return }
        if (password.isEmpty() || (!useInvite && name.isBlank()) || (useInvite && invite.isBlank())) { error = "Fill in every box"; return }
        busy = true; error = null
        scope.launch {
            error = tryServers(app, urls, null) { if (useInvite) it.acceptInvite(invite.trim().uppercase(), password, app.deviceName) else it.login(name.trim(), password, app.deviceName) }
            busy = false
        }
    }

    Header(if (useInvite) "Join with an invite" else "Sign in", if (useInvite) "Type the invite code the server's owner gave you and choose a password." else "Use the name and password of your account on the server.", onBack)
    Field(address, { onAddress(it) }, if (found.isNotEmpty()) "Server address (found: ${found[0].name})" else "Server address", keyboard = KeyboardType.Uri)
    Spacer(Modifier.height(10.dp))
    if (useInvite) Field(invite, { invite = it }, "Invite code") else Field(name, { name = it }, "Name")
    Spacer(Modifier.height(10.dp))
    Field(password, { password = it }, if (useInvite) "Choose a password" else "Password", password = true, imeAction = ImeAction.Done, onDone = ::submit)
    ErrorText(error)
    Spacer(Modifier.height(20.dp))
    PrimaryButton(if (useInvite) "Join" else "Sign in", Modifier.fillMaxWidth(), busy = busy, onClick = ::submit)
    TextButton(onClick = { useInvite = !useInvite; error = null }) { Text(if (useInvite) "I already have an account" else "I have an invite code", color = Nimbus.Sky) }
}

private val AvatarColors = listOf(Color(0xFF4F7BFF), Color(0xFF3DDC84), Color(0xFFFFB020), Color(0xFFE5484D), Color(0xFF7B5CFF), Color(0xFF38C6F4), Color(0xFFFF7AB6), Color(0xFF9AA6BC))

/** "Who's watching?" — wraps into centred rows, so the full 10 profiles never run off any screen. */
@OptIn(ExperimentalLayoutApi::class)
@Composable
fun ProfilePicker() {
    val app = app()
    val scope = rememberCoroutineScope()
    var profiles by remember { mutableStateOf<List<Profile>?>(null) }
    var error by remember { mutableStateOf<String?>(null) }

    suspend fun load() {
        try {
            val api = app.api ?: return
            var list = api.profiles()
            if (list.isEmpty()) {    // a brand-new account: make its first profile
                api.createProfile(app.session.current.userName?.ifBlank { null } ?: "Me")
                list = api.profiles()
            }
            profiles = list; error = null
        } catch (e: ApiException) {
            if (e.code == 401) app.session.signOut() else error = e.message
        }
    }
    LaunchedEffect(Unit) { load() }

    Backdrop {
        Column(Modifier.fillMaxSize().systemBarsPadding().verticalScroll(rememberScrollState()).padding(24.dp), horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.Center) {
            Wordmark(30)
            Spacer(Modifier.height(28.dp))
            Text("Who's watching?", style = MaterialTheme.typography.headlineMedium, color = Nimbus.Text)
            Spacer(Modifier.height(28.dp))
            val list = profiles
            if (list == null && error == null) Box(Modifier.height(140.dp)) { Loading() }
            if (list != null) {
                FlowRow(horizontalArrangement = Arrangement.spacedBy(18.dp, Alignment.CenterHorizontally), verticalArrangement = Arrangement.spacedBy(18.dp), modifier = Modifier.widthIn(max = 720.dp)) {
                    list.take(10).forEach { p ->
                        Column(
                            Modifier.width(96.dp).clip(RoundedCornerShape(16.dp)).clickable {
                                app.session.update { it.copy(profileId = p.id, profileName = p.name, profileKids = p.kids) }
                                app.syncNow()
                            }.padding(6.dp),
                            horizontalAlignment = Alignment.CenterHorizontally,
                        ) {
                            Box(Modifier.size(84.dp).clip(RoundedCornerShape(20.dp)).background(AvatarColors[p.color.mod(AvatarColors.size)]), contentAlignment = Alignment.Center) {
                                Text(p.name.take(1).uppercase(), color = Color.White, fontSize = 34.sp, fontWeight = FontWeight.Black)
                            }
                            Spacer(Modifier.height(8.dp))
                            Text(p.name, color = Nimbus.Text, maxLines = 1, fontWeight = FontWeight.SemiBold, fontSize = 14.sp)
                        }
                    }
                }
            }
            ErrorText(error)
            if (error != null) { Spacer(Modifier.height(12.dp)); QuietButton("Try again") { scope.launch { load() } } }
            Spacer(Modifier.height(28.dp))
            TextButton(onClick = { scope.launch { app.api?.logout(); app.session.signOut() } }) { Text("Sign out", color = Nimbus.Dim) }
        }
    }
}
