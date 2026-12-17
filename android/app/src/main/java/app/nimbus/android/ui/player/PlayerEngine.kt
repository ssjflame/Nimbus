// The interface the player uses to drive playback, and its Media3/ExoPlayer implementation.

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
    /** Subtitle style: true = "File's own" (a styled track keeps its colours and fonts), false = "Nimbus" (one look for
     *  every track). Either way dialogue sits at the Position the user picked; only signs placed high keep their place. */
    fun setSubtitleLook(fileStyle: Boolean) {}
    /** Draw these cues instead of the player's own subtitle track, moved by [offsetMs] (positive = later), following the
     *  playback position: used for a live timing change and for a subtitle downloaded while playing. null = back to normal. */
    fun setManualSubtitles(cues: List<app.nimbus.android.data.VttCue>?, offsetMs: Long) {}
    /** For a subtitle track id from tracks(): the index of the side-loaded file in the list given to load(), else null. */
    fun sideIndex(trackId: String): Int? = null
    fun release()
}

data class TrackOption(val id: String, val label: String, val selected: Boolean, val lang: String? = null)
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
    // subtitles are drawn by our own SubtitleView (PlayerView's is hidden) so cues can be placed and timed by Nimbus
    private var subs: androidx.media3.ui.SubtitleView? = null
    private var lastCues: List<androidx.media3.common.text.Cue> = emptyList()
    private var fileLook = true
    private var subScale = 1f
    private var subBottom = 0.07f
    private var subBox = false
    private var manualCues: List<app.nimbus.android.data.VttCue>? = null
    private var manualOffset = 0L
    private var shownKey = ""
    private val main = android.os.Handler(android.os.Looper.getMainLooper())
    private val tick = object : Runnable {
        override fun run() {
            val m = manualCues ?: return
            val act = app.nimbus.android.data.Vtt.active(m, player.currentPosition, manualOffset)
            val key = act.joinToString("|") { it.startMs.toString() }
            if (key != shownKey) { shownKey = key; render(act.map { androidx.media3.common.text.Cue.Builder().setText(styled(it.text)).build() }) }
            main.postDelayed(this, 80)
        }
    }

    init {
        player.addListener(object : Player.Listener {
            override fun onPlaybackStateChanged(state: Int) { if (state == Player.STATE_ENDED) onEnded?.invoke() }
            override fun onIsPlayingChanged(isPlaying: Boolean) { onPlayingChanged?.invoke(isPlaying) }
            override fun onCues(cueGroup: androidx.media3.common.text.CueGroup) {
                lastCues = cueGroup.cues
                if (manualCues == null) render(lastCues)
            }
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
        subtitleView?.let { orig ->
            val parent = orig.parent as? android.view.ViewGroup ?: return@let
            val mine = androidx.media3.ui.SubtitleView(context)
            parent.addView(mine, parent.indexOfChild(orig) + 1, android.widget.FrameLayout.LayoutParams(android.view.ViewGroup.LayoutParams.MATCH_PARENT, android.view.ViewGroup.LayoutParams.MATCH_PARENT))
            orig.visibility = View.GONE
            subs = mine
        }
        styleSubs()
    }

    private fun subView(): androidx.media3.ui.SubtitleView? = subs ?: view?.subtitleView

    /** Dialogue placed in the lower half of the picture goes to the user's Position; in "Nimbus" style it also loses the
     *  file's own placement. Cues placed in the upper half (signs, captions over a speaker) and picture subtitles stay put. */
    private fun place(c: androidx.media3.common.text.Cue): androidx.media3.common.text.Cue {
        if (c.bitmap != null || c.line == androidx.media3.common.text.Cue.DIMEN_UNSET) return c
        val low = (c.lineType == androidx.media3.common.text.Cue.LINE_TYPE_FRACTION && c.line >= 0.5f) || (c.lineType == androidx.media3.common.text.Cue.LINE_TYPE_NUMBER && c.line < 0)
        if (!low) return c
        return if (fileLook) c.buildUpon().setLine(1f - subBottom, androidx.media3.common.text.Cue.LINE_TYPE_FRACTION).setLineAnchor(androidx.media3.common.text.Cue.ANCHOR_TYPE_END).build()
        else c.buildUpon().setLine(androidx.media3.common.text.Cue.DIMEN_UNSET, androidx.media3.common.text.Cue.TYPE_UNSET).setLineAnchor(androidx.media3.common.text.Cue.TYPE_UNSET).build()
    }

    private fun render(cues: List<androidx.media3.common.text.Cue>) {
        subView()?.setCues(try { cues.map { place(it) } } catch (e: Exception) { cues })
    }

    private fun styled(text: String): CharSequence =
        androidx.core.text.HtmlCompat.fromHtml(text.replace("&", "&amp;").replace(Regex("<(?![/]?[ibu]>|/?font)"), "&lt;").replace("\n", "<br>"), androidx.core.text.HtmlCompat.FROM_HTML_MODE_LEGACY).trimEnd()

    private fun styleSubs() {
        subView()?.apply {
            setFractionalTextSize(androidx.media3.ui.SubtitleView.DEFAULT_TEXT_SIZE_FRACTION * subScale)
            setBottomPaddingFraction(subBottom)
            setApplyEmbeddedStyles(fileLook)
            setStyle(androidx.media3.ui.CaptionStyleCompat(0xFFFFFFFF.toInt(), if (subBox) 0xB3000000.toInt() else 0, 0, androidx.media3.ui.CaptionStyleCompat.EDGE_TYPE_OUTLINE, 0xFF000000.toInt(), null))
        }
    }

    override fun setSubtitleLook(fileStyle: Boolean) {
        fileLook = fileStyle; styleSubs()
        if (manualCues == null) render(lastCues) else { shownKey = "\u0000"; main.removeCallbacks(tick); tick.run() }
    }

    override fun setManualSubtitles(cues: List<app.nimbus.android.data.VttCue>?, offsetMs: Long) {
        main.removeCallbacks(tick)
        manualCues = cues; manualOffset = offsetMs; shownKey = "\u0000"
        if (cues == null) render(lastCues) else tick.run()
    }

    override fun sideIndex(trackId: String): Int? {
        if (!Regex("""\d+:\d+""").matches(trackId)) return null      // "pic:…" / "man:…" options aren't the player's tracks
        val parts = trackId.split(":").mapNotNull { it.toIntOrNull() }
        val g = player.currentTracks.groups.getOrNull(parts.getOrNull(0) ?: -1) ?: return null
        val id = g.getTrackFormat(parts.getOrNull(1) ?: 0).id ?: return null
        return if (id.startsWith("side:")) id.removePrefix("side:").toIntOrNull() else null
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
                out += TrackOption("$gi:$i", label, g.isTrackSelected(i), f.language?.takeIf { it != "und" })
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
        subScale = scale; subBottom = bottom; subBox = box
        styleSubs()
        if (manualCues == null) render(lastCues)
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
        val item = MediaItem.Builder().setUri(url).setSubtitleConfigurations(subs.mapIndexed { i, it ->
            MediaItem.SubtitleConfiguration.Builder(android.net.Uri.parse(it.url)).setMimeType(androidx.media3.common.MimeTypes.TEXT_VTT)
                .setLanguage(it.lang).setLabel(it.label).setId("side:$i").build()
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
    override fun release() { main.removeCallbacks(tick); manualCues = null; player.release() }
}
