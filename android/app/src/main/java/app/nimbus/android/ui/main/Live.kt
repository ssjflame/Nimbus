package app.nimbus.android.ui.main

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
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
                       val now: LiveProg?, val next: LiveProg?)
data class LiveProg(val title: String, val sub: String, val start: Double, val stop: Double)

object LiveState {
    /** the Live tab shows once the server has channels (or is set up for them) */
    var available by mutableStateOf(false)
    var canManage by mutableStateOf(false)
    var channels by mutableStateOf(listOf<LiveChannel>())

    fun parse(o: JsonObject) {
        fun prog(x: JsonObject?) = x?.let { LiveProg(it.s("title") ?: "", it.s("sub") ?: "", it["start"].dbl() ?: 0.0, it["stop"].dbl() ?: 0.0) }
        channels = o["channels"].arr().mapNotNull { e ->
            val c = e.obj() ?: return@mapNotNull null
            LiveChannel(c.s("id") ?: return@mapNotNull null, c.s("name") ?: "", c.s("number") ?: "", c.s("logo"), c.s("group") ?: "",
                prog(c["now"].obj()), prog(c["next"].obj()))
        }
        canManage = o["canManage"].bool()
        available = channels.isNotEmpty()
    }

    /** asked once the app is connected (and again when the Live tab opens) */
    suspend fun refresh(api: NimbusApi?) {
        val a = api ?: return
        try { parse(a.get("/api/live")) } catch (e: ApiException) { if (e.code == 404 || e.code == 403) { available = false; channels = emptyList() } } catch (e: Exception) { }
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
        Modifier.fillMaxWidth().clip(RoundedCornerShape(20.dp)).background(Nimbus.SurfaceHigh).clickable(onClick = onClick).padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(6.dp),
    ) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            if (!c.logo.isNullOrBlank()) AsyncImage(c.logo, null, Modifier.size(40.dp, 28.dp).clip(RoundedCornerShape(6.dp)), contentScale = ContentScale.Fit)
            if (!c.logo.isNullOrBlank()) Spacer(Modifier.width(10.dp))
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
        } else Text("Live", color = Nimbus.Dim)
        c.next?.let { Text("Next  ${hm(it.start)} ${it.title}", color = Nimbus.Dim, fontSize = 13.sp, maxLines = 1, overflow = TextOverflow.Ellipsis) }
    }
}
