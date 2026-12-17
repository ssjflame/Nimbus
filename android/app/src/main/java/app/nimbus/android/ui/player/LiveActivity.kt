// Full-screen Live TV player: plays /api/live/watch for one channel and lets you change channel or record.

package app.nimbus.android.ui.player

import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Bundle
import android.view.WindowManager
import android.widget.Toast
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Text
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.lifecycle.lifecycleScope
import androidx.media3.common.MediaItem
import androidx.media3.common.PlaybackException
import androidx.media3.common.Player
import androidx.media3.datasource.okhttp.OkHttpDataSource
import androidx.media3.exoplayer.ExoPlayer
import androidx.media3.exoplayer.source.ProgressiveMediaSource
import androidx.media3.ui.AspectRatioFrameLayout
import androidx.media3.ui.PlayerView
import app.nimbus.android.NimbusApp
import app.nimbus.android.ui.main.LiveState
import app.nimbus.android.ui.theme.NimbusTheme
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject

/**
 * The Live TV player: one channel at a time from /api/live/watch (fragmented MP4 that never ends), channel up / down,
 * Record (owner / admin). Leaving it closes the stream, which ends the server's ffmpeg and frees the tuner.
 */
@androidx.annotation.OptIn(androidx.media3.common.util.UnstableApi::class)
class LiveActivity : ComponentActivity() {
    private var player: ExoPlayer? = null
    private var index by mutableIntStateOf(0)
    private var playing by mutableStateOf(false)
    private var failed by mutableStateOf(false)

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        val app = application as NimbusApp
        val api = app.api ?: return finish()
        val chans = LiveState.channels
        index = chans.indexOfFirst { it.id == intent.getStringExtra(EXTRA) }.coerceAtLeast(0)
        if (chans.isEmpty()) return finish()
        val exo = ExoPlayer.Builder(this).setMediaSourceFactory(ProgressiveMediaSource.Factory(OkHttpDataSource.Factory(api.client))).build()
        player = exo
        exo.addListener(object : Player.Listener {
            override fun onPlaybackStateChanged(state: Int) { playing = state == Player.STATE_READY }
            override fun onPlayerError(error: PlaybackException) { failed = true }
        })
        fun tune(i: Int) {
            index = (i + chans.size) % chans.size
            failed = false; playing = false
            exo.setMediaItem(MediaItem.fromUri(api.baseUrl + "/api/live/watch?ch=" + Uri.encode(chans[index].id)))
            exo.prepare(); exo.playWhenReady = true
        }
        tune(index)
        setContent {
            NimbusTheme {
                var shown by remember { mutableStateOf(true) }
                var poke by remember { mutableIntStateOf(0) }
                LaunchedEffect(poke) { delay(4000); shown = false }
                val c = chans[index]
                Box(Modifier.fillMaxSize().background(Color.Black).clickable { shown = !shown; poke++ }) {
                    AndroidView({ ctx -> PlayerView(ctx).apply { useController = false; resizeMode = AspectRatioFrameLayout.RESIZE_MODE_FIT; this.player = exo } }, Modifier.fillMaxSize())
                    if (!playing && !failed) CircularProgressIndicator(Modifier.align(Alignment.Center), color = Color.White)
                    if (failed) Text("This channel isn't playing. It may be off air, or every tuner may be busy.", Modifier.align(Alignment.Center).padding(32.dp), color = Color.White)
                    if (shown || !playing) Row(
                        Modifier.fillMaxWidth().background(Brush.verticalGradient(listOf(Color(0xC0000000), Color.Transparent))).safeDrawingPadding().padding(16.dp),
                        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp),
                    ) {
                        Pill("✕") { finish() }
                        Column(Modifier.weight(1f)) {
                            Text("${c.number}  ${c.name}", color = Color.White, fontWeight = FontWeight.SemiBold, fontSize = 17.sp)
                            c.now?.let { Text(it.title, color = Color.White.copy(alpha = 0.8f), fontSize = 14.sp) }
                        }
                        Pill("▲") { tune(index - 1); poke++ }
                        Pill("▼") { tune(index + 1); poke++ }
                        if (LiveState.canManage) Pill("● Record") {
                            lifecycleScope.launch {
                                val now = System.currentTimeMillis() / 1000.0
                                val n = c.now
                                try {
                                    api.post("/api/live/record", buildJsonObject {
                                        put("ch", JsonPrimitive(c.id)); put("start", JsonPrimitive(now))
                                        put("stop", JsonPrimitive(n?.stop ?: (now + 3600))); put("title", JsonPrimitive(n?.title ?: c.name)); put("sub", JsonPrimitive(n?.sub ?: ""))
                                    })
                                    Toast.makeText(this@LiveActivity, if (n != null) "Recording \"${n.title}\"" else "Recording the next hour", Toast.LENGTH_SHORT).show()
                                } catch (e: Exception) { Toast.makeText(this@LiveActivity, e.message ?: "Couldn't record", Toast.LENGTH_LONG).show() }
                            }
                        }
                    }
                }
            }
        }
    }

    override fun onStop() { super.onStop(); player?.pause() }
    override fun onStart() { super.onStart(); player?.let { if (it.playbackState != Player.STATE_IDLE) it.play() } }
    override fun onDestroy() { player?.release(); player = null; super.onDestroy() }

    companion object {
        private const val EXTRA = "channel"
        fun intent(ctx: Context, channel: String): Intent = Intent(ctx, LiveActivity::class.java).putExtra(EXTRA, channel)
    }
}

@androidx.compose.runtime.Composable
private fun Pill(text: String, onClick: () -> Unit) {
    Text(text, Modifier.clip(RoundedCornerShape(50)).background(Color(0x33FFFFFF)).clickable(onClick = onClick).padding(horizontal = 14.dp, vertical = 8.dp),
        color = Color.White, fontSize = 14.sp)
}
