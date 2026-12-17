// Dialogs for sending or cancelling a download request across linked servers, and request status labels.

package app.nimbus.android.ui.main

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import app.nimbus.android.data.*
import app.nimbus.android.ui.theme.Nimbus
import kotlinx.serialization.json.JsonObject

/** Request statuses as people read them (same words as the web page). */
fun requestStatusLabel(s: String?): String = when (s) {
    "available" -> "Ready"; "approved" -> "Approved"; "declined" -> "Declined"; "sending" -> "Waiting to send"; "cancelled" -> "Cancelled"; "pending" -> "Waiting"; else -> "Waiting"
}
fun requestOpen(s: String?) = s == "pending" || s == "approved" || s == "sending"

@Composable
private fun TickRow(label: String, sub: String?, on: Boolean, onToggle: () -> Unit) {
    Row(Modifier.fillMaxWidth().clickable(onClick = onToggle).padding(vertical = 6.dp), verticalAlignment = Alignment.CenterVertically) {
        Checkbox(checked = on, onCheckedChange = { onToggle() })
        Column(Modifier.weight(1f)) {
            Text(label, color = Nimbus.Text, fontSize = 15.sp, fontWeight = FontWeight.Medium)
            if (sub != null) Text(sub, color = Nimbus.Faint, fontSize = 12.sp, lineHeight = 16.sp)
        }
    }
}

/** "Send to": this server is ticked, linked servers are offered but never ticked for you. */
@Composable
fun SendToDialog(title: String, targets: List<JsonObject>, onSend: (List<String>) -> Unit, onDismiss: () -> Unit) {
    val picked = remember { mutableStateListOf("local") }
    AlertDialog(
        onDismissRequest = onDismiss, containerColor = Nimbus.SurfaceHigh, title = { Text("Request $title") },
        text = {
            Column {
                Text("Send to", color = Nimbus.Dim, fontSize = 13.sp, lineHeight = 18.sp)
                Spacer(Modifier.height(4.dp))
                targets.forEach { t ->
                    val id = t.s("id") ?: return@forEach
                    val here = t["here"].bool()
                    val sub = when { here -> "This server"; !t["online"].bool() -> "Offline · it'll be sent when it's back"; else -> null }
                    TickRow(t.s("name") ?: "Server", sub, id in picked) { if (id in picked) picked.remove(id) else picked.add(id) }
                }
                Text("Only the servers you tick see this request.", color = Nimbus.Faint, fontSize = 12.sp, lineHeight = 16.sp)
            }
        },
        confirmButton = { TextButton(enabled = picked.isNotEmpty(), onClick = { onSend(picked.toList()) }) { Text("Send request") } },
        dismissButton = { TextButton(onClick = onDismiss) { Text("Cancel") } },
    )
}

/** Take a request back: one server, some, or everywhere it went (confirmed here, done by [onCancel]). */
@Composable
fun CancelRequestDialog(row: JsonObject, onCancel: (List<String>?) -> Unit, onDismiss: () -> Unit) {
    val open = row["targets"].arr().mapNotNull { it.obj() }.filter { requestOpen(it.s("status")) }
    val picked = remember { mutableStateListOf<String>().apply { addAll(open.mapNotNull { it.s("id") }) } }
    AlertDialog(
        onDismissRequest = onDismiss, containerColor = Nimbus.SurfaceHigh, title = { Text("Cancel your request?") },
        text = {
            Column {
                Text("“${row.s("title") ?: "This title"}” stops being asked for on the servers you tick.", color = Nimbus.Dim, fontSize = 13.sp, lineHeight = 18.sp)
                if (open.size > 1) {
                    Spacer(Modifier.height(6.dp))
                    open.forEach { t ->
                        val id = t.s("id") ?: return@forEach
                        TickRow(t.s("name") ?: "Server", requestStatusLabel(t.s("status")), id in picked) { if (id in picked) picked.remove(id) else picked.add(id) }
                    }
                }
            }
        },
        confirmButton = {
            TextButton(enabled = open.size <= 1 || picked.isNotEmpty(), onClick = { onCancel(if (open.size <= 1 || picked.size == open.size) null else picked.toList()) }) {
                Text(if (open.size > 1 && picked.size == open.size) "Cancel everywhere" else "Cancel request", color = Nimbus.Red)
            }
        },
        dismissButton = { TextButton(onClick = onDismiss) { Text("Keep it") } },
    )
}
