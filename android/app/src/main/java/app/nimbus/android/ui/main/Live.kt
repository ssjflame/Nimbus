// The Live TV tab: LiveState (channels from /api/live) and the channel grid. Playback is in LiveActivity.kt.

package app.nimbus.android.ui.main

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.grid.GridCells
import androidx.compose.foundation.lazy.grid.LazyVerticalGrid
import androidx.compose.foundation.lazy.grid.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import app.nimbus.android.NimbusApp
import app.nimbus.android.data.ApiException
import app.nimbus.android.data.NimbusApi
import app.nimbus.android.data.arr
import app.nimbus.android.data.bool
import app.nimbus.android.data.dbl
import app.nimbus.android.data.obj
import app.nimbus.android.data.s
import app.nimbus.android.ui.player.LiveActivity
import app.nimbus.android.ui.theme.Nimbus
import coil.compose.AsyncImage
import kotlinx.coroutines.delay
import kotlinx.serialization.json.JsonObject

/** Live TV (server: livetv.rs): channels from an HDHomeRun tuner or an M3U list, with what's on now / next. */
data class LiveChannel(val id: String, val name: String, val number: String, val logo: String?, val group: String,
                       val now: LiveProg?, val next: LiveProg?, val still: String? = null)
data class LiveProg(val title: String, val sub: String, val start: Double, val stop: Double)

object LiveState {
    /** the Live tab shows once the server has channels (or is set up for them) */
    var available by mutableStateOf(false)
    var canManage by mutableStateOf(false)
    var channels by mutableStateOf(listOf<LiveChannel>())

    fun parse(o: JsonObject, abs: (String) -> String? = { it }) {
        fun prog(x: JsonObject?) = x?.let { LiveProg(it.s("title") ?: "", it.s("sub") ?: "", it["start"].dbl() ?: 0.0, it["stop"].dbl() ?: 0.0) }
        channels = o["channels"].arr().mapNotNull { e ->
            val c = e.obj() ?: return@mapNotNull null
            LiveChannel(c.s("id") ?: return@mapNotNull null, c.s("name") ?: "", c.s("number") ?: "", c.s("logo"), c.s("group") ?: "",
                prog(c["now"].obj()), prog(c["next"].obj()), c.s("still")?.let(abs))
        }
        canManage = o["canManage"].bool()
        available = channels.isNotEmpty()
    }

    /** asked once the app is connected (and again when the Live tab opens) */
    suspend fun refresh(api: NimbusApi?) {
        val a = api ?: return
        try { parse(a.get("/api/live")) { a.abs(it) } } catch (e: ApiException) { if (e.code == 404 || e.code == 403) { available = false; channels = emptyList() } } catch (e: Exception) { }
    }
}

private fun hm(t: Double): String = java.text.DateFormat.getTimeInstance(java.text.DateFormat.SHORT).format(java.util.Date((t * 1000).toLong()))

@Composable
fun LiveScreen(layout: Layout) {
    val ctx = LocalContext.current
    val app = ctx.applicationContext as NimbusApp
    LaunchedEffect(Unit) {
        while (true) { LiveState.refresh(app.api); delay(60_000) }      // what's on moves on
    }
    Column(Modifier.fillMaxSize()) {
        PageTitle("Live", layout)
        val chans = LiveState.channels
        if (chans.isEmpty()) {
            Text(if (LiveState.canManage) "Add a TV tuner or a channel list from Nimbus on your computer (Live → Set up)." else "No channels yet.",
                Modifier.padding(layout.gutter), color = Nimbus.Dim)
            return
        }
        LazyVerticalGrid(GridCells.Adaptive(if (layout.compact) 300.dp else 260.dp), Modifier.fillMaxSize(),
            contentPadding = PaddingValues(start = layout.gutter, end = layout.gutter, bottom = LocalBarInset.current + 16.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp), horizontalArrangement = Arrangement.spacedBy(12.dp)) {
            items(chans, key = { it.id }) { c ->
                ChannelCard(c) { ctx.startActivity(LiveActivity.intent(ctx, c.id)) }
            }
        }
    }
}

@Composable
private fun ChannelCard(c: LiveChannel, onClick: () -> Unit) {
    Column(
        Modifier.fillMaxWidth().clip(RoundedCornerShape(20.dp)).background(Nimbus.SurfaceHigh).clickable(onClick = onClick).padding(10.dp),
        verticalArrangement = Arrangement.spacedBy(6.dp),
    ) {
        // a recent picture from the channel (tuners have none), its logo on it; else the logo big on a soft gradient
        val hue = (c.name.fold(0) { h, ch -> (h * 31 + ch.code) % 360 }).toFloat()
        Box(
            Modifier.fillMaxWidth().aspectRatio(16f / 9f).clip(RoundedCornerShape(14.dp))
                .background(Brush.linearGradient(listOf(Color.hsl(hue, 0.45f, 0.26f), Color.hsl((hue + 40f) % 360f, 0.5f, 0.14f)))),
            contentAlignment = Alignment.Center,
        ) {
            if (!c.logo.isNullOrBlank()) AsyncImage(c.logo, null, Modifier.fillMaxWidth(0.55f).fillMaxHeight(0.5f), contentScale = ContentScale.Fit)
            else Text(c.name.replace(Regex("\\(.*?\\)"), "").trim().split(Regex("\\s+")).take(2).mapNotNull { it.firstOrNull()?.uppercaseChar() }.joinToString(""),
                color = Color.White.copy(alpha = 0.85f), fontSize = 30.sp, fontWeight = FontWeight.ExtraBold)
            if (c.still != null) AsyncImage(c.still, null, Modifier.fillMaxSize(), contentScale = ContentScale.Crop)
            Text("LIVE", Modifier.align(Alignment.TopEnd).padding(8.dp).clip(RoundedCornerShape(50)).background(Color(0xE6E6283C)).padding(horizontal = 7.dp, vertical = 2.dp),
                color = Color.White, fontSize = 10.sp, fontWeight = FontWeight.ExtraBold)
        }
        Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.padding(horizontal = 4.dp)) {
            Text(c.number, Modifier.clip(RoundedCornerShape(50)).background(Color(0x1FFFFFFF)).padding(horizontal = 7.dp, vertical = 2.dp),
                color = Nimbus.Text, fontSize = 12.sp, fontWeight = FontWeight.Bold)
            Spacer(Modifier.width(10.dp))
            Text(c.name, color = Nimbus.Text, fontWeight = FontWeight.SemiBold, maxLines = 1, overflow = TextOverflow.Ellipsis)
        }
        val n = c.now
        if (n != null) {
            Text(n.title, color = Nimbus.Text, fontSize = 17.sp, fontWeight = FontWeight.SemiBold, maxLines = 1, overflow = TextOverflow.Ellipsis)
            val now = System.currentTimeMillis() / 1000.0
            val f = ((now - n.start) / (n.stop - n.start)).coerceIn(0.0, 1.0).toFloat()
            Box(Modifier.fillMaxWidth().height(4.dp).clip(RoundedCornerShape(50)).background(Color(0x26FFFFFF))) {
                Box(Modifier.fillMaxWidth(f).height(4.dp).background(Nimbus.Accent))
            }
            Text("${hm(n.start)} – ${hm(n.stop)}", color = Nimbus.Dim, fontSize = 13.sp)
        }
        c.next?.let { Text("Next  ${hm(it.start)} ${it.title}", color = Nimbus.Dim, fontSize = 13.sp, maxLines = 1, overflow = TextOverflow.Ellipsis) }
    }
}
