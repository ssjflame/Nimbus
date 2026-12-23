// Dialog to start, join or leave a watch party, and the rule for picking what plays while in one.

package app.nimbus.android.ui.main

import app.nimbus.android.ui.tv.tvField
import android.content.Intent
import android.widget.Toast
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import app.nimbus.android.NimbusApp
import app.nimbus.android.data.ApiException
import app.nimbus.android.data.Party
import app.nimbus.android.data.PartyView
import app.nimbus.android.ui.player.PlayerActivity
import app.nimbus.android.ui.theme.Nimbus
import kotlinx.coroutines.launch

/** Opens what the watch party is watching, closing the player if it shows something else. */
private fun installLauncher(app: NimbusApp) {
    Party.onMedia = media@{ v: PartyView ->
        val api = app.api ?: return@media
        app.scope.launch {
            val t = app.titles[v.play.titleId] ?: try { api.library().firstOrNull { it.id == v.play.titleId }?.also { app.titles[it.id] = it } } catch (e: ApiException) { null }
            if (t == null) { Toast.makeText(app, "The party is watching something this device can't find", Toast.LENGTH_LONG).show(); return@launch }
            val path = (if (v.play.epId.isNotEmpty()) t.episodes.firstOrNull { it.id == v.play.epId }?.videoPath else t.videoPath) ?: return@launch
            PlayerActivity.current?.get()?.let { if (!it.isFinishing) it.finish() }
            app.startActivity(PlayerActivity.intent(app, path, t.id, t.queueAfter(path)).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
        }
    }
    Party.onEnded = { reason -> app.scope.launch { Toast.makeText(app, reason, Toast.LENGTH_LONG).show() } }
}

/** Playing a title while in a party: the party picks it for everyone (when allowed). Returns true when handled. */
internal fun partyPick(app: NimbusApp, t: app.nimbus.android.data.Title, path: String): Boolean {
    if (!Party.active) return false
    val ep = t.episodes.firstOrNull { it.videoPath == path }?.id ?: ""
    val p = Party.view?.play
    if (p != null && p.titleId == t.id && p.epId == ep) return false
    if (Party.view?.canPick != true) { Toast.makeText(app, "Only the party leader picks what to watch.", Toast.LENGTH_SHORT).show(); return true }
    app.titles[t.id] = t
    app.scope.launch { if (!Party.act("media", pos = 0.0, titleId = t.id, epId = ep)) Party.lastError?.let { Toast.makeText(app, it, Toast.LENGTH_SHORT).show() } }
    return true
}

@Composable
fun PartyDialog(app: NimbusApp, onClose: () -> Unit) {
    val scope = rememberCoroutineScope()
    val v = Party.view
    var code by remember { mutableStateOf("") }
    var err by remember { mutableStateOf<String?>(null) }
    var busy by remember { mutableStateOf(false) }
    val profile = app.session.current.profileId
    fun go(block: suspend () -> Unit) {
        if (app.api == null) return
        busy = true; err = null
        installLauncher(app)
        scope.launch { try { block() } catch (e: ApiException) { err = e.message } finally { busy = false } }
    }
    AlertDialog(
        onDismissRequest = onClose, containerColor = Nimbus.SurfaceHigh,
        title = { Text(if (v?.host == true) "Party settings" else "Watch party") },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                if (v == null) {
                    Text("Watch together, in sync, with up to 6 people.", color = Nimbus.Dim)
                    Button(onClick = { go { Party.host(app.api!!, profile, app.scope) } }, enabled = !busy, modifier = Modifier.fillMaxWidth()) { Text("Start a party") }
                    Text("or join a friend's party with their code", color = Nimbus.Faint, fontSize = 13.sp, modifier = Modifier.fillMaxWidth(), textAlign = TextAlign.Center)
                    OutlinedTextField(code, { s ->
                        code = s.filter { it.isDigit() }.take(6)
                        if (code.length == 6) go { Party.join(app.api!!, profile, code, app.scope) }
                    }, singleLine = true, enabled = !busy, placeholder = { Text("000000") },
                        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.NumberPassword), modifier = Modifier.tvField().fillMaxWidth())
                } else {
                    if (v.host) {
                        Text(v.code.chunked(3).joinToString(" "), fontSize = 36.sp, fontWeight = FontWeight.Bold, color = Nimbus.Text, modifier = Modifier.fillMaxWidth(), textAlign = TextAlign.Center)
                        Text("Friends enter this code under Watch party.", color = Nimbus.Dim, fontSize = 13.sp)
                    }
                    v.members.forEach { m ->
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Text(m.name + (if (m.id == v.me) " (you)" else "") + (if (m.host) " · leader" else "") + (if (m.blocked) " · can't watch this" else ""),
                                Modifier.weight(1f), color = if (m.stale) Nimbus.Faint else Nimbus.Text)
                            if (v.host && m.id != v.me) {
                                TextButton({ scope.launch { Party.manage("transfer", who = m.id) } }) { Text("Make leader", fontSize = 12.sp) }
                                TextButton({ scope.launch { Party.manage("kick", who = m.id) } }) { Text("Remove", fontSize = 12.sp) }
                            }
                        }
                    }
                    if (v.host) {
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Text("Anyone can control playback", Modifier.weight(1f), color = Nimbus.Text)
                            Switch(v.anyoneControl, { on -> scope.launch { Party.manage("settings", anyoneControl = on) } })
                        }
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Text("Guests can pick what to watch", Modifier.weight(1f), color = Nimbus.Text)
                            Switch(v.guestsPick, { on -> scope.launch { Party.manage("settings", guestsPick = on) } })
                        }
                    }
                }
                err?.let { Text(it, color = Color(0xFFFF6B6B), fontSize = 13.sp) }
            }
        },
        confirmButton = {
            when {
                v == null -> TextButton(onClose) { Text("Close") }
                v.host -> TextButton({ scope.launch { Party.manage("end"); onClose() } }) { Text("End party", color = Color(0xFFFF6B6B)) }
                else -> TextButton({ scope.launch { Party.leave(); onClose() } }) { Text("Leave party") }
            }
        },
        dismissButton = { if (v != null) TextButton(onClose) { Text("Done") } },
    )
}
