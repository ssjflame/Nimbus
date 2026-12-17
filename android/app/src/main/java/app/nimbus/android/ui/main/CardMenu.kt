// Long-press menu on a title card (Continue Watching on/off, Save to..., and the other actions from Details).

package app.nimbus.android.ui.main

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import app.nimbus.android.data.ContinueRules
import app.nimbus.android.data.Title
import app.nimbus.android.ui.SaveTo
import app.nimbus.android.ui.app

/**
 * Holding a card opens this instead of the title's page (the web's right-click ⋯ menu): Show in Continue Watching
 * (on by default, synced per profile), Save to…, and every other action (Prowlarr, Complete the series, Manage,
 * Copy or move…) one tap away on the title's page, which keeps their permission checks.
 */
@Composable
fun CardMenuDialog(t: Title, data: BrowseData, open: (Title) -> Unit, onDismiss: () -> Unit) {
    val app = app()
    var shown by remember(t.id) { mutableStateOf(!ContinueRules.hidden(app.sync?.get(ContinueRules.hiddenKey(t.id)))) }
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(t.title.ifBlank { "This title" }) },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
                if (t.available) Row(Modifier.fillMaxWidth().clickable {
                    shown = !shown; setContinueShown(app, t, shown); data.version++
                }.padding(vertical = 8.dp), verticalAlignment = Alignment.CenterVertically) {
                    Text("Show in Continue Watching", Modifier.weight(1f))
                    Spacer(Modifier.width(12.dp))
                    Switch(checked = shown, onCheckedChange = { shown = it; setContinueShown(app, t, it); data.version++ })
                }
                Text("Save to…", Modifier.fillMaxWidth().clickable { onDismiss(); SaveTo.title = t }.padding(vertical = 12.dp))
                Text("More options…", Modifier.fillMaxWidth().clickable { onDismiss(); open(t) }.padding(vertical = 12.dp))
            }
        },
        confirmButton = { TextButton(onClick = onDismiss) { Text("Close") } },
    )
}
