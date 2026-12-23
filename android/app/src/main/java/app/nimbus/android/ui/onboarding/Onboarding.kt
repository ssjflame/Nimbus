// First-run flow: welcome, connect to a server (QR, discovery or typed address), sign in or use this phone alone.

package app.nimbus.android.ui.onboarding

import app.nimbus.android.ui.tv.tvField
import app.nimbus.android.data.Anywhere
import app.nimbus.android.data.Failover
import app.nimbus.android.data.Enter
import app.nimbus.android.data.enterProfile
import app.nimbus.android.data.setProfilePin
import app.nimbus.android.ui.handoff.BringProfile
import app.nimbus.android.ui.pin.PasswordDialog
import app.nimbus.android.ui.pin.SetPinDialog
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
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.interaction.collectIsFocusedAsState
import app.nimbus.android.ui.Avatar
import app.nimbus.android.ui.StorageInfo
import app.nimbus.android.ui.main.PinDialog
import app.nimbus.android.ui.main.NumberPad
import app.nimbus.android.ui.QuietButton
import app.nimbus.android.ui.Wordmark
import app.nimbus.android.ui.app
import app.nimbus.android.ui.theme.Nimbus
import app.nimbus.android.ui.tv.*
import com.journeyapps.barcodescanner.ScanContract
import com.journeyapps.barcodescanner.ScanOptions
import kotlinx.coroutines.launch
import androidx.compose.material.icons.filled.Check
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.ui.text.style.TextOverflow
import app.nimbus.android.ui.pressScale

private enum class Step { Welcome, Connect, SignIn, Local }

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
private fun finish(app: NimbusApp, baseUrl: String, fingerprint: String?, r: AuthResult, link: PairLink? = null) {
    app.session.update {
        it.copy(
            baseUrl = baseUrl, token = r.token,
            fingerprint = fingerprint ?: r.server?.fingerprint,
            secure = baseUrl.startsWith("https://") && (fingerprint ?: r.server?.fingerprint) != null,
            urls = Failover.keep(listOf(baseUrl) + (r.server?.urls ?: emptyList()) + (link?.urls ?: emptyList()), r.server?.p2pId ?: link?.p2pId),
            p2pId = r.server?.p2pId ?: link?.p2pId, p2pRelay = r.server?.p2pRelay,
            serverName = r.server?.name, serverId = r.server?.id, userName = r.userName, role = r.role, profileId = null, profileName = null,
        )
    }
}

/** Tries each address the QR / discovery gave us until one answers; then the zero-setup tunnel when the QR has one. */
// Order matters. A plain-http address with no pinned certificate first asks the server for its https address and
// certificate, so the code, password and token are not sent in the clear. https is tried before http. An error from a
// server that did answer stops the loop, since other addresses reach the same server. The tunnel is the last resort.
private suspend fun tryServers(app: NimbusApp, urls: List<String>, fingerprint: String?, link: PairLink? = null, call: suspend (app.nimbus.android.data.NimbusApi) -> AuthResult): String? {
    var last: String? = "Couldn't find the server"
    var addrs = urls
    var pin = fingerprint
    // No certificate to pin yet (a typed address, a server found on the Wi-Fi): ask the server for its encrypted
    // address and certificate first, so the pairing code, password and sign-in token don't cross the network in
    // the clear. Servers from before home-network https have none, and are used as before.
    if (pin == null) {
        for (u in addrs.filter { it.startsWith("http://") }) {
            val info = try { kotlinx.coroutines.withTimeoutOrNull(4000) { app.clientFor(u, null, 3) { null }.serverInfo() } } catch (e: Exception) { null } ?: continue
            val fp = info.fingerprint ?: break
            val secure = info.urls.filter { it.startsWith("https://") && Failover.hostOf(it) == Failover.hostOf(u) }
            if (secure.isNotEmpty()) { pin = fp; addrs = (secure + addrs).distinct() }
            break
        }
    }
    // encrypted addresses first; a plain one only when no encrypted address answers (a server from before
    // home-network https has none). After the first connection over https the app never goes back to plain http.
    for (u in addrs.sortedBy { if (it.startsWith("https://")) 0 else 1 }) {
        if (u.startsWith("https://") && pin == null) { last = "Scan the QR code on the server to connect securely"; continue }
        try {
            val r = call(app.clientFor(u, if (u.startsWith("https://")) pin else null, 5) { null })
            finish(app, u, pin, r, link)
            return null
        } catch (e: ApiException) {
            last = e.message
            if (e.code > 0) return last      // the server answered (wrong code, locked out…): other addresses won't differ
        }
    }
    // not on the server's network (mobile data, a friend's QR sent over chat…): connect from anywhere
    val l = link ?: return last
    val id = l.p2pId ?: return last
    val tunnel = app.openTunnel(id, null, l.serverId) ?: return if (Anywhere.available) "Couldn't reach the server from here. Is it switched on and online?" else last
    return try {
        val r = call(app.clientFor(tunnel, null, 10) { null })
        finish(app, tunnel, pin, r, link)
        null
    } catch (e: ApiException) { e.message }
}

@Composable
fun Onboarding(pendingLink: PairLink?, startAt: Int = 0, onLinkUsed: () -> Unit) {
    val app = app()
    var step by rememberSaveable { mutableStateOf(Step.values()[startAt.coerceIn(0, 3)]) }      // startAt: screenshots open straight on Connect / Sign in
    var address by rememberSaveable { mutableStateOf("") }
    val scope = rememberCoroutineScope()
    var busy by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf<String?>(null) }

    fun claim(link: PairLink) {
        busy = true; error = null
        scope.launch {
            var l = link
            // just the code, no address: find the server from the record it published for the code (works on any network)
            if (l.urls.isEmpty() && l.p2pId == null) {
                val found = kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.IO) { Anywhere.lookup(l.code) }
                val server = found.getOrNull()
                if (server == null) { error = found.exceptionOrNull()?.message; busy = false; return@launch }
                l = l.copy(p2pId = server.first)
            }
            error = tryServers(app, l.urls, l.fingerprint, l) { it.claim(l.code, app.deviceName) }
            busy = false
        }
    }
    // A link opened from a browser or another app could come from anyone: say where it leads and ask first.
    var confirmLink by remember { mutableStateOf<PairLink?>(null) }
    LaunchedEffect(pendingLink) { if (pendingLink != null) { step = Step.Connect; onLinkUsed(); confirmLink = pendingLink } }
    confirmLink?.let { link ->
        val where = link.urls.firstOrNull()?.substringAfter("://")?.substringBefore('/') ?: "a server over the internet"
        androidx.compose.material3.AlertDialog(
            onDismissRequest = { confirmLink = null },
            title = { Text("Connect to this server?") },
            text = { Text("This link connects your device to $where. Only continue if you asked for it, from someone you know.") },
            confirmButton = { TextButton(onClick = { confirmLink = null; claim(link) }) { Text("Connect") } },
            dismissButton = { TextButton(onClick = { confirmLink = null }) { Text("Cancel") } },
        )
    }
    BackHandler(step != Step.Welcome) { step = if (step == Step.SignIn) Step.Connect else Step.Welcome; error = null }

    if (step == Step.Welcome) {
        // someone who already set this phone up (and then connected elsewhere) goes straight back to their library
        WelcomeScreen(onLocal = { if (app.local.folders.isNotEmpty()) app.startStandalone() else step = Step.Local }, hasLocal = app.local.folders.isNotEmpty(), onConnect = { step = Step.Connect })
        return
    }
    Backdrop {
        BoxWithConstraints(Modifier.fillMaxSize().systemBarsPadding().imePadding(), contentAlignment = Alignment.TopCenter) {
            val tall = maxHeight > 700.dp
            Column(
                Modifier.widthIn(max = 420.dp).fillMaxWidth().tvPad(top = 27, bottom = 27).tvEnter(step).verticalScroll(rememberScrollState()).padding(horizontal = 24.dp).padding(top = if (tall) maxHeight * 0.07f else 8.dp, bottom = 24.dp),
                horizontalAlignment = Alignment.CenterHorizontally,
            ) {
                when (step) {
                    Step.Welcome -> Unit
                    Step.Connect -> Connect(
                        busy = busy, error = error, address = address, onAddress = { address = it },
                        onBack = { step = Step.Welcome; error = null }, onClaim = ::claim, onError = { error = it },
                        onSignIn = { step = Step.SignIn; error = null },
                    )
                    Step.SignIn -> SignIn(address = address, onAddress = { address = it }, onBack = { step = Step.Connect; error = null })
                    Step.Local -> SetupLocal(onBack = { step = Step.Welcome })
                }
            }
        }
    }
}

/** A slowly drifting wall of soft poster shapes: gives the first screen the feel of a library before any artwork exists. */
@Composable
private fun PosterWall() {
    val still = app.nimbus.android.ui.reduceMotion()
    val drift = rememberInfiniteTransition(label = "wall")
    val a by drift.animateFloat(0f, 1f, infiniteRepeatable(tween(60000, easing = LinearEasing), RepeatMode.Restart), label = "x")
    val shades = listOf(Nimbus.Sky, Nimbus.Blue, Nimbus.Violet, Color(0xFF3C4A6B), Color(0xFF26324D), Color(0xFF6C5BD6), Color(0xFF2E6FB8))
    androidx.compose.foundation.Canvas(Modifier.fillMaxSize().graphicsLayer { rotationZ = -10f; scaleX = 1.35f; scaleY = 1.35f; alpha = 0.55f }) {
        val w = size.width / 4.2f; val h = w * 1.5f; val gap = w * 0.09f
        val rows = (size.height / (h + gap)).toInt() + 2
        for (r in -1 until rows) {
            val dir = if (r % 2 == 0) 1f else -1f
            val shift = (if (still) 0.3f else a) * (w + gap) * 7f * dir
            for (c in -8 until 14) {
                val x = c * (w + gap) + shift + (if (r % 2 == 0) 0f else w / 2)
                if (x < -w * 1.2f || x > size.width + w * 0.2f) continue
                val k = Math.floorMod(c * 3 + r * 5, shades.size)
                drawRoundRect(
                    Brush.linearGradient(listOf(shades[k].copy(alpha = 0.85f), shades[(k + 3) % shades.size].copy(alpha = 0.35f)), start = androidx.compose.ui.geometry.Offset(x, r * (h + gap)), end = androidx.compose.ui.geometry.Offset(x + w, r * (h + gap) + h)),
                    topLeft = androidx.compose.ui.geometry.Offset(x, r * (h + gap)), size = androidx.compose.ui.geometry.Size(w, h), cornerRadius = androidx.compose.ui.geometry.CornerRadius(w * 0.08f),
                )
            }
        }
    }
}

/** First screen: the wordmark is the hero, centred over the drifting wall; one line of copy; the buttons rise in last. */
@Composable
fun WelcomeScreen(onLocal: () -> Unit = {}, hasLocal: Boolean = false, onConnect: () -> Unit) {
    var shown by remember { mutableStateOf(false) }
    LaunchedEffect(Unit) { shown = true }
    val fade by animateFloatAsState(if (shown) 1f else 0f, tween(1100), label = "fade")
    val grow by animateFloatAsState(if (shown) 1f else 0.86f, tween(1100), label = "grow")
    val rise by animateFloatAsState(if (shown) 0f else 40f, tween(700, delayMillis = 500), label = "rise")
    val late by animateFloatAsState(if (shown) 1f else 0f, tween(700, delayMillis = 500), label = "late")
    Box(Modifier.fillMaxSize().background(Nimbus.Bg)) {
        PosterWall()
        Box(Modifier.fillMaxSize().background(Brush.verticalGradient(0f to Nimbus.Bg.copy(alpha = 0.72f), 0.42f to Nimbus.Bg.copy(alpha = 0.5f), 0.74f to Nimbus.Bg.copy(alpha = 0.94f), 1f to Nimbus.Bg)))
        Column(Modifier.fillMaxSize().systemBarsPadding().padding(horizontal = 28.dp), horizontalAlignment = Alignment.CenterHorizontally) {
            Spacer(Modifier.weight(1f))
            // the wordmark is the hero: about 62% of a phone's width (capped), bigger again on unfolded screens and tablets
            val sw = androidx.compose.ui.platform.LocalConfiguration.current.screenWidthDp
            val markWidth = if (sw < 600) (sw * 0.62f).coerceAtMost(320f) else (sw * 0.42f).coerceAtMost(460f)
            Wordmark((markWidth / 3.274f).toInt(), Modifier.graphicsLayer { alpha = fade; scaleX = grow; scaleY = grow })
            Spacer(Modifier.height(20.dp))
            Text("Your films and shows. Your library.", color = Nimbus.Text.copy(alpha = 0.92f), fontSize = 18.sp, fontWeight = FontWeight.SemiBold, textAlign = TextAlign.Center, modifier = Modifier.graphicsLayer { alpha = late })
            Spacer(Modifier.weight(1.25f))
            Column(Modifier.widthIn(max = 420.dp).graphicsLayer { translationY = rise; alpha = late }, horizontalAlignment = Alignment.CenterHorizontally) {
                PrimaryButton(if (hasLocal) "Open my library on this device" else "Set up Nimbus on this device", Modifier.fillMaxWidth().tvInitialFocus(), onClick = onLocal)
                Spacer(Modifier.height(12.dp))
                QuietButton("Connect to a device", Modifier.fillMaxWidth(), onClick = onConnect)
                Spacer(Modifier.height(14.dp))
                Text("Use the films and shows on this device, or connect to a computer or NAS that has your library.", color = Nimbus.Dim, textAlign = TextAlign.Center, fontSize = 14.sp, lineHeight = 20.sp)
            }
            Spacer(Modifier.height(28.dp))
        }
    }
}

@Composable
private fun Header(title: String, sub: String, onBack: () -> Unit) {
    Box(Modifier.fillMaxWidth().height(48.dp)) {
        if (!LocalTv.current) IconButton(onClick = onBack, modifier = Modifier.align(Alignment.CenterStart).offset(x = (-12).dp)) { Icon(Icons.AutoMirrored.Filled.ArrowBack, "Back", tint = Nimbus.Text) }      // TV: the remote's Back
        Wordmark(20, Modifier.align(Alignment.Center))
    }
    Spacer(Modifier.height(28.dp))
    Text(title, style = MaterialTheme.typography.headlineSmall, fontWeight = FontWeight.Bold, color = Nimbus.Text, textAlign = TextAlign.Center)
    Spacer(Modifier.height(8.dp))
    Text(sub, color = Nimbus.Dim, textAlign = TextAlign.Center, style = MaterialTheme.typography.bodyMedium, lineHeight = 20.sp)
    Spacer(Modifier.height(28.dp))
}

/** Nine big boxes (three groups of three) backed by one hidden text field: paste works, the keyboard stays numeric,
 *  boxes fill as you type. */
const val CODE_DIGITS = 9

@Composable
fun CodeBoxes(code: String, onCode: (String) -> Unit, onDone: () -> Unit) {
    val focus = remember { FocusRequester() }
    val tv = LocalTv.current      // a TV types the code on the number pad under the boxes: no hidden field, no on-screen keyboard
    BasicTextField(
        enabled = !tv,
        value = code,
        onValueChange = { v -> val d = v.filter { it in '0'..'9' }.take(CODE_DIGITS); onCode(d); if (d.length == CODE_DIGITS && code.length < CODE_DIGITS) onDone() },
        modifier = Modifier.tvField().focusRequester(focus),
        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.NumberPassword, imeAction = ImeAction.Done),
        keyboardActions = KeyboardActions(onDone = { onDone() }),
        textStyle = TextStyle(color = Color.Transparent), cursorBrush = SolidColor(Color.Transparent),
        decorationBox = {
            BoxWithConstraints(Modifier.fillMaxWidth(), contentAlignment = Alignment.Center) {
                val gap = 6.dp
                val w = ((maxWidth - gap * (CODE_DIGITS - 1) - 20.dp) / CODE_DIGITS).coerceIn(26.dp, 44.dp)
                Row(horizontalArrangement = Arrangement.spacedBy(gap), verticalAlignment = Alignment.CenterVertically) {
                    for (i in 0 until CODE_DIGITS) {
                        if (i == 3 || i == 6) Spacer(Modifier.width(4.dp))
                        val active = i == code.length.coerceAtMost(CODE_DIGITS - 1)
                        Box(
                            Modifier.size(width = w, height = w * 1.24f).clip(RoundedCornerShape(12.dp)).background(Nimbus.Surface)
                                .border(if (active) 2.dp else 1.dp, if (active) Nimbus.Blue else Nimbus.Line, RoundedCornerShape(12.dp)),
                            contentAlignment = Alignment.Center,
                        ) { Text(code.getOrNull(i)?.toString() ?: "", color = Nimbus.Text, fontSize = (w.value * 0.52f).sp, fontWeight = FontWeight.Bold) }
                    }
                }
            }
        },
    )
    LaunchedEffect(Unit) { if (!tv) try { focus.requestFocus() } catch (e: Exception) { } }
}

@Composable
private fun Field(value: String, onValue: (String) -> Unit, label: String, password: Boolean = false, keyboard: KeyboardType = KeyboardType.Text, imeAction: ImeAction = ImeAction.Next, onDone: () -> Unit = {}) {
    OutlinedTextField(
        value = value, onValueChange = onValue, label = { Text(label) }, singleLine = true, modifier = Modifier.fillMaxWidth().tvField(),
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
    var checking by remember { mutableStateOf<String?>(null) }      // key of the server being tried right now
    val appRef = app()
    val pickScope = rememberCoroutineScope()

    /** Tapping a server found on the Wi-Fi: make sure it really answers, then it becomes the one the code is sent to. */
    fun pick(s: FoundServer) {
        if (checking != null) return
        if (s.problem != null) { onError(s.problem); return }
        checking = s.key; onError(null)
        pickScope.launch {
            var good: String? = null; var why = "it didn't answer"
            for (u in s.urls.filter { it.startsWith("http://") }) {
                val id = try { kotlinx.coroutines.withTimeoutOrNull(4000) { appRef.clientFor(u, null, 3) { null }.ping() } } catch (e: Exception) { why = e.message ?: why; null }
                android.util.Log.w(Discovery.TAG, "ping $u -> ${id ?: "no answer"}")
                if (id != null && (s.id == null || id == s.id)) { good = u; break }
                if (id != null) why = "a different Nimbus answered at that address"
            }
            checking = null
            if (good != null) { picked = s.copy(urls = listOf(good) + s.urls.filter { it != good }); onAddress(good) }
            else if (s.urls.none { it.startsWith("http://") }) { picked = s; onError("${s.name} only accepts secure connections. Scan the QR code shown on it to connect.") }
            else { picked = null; onError("Found ${s.name}, but $why. On that computer open Nimbus → Settings → People & devices → Remote access and switch on \"Home Wi-Fi\", then tap it again.") }
        }
    }
    val found by remember { Discovery.servers(ctx) }.collectAsState(initial = emptyList())
    val hasCamera = remember { ctx.packageManager.hasSystemFeature(android.content.pm.PackageManager.FEATURE_CAMERA_ANY) }
    val scanner = rememberLauncherForActivityResult(ScanContract()) { res ->
        val link = res.contents?.let { PairLink.parse(it) }
        if (res.contents != null && link == null) onError("That isn't a Nimbus pairing code") else if (link != null) onClaim(link)
    }
    // the only server on the Wi-Fi is tried straight away; an address that changed since is picked up too
    LaunchedEffect(found) {
        val p = picked
        if (p == null && checking == null && found.size == 1 && found[0].problem == null) pick(found[0])
        else if (p != null) found.firstOrNull { it.key == p.key }?.let { now -> if (now.urls.none { it == p.urls.firstOrNull() }) picked = null }
    }

    fun submit() {
        val c = PairLink.normalizeCode(code) ?: return onError("Enter the 9-digit code shown on the server")
        val urls = picked?.urls ?: PairLink.normalizeAddress(address)?.let { listOf(it) }
        // nine digits and no address: the code alone finds the server, on this Wi-Fi or anywhere else
        if (urls == null && c.length == CODE_DIGITS && Anywhere.available) return onClaim(PairLink(emptyList(), c, null, null))
        if (urls == null) return onError(if (found.isEmpty()) "No server found on this Wi-Fi. Type its address below, or scan the QR code" else "Pick your server first")
        onClaim(PairLink(urls, c, picked?.id, null))
    }
    val codeReady = code.length == CODE_DIGITS || (code.length == 6 && (picked != null || address.isNotBlank()))

    val p = picked
    Header(
        if (p != null) "Connect to ${p.name}" else "Connect to your server",
        if (p != null) "On ${p.name} open Settings → People & devices → Connect a device, then type the code it shows."
        else "On a device that's already signed in, open Settings → People & devices → Connect a device and type the code it shows. Any Wi-Fi or mobile data works.", onBack,
    )
    if (found.isNotEmpty()) {
        Text("ON THIS WI-FI", Modifier.fillMaxWidth().padding(start = 4.dp, bottom = 8.dp), color = Nimbus.Faint, fontSize = 11.sp, fontWeight = FontWeight.Bold, letterSpacing = 1.sp)
        found.forEach { s ->
            val sel = p?.key == s.key
            val busyHere = checking == s.key
            val src = remember(s.key) { androidx.compose.foundation.interaction.MutableInteractionSource() }
            Row(
                Modifier.fillMaxWidth().padding(bottom = 8.dp).pressScale(src, 0.98f).clip(RoundedCornerShape(14.dp)).background(if (sel) Nimbus.SurfaceHigh else Nimbus.Surface)
                    .border(if (sel) 2.dp else 1.dp, if (sel) Nimbus.Blue else Nimbus.Line, RoundedCornerShape(14.dp))
                    .clickable(interactionSource = src, indication = androidx.compose.material3.ripple(), enabled = checking == null) { pick(s) }.padding(horizontal = 14.dp, vertical = 12.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Icon(Icons.Filled.Wifi, null, tint = if (sel) Nimbus.Sky else Nimbus.Dim)
                Spacer(Modifier.width(12.dp))
                Column(Modifier.weight(1f)) {
                    Text(s.name, color = Nimbus.Text, fontWeight = FontWeight.SemiBold, maxLines = 1, overflow = TextOverflow.Ellipsis)
                    Text(when { busyHere -> "Connecting…"; sel -> "Ready. Type the code below"; s.problem != null -> "Needs its address typed in"; else -> "Tap to connect" }, color = if (sel) Nimbus.Sky else Nimbus.Dim, fontSize = 13.sp)
                }
                when {
                    busyHere -> CircularProgressIndicator(Modifier.size(20.dp), color = Nimbus.Sky, strokeWidth = 2.dp)
                    sel -> Icon(Icons.Filled.Check, "Selected", tint = Nimbus.Sky)
                }
            }
        }
        Spacer(Modifier.height(14.dp))
    }
    CodeBoxes(code, { code = it; onError(null) }, ::submit)
    if (LocalTv.current) {
        // TV: an on-screen keyboard is clumsy with a remote, so the digits are right here
        Spacer(Modifier.height(18.dp))
        NumberPad(onDigit = { d -> if (code.length < CODE_DIGITS) { code += d; onError(null) } }, onDelete = { code = code.dropLast(1) }, onDone = if (codeReady) ::submit else null, keySize = 46)
    }
    Spacer(Modifier.height(18.dp))
    if (p == null) {
        Field(address, { onAddress(it); onError(null) }, if (Anywhere.available) "Server address (optional)" else "Server address (e.g. 192.168.1.20)", keyboard = KeyboardType.Uri, imeAction = ImeAction.Done, onDone = ::submit)
        Spacer(Modifier.height(6.dp))
        if (found.isEmpty()) Text("Looking for servers on this Wi-Fi…", color = Nimbus.Dim, fontSize = 13.sp)
    }
    ErrorText(error)
    Spacer(Modifier.height(16.dp))
    PrimaryButton("Connect", Modifier.fillMaxWidth(), enabled = codeReady, busy = busy, onClick = ::submit)
    if (hasCamera) {
        Spacer(Modifier.height(10.dp))
        QuietButton("Scan the QR code instead", Modifier.fillMaxWidth()) {
            scanner.launch(ScanOptions().setDesiredBarcodeFormats(ScanOptions.QR_CODE).setPrompt("Point at the QR code on your server").setBeepEnabled(false).setOrientationLocked(false))
        }
    }
    TextButton(onClick = onSignIn) { Text("Sign in with a name and password instead", color = Nimbus.Sky, fontSize = 14.sp) }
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
    var needCode by rememberSaveable { mutableStateOf(false) }     // the account has two-factor sign-in on
    var code by remember { mutableStateOf("") }
    val found by remember { Discovery.servers(ctx) }.collectAsState(initial = emptyList())

    fun submit() {
        val urls = PairLink.normalizeAddress(address)?.let { listOf(it) } ?: found.firstOrNull()?.urls
        if (urls == null) { error = "Type the server's address"; return }
        if (password.isEmpty() || (!useInvite && name.isBlank()) || (useInvite && invite.isBlank())) { error = "Fill in every box"; return }
        busy = true; error = null
        scope.launch {
            val asked = needCode
            error = tryServers(app, urls, null) {
                if (useInvite) it.acceptInvite(invite.trim().uppercase(), password, app.deviceName)
                else try { it.login(name.trim(), password, app.deviceName, code.takeIf { needCode }) } catch (e: ApiException) {
                    if (e.twoFactor == "required") needCode = true
                    throw e
                }
            }
            if (needCode && !asked && error != null) error = null      // first time: just show the code box
            if (error != null && app.session.current.signedIn.not() && needCode && asked) code = ""
            busy = false
        }
    }

    Header(if (useInvite) "Join with an invite" else "Sign in", if (useInvite) "Type the invite code the server's owner gave you and choose a password." else "Use the name and password of your account on the server.", onBack)
    Field(address, { onAddress(it) }, if (found.isNotEmpty()) "Server address (found: ${found[0].name})" else "Server address", keyboard = KeyboardType.Uri)
    Spacer(Modifier.height(10.dp))
    if (useInvite) Field(invite, { invite = it }, "Invite code") else Field(name, { name = it }, "Name")
    Spacer(Modifier.height(10.dp))
    Field(password, { password = it }, if (useInvite) "Choose a password" else "Password", password = true, imeAction = if (needCode && !useInvite) ImeAction.Next else ImeAction.Done, onDone = ::submit)
    if (needCode && !useInvite) {
        Spacer(Modifier.height(10.dp))
        Field(code, { code = it }, "6-digit code from your authenticator app", keyboard = KeyboardType.Number, imeAction = ImeAction.Done, onDone = ::submit)
        Spacer(Modifier.height(6.dp))
        Text("This account uses two-step sign-in. No phone to hand? Type one of your recovery codes instead.", color = Nimbus.Dim, fontSize = 13.sp, textAlign = TextAlign.Center)
    }
    ErrorText(error)
    Spacer(Modifier.height(20.dp))
    PrimaryButton(if (useInvite) "Join" else "Sign in", Modifier.fillMaxWidth(), busy = busy, onClick = ::submit)
    TextButton(onClick = { useInvite = !useInvite; error = null }) { Text(if (useInvite) "I already have an account" else "I have an invite code", color = Nimbus.Sky, fontSize = 14.sp) }
}

/**
 * "Set up Nimbus on this device": pick the folders the films and shows are in. Nothing leaves the device.
 * A TMDB key is optional: with one, Nimbus fetches posters and descriptions; without, it names things from the files.
 */
@Composable
fun SetupLocal(onBack: () -> Unit) {
    val app = app()
    val scope = rememberCoroutineScope()
    var folders by remember { mutableStateOf(app.local.folders) }
    var key by rememberSaveable { mutableStateOf(app.local.tmdbKey) }
    var busy by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf<String?>(null) }
    val pick = rememberLauncherForActivityResult(androidx.activity.result.contract.ActivityResultContracts.OpenDocumentTree()) { uri ->
        if (uri != null) { app.local.addFolder(uri); folders = app.local.folders; error = null }
    }
    Header("Set up Nimbus on this device", "Choose the folders your films and shows are in. Everything stays on this device.", onBack)
    folders.forEach { f ->
        Row(Modifier.fillMaxWidth().padding(bottom = 8.dp).clip(RoundedCornerShape(12.dp)).background(Nimbus.Surface).padding(start = 14.dp, end = 4.dp), verticalAlignment = Alignment.CenterVertically) {
            Text(app.local.folderName(f), Modifier.weight(1f).padding(vertical = 14.dp), color = Nimbus.Text, fontWeight = FontWeight.SemiBold, maxLines = 1, overflow = androidx.compose.ui.text.style.TextOverflow.Ellipsis)
            TextButton(onClick = { app.local.removeFolder(f); folders = app.local.folders }) { Text("Remove", color = Nimbus.Dim) }
        }
    }
    QuietButton(if (folders.isEmpty()) "Choose a folder" else "Add another folder", Modifier.fillMaxWidth()) {
        try { pick.launch(null) } catch (e: Exception) { error = "This device has no folder picker. Connect to another device instead." }
    }
    Spacer(Modifier.height(20.dp))
    StorageInfo()
    Spacer(Modifier.height(20.dp))
    Field(key, { key = it; error = null }, "TMDB key (optional)", imeAction = ImeAction.Done)
    Spacer(Modifier.height(6.dp))
    Text("Adds posters, descriptions and episode names. It's free: themoviedb.org → Settings → API → copy the \"API Key\". Without one, Nimbus uses the file names and a frame from each video.", color = Nimbus.Dim, fontSize = 13.sp, lineHeight = 18.sp, textAlign = TextAlign.Center)
    ErrorText(error)
    Spacer(Modifier.height(20.dp))
    PrimaryButton("Start watching", Modifier.fillMaxWidth(), enabled = folders.isNotEmpty(), busy = busy) {
        busy = true; error = null
        scope.launch {
            val problem = if (key.isBlank()) null else kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.IO) { app.local.checkKey(key) }
            if (problem != null) { error = problem; busy = false; return@launch }
            app.local.tmdbKey = key
            kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.IO) { app.startStandalone() }
            busy = false
        }
    }
    if (folders.isEmpty()) Text("Choose at least one folder to continue.", color = Nimbus.Faint, fontSize = 13.sp, modifier = Modifier.padding(top = 10.dp))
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
    var empty by remember { mutableStateOf(false) }
    var doorFor by remember { mutableStateOf<Profile?>(null) }     // this profile has its own PIN: needed to open it here
    var doorError by remember { mutableStateOf<String?>(null) }
    var setupFor by remember { mutableStateOf<Profile?>(null) }    // an owner / admin profile that must get a PIN first
    var setupPin by remember { mutableStateOf<String?>(null) }
    var setupError by remember { mutableStateOf<String?>(null) }

    suspend fun load() {
        try {
            val api = app.api ?: return
            val list = api.profiles()
            // no profile on this device yet: bring one from another device or server, or start fresh (never created silently)
            empty = list.isEmpty()
            profiles = list; error = null
        } catch (e: ApiException) {
            if (e.code == 401) app.session.signOut() else error = e.message
        }
    }
    LaunchedEffect(Unit) { load() }

    var avatars by remember { mutableStateOf<Map<String, String>>(emptyMap()) }
    LaunchedEffect(Unit) { avatars = app.api?.avatars()?.toMap() ?: emptyMap() }
    var pinFor by remember { mutableStateOf<Profile?>(null) }      // leaving a PIN-locked (kids) profile needs its PIN
    var pinError by remember { mutableStateOf<String?>(null) }
    var pinBusy by remember { mutableStateOf(false) }

    fun enter(p: Profile) {
        app.session.update { it.copy(profileId = p.id, profileName = p.name, profileKids = p.kids, profileAvatar = avatarUrl(app, avatars, p), prefs = it.prefs + ("pColor" to p.color.toString()) + ("pFace" to p.face.toString())) }
        app.syncNow()
    }
    /** The server locks this device to a limited profile; picking another one asks for that profile's PIN first. */
    fun pick(p: Profile, pin: String? = null, door: String? = null) {
        pinBusy = true
        scope.launch {
            try {
                // first the profile's own door (its PIN, if it has one), then the device lock of a limited profile
                when (val r = app.api?.enterProfile(p.id, door)) {
                    is Enter.NeedsPin -> { doorError = r.message; doorFor = p; return@launch }
                    is Enter.NeedsSetup -> { doorFor = null; setupFor = p; setupPin = null; setupError = null; return@launch }
                    is Enter.SignedOut -> { app.session.signOut(); return@launch }
                    is Enter.Failed -> { doorFor = null; error = r.message; return@launch }
                    else -> { doorFor = null; doorError = null }
                }
                app.api?.parentalEnter(p.id, pin)
                pinFor = null; pinError = null; enter(p)
            } catch (e: ApiException) {
                when (e.code) {
                    403, 429 -> { pinError = if (pinFor != null || e.code == 429) e.message else null; pinFor = p }
                    401 -> app.session.signOut()
                    else -> if (e.code == 404 || e.code < 0) { pinFor = null; enter(p) } else error = e.message     // older server / offline: nothing to unlock
                }
            } finally { pinBusy = false }
        }
    }
    if (empty) {
        BringProfile(first = true, onDone = { scope.launch { load() } }, onClose = { scope.launch { app.api?.logout(); app.session.signOut() } })
        return
    }
    WhoIsWatching(profiles, error, { p -> avatarUrl(app, avatars, p) }, onPick = { p -> if (!pinBusy) pick(p) },
        onRetry = { scope.launch { load() } }, onSignOut = { scope.launch { app.api?.logout(); app.session.signOut() } })
    doorFor?.let { p ->
        PinDialog(
            "Enter the PIN", "${p.name} is protected by a PIN.", doorError, pinBusy,
            onSubmit = { pick(p, door = it) }, onCancel = { doorFor = null; doorError = null },
        )
    }
    setupFor?.let { p ->
        val chosen = setupPin
        if (chosen == null) SetPinDialog(p.name, "Owner and admin profiles need a PIN on devices that aren't marked as personal.", pinBusy, setupError,
            onSet = { setupPin = it; setupError = null }, onCancel = { setupFor = null })
        else PasswordDialog("Confirm it's you", "Enter your account password to set this PIN.", "Set PIN", false, pinBusy, setupError,
            onSubmit = { pw ->
                pinBusy = true
                scope.launch {
                    try { app.api?.setProfilePin(p.id, chosen, password = pw); setupFor = null; setupPin = null; pinBusy = false; pick(p, door = chosen) }
                    catch (e: Exception) { setupError = e.message; pinBusy = false }
                }
            }, onCancel = { setupFor = null; setupPin = null })
    }
    pinFor?.let { p ->
        PinDialog(
            "Enter the PIN", "This device is locked to a profile with a PIN. Enter it to switch to ${p.name}.", pinError, pinBusy,
            onSubmit = { pick(p, it) }, onCancel = { pinFor = null; pinError = null },
        )
    }
}

private fun avatarUrl(app: NimbusApp, library: Map<String, String>, p: Profile): String? = app.api?.avatarUrl(p.avatar)

/** Who's watching: big rounded-square faces in centred rows (two across on a phone, up to five on big screens). */
@OptIn(ExperimentalLayoutApi::class)
@Composable
fun WhoIsWatching(profiles: List<Profile>?, error: String?, avatarOf: (Profile) -> String?, onPick: (Profile) -> Unit, onRetry: () -> Unit, onSignOut: () -> Unit) {
    Box(Modifier.fillMaxSize().background(Nimbus.Bg)) {
        Column(Modifier.fillMaxSize().systemBarsPadding().tvSafe(h = 24).tvEnter(profiles == null).verticalScroll(rememberScrollState()).padding(horizontal = 24.dp), horizontalAlignment = Alignment.CenterHorizontally) {
            Spacer(Modifier.height(18.dp))
            Wordmark(22)
            Spacer(Modifier.height(40.dp))
            Text("Who's watching?", style = MaterialTheme.typography.headlineMedium, color = Nimbus.Text)
            Spacer(Modifier.height(28.dp))
            if (profiles == null && error == null) Box(Modifier.height(140.dp)) { Loading() }
            if (profiles != null) BoxWithConstraints(Modifier.fillMaxWidth(), contentAlignment = Alignment.Center) {
                val per = when { maxWidth < 300.dp -> 2; maxWidth < 600.dp -> 3; maxWidth < 900.dp -> 4; else -> 5 }
                val tile = ((maxWidth - 22.dp * (per - 1)) / per).coerceAtMost(if (per == 3) 100.dp else 132.dp)
                FlowRow(horizontalArrangement = Arrangement.spacedBy(22.dp, Alignment.CenterHorizontally), verticalArrangement = Arrangement.spacedBy(22.dp), maxItemsInEachRow = per) {
                    profiles.take(10).forEach { p ->
                        val src = remember { MutableInteractionSource() }
                        val focused = src.collectIsFocusedAsState().value
                        Column(Modifier.width(tile).clickable(interactionSource = src, indication = null) { onPick(p) }, horizontalAlignment = Alignment.CenterHorizontally) {
                            Box(Modifier.border(3.dp, if (focused) Color.White else Color.Transparent, RoundedCornerShape(tile * 0.26f)).padding(if (focused) 5.dp else 0.dp)) {
                                Avatar(p.name, p.color, p.face, avatarOf(p), if (focused) tile - 10.dp else tile)
                                if (p.kids) Text("kids", Modifier.align(Alignment.BottomEnd).padding(6.dp).background(Nimbus.Accent, RoundedCornerShape(50)).padding(horizontal = 7.dp, vertical = 1.dp), color = Color.White, fontSize = 10.sp, fontWeight = FontWeight.Black)
                            }
                            Spacer(Modifier.height(10.dp))
                            Text(p.name, color = Nimbus.Dim, maxLines = 1, fontSize = 14.sp, overflow = androidx.compose.ui.text.style.TextOverflow.Ellipsis)
                        }
                    }
                }
            }
            ErrorText(error)
            if (error != null) { Spacer(Modifier.height(12.dp)); QuietButton("Try again", onClick = onRetry) }
            Spacer(Modifier.height(36.dp))
            TextButton(onClick = onSignOut) { Text("Sign out", color = Nimbus.Faint) }
            Spacer(Modifier.height(20.dp))
        }
    }
}
