package app.nimbus.android.ui.player

import android.app.PictureInPictureParams
import android.content.Context
import android.content.Intent
import android.os.Build
import android.os.Bundle
import android.util.Rational
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.Button
import app.nimbus.android.ui.theme.NimbusTheme
import android.widget.FrameLayout
import android.widget.Toast
import androidx.activity.ComponentActivity
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.WindowInsetsControllerCompat
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.lifecycleScope
import androidx.lifecycle.repeatOnLifecycle
import androidx.window.layout.FoldingFeature
import androidx.window.layout.WindowInfoTracker
import app.nimbus.android.NimbusApp
import app.nimbus.android.data.Episode
import app.nimbus.android.data.dbl
import app.nimbus.android.data.enc
import app.nimbus.android.data.obj
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put

/** Full-screen player. Landscape, picture-in-picture, tabletop posture on foldables, progress saved through sync. */
class PlayerActivity : ComponentActivity() {
    private lateinit var engine: PlayerEngine
    private lateinit var videoView: View
    private var videoPath = ""
    private var titleId = ""
    private var ended = false
    private val ui = PlayerUiState()
    private var queue = arrayListOf<String>()
    private var intro: Pair<Double, Double>? = null
    private var credits: Double? = null
    private var convert = 0            // 0 = original file, 1 = server converts the audio, 2 = server converts everything
    private var streamBase = 0.0       // where a converted stream started (its own clock starts at 0)
    private var knownDuration = 0.0

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val app = application as NimbusApp
        val api = app.api
        videoPath = intent.getStringExtra(EXTRA_VIDEO) ?: ""
        titleId = intent.getStringExtra(EXTRA_TITLE_ID) ?: ""
        if (api == null || videoPath.isEmpty()) { finish(); return }

        WindowCompat.setDecorFitsSystemWindows(window, false)
        WindowInsetsControllerCompat(window, window.decorView).apply {
            hide(WindowInsetsCompat.Type.systemBars())
            systemBarsBehavior = WindowInsetsControllerCompat.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
        }

        // phones play in landscape; tablets and unfolded foldables may also be held upright
        if (resources.configuration.smallestScreenWidthDp >= 600) requestedOrientation = android.content.pm.ActivityInfo.SCREEN_ORIENTATION_FULL_USER
        engine = ExoEngine(this, api.client)
        val root = FrameLayout(this).apply { setBackgroundColor(0xFF000000.toInt()) }
        videoView = engine.createView(this)
        root.addView(videoView, FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))
        setContentView(root)

        engine.onEnded = { ended = true; saveProgress(); if (!(app.session.current.flag("autoNext", true) && playNext())) finish() }
        engine.onError = { msg -> Toast.makeText(this, msg, Toast.LENGTH_LONG).show() }
        engine.onUnsupported = { convertOnServer() }

        engine.onTracksChanged = { refreshTracks() }
        engine.onPlayingChanged = { ui.playing = it }
        val prefs = app.session.current
        ui.seekStep = prefs.pref("seekStep", "10").toIntOrNull() ?: 10
        ui.gestures = prefs.flag("gestures", true)
        applySubtitleStyle()
        root.addView(androidx.compose.ui.platform.ComposeView(this).apply {
            setContent {
                NimbusTheme {
                    PlayerOverlay(ui, object : PlayerActions {
                        override fun back() { finish() }
                        override fun toggle() { if (engine.isPlaying) engine.pause() else engine.play() }
                        override fun seekBy(seconds: Int) { seekSeconds((streamBase + engine.positionMs / 1000.0 + seconds).coerceAtLeast(0.0)) ; tick() }
                        override fun seekTo(seconds: Double) { seekSeconds(seconds); tick() }
                        override fun skip() { ui.skipAction?.invoke() }
                        override fun next() { ended = true; saveProgress(); if (!playNext()) finish() }
                        override fun pickAudio(id: String) { engine.selectTrack(TRACK_AUDIO, id); refreshTracks() }
                        override fun pickSubtitle(id: String?) { engine.selectTrack(TRACK_TEXT, id); refreshTracks() }
                        override fun setSubSize(v: String) { app.session.setPref("subSize", v); ui.subSize = v; applySubtitleStyle() }
                        override fun setSubPos(v: String) { app.session.setPref("subPos", v); ui.subPos = v; applySubtitleStyle() }
                        override fun setSpeed(v: Float) { ui.speed = v; engine.setSpeed(v) }
                        override fun setFill(v: Boolean) { ui.fill = v; engine.setZoom(v) }
                        override fun setQuality(q: Quality) { changeQuality(q) }
                        override fun playEpisode(path: String) {
                            if (path == videoPath) return
                            saveProgress()
                            val all = app.titles[titleId]?.episodes?.mapNotNull { it.videoPath } ?: emptyList()
                            queue = ArrayList(all.drop(all.indexOf(path) + 1)); start(path)
                        }
                        override fun downloadEpisode(e: Episode) {
                            val t = app.titles[titleId] ?: return
                            e.videoPath?.let { app.downloads.start(it, t.id, t.title, "S${e.season} E${e.episode} · ${e.title}", api.abs(t.wide)) }
                        }
                        override fun brightness(delta: Float): Float {
                            val lp = window.attributes
                            val cur = if (lp.screenBrightness < 0) 0.5f else lp.screenBrightness
                            lp.screenBrightness = (cur + delta).coerceIn(0.02f, 1f); window.attributes = lp
                            return lp.screenBrightness
                        }
                        override fun volume(delta: Float): Float {
                            val am = getSystemService(Context.AUDIO_SERVICE) as android.media.AudioManager
                            val max = am.getStreamMaxVolume(android.media.AudioManager.STREAM_MUSIC).coerceAtLeast(1)
                            volumeLevel = (volumeLevel.takeIf { it >= 0 } ?: am.getStreamVolume(android.media.AudioManager.STREAM_MUSIC).toFloat() / max) + delta
                            volumeLevel = volumeLevel.coerceIn(0f, 1f)
                            am.setStreamVolume(android.media.AudioManager.STREAM_MUSIC, Math.round(volumeLevel * max), 0)
                            return volumeLevel
                        }
                    })
                }
            }
        }, FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))

        queue = intent.getStringArrayListExtra(EXTRA_QUEUE) ?: arrayListOf()
        start(videoPath)

        // twice a second: clock, Skip intro while inside the intro, Next episode once the credits start
        lifecycleScope.launch { while (isActive) { delay(500); tick() } }
        lifecycleScope.launch {
            while (isActive) { delay(10_000); if (engine.isPlaying) saveProgress() }
        }
        // Foldable half-open (tabletop): keep the picture on the top half so the hinge doesn't cut through it.
        lifecycleScope.launch {
            repeatOnLifecycle(Lifecycle.State.STARTED) {
                WindowInfoTracker.getOrCreate(this@PlayerActivity).windowLayoutInfo(this@PlayerActivity).collect { info ->
                    val fold = info.displayFeatures.filterIsInstance<FoldingFeature>().firstOrNull()
                    val tabletop = fold != null && fold.state == FoldingFeature.State.HALF_OPENED && fold.orientation == FoldingFeature.Orientation.HORIZONTAL
                    val lp = videoView.layoutParams as FrameLayout.LayoutParams
                    lp.height = if (tabletop) fold!!.bounds.top else ViewGroup.LayoutParams.MATCH_PARENT
                    lp.gravity = Gravity.TOP
                    videoView.layoutParams = lp
                    ui.tabletopTop = if (tabletop) fold!!.bounds.top else 0
                }
            }
        }
    }

    private var volumeLevel = -1f

    /** Remote / keyboard. With the controls hidden: left/right seek, OK or Play/Pause toggles, up/down show the controls.
     *  Back closes a panel first, then hides the controls, then leaves. With controls showing, the D-pad moves focus. */
    override fun dispatchKeyEvent(event: android.view.KeyEvent): Boolean {
        if (!this::engine.isInitialized) return super.dispatchKeyEvent(event)
        val down = event.action == android.view.KeyEvent.ACTION_DOWN
        when (event.keyCode) {
            android.view.KeyEvent.KEYCODE_MEDIA_PLAY_PAUSE, android.view.KeyEvent.KEYCODE_SPACE -> { if (down && event.repeatCount == 0) { if (engine.isPlaying) engine.pause() else engine.play() }; return true }
            android.view.KeyEvent.KEYCODE_MEDIA_PLAY -> { if (down) engine.play(); return true }
            android.view.KeyEvent.KEYCODE_MEDIA_PAUSE -> { if (down) engine.pause(); return true }
            android.view.KeyEvent.KEYCODE_MEDIA_FAST_FORWARD -> { if (down) seekSeconds(streamBase + engine.positionMs / 1000.0 + 30); return true }
            android.view.KeyEvent.KEYCODE_MEDIA_REWIND -> { if (down) seekSeconds((streamBase + engine.positionMs / 1000.0 - 30).coerceAtLeast(0.0)); return true }
            android.view.KeyEvent.KEYCODE_BACK, android.view.KeyEvent.KEYCODE_ESCAPE -> {
                if (ui.sheet.isNotEmpty()) { if (!down) ui.sheet = ""; return true }
                if (ui.shown && engine.isPlaying && packageManager.hasSystemFeature("android.software.leanback")) { if (!down) ui.shown = false; return true }
            }
        }
        if (!ui.shown && ui.sheet.isEmpty()) {
            when (event.keyCode) {
                android.view.KeyEvent.KEYCODE_DPAD_LEFT, android.view.KeyEvent.KEYCODE_DPAD_RIGHT -> {
                    // held down = scrub faster the longer it's held
                    if (down) { val step = ui.seekStep * (1 + event.repeatCount / 6).coerceAtMost(6); seekSeconds((streamBase + engine.positionMs / 1000.0 + if (event.keyCode == android.view.KeyEvent.KEYCODE_DPAD_LEFT) -step else step).coerceAtLeast(0.0)); tick() }
                    return true
                }
                android.view.KeyEvent.KEYCODE_DPAD_CENTER, android.view.KeyEvent.KEYCODE_ENTER, android.view.KeyEvent.KEYCODE_NUMPAD_ENTER -> { if (down && event.repeatCount == 0) { if (engine.isPlaying) engine.pause() else engine.play(); ui.shown = true }; return true }
                android.view.KeyEvent.KEYCODE_DPAD_UP, android.view.KeyEvent.KEYCODE_DPAD_DOWN -> { if (down) ui.shown = true; return true }
            }
        }
        return super.dispatchKeyEvent(event)
    }

    private fun tick() {
        val app = application as NimbusApp
        val pos = streamBase + engine.positionMs / 1000.0
        ui.position = pos
        ui.duration = if (convert > 0 && knownDuration > 0) knownDuration else engine.durationMs / 1000.0
        ui.playing = engine.isPlaying; ui.buffering = engine.isBuffering; ui.hasNext = queue.isNotEmpty()
        val i = intro; val c = credits
        when {
            i != null && pos >= i.first && pos < i.second - 1 -> {
                if (app.session.current.flag("autoSkipIntro", false) && !skippedIntro) { skippedIntro = true; seekSeconds(i.second) }
                else { ui.skipLabel = "Skip intro"; ui.skipAction = { seekSeconds(i.second) } }
            }
            c != null && pos >= c && queue.isNotEmpty() -> { ui.skipLabel = "Next episode"; ui.skipAction = { ended = true; saveProgress(); playNext() } }
            else -> { ui.skipLabel = null; ui.skipAction = null }
        }
    }
    private var skippedIntro = false

    private fun refreshTracks() {
        ui.audio = engine.tracks(TRACK_AUDIO)
        ui.subtitles = engine.tracks(TRACK_TEXT)
    }

    /** Subtitle size that suits the screen (phone, unfolded, tablet, TV) times the user's Size; position from the user's Position. */
    private fun applySubtitleStyle() {
        val app = application as NimbusApp
        val s = app.session.current
        ui.subSize = s.pref("subSize", "m"); ui.subPos = s.pref("subPos", "normal")
        val widthDp = resources.configuration.screenWidthDp
        val tv = packageManager.hasSystemFeature("android.software.leanback")
        val screen = when { tv -> 0.92f; widthDp >= 1000 -> 0.95f; widthDp >= 600 -> 1.0f; else -> 1.12f }     // small screens need relatively bigger text
        val user = when (ui.subSize) { "s" -> 0.8f; "l" -> 1.25f; "xl" -> 1.55f; else -> 1f }
        val bottom = when (ui.subPos) { "low" -> 0.03f; "high" -> 0.16f; else -> 0.07f }
        engine.setSubtitleStyle(screen * user, bottom, s.flag("subBox", false))
    }

    private fun changeQuality(q: Quality) {
        ui.quality = q
        val at = streamBase + engine.positionMs / 1000.0
        if (q == Quality.Original) { convert = 0; streamBase = 0.0; val app = application as NimbusApp; val api = app.api ?: return
            engine.load(app.downloads.localFile(videoPath)?.let { android.net.Uri.fromFile(it).toString() } ?: api.mediaUrl(videoPath, app.session.current.token), (at * 1000).toLong()) }
        else { convert = 2; val path = videoPath; val app = application as NimbusApp; val api = app.api ?: return
            lifecycleScope.launch {
                if (knownDuration <= 0) knownDuration = try { api.get("/api/play?v=" + enc(path) + "&caps=%7B%7D")["duration"].dbl() ?: 0.0 } catch (e: Exception) { 0.0 }
                if (videoPath == path) loadConverted(at, q.height)
            } }
    }

    /** Loads a film or episode: the downloaded copy if this device has one, else the stream. Resumes where the profile left off. */
    private fun start(path: String) {
        val app = application as NimbusApp
        val api = app.api ?: return
        videoPath = path; ended = false; intro = null; credits = null; convert = 0; streamBase = 0.0; knownDuration = 0.0; skippedIntro = false
        ui.quality = Quality.Original; ui.local = app.downloads.localFile(path) != null
        ui.currentPath = path; ui.episodes = app.titles[titleId]?.episodes?.filter { it.videoPath != null } ?: emptyList()
        ui.art = { api.abs(it) }; ui.downloaded = { p -> p != null && app.downloads.localFile(p) != null }
        app.titles[titleId]?.let { t -> ui.title = t.title; ui.subtitle = t.episodes.firstOrNull { it.videoPath == path }?.let { e -> "S${e.season} E${e.episode}  ${e.title}" } ?: "" }
        val saved = app.sync?.get("progress/$path").obj()
        val t = saved?.get("t").dbl() ?: 0.0
        val d = saved?.get("d").dbl() ?: 0.0
        val startMs = if (t > 30 && (d <= 0 || t < d * 0.95)) (t * 1000).toLong() else 0L
        val local = app.downloads.localFile(path)
        engine.load(if (local != null) android.net.Uri.fromFile(local).toString() else api.mediaUrl(path, app.session.current.token), startMs)
        lifecycleScope.launch {
            try {
                val m = api.get("/api/markers?id=" + enc(path))
                val io = m["intro"].obj()
                val s0 = io?.get("start").dbl(); val e0 = io?.get("end").dbl()
                if (s0 != null && e0 != null && videoPath == path) intro = s0 to e0
                m["credits"].obj()?.get("start").dbl()?.let { if (videoPath == path) credits = it }
            } catch (e: Exception) { }
        }
    }

    /** Phones often can't decode TrueHD/DTS audio (or some video): ask the server to convert on the fly, from where we were. */
    private fun convertOnServer(): Boolean {
        val app = application as NimbusApp
        val api = app.api ?: return false
        if (convert >= 2 || app.downloads.localFile(videoPath) != null) return false
        convert++
        val at = streamBase + engine.positionMs / 1000.0
        val path = videoPath
        lifecycleScope.launch {
            if (knownDuration <= 0) knownDuration = try { api.get("/api/play?v=" + enc(path) + "&caps=%7B%7D")["duration"].dbl() ?: 0.0 } catch (e: Exception) { 0.0 }
            if (videoPath == path) loadConverted(at)
        }
        return true
    }

    private fun loadConverted(at: Double, height: Int? = null) {
        val app = application as NimbusApp
        val api = app.api ?: return
        streamBase = at
        val token = app.session.current.token
        engine.load(api.baseUrl + "/api/stream?v=" + enc(videoPath) + "&start=" + at + "&vc=" + (if (convert == 1) "1" else "0") + "&sid=" + app.session.current.deviceId.filter { it.isLetterOrDigit() } + (if (height != null) "&h=$height" else "") + (if (token != null) "&t=" + enc(token) else ""), 0)
    }

    private fun seekSeconds(to: Double) { if (convert > 0) loadConverted(to) else engine.seekTo((to * 1000).toLong()) }

    private fun playNext(): Boolean {
        val next = queue.removeFirstOrNull() ?: return false
        (application as NimbusApp).syncNow()
        start(next)
        return true
    }

    private fun saveProgress() {
        val app = application as NimbusApp
        val pos = streamBase + engine.positionMs / 1000.0
        val dur = if (convert > 0) knownDuration else engine.durationMs / 1000.0
        if (pos < 5 && !ended) return
        app.sync?.set("progress/$videoPath", buildJsonObject {
            put("t", if (ended && dur > 0) dur else pos); put("d", dur); put("at", System.currentTimeMillis())
            if (titleId.isNotEmpty()) put("title", titleId)
            if (ended) put("done", true)
        })
    }

    override fun onUserLeaveHint() {
        super.onUserLeaveHint()
        if (this::engine.isInitialized && engine.isPlaying && Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            try { enterPictureInPictureMode(PictureInPictureParams.Builder().setAspectRatio(Rational(16, 9)).build()) } catch (e: Exception) { }
        }
    }

    override fun onStop() {
        super.onStop()
        if (this::engine.isInitialized) {
            engine.pause()                  // no background audio: leaving (or closing the PiP window) pauses
            saveProgress()
            (application as NimbusApp).syncNow()
        }
    }

    override fun onDestroy() {
        if (this::engine.isInitialized) engine.release()
        super.onDestroy()
    }

    companion object {
        const val EXTRA_VIDEO = "video"
        const val EXTRA_TITLE_ID = "titleId"
        const val EXTRA_QUEUE = "queue"
        /** `queue`: the episodes that follow, so "Next episode" and auto-play work. */
        fun intent(ctx: Context, videoPath: String, titleId: String, queue: List<String> = emptyList()): Intent =
            Intent(ctx, PlayerActivity::class.java).putExtra(EXTRA_VIDEO, videoPath).putExtra(EXTRA_TITLE_ID, titleId).putStringArrayListExtra(EXTRA_QUEUE, ArrayList(queue))
    }
}
