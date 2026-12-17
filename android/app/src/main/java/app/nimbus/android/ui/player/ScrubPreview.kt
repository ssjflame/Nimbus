// Thumbnail previews shown while dragging the seek bar, from the server's /api/previews sprite sheets.

package app.nimbus.android.ui.player

import android.graphics.Bitmap
import android.graphics.drawable.BitmapDrawable
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.shadow
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.IntOffset
import androidx.compose.ui.unit.IntSize
import androidx.compose.ui.unit.dp
import app.nimbus.android.data.arr
import app.nimbus.android.data.bool
import app.nimbus.android.data.dbl
import app.nimbus.android.data.int
import app.nimbus.android.data.str
import coil.imageLoader
import coil.request.ImageRequest
import coil.request.SuccessResult
import kotlinx.serialization.json.JsonObject

/**
 * Progress-bar previews from the server (/api/previews): one picture every [interval] seconds, tiled [cols]×[rows]
 * into JPEG sheets. While the seek bar is dragged a small rounded picture of that moment floats above it.
 */
data class Previews(val interval: Double, val cols: Int, val rows: Int, val w: Int, val h: Int, val count: Int, val sheets: List<String>) {
    /** (sheet, x, y) of the picture for second [t] */
    fun at(t: Double): Triple<Int, Int, Int> {
        val i = (t / interval).toInt().coerceIn(0, (count - 1).coerceAtLeast(0))
        val per = cols * rows
        val k = i % per
        return Triple(i / per, (k % cols) * w, (k / cols) * h)
    }

    companion object {
        /** the server's answer, sheet urls made absolute; null while they're still being made (or can't be) */
        fun from(o: JsonObject, abs: (String) -> String?): Previews? {
            if (!o["ready"].bool()) return null
            val sheets = o["sheets"].arr().mapNotNull { it.str()?.let(abs) }
            val p = Previews(o["interval"].dbl() ?: return null, o["cols"].int() ?: return null, o["rows"].int() ?: return null,
                o["w"].int() ?: return null, o["h"].int() ?: return null, o["count"].int() ?: return null, sheets)
            return p.takeIf { it.sheets.isNotEmpty() && it.count > 0 && it.interval > 0 }
        }
    }
}

@Composable
fun ScrubPreview(p: Previews, seconds: Double, modifier: Modifier = Modifier) {
    val ctx = LocalContext.current
    val (sheet, x, y) = p.at(seconds)
    var image by remember(p) { mutableStateOf<Pair<Int, ImageBitmap>?>(null) }
    LaunchedEffect(p, sheet) {
        if (image?.first == sheet) return@LaunchedEffect
        // RGB_565: a sheet is 3200×1800, so half the memory of ARGB; Coil's cache keeps recent sheets
        val req = ImageRequest.Builder(ctx).data(p.sheets.getOrNull(sheet) ?: return@LaunchedEffect)
            .allowHardware(false).bitmapConfig(Bitmap.Config.RGB_565).build()
        val r = ctx.imageLoader.execute(req)
        val bmp = ((r as? SuccessResult)?.drawable as? BitmapDrawable)?.bitmap ?: return@LaunchedEffect
        image = sheet to bmp.asImageBitmap()
    }
    val shape = RoundedCornerShape(18.dp)
    Box(
        modifier.size(176.dp, 99.dp).shadow(14.dp, shape).clip(shape).background(Color.Black)
            .border(2.dp, Color.White.copy(alpha = 0.16f), shape),
    ) {
        val img = image?.takeIf { it.first == sheet }?.second
        if (img != null) Canvas(Modifier.size(176.dp, 99.dp)) {
            drawImage(img, srcOffset = IntOffset(x, y), srcSize = IntSize(p.w, p.h),
                dstSize = IntSize(size.width.toInt(), size.height.toInt()))
        }
    }
}
