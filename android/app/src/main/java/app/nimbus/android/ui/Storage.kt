// Reads free/total space on this device and shows a storage bar; used where downloads need room.

package app.nimbus.android.ui

import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.tween
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import app.nimbus.android.ui.theme.Nimbus
import app.nimbus.android.ui.tv.*

/** (free bytes, total bytes) of the storage this app saves to. */
fun deviceStorage(ctx: android.content.Context): Pair<Long, Long> = try {
    val st = android.os.StatFs((ctx.getExternalFilesDir(null) ?: ctx.filesDir).path)
    st.availableBytes to st.totalBytes
} catch (e: Exception) { 0L to 0L }

private fun gbText(n: Long): String = if (n >= 10_000_000_000L) "${n / 1_000_000_000L} GB" else "%.1f GB".format(n / 1e9)

/** Films are large: under this much free space the app warns before setting up or downloading. */
const val LOW_STORAGE_BYTES = 10_000_000_000L

/**
 * How much room this device has, with a plain warning when it's little. Shown when setting the device up, on the
 * Downloads page and before big downloads. `needBytes`: what is about to be downloaded, if anything.
 */
@Composable
fun StorageInfo(modifier: Modifier = Modifier, needBytes: Long = 0L) {
    val ctx = LocalContext.current
    val (free, total) = remember(needBytes) { deviceStorage(ctx) }
    if (total <= 0L) return
    val tv = remember { ctx.isTv() }
    val used by animateFloatAsState(((total - free).toFloat() / total).coerceIn(0f, 1f), tween(if (reduceMotion()) 0 else 600), label = "storage")
    val low = free < LOW_STORAGE_BYTES
    val wontFit = needBytes > 0 && needBytes > free - 500_000_000L
    Column(modifier.fillMaxWidth()) {
        Text("${gbText(free)} free of ${gbText(total)} on this device", color = Nimbus.Dim, fontSize = 13.sp)
        Spacer(Modifier.height(8.dp))
        Box(Modifier.fillMaxWidth().height(6.dp).clip(RoundedCornerShape(50)).background(Nimbus.SurfaceHigh)) {
            Box(Modifier.fillMaxWidth(used).height(6.dp).background(if (low || wontFit) Nimbus.Red else Nimbus.Sky))
        }
        val warning = when {
            wontFit -> "This needs ${gbText(needBytes)} and there isn't enough room. Free up space, or keep it on a device with more storage."
            tv -> "TV boxes have little storage, so downloads are off on this device. Films stream from your other devices instead."
            low -> "This device has little free space. Films are large: consider linking a device with more storage."
            else -> null
        }
        if (warning != null) Text(warning, color = if (wontFit || low) Nimbus.Red else Nimbus.Faint, fontSize = 12.sp, lineHeight = 16.sp, modifier = Modifier.padding(top = 8.dp))
    }
}
