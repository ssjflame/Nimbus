// Moving a profile between devices: the "Bring my profile" flow and the approval dialog/notification on the
// device that already has it.

package app.nimbus.android.ui.handoff

import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.os.Build
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.core.app.NotificationCompat
import app.nimbus.android.data.*
import app.nimbus.android.ui.PrimaryButton
import app.nimbus.android.ui.QuietButton
import app.nimbus.android.ui.Wordmark
import app.nimbus.android.ui.app
import app.nimbus.android.ui.main.NumberPad
import app.nimbus.android.ui.theme.Nimbus
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch

/** Where "Bring my profile" stands. Pure state, so every step can be drawn in a test. */
class BringState {
    /** ask (already somewhere? / start fresh), source (which server or "another device"), code (waiting for approval), done */
    var step by mutableStateOf("ask")
    var sources by mutableStateOf<List<SavedServer>>(emptyList())
    var code by mutableStateOf<String?>(null)
    var busy by mutableStateOf(false)
    var error by mutableStateOf<String?>(null)
    var name by mutableStateOf("")
    var server by mutableStateOf("this server")
    /** false = opened from "Add my profile to this device": no Start fresh, and it can be closed */
    var first by mutableStateOf(true)
}

interface BringActions {
    fun fresh()
    fun from(server: SavedServer)
    fun otherDevice()
    fun cancel()
    fun signOut()
}

@Composable
private fun StepDots(at: Int) = Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
    repeat(3) { i -> Box(Modifier.size(width = if (i == at) 18.dp else 6.dp, height = 6.dp).clip(RoundedCornerShape(50)).background(if (i <= at) Nimbus.Sky else Nimbus.Line)) }
}

@Composable
private fun Option(title: String, detail: String, onClick: () -> Unit) {
    Column(
        Modifier.fillMaxWidth().widthIn(max = 420.dp).padding(vertical = 5.dp).clip(RoundedCornerShape(14.dp)).background(Nimbus.Surface).border(1.dp, Nimbus.Line, RoundedCornerShape(14.dp))
            .clickable(onClick = onClick).padding(horizontal = 16.dp, vertical = 14.dp),
    ) {
        Text(title, color = Nimbus.Text, fontSize = 16.sp, fontWeight = FontWeight.SemiBold)
        Text(detail, color = Nimbus.Dim, fontSize = 13.sp, lineHeight = 18.sp)
    }
}

/** A new person on a server (no profile yet), or "Add my profile to this device": bring the profile along in three steps, or start fresh. */
@Composable
fun BringProfileContent(st: BringState, act: BringActions) {
    Box(Modifier.fillMaxSize().background(Nimbus.Bg)) {
        Column(
            Modifier.fillMaxSize().systemBarsPadding().verticalScroll(rememberScrollState()).padding(horizontal = 24.dp, vertical = 18.dp),
            horizontalAlignment = Alignment.CenterHorizontally,
        ) {
            Wordmark(22)
            Spacer(Modifier.height(28.dp))
            when (st.step) {
                "ask" -> {
                    Text(if (st.name.isBlank()) "Welcome" else "Welcome, ${st.name}", style = MaterialTheme.typography.headlineMedium, color = Nimbus.Text, textAlign = TextAlign.Center)
                    Spacer(Modifier.height(10.dp))
                    Text("Is your profile already on another device or server?", color = Nimbus.Dim, fontSize = 16.sp, textAlign = TextAlign.Center)
                    Spacer(Modifier.height(24.dp))
                    Option("Bring my profile", "Your picture, ratings and lists come along. Takes three steps.") { st.error = null; st.step = "source" }
                    if (st.first) Option("Start fresh", "Make a new profile on ${st.server}.") { act.fresh() }
                }
                "source" -> {
                    StepDots(0)
                    Spacer(Modifier.height(16.dp))
                    Text("Where is your profile now?", style = MaterialTheme.typography.headlineSmall, color = Nimbus.Text, textAlign = TextAlign.Center)
                    Spacer(Modifier.height(20.dp))
                    st.sources.forEach { o -> Option("On ${o.serverName ?: "another server"}", "Bring “${o.profileName ?: "my profile"}” over from the server this app is also signed in to.") { act.from(o) } }
                    Option("On another device", "A phone, tablet, TV or computer that already shows your profile on ${st.server}.") { act.otherDevice() }
                }
                "code" -> {
                    StepDots(1)
                    Spacer(Modifier.height(16.dp))
                    Text("Approve it on a device that has your profile", style = MaterialTheme.typography.headlineSmall, color = Nimbus.Text, textAlign = TextAlign.Center)
                    Spacer(Modifier.height(10.dp))
                    Text("Open Nimbus there. It asks whether to share a profile with this device: check that it shows this code, then approve.", color = Nimbus.Dim, fontSize = 14.sp, lineHeight = 20.sp, textAlign = TextAlign.Center, modifier = Modifier.widthIn(max = 420.dp))
                    Spacer(Modifier.height(22.dp))
                    Text(st.code ?: "· · ·", color = Nimbus.Text, fontSize = 44.sp, fontWeight = FontWeight.Bold, letterSpacing = 6.sp)
                    Spacer(Modifier.height(14.dp))
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        CircularProgressIndicator(Modifier.size(16.dp), color = Nimbus.Sky, strokeWidth = 2.dp); Spacer(Modifier.width(10.dp))
                        Text("Waiting for approval…", color = Nimbus.Faint, fontSize = 13.sp)
                    }
                    Spacer(Modifier.height(10.dp))
                    Text("The server's owner or an admin can approve it too, from any of their devices.", color = Nimbus.Faint, fontSize = 12.sp, textAlign = TextAlign.Center)
                }
                else -> {
                    StepDots(2)
                    Spacer(Modifier.height(16.dp))
                    Text("Your profile is here", style = MaterialTheme.typography.headlineSmall, color = Nimbus.Text)
                }
            }
            if (st.busy && st.step != "code") { Spacer(Modifier.height(18.dp)); CircularProgressIndicator(Modifier.size(24.dp), color = Nimbus.Sky, strokeWidth = 2.5.dp) }
            st.error?.let { Spacer(Modifier.height(14.dp)); Text(it, color = Nimbus.Red, fontSize = 14.sp, textAlign = TextAlign.Center, modifier = Modifier.widthIn(max = 420.dp)) }
            Spacer(Modifier.height(26.dp))
            if (st.step != "ask" || !st.first) QuietButton(if (st.step == "ask") "Close" else "Back", Modifier.fillMaxWidth()) { act.cancel() }
            if (st.first && st.step == "ask") TextButton(onClick = { act.signOut() }) { Text("Sign out", color = Nimbus.Faint) }
        }
    }
}

/**
 * Wires BringProfileContent to the server. `first`: this person has no profile here yet.
 * `onDone`: a profile arrived on this device (reload the list); `onClose`: backed out of "Add my profile".
 */
@Composable
fun BringProfile(first: Boolean, onDone: () -> Unit, onClose: () -> Unit) {
    val app = app()
    val scope = rememberCoroutineScope()
    val s = app.session.state.collectAsState().value
    val st = remember { BringState() }
    var request by remember { mutableStateOf<AttachRequest?>(null) }
    LaunchedEffect(s.serverId) {
        st.first = first; st.name = s.userName ?: ""; st.server = s.serverName ?: "this server"
        st.sources = app.servers.others(s).filter { it.profileId != null }
    }
    // step 2: wait for someone to approve
    LaunchedEffect(request) {
        val r = request ?: return@LaunchedEffect
        while (true) {
            delay(2500)
            val res = try { app.api?.handoffPoll(r) } catch (e: Exception) { null }
            when (res?.first) {
                "approved" -> { st.step = "done"; delay(900); request = null; onDone(); break }
                "denied" -> { st.error = "That device said no. Ask again when you're ready."; st.step = "source"; request = null; break }
                "expired" -> { st.error = "The code ran out. Ask again for a new one."; st.step = "source"; request = null; break }
            }
        }
    }
    fun ask(profile: String?) {
        st.busy = true; st.error = null
        scope.launch {
            try { val r = app.api?.handoffStart(profile); st.code = r?.code; request = r; st.step = "code" }
            catch (e: Exception) { st.error = e.message } finally { st.busy = false }
        }
    }
    val act = remember {
        object : BringActions {
            override fun fresh() {
                st.busy = true
                scope.launch { try { app.api?.createProfile(st.name.ifBlank { "Me" }); onDone() } catch (e: Exception) { st.error = e.message } finally { st.busy = false } }
            }
            override fun from(server: SavedServer) {
                st.busy = true; st.error = null
                scope.launch {
                    try { app.bringProfile(server); st.step = "done"; delay(900); onDone() }
                    catch (e: ApiError) {
                        // the profile is on this server already, just not on this device: that needs an approval
                        val there = e.body.s("attach")
                        if (e.code == 409 && there != null) { st.busy = false; ask(there) } else st.error = e.message
                    } catch (e: Exception) { st.error = e.message } finally { st.busy = false }
                }
            }
            override fun otherDevice() = ask(null)
            override fun cancel() { request = null; st.error = null; if (st.step == "ask") onClose() else st.step = if (st.step == "code") "source" else "ask" }
            override fun signOut() { scope.launch { app.api?.logout(); app.session.signOut() } }
        }
    }
    BringProfileContent(st, act)
}

/** What the approval prompt shows. */
class ApprovalState(val request: AttachRequest, val profiles: List<Pair<String, String>>) {
    var picked by mutableStateOf(request.profileId ?: profiles.singleOrNull()?.first)
    var code by mutableStateOf("")
    var needsCode by mutableStateOf(request.old)
    var busy by mutableStateOf(false)
    var error by mutableStateOf<String?>(null)
}

/** "Share a profile with this device?": shown on a device that has the profile when another device asks for it. */
@Composable
fun ApprovalDialog(st: ApprovalState, onApprove: () -> Unit, onDeny: () -> Unit, onLater: () -> Unit) {
    val r = st.request
    AlertDialog(
        onDismissRequest = onLater, containerColor = Nimbus.SurfaceHigh,
        title = { Text("Share a profile with ${r.deviceName}?") },
        text = {
            Column(Modifier.verticalScroll(rememberScrollState()), horizontalAlignment = Alignment.CenterHorizontally) {
                Text(
                    (if (r.userName.isBlank()) "A device" else "${r.userName}'s device") + " is asking for a profile that is on this device. Only approve if that is you or someone you know.",
                    color = Nimbus.Dim, fontSize = 14.sp, lineHeight = 20.sp,
                )
                if (r.hint != null && !st.needsCode) Text("It shows a code ending in ${r.hint}.", Modifier.padding(top = 10.dp).fillMaxWidth(), color = Nimbus.Text, fontSize = 14.sp, fontWeight = FontWeight.SemiBold)
                if (st.profiles.size > 1 || st.picked == null) {
                    Text("WHICH PROFILE", Modifier.padding(top = 14.dp, bottom = 6.dp).fillMaxWidth(), color = Nimbus.Faint, fontSize = 11.sp, fontWeight = FontWeight.Bold)
                    Row(Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        st.profiles.forEach { (id, name) ->
                            val sel = st.picked == id
                            Text(name, Modifier.clip(RoundedCornerShape(50)).background(if (sel) Nimbus.Sky.copy(alpha = 0.18f) else androidx.compose.ui.graphics.Color.Transparent).border(1.dp, if (sel) Nimbus.Sky else Nimbus.Line, RoundedCornerShape(50))
                                .clickable { st.picked = id }.padding(horizontal = 14.dp, vertical = 8.dp), color = Nimbus.Text, fontSize = 14.sp, fontWeight = if (sel) FontWeight.SemiBold else FontWeight.Normal)
                        }
                    }
                } else st.profiles.firstOrNull { it.first == st.picked }?.let { Text("Profile: ${it.second}", Modifier.padding(top = 10.dp).fillMaxWidth(), color = Nimbus.Text, fontSize = 14.sp) }
                if (st.needsCode) {
                    Text("Type the code the other device shows", Modifier.padding(top = 14.dp), color = Nimbus.Dim, fontSize = 13.sp)
                    Text(st.code.ifEmpty { "– – – –" }, Modifier.padding(vertical = 8.dp), color = Nimbus.Text, fontSize = 28.sp, fontWeight = FontWeight.Bold, letterSpacing = 4.sp)
                    NumberPad(onDigit = { if (st.code.length < 6) st.code += it }, onDelete = { st.code = st.code.dropLast(1) }, keySize = 48)
                }
                st.error?.let { Text(it, Modifier.padding(top = 10.dp), color = Nimbus.Red, fontSize = 13.sp) }
            }
        },
        confirmButton = { TextButton(enabled = !st.busy && st.picked != null && (!st.needsCode || st.code.length >= 4), onClick = onApprove) { Text(if (st.busy) "Sharing…" else "Share profile", color = Nimbus.Sky, fontWeight = FontWeight.SemiBold) } },
        dismissButton = { Row { TextButton(onClick = onLater) { Text("Not now", color = Nimbus.Dim) }; TextButton(onClick = onDeny) { Text("Don't share", color = Nimbus.Red) } } },
    )
}

/** Runs while the app is open on a profile: notices when another device asks for a profile this one has, and asks here. */
@Composable
fun ApprovalHost() {
    val app = app()
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    val s = app.session.state.collectAsState().value
    var st by remember { mutableStateOf<ApprovalState?>(null) }
    var seen by remember { mutableStateOf<Set<String>>(emptySet()) }
    LaunchedEffect(s.serverId, s.token, s.profileId) {
        if (s.standalone || app.isTour || s.profileId == null) return@LaunchedEffect
        while (true) {
            val list = try { app.api?.handoffPending() } catch (e: ApiError) { if (e.missing || e.code == 403) return@LaunchedEffect else null } catch (e: Exception) { null }
            val next = list?.firstOrNull { it.id !in seen }
            if (next != null && st == null) {
                val mine = (try { app.api?.profileCards()?.map { it.id to it.name } } catch (e: Exception) { null }) ?: emptyList()
                st = ApprovalState(next, mine)
                notifyRequest(ctx, next)
            }
            delay(if (list == null) 20_000 else 6_000)
        }
    }
    st?.let { a ->
        fun close() { seen = seen + a.request.id; st = null; cancelNotice(ctx) }
        ApprovalDialog(a,
            onApprove = {
                val pid = a.picked ?: return@ApprovalDialog
                a.busy = true; a.error = null
                scope.launch {
                    try { app.api?.handoffApprove(a.request, a.code.ifEmpty { null }, pid); close() }
                    catch (e: ApiError) {
                        if (!a.needsCode && (e.body.s("code") != null || e.code == 400)) { a.needsCode = true; a.error = null }
                        else { a.code = ""; a.error = if (e.body.s("code") == "wrong") "That isn't the code the other device shows." else e.message }
                    } catch (e: Exception) { a.error = e.message } finally { a.busy = false }
                }
            },
            onDeny = { scope.launch { try { app.api?.handoffDeny(a.request) } catch (e: Exception) { } }; close() },
            onLater = { close() },
        )
    }
}

private const val NOTICE = 4107
private fun notifyRequest(ctx: Context, r: AttachRequest) {
    try {
        val nm = ctx.getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
        if (Build.VERSION.SDK_INT >= 26) nm.createNotificationChannel(NotificationChannel("approvals", "Profile requests", NotificationManager.IMPORTANCE_HIGH))
        val open = ctx.packageManager.getLaunchIntentForPackage(ctx.packageName)?.addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP)
        val n = NotificationCompat.Builder(ctx, "approvals").setSmallIcon(android.R.drawable.ic_dialog_info)
            .setContentTitle("${r.deviceName} is asking for a profile").setContentText("Open Nimbus to share it or say no.").setAutoCancel(true)
            .apply { if (open != null) setContentIntent(PendingIntent.getActivity(ctx, 0, open, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)) }
            .build()
        nm.notify(NOTICE, n)
    } catch (e: Exception) { /* notifications are off: the prompt in the app is enough */ }
}
private fun cancelNotice(ctx: Context) { try { (ctx.getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager).cancel(NOTICE) } catch (e: Exception) { } }
