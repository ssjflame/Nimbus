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
/** A subtitle file that lives next to the video (on the server, or saved with a download). WebVTT. */
data class SideSub(val url: String, val label: String, val lang: String?)

interface PlayerEngine {
    fun createView(context: Context): View
    fun load(url: String, startMs: Long, subs: List<SideSub> = emptyList())
    fun seekTo(ms: Long)
    fun play()
    fun pause()
    val isPlaying: Boolean
    val positionMs: Long
    val durationMs: Long
    /** How far ahead is loaded (ms from the start). */
    val bufferedMs: Long get() = 0L
    /** Height of the picture being shown right now (0 = not known yet): with Auto it follows the step the player picked. */
    val videoHeight: Int get() = 0
    val videoWidth: Int get() = 0
    /** Frames the decoder dropped since this video started (for the upscaling backoff). */
    val droppedFrames: Int get() = 0
    /** Live upscaling pass (Upscaler.kt); null takes it out. Returns false if this engine can't do it. */
    fun setUpscale(state: UpscaleState?): Boolean = false
    var onEnded: (() -> Unit)?
    var onError: ((String) -> Unit)?
    /** The device can't decode the file as it is. Return true if you handled it (e.g. asked the server to convert). */
    var onUnsupported: (() -> Boolean)?
    var onPlayingChanged: ((Boolean) -> Unit)?
    var onTracksChanged: (() -> Unit)?
    val isBuffering: Boolean
    /** Tracks inside the file. `kind` is TRACK_AUDIO or TRACK_TEXT. */
    fun tracks(kind: Int): List<TrackOption>
    /** `id` from tracks(); null turns that kind off (subtitles off). */
    fun selectTrack(kind: Int, id: String?)
    /** `scale` 1 = the engine's normal size; `bottom` = gap under the text as a fraction of the view; `box` = dark box behind. */
    fun setSubtitleStyle(scale: Float, bottom: Float, box: Boolean)
    fun setSpeed(speed: Float)
    /** Within an adaptive (HLS master) stream: null = let the player pick (Auto), 0 = always the highest step,
     *  else stay on the step closest to this height. Takes effect at the next segment; playback never stops. */
    fun setVideoStep(height: Int?) {}
    /** 0 = fit (bars), 1 = zoom to fill. */
    fun setZoom(fill: Boolean)
    fun release()
}

data class TrackOption(val id: String, val label: String, val selected: Boolean)
const val TRACK_AUDIO = 1
const val TRACK_TEXT = 3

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
    override var onTracksChanged: (() -> Unit)? = null
    private var view: PlayerView? = null

    init {
        player.addListener(object : Player.Listener {
            override fun onPlaybackStateChanged(state: Int) { if (state == Player.STATE_ENDED) onEnded?.invoke() }
            override fun onIsPlayingChanged(isPlaying: Boolean) { onPlayingChanged?.invoke(isPlaying) }
            override fun onTracksChanged(tracks: androidx.media3.common.Tracks) {
                if (wantedStep != null && player.trackSelectionParameters.overrides.keys.none { it.type == C.TRACK_TYPE_VIDEO }) applyStep()
                onTracksChanged?.invoke()
            }
            override fun onPlayerError(error: androidx.media3.common.PlaybackException) {
                val format = error.errorCode in 3000..4999      // container / decoder problems, not the network
                if (format && onUnsupported?.invoke() == true) return
                onError?.invoke(if (format) "This device can't play this file's video or audio format" else "Playback stopped: can't reach the server")
            }
        })
    }

    override fun createView(context: Context): View = PlayerView(context).apply {
        player = this@ExoEngine.player
        useController = false          // Nimbus draws its own controls (PlayerUi.kt)
        keepScreenOn = true
        view = this
    }

    override val isBuffering get() = player.playbackState == Player.STATE_BUFFERING

    override fun tracks(kind: Int): List<TrackOption> {
        val out = ArrayList<TrackOption>()
        player.currentTracks.groups.forEachIndexed { gi, g ->
            if (g.type != kind) return@forEachIndexed
            for (i in 0 until g.length) {
                if (!g.isTrackSupported(i)) continue
                val f = g.getTrackFormat(i)
                val lang = f.language?.takeIf { it != "und" }?.let { try { java.util.Locale.forLanguageTag(it).displayLanguage.ifBlank { it } } catch (e: Exception) { it } }
                val extra = if (kind == TRACK_AUDIO) when (f.channelCount) { 1 -> "Mono"; 2 -> "Stereo"; 6 -> "5.1"; 8 -> "7.1"; else -> null } else null
                val label = listOfNotNull(lang, f.label?.takeIf { it != lang }, extra).joinToString(" · ").ifBlank { (if (kind == TRACK_AUDIO) "Audio " else "Subtitles ") + (out.size + 1) }
                out += TrackOption("$gi:$i", label, g.isTrackSelected(i))
            }
        }
        return out
    }

    override fun selectTrack(kind: Int, id: String?) {
        val b = player.trackSelectionParameters.buildUpon()
        if (id == null) b.setTrackTypeDisabled(kind, true)
        else {
            val parts = id.split(":").mapNotNull { it.toIntOrNull() }
            val g = player.currentTracks.groups.getOrNull(parts.getOrNull(0) ?: -1) ?: return
            b.setTrackTypeDisabled(kind, false).setOverrideForType(androidx.media3.common.TrackSelectionOverride(g.mediaTrackGroup, parts.getOrNull(1) ?: 0))
        }
        player.trackSelectionParameters = b.build()
    }

    override fun setSubtitleStyle(scale: Float, bottom: Float, box: Boolean) {
        view?.subtitleView?.apply {
            setFractionalTextSize(androidx.media3.ui.SubtitleView.DEFAULT_TEXT_SIZE_FRACTION * scale)
            setBottomPaddingFraction(bottom)
            setStyle(androidx.media3.ui.CaptionStyleCompat(0xFFFFFFFF.toInt(), if (box) 0xB3000000.toInt() else 0, 0, androidx.media3.ui.CaptionStyleCompat.EDGE_TYPE_OUTLINE, 0xFF000000.toInt(), null))
        }
    }

    override fun setSpeed(speed: Float) { player.setPlaybackSpeed(speed) }

    private var wantedStep: Int? = null
    override fun setVideoStep(height: Int?) { wantedStep = height; applyStep() }
    private fun applyStep() {
        val b = player.trackSelectionParameters.buildUpon().clearOverridesOfType(C.TRACK_TYPE_VIDEO)
        val h = wantedStep
        if (h != null) {
            // the ladder is one video group in the master playlist: pin one of its tracks (the switch lands on the next segment)
            val g = player.currentTracks.groups.firstOrNull { it.type == C.TRACK_TYPE_VIDEO && it.length > 1 }
            if (g == null) { player.trackSelectionParameters = b.build(); return }      // tracks not known yet: applied again from onTracksChanged
            val idx = (0 until g.length).filter { g.isTrackSupported(it) }.let { ok ->
                if (h == 0) ok.maxByOrNull { g.getTrackFormat(it).height } else ok.minByOrNull { kotlin.math.abs(g.getTrackFormat(it).height - h) }
            }
            if (idx != null) b.setOverrideForType(androidx.media3.common.TrackSelectionOverride(g.mediaTrackGroup, idx))
        }
        player.trackSelectionParameters = b.build()
    }
    override fun setZoom(fill: Boolean) { view?.resizeMode = if (fill) androidx.media3.ui.AspectRatioFrameLayout.RESIZE_MODE_ZOOM else androidx.media3.ui.AspectRatioFrameLayout.RESIZE_MODE_FIT }

    /** Called just before each video is prepared (the upscaling pass goes in here). */
    var onBeforeLoad: (() -> Unit)? = null

    override fun load(url: String, startMs: Long, subs: List<SideSub>) {
        onBeforeLoad?.invoke()
        wantedStep = null; player.trackSelectionParameters = player.trackSelectionParameters.buildUpon().clearOverridesOfType(C.TRACK_TYPE_VIDEO).build()
        val item = MediaItem.Builder().setUri(url).setSubtitleConfigurations(subs.map {
            MediaItem.SubtitleConfiguration.Builder(android.net.Uri.parse(it.url)).setMimeType(androidx.media3.common.MimeTypes.TEXT_VTT)
                .setLanguage(it.lang).setLabel(it.label).build()
        }).build()
        player.setMediaItem(item, if (startMs > 0) startMs else C.TIME_UNSET)
        player.prepare()
        player.playWhenReady = true
    }

    override fun seekTo(ms: Long) { player.seekTo(ms) }
    override fun play() { player.play() }
    override fun pause() { player.pause() }
    override val isPlaying get() = player.isPlaying
    override val positionMs get() = player.currentPosition
    override val bufferedMs get() = player.bufferedPosition
    override val videoHeight get() = player.videoSize.height
    override val videoWidth get() = player.videoSize.width
    override val droppedFrames get() = player.videoDecoderCounters?.droppedBufferCount ?: 0
    override fun setUpscale(state: UpscaleState?): Boolean = try {
        player.setVideoEffects(if (state == null) emptyList() else listOf(UpscaleEffect(state)))
        state != null
    } catch (e: Throwable) { android.util.Log.w("Nimbus", "upscaling unavailable: $e"); false }
    override val durationMs get() = player.duration.takeIf { it != C.TIME_UNSET } ?: 0L
    override fun release() { player.release() }
}
