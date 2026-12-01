package app.nimbus.android.ui.player

import android.content.Context
import android.view.View
import androidx.annotation.OptIn
import androidx.media3.common.C
import androidx.media3.common.MediaItem
import androidx.media3.common.Player
import androidx.media3.common.util.UnstableApi
import androidx.media3.datasource.DefaultDataSource
import androidx.media3.datasource.okhttp.OkHttpDataSource
import androidx.media3.exoplayer.ExoPlayer
import androidx.media3.exoplayer.source.DefaultMediaSourceFactory
import androidx.media3.ui.PlayerView
import okhttp3.OkHttpClient

/**
 * The seam between the app and whatever decodes video. Today it's Media3 ExoPlayer; an mpv (libmpv) engine can
 * implement the same interface later for full ASS styling and TrueHD, without touching the screens.
 */
interface PlayerEngine {
    fun createView(context: Context): View
    fun load(url: String, startMs: Long)
    fun seekTo(ms: Long)
    fun play()
    fun pause()
    val isPlaying: Boolean
    val positionMs: Long
    val durationMs: Long
    var onEnded: (() -> Unit)?
    var onError: ((String) -> Unit)?
    /** The device can't decode the file as it is. Return true if you handled it (e.g. asked the server to convert). */
    var onUnsupported: (() -> Boolean)?
    var onPlayingChanged: ((Boolean) -> Unit)?
    fun release()
}

@OptIn(UnstableApi::class)
class ExoEngine(context: Context, http: OkHttpClient) : PlayerEngine {
    private val player: ExoPlayer = ExoPlayer.Builder(context)
        .setMediaSourceFactory(DefaultMediaSourceFactory(DefaultDataSource.Factory(context, OkHttpDataSource.Factory(http))))   // same client: pinned TLS + sign-in
        .setSeekBackIncrementMs(10_000).setSeekForwardIncrementMs(10_000)
        .build()

    override var onEnded: (() -> Unit)? = null
    override var onError: ((String) -> Unit)? = null
    override var onUnsupported: (() -> Boolean)? = null
    override var onPlayingChanged: ((Boolean) -> Unit)? = null

    init {
        player.addListener(object : Player.Listener {
            override fun onPlaybackStateChanged(state: Int) { if (state == Player.STATE_ENDED) onEnded?.invoke() }
            override fun onIsPlayingChanged(isPlaying: Boolean) { onPlayingChanged?.invoke(isPlaying) }
            override fun onPlayerError(error: androidx.media3.common.PlaybackException) {
                val format = error.errorCode in 3000..4999      // container / decoder problems, not the network
                if (format && onUnsupported?.invoke() == true) return
                onError?.invoke(if (format) "This device can't play this file's video or audio format" else "Playback stopped: can't reach the server")
            }
        })
    }

    override fun createView(context: Context): View = PlayerView(context).apply {
        player = this@ExoEngine.player
        setShowSubtitleButton(true)
        setShowNextButton(false); setShowPreviousButton(false)
        keepScreenOn = true
        controllerAutoShow = true
    }

    override fun load(url: String, startMs: Long) {
        player.setMediaItem(MediaItem.fromUri(url), if (startMs > 0) startMs else C.TIME_UNSET)
        player.prepare()
        player.playWhenReady = true
    }

    override fun seekTo(ms: Long) { player.seekTo(ms) }
    override fun play() { player.play() }
    override fun pause() { player.pause() }
    override val isPlaying get() = player.isPlaying
    override val positionMs get() = player.currentPosition
    override val durationMs get() = player.duration.takeIf { it != C.TIME_UNSET } ?: 0L
    override fun release() { player.release() }
}


/** What the Quality menu offers. `Original` plays the file untouched; the rest ask the server to convert on the fly. */
enum class Quality(val label: String, val height: Int?) {
    Auto("Auto", null), Original("Original", null), P1080("1080p", 1080), P720("720p", 720), P480("480p", 480), DataSaver("Data saver", 360),
}

/**
 * Chooses the address the engine plays for a file at a quality. The player only talks to this, so when the server's
 * transcoding endpoint (HLS or progressive, with a quality parameter) lands, only an implementation of this changes.
 */
interface SourceResolver {
    fun qualities(videoPath: String): List<Quality>
    fun url(videoPath: String, quality: Quality, startSeconds: Double): String
}
