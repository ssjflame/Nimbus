// The full-screen video player activity. Owns the engine, picks the stream (direct or converted), and saves
// progress through sync. Controls are in PlayerUi.kt.

package app.nimbus.android.ui.player

import app.nimbus.android.data.ContinueRules
import app.nimbus.android.data.ConnHealth
import app.nimbus.android.data.AudioLang

import kotlinx.coroutines.async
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
import app.nimbus.android.ui.tv.*
import android.widget.FrameLayout
import android.widget.Toast
import app.nimbus.android.data.Party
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
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import app.nimbus.android.data.ApiException
import app.nimbus.android.data.Episode
import app.nimbus.android.downloads.DownloadConfirmSheet
import app.nimbus.android.downloads.DownloadItem
import app.nimbus.android.data.bool
import app.nimbus.android.data.dbl
import app.nimbus.android.data.enc
import app.nimbus.android.data.SubFile
import app.nimbus.android.data.SubResult
import app.nimbus.android.data.Vtt
import app.nimbus.android.data.VttCue
import app.nimbus.android.data.arr
import app.nimbus.android.data.str
import app.nimbus.android.data.libPerms
import app.nimbus.android.data.s
import app.nimbus.android.data.autoSyncSub
import app.nimbus.android.data.downloadSub
import app.nimbus.android.data.fetchText
import app.nimbus.android.data.saveSubOffset
import app.nimbus.android.data.searchSubs
import app.nimbus.android.data.subSyncStatus
import app.nimbus.android.data.subtitleFilesInfo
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

    /** this phone's download of [p], even if the server's file has moved since (see DownloadStore.findLocal) */
    private fun localDownload(p: String): app.nimbus.android.downloads.Download? {
        val e = app().titles[titleId]?.episodes?.firstOrNull { it.videoPath == p }
        return app().downloads.findLocal(p, titleId, e?.season, e?.episode)
    }
    private fun localOf(p: String): java.io.File? = localDownload(p)?.let { java.io.File(it.file) }
    private var ended = false
    private val ui = PlayerUiState()
    private var queue = arrayListOf<String>()
    private var askDownload by mutableStateOf<List<DownloadItem>?>(null)
    private var intro: Pair<Double, Double>? = null
    private var recap: Pair<Double, Double>? = null
    private var markersPending = false
    private var markersAsked = 0L
    private var markersLate = false
    private var credits: Double? = null
    private var adaptiveLoaded = false       // playing the server's Auto master playlist: quality changes are track picks
    private var ladder: List<app.nimbus.android.data.Rendition> = emptyList()
    private var hlsSession: String? = null   // set while the server converts on the fly (Quality menu, or a format this device can't play)
    private var knownDuration = 0.0
    private var streamRetries = 0
    private var loadJob: kotlinx.coroutines.Job? = null
    private var sideSubs: List<SideSub> = emptyList()
    private var subsChosen = false
    // subtitle timing (Subtitles menu): the files given to the player, in the same order as sideSubs, and the one Nimbus is
    // drawing itself after a live timing change or a download while playing (the player's own track is off meanwhile)
    private var subFiles: List<SubFile> = emptyList()
    private var extraSubs: List<SubFile> = emptyList()
    private class ManualSub(val key: String, val file: SubFile, val cues: List<VttCue>, var offset: Double)
    private var manualSub: ManualSub? = null
    private var saveOffsetJob: kotlinx.coroutines.Job? = null
    // Auto at home: the server sent the file untouched (direct:true); move to the ladder if it stalls (2 rebuffers in a minute, or one over 2 s)
    private var autoDirect = false
    private var stallStart = 0L
    private val stalls = ArrayDeque<Long>()
    private var wasPlaying = false
    // converted streams: Nimbus picks the step itself (ExoPlayer's own guess reads the server's converting time as a slow
    // network and keeps jumping between steps, each jump starting a new conversion). Down on a stall, up when well ahead.
    private var autoStep = 0                 // height pinned while Auto plays the ladder
    private var stepChangedAt = 0L
    private var noUpUntil = 0L
    private var aheadSince = 0L
    private var convStall = 0L
    // a converted stream that hasn't shown a picture yet: lower first, then say so (never a spinner forever)
    private var convLoadedAt = 0L
    private var convLowered = false
    private var convWarned = false
    private var convertedForFormat = false   // converting because this device can't play the file (Original won't help)
    // converted streams: sound track / picture subtitle chosen from the server's lists (null = the server's choice / none)
    private var serverAudio: List<app.nimbus.android.data.ServerTrack> = emptyList()
    private var serverPics: List<app.nimbus.android.data.ServerTrack> = emptyList()
    private var chosenAudio: Int? = null
    private var chosenBurn: Int? = null
    /** Preferred audio language (Settings → Playback → Audio language, synced with the web): applied once per file. */
    private var audioChosen = false
    private var origLang: String? = null
    private var origAskedAt = 0L
    private var upscaler: UpscaleController? = null
    private var partySync: PartySync? = null
    private var caster: Caster? = null

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val app = application as NimbusApp
        val api = app.api
        videoPath = intent.getStringExtra(EXTRA_VIDEO) ?: ""
        titleId = intent.getStringExtra(EXTRA_TITLE_ID) ?: ""
        if (api == null || videoPath.isEmpty()) { finish(); return }

        immersive()

        // follows the phone's auto-rotate: held upright the picture moves to the top third. With auto-rotate off phones open in
        // landscape (either way round); tablets and unfolded foldables may always be held upright.
        val autoRotate = try { android.provider.Settings.System.getInt(contentResolver, android.provider.Settings.System.ACCELEROMETER_ROTATION, 0) == 1 } catch (e: Exception) { false }
        requestedOrientation = if (autoRotate || resources.configuration.smallestScreenWidthDp >= 600) android.content.pm.ActivityInfo.SCREEN_ORIENTATION_FULL_USER
            else android.content.pm.ActivityInfo.SCREEN_ORIENTATION_USER_LANDSCAPE
        engine = ExoEngine(this, api.client)
        val root = FrameLayout(this).apply { setBackgroundColor(0xFF000000.toInt()) }
        videoView = engine.createView(this)
        root.addView(videoView, FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))
        setContentView(root)
        root.addOnLayoutChangeListener { _, l, t, r, b, ol, ot, orr, ob -> if (r - l != orr - ol || b - t != ob - ot) root.post { layoutVideo(r - l, b - t) } }

        // never moves on by itself: with another episode queued the Next episode button stays up until it is pressed
        engine.onEnded = { ended = true; saveProgress(); if (queue.isEmpty()) finish() else ui.shown = true }
        engine.onError = { msg ->
            // a converted stream stops on the server after a long pause (or a server restart): ask for it again, once or twice
            if (hlsSession != null && streamRetries < 2) { streamRetries++; changeQuality(ui.qualityId, announce = false, reload = true) }
            else Toast.makeText(this, msg, Toast.LENGTH_LONG).show()
        }
        engine.onUnsupported = { convertOnServer() }

        engine.onTracksChanged = { refreshTracks() }
        upscaler = UpscaleController(this, engine, ui,
            pref = { k, d -> app.session.current.pref(k, d) }, save = { k, v -> app.session.setPref(k, v) },
            notice = { m -> runOnUiThread { Toast.makeText(this, m, Toast.LENGTH_SHORT).show() } }).also {
            val dm = resources.displayMetrics; it.setScreen(dm.widthPixels, dm.heightPixels); it.start()
        }
        (engine as? ExoEngine)?.onBeforeLoad = { upscaler?.beforeLoad() }
        engine.onPlayingChanged = { ui.playing = it; keepAwake(it) }
        // a watch party showing this title: follow its clock (PartySync.kt)
        current = java.lang.ref.WeakReference(this)
        if (Party.active && Party.view?.play?.titleId == titleId)
            partySync = PartySync(engine, lifecycleScope) { m -> runOnUiThread { Toast.makeText(this, m, Toast.LENGTH_SHORT).show() } }.also { it.start() }
        caster = Caster(this, ui, object : Caster.Hooks {
            override fun now(): Caster.Media? {
                if (videoPath.isEmpty()) return null
                val t = app.titles[titleId]
                return Caster.Media(videoPath, ui.title, ui.subtitle, t?.backdrop?.let { app.api?.abs(it) }, engine.positionMs / 1000.0)
            }
            override fun api() = app.api
            override fun launch(block: suspend () -> Unit) { lifecycleScope.launch { block() } }
            override fun started() { engine.pause() }
            override fun ended(at: Double) { seekSeconds(at); engine.play() }
            override fun note(message: String) { runOnUiThread { Toast.makeText(this@PlayerActivity, message, Toast.LENGTH_LONG).show() } }
        }).also { it.start() }
        val prefs = app.session.current
        ui.seekStep = prefs.pref("seekStep", "10").toIntOrNull() ?: 10
        ui.gestures = prefs.flag("gestures", true)
        applySubtitleStyle()
        root.addView(androidx.compose.ui.platform.ComposeView(this).apply {
            setContent {
                NimbusTheme { TvHost {
                    PlayerOverlay(ui, object : PlayerActions {
                        override fun back() { finish() }
                        override fun toggle() { caster?.takeIf { it.casting }?.let { it.toggle(); return }; if (partySync?.toggle() == true) return; if (engine.isPlaying) engine.pause() else engine.play() }
                        override fun seekBy(seconds: Int) { caster?.takeIf { it.casting }?.let { it.seekTo((it.position() ?: 0.0) + seconds); return }; if (partySync?.seek(engine.positionMs / 1000.0 + seconds) == true) return; seekSeconds((engine.positionMs / 1000.0 + seconds).coerceAtLeast(0.0)) ; tick() }
                        override fun seekTo(seconds: Double) { caster?.takeIf { it.casting }?.let { it.seekTo(seconds); return }; if (partySync?.seek(seconds) == true) return; seekSeconds(seconds); tick() }
                        override fun cast() { caster?.pick(this@PlayerActivity) }
                        override fun skip() { ui.skipAction?.invoke() }
                        override fun next() { ended = true; saveProgress(); if (!playNext()) finish() }
                        override fun pickAudio(id: String) {
                            rememberAudio(ui.audio.firstOrNull { it.id == id }?.lang)
                            if (id.startsWith("srv:")) { val i = id.removePrefix("srv:").toIntOrNull() ?: return; if (i != chosenAudio) { chosenAudio = i; restartConverted() }; return }
                            engine.selectTrack(TRACK_AUDIO, id); refreshTracks()
                        }
                        override fun pickSubtitle(id: String?) {
                            if (id != null && id.startsWith("man:")) { extraSubs.firstOrNull { "man:" + it.path == id }?.let { setSubOffset(id, it, it.offset, save = false) }; return }
                            val m = manualSub
                            if (m != null) {
                                if (id != null && m.key == "side:" + engine.sideIndex(id)) { refreshTracks(); return }    // the track being drawn already
                                manualSub = null; engine.setManualSubtitles(null, 0)
                            }
                            if (id != null && id.startsWith("pic:")) {     // picture subtitles are drawn into the converted picture: start again from here
                                val i = id.removePrefix("pic:").toIntOrNull() ?: return
                                engine.selectTrack(TRACK_TEXT, null)
                                if (i != chosenBurn) { chosenBurn = i; restartConverted() } else refreshTracks()
                                return
                            }
                            engine.selectTrack(TRACK_TEXT, id)
                            if (chosenBurn != null) { chosenBurn = null; restartConverted() } else refreshTracks()
                        }
                        override fun setSubSize(v: String) { app.session.setPref("subSize", v); ui.subSize = v; applySubtitleStyle() }
                        override fun setSubPos(v: String) { app.session.setPref("subPos", v); ui.subPos = v; applySubtitleStyle() }
                        override fun setSubLook(v: String) { app.session.setPref("subLook", v); ui.subLook = v; applySubtitleStyle() }
                        override fun nudgeSub(delta: Double) { nudgeSubtitle(delta) }
                        override fun resetSub() { val (k, f) = currentSubFile() ?: return; setSubOffset(k, f, 0.0, save = true) }
                        override fun autoSyncSub() { autoSyncSubtitle() }
                        override fun findSubs(lang: String) { findSubtitles(lang) }
                        override fun downloadSub(r: SubResult) { downloadSubtitle(r) }
                        override fun setSpeed(v: Float) { ui.speed = v; engine.setSpeed(v) }
                        override fun setFill(v: Boolean) { ui.fill = v; engine.setZoom(v) }
                        override fun setQuality(id: String) { changeQuality(id) }
                        override fun setUpscale(key: String, value: String) { upscaler?.set(key, value) }
                        override fun editMarker(what: String) { editMarkerHere(what) }
                        override fun pickVersion(path: String) {
                            if (path == videoPath) return
                            saveProgress()
                            val at = engine.positionMs
                            start(path, at)
                        }
                        override fun playEpisode(path: String) {
                            if (path == videoPath) return
                            saveProgress()
                            queue = ArrayList(app.titles[titleId]?.queueAfter(path) ?: emptyList()); start(path)
                        }
                        override fun downloadEpisode(e: Episode) {      // asks first, like everywhere else: size, room left, mobile data
                            val path = e.videoPath ?: return
                            askDownload = listOf(DownloadItem(path, "${e.episode}. ${e.title.ifBlank { "Episode ${e.episode}" }}", e.runtime?.takeIf { it > 0 }?.let { "$it min" } ?: "", "S${e.season} E${e.episode} · ${e.title}"))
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
                    PartyOverlay(partySync)
                    val t = app.titles[titleId]
                    val ask = askDownload
                    if (t != null && ask != null) DownloadConfirmSheet(t.title, t.id, true, api.abs(t.wide), ask) { askDownload = null; ui.sheet = "" }
                } }
            }
        }, FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))

        queue = intent.getStringArrayListExtra(EXTRA_QUEUE) ?: arrayListOf()
        start(videoPath)

        // four times a second: clock, Skip intro from the moment the intro starts, Next episode from the moment the credits do
        lifecycleScope.launch { while (isActive) { delay(250); tick() } }
        lifecycleScope.launch {
            while (isActive) { delay(10_000); if (engine.isPlaying) saveProgress() }
        }
        // Foldable half-open (tabletop): keep the picture on the top half so the hinge doesn't cut through it.
        lifecycleScope.launch {
            repeatOnLifecycle(Lifecycle.State.STARTED) {
                WindowInfoTracker.getOrCreate(this@PlayerActivity).windowLayoutInfo(this@PlayerActivity).collect { info ->
                    val fold = info.displayFeatures.filterIsInstance<FoldingFeature>().firstOrNull()
                    val tabletop = fold != null && fold.state == FoldingFeature.State.HALF_OPENED && fold.orientation == FoldingFeature.Orientation.HORIZONTAL
                    tabletopFold = if (tabletop) fold!!.bounds.top else 0
                    val host = videoView.parent as? View
                    layoutVideo(host?.width ?: 0, host?.height ?: 0)
                }
            }
        }
    }

    private var tabletopFold = 0

    /**
     * Where the picture goes: half-folded (tabletop) on the top half above the hinge; a phone held upright (window clearly
     * taller than wide) 16:9 centred in the top third, with the controls under it; otherwise the whole window.
     */
    private fun layoutVideo(w: Int, h: Int) {
        val lp = videoView.layoutParams as? FrameLayout.LayoutParams ?: return
        lp.gravity = Gravity.TOP
        var top = 0; var bottom = 0
        when {
            tabletopFold > 0 -> { lp.height = tabletopFold; lp.topMargin = 0 }
            w > 0 && h > w * 13 / 10 && !isInPictureInPictureModeCompat() -> {
                val vh = w * 9 / 16
                top = ((h / 3 - vh) / 2).coerceAtLeast(0); bottom = top + vh
                lp.height = vh; lp.topMargin = top
            }
            else -> { lp.height = ViewGroup.LayoutParams.MATCH_PARENT; lp.topMargin = 0 }
        }
        upscaler?.setScreen(w, if (lp.height > 0) lp.height else h)      // the pass draws at the size the picture is shown
        videoView.layoutParams = lp
        ui.tabletopTop = tabletopFold
        ui.videoTop = top; ui.videoBottom = bottom
    }

    private fun isInPictureInPictureModeCompat(): Boolean = android.os.Build.VERSION.SDK_INT >= 24 && isInPictureInPictureMode

    /**
     * The player owns the whole screen: no status bar, no navigation bar (a swipe from the edge shows them for a moment),
     * and the picture runs under the camera cut-out. Android brings the bars back after rotation, fold / unfold,
     * picture-in-picture, a notification or a dialog, so this is applied again every time the window gets focus.
     */
    private fun immersive() {
        try {
            WindowCompat.setDecorFitsSystemWindows(window, false)
            if (android.os.Build.VERSION.SDK_INT >= 28) window.attributes = window.attributes.apply {
                layoutInDisplayCutoutMode = if (android.os.Build.VERSION.SDK_INT >= 30) android.view.WindowManager.LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_ALWAYS
                    else android.view.WindowManager.LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_SHORT_EDGES
            }
            WindowInsetsControllerCompat(window, window.decorView).apply {
                systemBarsBehavior = WindowInsetsControllerCompat.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
                hide(WindowInsetsCompat.Type.systemBars())
            }
        } catch (e: Exception) { }
    }

    override fun onWindowFocusChanged(hasFocus: Boolean) { super.onWindowFocusChanged(hasFocus); if (hasFocus) immersive() }
    override fun onConfigurationChanged(newConfig: android.content.res.Configuration) { super.onConfigurationChanged(newConfig); immersive() }
    override fun onResume() { super.onResume(); immersive() }

    /** The screen stays awake while something is playing, and may sleep again when paused. */
    private fun keepAwake(on: Boolean) {
        if (on) window.addFlags(android.view.WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON) else window.clearFlags(android.view.WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
    }

    private var volumeLevel = -1f

    /** Remote / keyboard. With the controls hidden: left/right seek, OK or Play/Pause toggles, up/down show the controls.
     *  Back closes a panel first, then hides the controls, then leaves. With controls showing, the D-pad moves focus. */
    override fun dispatchKeyEvent(event: android.view.KeyEvent): Boolean {
        if (!this::engine.isInitialized) return super.dispatchKeyEvent(event)
        // what each key does is decided in one tested place (ui/tv/TvShell.kt → PlayerKeys); anything it leaves alone goes to the focused control
        val r = PlayerKeys.decide(event.keyCode, event.action == android.view.KeyEvent.ACTION_DOWN, event.repeatCount, ui.shown, ui.sheet.isNotEmpty(), engine.isPlaying, isTv(), ui.seekStep, ui.skipLabel != null)
            ?: return super.dispatchKeyEvent(event)
        when (r.action) {
            PlayerKeyAction.Toggle -> if (engine.isPlaying) engine.pause() else engine.play()
            PlayerKeyAction.ToggleShow -> { if (engine.isPlaying) engine.pause() else engine.play(); ui.shown = true }
            PlayerKeyAction.Skip -> ui.skipAction?.invoke()
            PlayerKeyAction.Play -> engine.play()
            PlayerKeyAction.Pause -> engine.pause()
            PlayerKeyAction.SeekBy -> { seekSeconds((engine.positionMs / 1000.0 + r.seconds).coerceAtLeast(0.0)); tick() }
            PlayerKeyAction.ShowControls -> ui.shown = true
            PlayerKeyAction.HideControls -> ui.shown = false
            PlayerKeyAction.CloseSheet -> ui.sheet = ""
            PlayerKeyAction.Next -> if (queue.isNotEmpty()) { ended = true; saveProgress(); if (!playNext()) finish() }
            PlayerKeyAction.Restart -> { seekSeconds(0.0); tick() }
            PlayerKeyAction.Exit -> finish()
            PlayerKeyAction.OpenSettings -> { ui.shown = true; ui.sheet = "more" }
            null -> Unit
        }
        return true
    }

    private fun tick() {
        val app = application as NimbusApp
        caster?.takeIf { it.casting }?.let { c ->
            // casting: the seek bar and play button follow the TV
            c.position()?.let { ui.position = it }
            c.duration()?.let { ui.duration = it }
            ui.playing = c.playing(); ui.buffering = false
            return
        }
        val pos = engine.positionMs / 1000.0
        ui.position = pos
        engine.videoHeight.takeIf { it > 0 }?.let { if (it != ui.playingHeight) ui.playingHeight = it }
        if (ui.converting && engine.isPlaying) ui.converting = false
        ui.buffered = engine.bufferedMs / 1000.0
        ui.duration = (engine.durationMs / 1000.0).takeIf { it > 0 } ?: knownDuration
        ui.playing = engine.isPlaying; ui.buffering = engine.isBuffering || ui.switching; ui.hasNext = queue.isNotEmpty()
        ConnHealth.mediaFlowing = engine.isPlaying && !engine.isBuffering     // video arriving fine: the server is reachable
        watchStalls()
        watchConverted()
        upscaler?.evaluate(videoPath)
        val dur = ui.duration
        // the server may still be working the markers out (or the first ask failed): ask again every 5 s while playing,
        // and once more near the end when the credits are still unknown
        val now = android.os.SystemClock.elapsedRealtime()
        if (markersPending && engine.isPlaying && now - markersAsked > 5000) loadMarkers(videoPath)
        if (credits == null && !markersLate && dur > 0 && pos / dur > 0.8) { markersLate = true; loadMarkers(videoPath) }
        // nearly at the end with another episode queued: get its subtitles, quality steps and markers ready now
        if (dur > 0 && pos / dur > 0.85 && engine.isPlaying) queue.firstOrNull()?.let { next ->
            if (next != warmedNext) { warmedNext = next; if (!app.session.current.standalone && localOf(next) == null) app.api?.warmPlay(next) }
        }
        val offer = SkipOffer.at(pos, dur, intro, recap, credits, queue.isNotEmpty())
        when (offer?.kind) {
            SkipOffer.NEXT -> { ui.skipLabel = "Next episode"; ui.skipAction = { ended = true; saveProgress(); playNext() } }
            null -> { ui.skipLabel = null; ui.skipAction = null }
            else -> {
                val to = offer?.to ?: 0.0
                if (offer?.kind == SkipOffer.INTRO && app.session.current.flag("autoSkipIntro", false) && !skippedIntro) { skippedIntro = true; seekSeconds(to) }
                else { ui.skipLabel = if (offer?.kind == SkipOffer.RECAP) "Skip recap" else "Skip intro"; ui.skipAction = { seekSeconds(to) } }
            }
        }
    }

    /** Auto playing the untouched file: two rebuffers within a minute, or one longer than 2 s, moves playback onto the ladder from here. */
    private fun watchStalls() {
        if (engine.isPlaying) wasPlaying = true
        if (!autoDirect || ui.switching) { stallStart = 0L; return }
        val now = android.os.SystemClock.elapsedRealtime()
        if (engine.isBuffering && wasPlaying && now - lastSeek > 3000) {      // loading after a seek isn't a stall
            if (stallStart == 0L) { stallStart = now; stalls.addLast(now) }
            while (stalls.isNotEmpty() && now - stalls.first() > 60_000) stalls.removeFirst()
            if (now - stallStart > 2000 || stalls.size >= 2) { stallStart = 0L; stalls.clear(); changeQuality("auto", announce = false, reload = true) }
        } else stallStart = 0L
    }

    /** New sound track or picture subtitle in a converted stream: the server starts again from the current position. */
    private fun restartConverted() {
        if (hlsSession == null) return
        changeQuality(if (ui.qualityId == "original") "auto" else ui.qualityId, announce = true, reload = true)
    }

    /** Intro, recap and credits times for this file (seconds). Keeps `markersPending` set while the server is still detecting. */
    private fun loadMarkers(path: String) {
        val api = (application as NimbusApp).api ?: return
        markersAsked = android.os.SystemClock.elapsedRealtime(); markersPending = false
        lifecycleScope.launch {
            try {
                val m = api.get("/api/markers?id=" + enc(path))
                if (videoPath != path) return@launch
                fun range(k: String): Pair<Double, Double>? { val o = m[k].obj(); val e = o?.get("end").dbl() ?: return null; val s0 = o?.get("start").dbl() ?: 0.0; return if (e > s0) s0 to e else null }
                range("intro")?.let { intro = it }; range("recap")?.let { recap = it }
                m["credits"].obj()?.get("start").dbl()?.takeIf { it > 0 }?.let { credits = it }
                markersPending = m["pending"].bool()
                ui.markerIntro = intro; ui.markerCredits = credits; ui.markerDraftStart = null; ui.markerNote = null
                android.util.Log.i("NimbusPlayer", "markers intro=$intro recap=$recap credits=$credits pending=$markersPending at=${engine.positionMs / 1000}s")
            } catch (e: ApiException) {
                if (videoPath == path) markersPending = e.code != 404 && e.code != 403       // a hiccup: try again; no such endpoint: stop asking
            } catch (e: Exception) { if (videoPath == path) markersPending = true }
        }
    }
    /** Progress-bar previews: asked for when a video starts (with the next episode, so its are ready in time);
     *  while the server is still making them, asked again every 8 s for a few minutes. */
    private fun loadPreviews(path: String) {
        val app = application as NimbusApp
        val api = app.api ?: return
        ui.previews = null
        val next = queue.firstOrNull()
        lifecycleScope.launch {
            repeat(180) {
                if (videoPath != path) return@launch
                try {
                    val o = api.get("/api/previews?v=" + enc(path) + (if (next != null) "&next=" + enc(next) else ""))
                    if (videoPath != path) return@launch
                    Previews.from(o) { api.abs(it) }?.let { ui.previews = it; return@launch }
                    if (!o["pending"].bool()) return@launch
                } catch (e: ApiException) { if (e.code == 404 || e.code == 403) return@launch }
                delay(8000)
            }
        }
    }
    private var skippedIntro = false

    private fun refreshTracks() = refreshTracksOnly()

    private fun refreshTracksOnly() {
        val converted = hlsSession != null
        // a converted stream carries one sound track: offer the file's tracks from the server's list instead
        ui.audio = if (converted && serverAudio.size > 1) serverAudio.map { TrackOption("srv:${it.index}", it.label, it.index == (chosenAudio ?: serverAudio.firstOrNull { a -> a.selected }?.index ?: 0), it.lang) }
                   else engine.tracks(TRACK_AUDIO)
        if (!audioChosen && applyPreferredAudio()) return
        val text = engine.tracks(TRACK_TEXT)
        ui.subtitles = if (converted && serverPics.isNotEmpty())
            text.map { if (chosenBurn != null) it.copy(selected = false) else it } + serverPics.map { TrackOption("pic:${it.index}", it.label + "  ·  picture", it.index == chosenBurn) }
        else text
        val m = manualSub
        if (m != null || extraSubs.isNotEmpty()) {
            // Nimbus is drawing a subtitle itself: show it as the chosen one (the player's own track is off meanwhile)
            val base = ui.subtitles.map { o -> if (m != null && m.key.startsWith("side:")) o.copy(selected = "side:" + engine.sideIndex(o.id) == m.key) else if (m != null) o.copy(selected = false) else o }
            ui.subtitles = base + extraSubs.map { f -> TrackOption("man:" + f.path, f.label + "  ·  new", m?.key == "man:" + f.path) }
        }
        // "Subtitles on by default" (Settings → Advanced): once per film, turn on the track in the phone's language (else English, else the first), or turn them off
        if (!subsChosen && ui.subtitles.isNotEmpty()) {
            subsChosen = true
            val on = (application as NimbusApp).session.current.flag("subsOn", true)
            val lp = langPrefs()
            val audioLang = currentAudioLang()
            if (lp.autoSubs && AudioLang.norm(audioLang).isNotEmpty()) {
                // web rule: audio not in your language → full subtitles in yours; audio in your language → forced ones only
                val mine = ui.subtitles.filter { !it.id.startsWith("pic:") && subLangOf(it) == lp.subLang }
                val forced = { o: TrackOption -> o.label.contains("forced", ignoreCase = true) }
                val pick = if (AudioLang.wantsSubs(lp, audioLang)) mine.firstOrNull { !forced(it) } else mine.firstOrNull(forced)
                if (pick != null) engine.selectTrack(TRACK_TEXT, pick.id)
                else if (!AudioLang.wantsSubs(lp, audioLang) || !on) engine.selectTrack(TRACK_TEXT, null)
                else if (ui.subtitles.none { it.selected }) {
                    val any = ui.subtitles.firstOrNull { !it.id.startsWith("pic:") && it.label.startsWith(java.util.Locale.getDefault().displayLanguage, ignoreCase = true) }
                    if (any != null) engine.selectTrack(TRACK_TEXT, any.id)
                }
            }
            else if (!on) engine.selectTrack(TRACK_TEXT, null)
            else if (ui.subtitles.none { it.selected }) {
                val mine = java.util.Locale.getDefault().displayLanguage
                val pick = ui.subtitles.firstOrNull { mine.isNotBlank() && it.label.startsWith(mine, ignoreCase = true) } ?: ui.subtitles.firstOrNull { it.label.startsWith("English", ignoreCase = true) } ?: ui.subtitles.first()
                if (!pick.id.startsWith("pic:")) engine.selectTrack(TRACK_TEXT, pick.id)      // picture subtitles are never switched on by themselves (they need a restart)
            }
            refreshTracksOnly()
            return
        }
        val cur = currentSubFile()
        ui.subTimed = cur != null
        ui.subOffset = manualSub?.offset ?: cur?.second?.offset ?: 0.0
        ui.subPersonal = cur?.second?.path == null || !canEditSubs()
        if (cur != null && manualSub == null) personalOffset(cur.first, cur.second)
    }

    private fun langPrefs(): AudioLang.Prefs {
        val sync = (application as NimbusApp).sync
        fun pref(k: String) = sync?.get("pref/$k")
        fun flag(k: String) = (pref(k) as? kotlinx.serialization.json.JsonPrimitive)?.content != "false"
        val order = pref("audioLangOrder").arr().mapNotNull { it.str() }.filter { it.isNotBlank() }.ifEmpty { listOf("orig") }
        val per = (pref("perShowAudio") as? kotlinx.serialization.json.JsonObject)?.mapNotNull { (k, v) -> v.str()?.let { k to it } }?.toMap() ?: emptyMap()
        val sub = AudioLang.norm(pref("subLang").str()).ifEmpty { "eng" }
        return AudioLang.Prefs(order, flag("animeOriginal"), per, flag("autoSubsForForeignAudio"), sub)
    }

    private fun showKey(): String = (application as NimbusApp).titles[titleId]?.let { AudioLang.showKey(it.isShow, it.tmdbId, it.id) } ?: ""

    /** The title's original language (details: a display name like "Japanese"), cached or fetched in the background. */
    private fun loadOriginalLanguage() {
        val app = application as NimbusApp
        val t = app.titles[titleId] ?: run { origLang = null; return }
        origLang = t.originalLanguage
        val api = app.api ?: return
        origLang = origLang ?: api.cachedDetails(t.type, t.tmdbId)?.get("originalLanguage").str()
        val id = t.tmdbId ?: return
        if (origLang != null) return
        lifecycleScope.launch { kotlinx.coroutines.delay(3100); if (!audioChosen) refreshTracks() }     // details slow or failing: choose without them
        lifecycleScope.launch {
            try {
                val l = api.details(t.type, id)["originalLanguage"].str()
                if (app.titles[titleId]?.tmdbId == id) { origLang = l; if (!audioChosen) refreshTracks() }
            } catch (_: Exception) {}
        }
    }

    /** Switches to the preferred audio language once per file. True when a converted stream is restarting for it. */
    private fun applyPreferredAudio(): Boolean {
        val opts = ui.audio
        if (opts.isEmpty()) return false
        val app = application as NimbusApp
        val t = app.titles[titleId]
        val prefs = langPrefs()
        val langs = AudioLang.wanted(prefs, origLang, t?.genres ?: emptyList(), showKey())
        // without the original language yet, wait a moment for the details (unless nothing in the order needs it)
        val needsOrig = origLang == null && t?.tmdbId != null && ("orig" in prefs.order || prefs.animeOriginal)
        if (needsOrig && android.os.SystemClock.elapsedRealtime() - origAskedAt < 3000) return false   // refreshTracks runs again when the details arrive
        audioChosen = true
        val best = AudioLang.pick(opts.map { AudioLang.Track(it.id, it.lang, it.label) }, langs) ?: return false
        if (opts.firstOrNull { it.selected }?.id == best) return false
        if (best.startsWith("srv:")) {
            val i = best.removePrefix("srv:").toIntOrNull() ?: return false
            if (i == chosenAudio || engine.positionMs > 60_000) return false      // don't restart a stream that's well under way
            chosenAudio = i; restartConverted(); return true
        }
        engine.selectTrack(TRACK_AUDIO, best)
        ui.audio = engine.tracks(TRACK_AUDIO)
        return false
    }

    private fun currentAudioLang(): String? = ui.audio.firstOrNull { it.selected }?.lang ?: ui.audio.singleOrNull()?.lang

    private fun subLangOf(o: TrackOption): String = AudioLang.norm(o.lang).ifEmpty { AudioLang.norm(o.label.substringBefore(" ·").substringBefore(" (").trim()) }

    /** Series memory: the language picked here is used for this show's next episodes too (web: perShowAudio). */
    private fun rememberAudio(lang: String?) {
        val app = application as NimbusApp
        val m = AudioLang.remember(langPrefs().perShow, showKey(), lang) ?: return
        app.sync?.set("pref/perShowAudio", kotlinx.serialization.json.JsonObject(m.mapValues { kotlinx.serialization.json.JsonPrimitive(it.value) }))
        app.syncNow()
    }

    /** The web's "Intro & credits" corrections: saved on the server, so everyone's Skip intro / Next episode moves too. */
    private fun editMarkerHere(what: String) {
        val app = application as NimbusApp
        val api = app.api ?: return
        val path = videoPath
        val now = Math.round(engine.positionMs / 100.0) / 10.0
        val body: kotlinx.serialization.json.JsonObject = when (what) {
            "istart" -> {
                val end = intro?.second
                if (end != null && end > now) kotlinx.serialization.json.buildJsonObject { put("intro", kotlinx.serialization.json.buildJsonObject { put("start", now); put("end", end) }) }
                else { ui.markerDraftStart = now; ui.markerNote = "Intro start set — play to its end and press “Intro ends here”"; return }
            }
            "iend" -> {
                val st = ui.markerDraftStart ?: intro?.first ?: 0.0
                if (now <= st) { ui.markerNote = "The end has to come after the start"; return }
                kotlinx.serialization.json.buildJsonObject { put("intro", kotlinx.serialization.json.buildJsonObject { put("start", st); put("end", now) }) }
            }
            "cstart" -> kotlinx.serialization.json.buildJsonObject { put("credits", kotlinx.serialization.json.buildJsonObject { put("start", now) }) }
            "iclear" -> kotlinx.serialization.json.buildJsonObject { put("intro", kotlinx.serialization.json.JsonNull) }
            "cclear" -> kotlinx.serialization.json.buildJsonObject { put("credits", kotlinx.serialization.json.JsonNull) }
            else -> return
        }
        lifecycleScope.launch {
            try {
                api.post("/api/markers", kotlinx.serialization.json.JsonObject(body + ("id" to kotlinx.serialization.json.JsonPrimitive(path))))
                if (videoPath != path) return@launch
                when (what) {
                    "istart", "iend" -> { val o = body["intro"].obj(); intro = (o?.get("start").dbl() ?: 0.0) to (o?.get("end").dbl() ?: now) }
                    "cstart" -> credits = now
                    "iclear" -> intro = null
                    "cclear" -> credits = null
                }
                skippedIntro = false
                ui.markerIntro = intro; ui.markerCredits = credits; ui.markerDraftStart = null; ui.markerNote = "Saved ✓"
            } catch (e: Exception) { ui.markerNote = e.message ?: "Couldn't save" }
        }
    }

    private fun canEditSubs(): Boolean = (application as NimbusApp).session.current.role.let { it == null || it == "owner" || it == "admin" || it == "coowner" }

    /** The subtitle file showing now, if it's one whose timing can be changed (a file next to the video): (key, file). */
    private fun currentSubFile(): Pair<String, SubFile>? {
        manualSub?.let { return it.key to it.file }
        val sel = engine.tracks(TRACK_TEXT).firstOrNull { it.selected } ?: return null
        val i = engine.sideIndex(sel.id) ?: return null
        val f = subFiles.getOrNull(i) ?: return null
        return "side:$i" to f
    }

    /** A timing fix this person made that the server keeps only for them (members): applied each time the track shows. */
    private var personalPending: String? = null
    private fun personalOffset(key: String, f: SubFile) {
        if (canEditSubs() || f.path == null || personalPending == videoPath + key) return
        personalPending = videoPath + key
        val mine = (application as NimbusApp).session.current.pref("subOff:" + f.path, "").toDoubleOrNull() ?: return
        if (kotlin.math.abs(mine - f.offset) < 0.02) return
        setSubOffset(key, f, mine, save = false)
    }

    private fun nudgeSubtitle(delta: Double) {
        val (key, f) = currentSubFile() ?: return
        val base = manualSub?.offset ?: f.offset
        setSubOffset(key, f, Math.round((base + delta).coerceIn(-600.0, 600.0) * 100) / 100.0, save = true)
    }

    /**
     * Shows [f] moved by [offset] seconds, live: Nimbus draws its cues itself (fetched once from the server) and turns the
     * player's own copy off. With [save] the fix is kept: on the server for everyone when this person may edit the library,
     * else on this device just for them (the server doesn't keep a member's nudge).
     */
    private fun setSubOffset(key: String, f: SubFile, offset: Double, save: Boolean, reload: Boolean = false) {
        val app = application as NimbusApp
        val api = app.api ?: return
        val path = videoPath
        lifecycleScope.launch {
            val have = manualSub?.takeIf { it.key == key && !reload }?.cues
            val cues = have ?: api.fetchText(f.rawUrl)?.let { Vtt.parse(it) }
            if (videoPath != path) return@launch
            if (cues == null) { Toast.makeText(this@PlayerActivity, "Couldn't load that subtitle file", Toast.LENGTH_SHORT).show(); return@launch }
            engine.selectTrack(TRACK_TEXT, null)
            manualSub = ManualSub(key, f, cues, offset)
            engine.setManualSubtitles(cues, Math.round(offset * 1000))
            ui.subOffset = offset
            refreshTracksOnly()
            if (save && f.path != null) {
                saveOffsetJob?.cancel()
                saveOffsetJob = lifecycleScope.launch {
                    delay(600)          // one save for a run of taps
                    if (canEditSubs()) {
                        val kept = try { api.saveSubOffset(f.path, offset) } catch (e: Exception) { null }
                        if (kept == false) app.session.setPref("subOff:" + f.path, offset.toString())
                        else if (kept == null) Toast.makeText(this@PlayerActivity, "Couldn't save the timing on the server", Toast.LENGTH_SHORT).show()
                    } else app.session.setPref("subOff:" + f.path, offset.toString())
                }
            }
        }
    }

    /** Auto-sync: the server listens to the speech and lines the subtitle up (saved there like a manual fix). */
    private fun autoSyncSubtitle() {
        val app = application as NimbusApp
        val api = app.api ?: return
        val (key, f) = currentSubFile() ?: return
        val sp = f.path ?: run { ui.subNote = "Auto-sync works for subtitles on the server"; return }
        if (ui.subSyncing) return
        ui.subSyncing = true; ui.subNote = "Listening to the audio… usually a few seconds"
        val path = videoPath
        lifecycleScope.launch {
            try {
                val j = api.autoSyncSub(path, sp)
                if (videoPath != path) return@launch
                val off = j["offset"].dbl() ?: 0.0
                if (j["ok"].bool() && j["applied"].let { it == null || it.bool() } && j.s("method") != "none") {
                    val entry = j["subtitles"].arr().mapNotNull { it.obj() }.firstOrNull { it.s("path") == sp }
                    val raw = entry?.s("url")?.let { api.abs(it) } ?: f.rawUrl
                    val f2 = f.copy(rawUrl = raw, offset = off)
                    replaceSubFile(key, f2)
                    setSubOffset(key, f2, off, save = false, reload = raw != f.rawUrl)
                    ui.subNote = "✓ Synced (" + fmtOffset(off) + (if (j.s("method") == "fps") ", speed fixed" else "") + ")" +
                        (if ((j["confidence"].dbl() ?: 1.0) < 0.5) " · low confidence, fine-tune if it's still off" else "")
                } else ui.subNote = "Couldn't sync" + (j.s("error")?.let { " — $it" } ?: "") + ". Adjust it by hand."
            } catch (e: ApiException) {
                ui.subNote = "Couldn't sync — ${e.message}"
            } catch (e: Exception) {
                ui.subNote = "Couldn't sync. Adjust it by hand."
            } finally { ui.subSyncing = false }
        }
    }

    private fun replaceSubFile(key: String, f: SubFile) {
        if (key.startsWith("side:")) { val i = key.removePrefix("side:").toIntOrNull() ?: return; subFiles = subFiles.mapIndexed { j, x -> if (j == i) f else x } }
        else extraSubs = extraSubs.map { if ("man:" + it.path == key) f else it }
    }

    private fun findSubtitles(lang: String) {
        val api = (application as NimbusApp).api ?: return
        val path = videoPath
        ui.subFindLang = lang; ui.subFindBusy = true; ui.subFindNote = null; ui.subFind = emptyList()
        lifecycleScope.launch {
            try {
                val list = api.searchSubs(path, lang)
                if (videoPath != path) return@launch
                ui.subFind = list
                if (list.isEmpty()) ui.subFindNote = "Nothing found in that language."
            } catch (e: ApiException) {
                if (e.code == 403) { ui.canFindSubs = false; ui.subFindNote = "Only the owner or an admin can find subtitles online." }
                else ui.subFindNote = e.message
            } catch (e: Exception) { ui.subFindNote = "Couldn't search. Try again." }
            finally { ui.subFindBusy = false }
        }
    }

    /** Saves a found subtitle next to the video and shows it straight away (no restart): Nimbus draws it until the next start. */
    private fun downloadSubtitle(r: SubResult) {
        val app = application as NimbusApp
        val api = app.api ?: return
        val path = videoPath
        ui.subFindBusy = true; ui.subFindNote = "Downloading…"
        lifecycleScope.launch {
            try {
                val j = api.downloadSub(path, r)
                if (videoPath != path) return@launch
                val saved = j.s("saved") ?: throw ApiException(500, "The server didn't save it")
                val entry = j["subtitles"].arr().mapNotNull { it.obj() }.firstOrNull { it.s("path") == saved } ?: throw ApiException(500, "The server didn't list the new file")
                val url = entry.s("url")?.let { api.abs(it) } ?: throw ApiException(500, "The server didn't list the new file")
                val f = SubFile(url, url, entry.s("label") ?: r.language, entry.s("lang") ?: r.lang, saved, entry["offset"].dbl() ?: 0.0)
                extraSubs = extraSubs.filter { it.path != saved } + f
                ui.subFindNote = null; ui.sheet = "subs"
                setSubOffset("man:$saved", f, f.offset, save = false)
                Toast.makeText(this@PlayerActivity, "Subtitles added", Toast.LENGTH_SHORT).show()
                watchSync("man:$saved", saved)
            } catch (e: ApiException) { ui.subFindNote = e.message ?: "Couldn't download that one" }
            catch (e: Exception) { ui.subFindNote = "Couldn't download that one. Try another." }
            finally { ui.subFindBusy = false }
        }
    }

    /** The server may line a fresh download up with the speech in the background: pick the result up when it's done. */
    private fun watchSync(key: String, sp: String) {
        val api = (application as NimbusApp).api ?: return
        val path = videoPath
        lifecycleScope.launch {
            var seen = false
            for (i in 0 until 60) {
                delay(if (i == 0) 800 else 2000)
                if (videoPath != path) return@launch
                val st = try { api.subSyncStatus(sp) } catch (e: Exception) { return@launch }
                val state = st.s("state") ?: "idle"
                if (state == "running") { seen = true; ui.subNote = "Lining the new subtitles up with the speech…"; continue }
                if (!seen && i < 2) continue
                if (state == "done" || seen) {
                    val fresh = try { api.subtitleFilesInfo(path, cacheDir) } catch (e: Exception) { emptyList() }
                    val e = fresh.firstOrNull { it.path == sp } ?: return@launch
                    val cur = extraSubs.firstOrNull { it.path == sp } ?: return@launch
                    val f2 = cur.copy(rawUrl = e.rawUrl, offset = e.offset)
                    replaceSubFile(key, f2)
                    if (manualSub?.key == key) setSubOffset(key, f2, e.offset, save = false, reload = e.rawUrl != cur.rawUrl)
                    ui.subNote = if (state == "done") "✓ New subtitles synced (" + fmtOffset(e.offset) + ")" else null
                }
                return@launch
            }
        }
    }

    private fun fmtOffset(v: Double): String = (if (v > 0) "+" else if (v < 0) "−" else "") + "%.2f s".format(kotlin.math.abs(v))

    /** Subtitle size that suits the screen (phone, unfolded, tablet, TV) times the user's Size; position from the user's Position. */
    private fun applySubtitleStyle() {
        val app = application as NimbusApp
        val s = app.session.current
        ui.subSize = s.pref("subSize", "m"); ui.subPos = s.pref("subPos", "normal"); ui.subLook = s.pref("subLook", "original")
        val widthDp = resources.configuration.screenWidthDp
        val tv = isTv()
        val screen = when { tv -> 0.92f; widthDp >= 1000 -> 0.95f; widthDp >= 600 -> 1.0f; else -> 1.12f }     // small screens need relatively bigger text
        val user = when (ui.subSize) { "s" -> 0.8f; "l" -> 1.25f; "xl" -> 1.55f; else -> 1f }
        val bottom = when (ui.subPos) { "low" -> 0.03f; "high" -> 0.16f; else -> 0.07f }
        engine.setSubtitleStyle(screen * user, bottom, s.flag("subBox", false))
        engine.setSubtitleLook(ui.subLook != "nimbus")
    }

    /** Height to pin inside the Auto ladder for a quality id: null = adaptive, 0 = highest step. */
    private fun stepFor(id: String): Int? = when (id) {
        "auto" -> null
        "highest" -> 0
        else -> ladder.firstOrNull { it.id == id }?.height?.takeIf { it > 0 } ?: when (id) { "2160p" -> 2160; "1080p" -> 1080; "720p" -> 720; "480p" -> 480; "saver" -> 1; else -> null }      // saver not in the ladder: the lowest step
    }

    /**
     * Changes quality without stopping: every converted choice (Auto, Highest, 1080p…) plays from the server's one Auto
     * master playlist, so picking another step only changes which track ExoPlayer fetches next (no reload, no spinner).
     * Only Original (the untouched file) and the first move onto the ladder load a new stream, from where we are.
     */
    private fun changeQuality(id: String, announce: Boolean = true, reload: Boolean = false) {
        val app = application as NimbusApp
        val api = app.api ?: return
        if (id != "original" && adaptiveLoaded && !reload) { ui.qualityId = id; pinStep(if (id == "auto") autoStep.takeIf { it > 0 } ?: startStep() else stepFor(id)); return }
        if (id == "auto" && autoDirect && !reload) return       // already Auto (the untouched file, ladder if it stalls)
        autoDirect = false
        val path = videoPath
        val at = engine.positionMs / 1000.0
        val before = ui.qualityId
        ui.qualityId = id; ui.switching = true
        loadJob?.cancel()
        loadJob = lifecycleScope.launch {
            try {
                // a server without the Auto ladder (older Nimbus) converts one fixed quality: ask for that quality itself
                val ask = if (id == "original") "original" else if (serverLadder == false) oldServerQuality(id) else "auto"
                val r = api.streamStart(path, ask, at, clientId(),
                    direct = if (id == "original") null else false, audio = chosenAudio, burn = chosenBurn)
                if (videoPath != path) return@launch
                if (r.direct) {
                    hlsSession = r.session; adaptiveLoaded = false
                    engine.load(api.mediaUrl(path, app.session.current.token), (at * 1000).toLong(), sideSubs)
                } else if (!hasLadder(r) && id != "auto" && ask == "auto") {
                    val fixed = api.streamStart(path, oldServerQuality(id), at, clientId(), audio = chosenAudio, burn = chosenBurn)
                    if (videoPath != path) return@launch
                    playConverted(fixed, id, (at * 1000).toLong())
                } else playConverted(r, id, (at * 1000).toLong())
                if (announce) streamRetries = 0
            } catch (e: Exception) {
                if (videoPath == path) { ui.qualityId = before; if (announce) Toast.makeText(this@PlayerActivity, e.message ?: "Couldn't change the quality", Toast.LENGTH_LONG).show() }
            } finally { ui.switching = false }
        }
    }

    private var serverLadder: Boolean? = null      // null = not known yet; false = an older server that converts one fixed quality

    private fun hasLadder(r: app.nimbus.android.data.StreamStart): Boolean =
        (r.adaptive && r.renditions.size > 1).also { if (!r.direct) serverLadder = it }

    /** Quality ids an older server (no ladder, no "highest") understands. */
    private fun oldServerQuality(id: String): String = when (id) { "highest" -> "2160p"; "datasaver" -> "saver"; else -> id }

    /** Starts playing a converted stream: the ladder pinned to one step (Nimbus moves it), or an older server's one quality. */
    private fun playConverted(r: app.nimbus.android.data.StreamStart, id: String, atMs: Long) {
        hlsSession = r.session
        adaptiveLoaded = hasLadder(r)
        ladder = if (adaptiveLoaded) r.renditions else emptyList()
        serverAudio = r.audioTracks; serverPics = r.pictureSubs
        r.duration?.takeIf { it > 0 }?.let { knownDuration = it }
        ui.qualityId = id
        engine.load(r.url, atMs, sideSubs)
        ui.converting = true
        convLoadedAt = android.os.SystemClock.elapsedRealtime(); convLowered = false; convWarned = false; convStall = 0L; aheadSince = 0L
        if (adaptiveLoaded) {
            autoStep = startStep()
            pinStep(if (id == "auto") autoStep else stepFor(id))
        }
    }

    /** Biggest step worth sending to this screen: no 4K on a phone. */
    private fun screenCap(): Int {
        val dm = resources.displayMetrics
        val long = maxOf(dm.widthPixels, dm.heightPixels)
        return when { isTv() -> 2160; long >= 2800 -> 1440; else -> 1080 }
    }
    private fun heights(): List<Int> = ladder.map { it.height }.filter { it > 0 }.distinct().sorted()
    /** Where Auto starts: 720p (or the nearest step at or below it), so the first picture comes quickly. */
    private fun startStep(): Int { val h = heights(); return h.lastOrNull { it <= 720 } ?: h.firstOrNull() ?: 0 }
    private fun pinStep(h: Int?) { engine.setVideoStep(h); stepChangedAt = android.os.SystemClock.elapsedRealtime(); aheadSince = 0L }

    /**
     * Auto on the ladder: one step down after a stall longer than 1.5 s (no going back up for a minute), one step up after
     * 20 s with more than 30 s loaded ahead, never above the screen or the source. Also makes sure a converted stream that
     * shows nothing doesn't spin forever: a lower step after 15 s, then a message (and the original file when that can help).
     */
    private fun watchConverted() {
        if (hlsSession == null) { ui.converting = false; return }
        if (ui.switching) return
        val now = android.os.SystemClock.elapsedRealtime()
        val started = engine.isPlaying || engine.positionMs > 0 && engine.videoHeight > 0 && !engine.isBuffering
        if (convLoadedAt > 0 && !started && engine.isBuffering) {
            val waited = now - convLoadedAt
            if (waited > 15_000 && !convLowered && adaptiveLoaded && heights().size > 1) {
                convLowered = true; autoStep = heights().first(); pinStep(autoStep)
                Toast.makeText(this, "Converting is slow: trying a lower quality", Toast.LENGTH_SHORT).show()
            } else if (waited > 35_000 && !convWarned) {
                convWarned = true
                if (!convertedForFormat && localOf(videoPath) == null) {
                    Toast.makeText(this, "The server couldn't convert this in time: playing the original file", Toast.LENGTH_LONG).show()
                    changeQuality("original", announce = false)
                } else Toast.makeText(this, "The server is still converting. Is it busy, or asleep?", Toast.LENGTH_LONG).show()
            }
            return
        }
        if (started) { convLoadedAt = 0L; ui.converting = false }
        if (!adaptiveLoaded || ui.qualityId != "auto") return
        val h = heights(); if (h.size < 2) return
        val i = h.indexOfFirst { it >= autoStep }.let { if (it < 0) h.size - 1 else it }
        if (engine.isBuffering && wasPlaying && now - lastSeek > 3000 && now - stepChangedAt > 4000) {
            if (convStall == 0L) convStall = now
            if (now - convStall > 1500 && i > 0) { convStall = 0L; autoStep = h[i - 1]; noUpUntil = now + 60_000; pinStep(autoStep) }
            return
        }
        convStall = 0L
        val ahead = engine.bufferedMs - engine.positionMs
        val cap = minOf(screenCap(), ui.sourceHeight.takeIf { it > 0 } ?: Int.MAX_VALUE)
        if (engine.isPlaying && ahead > 30_000 && now > noUpUntil && i < h.size - 1 && h[i + 1] <= maxOf(cap, h.first())) {
            if (aheadSince == 0L) aheadSince = now
            if (now - aheadSince > 20_000) { autoStep = h[i + 1]; pinStep(autoStep) }
        } else aheadSince = 0L
    }
    private fun app() = application as NimbusApp

    /** Settings → Streaming quality. Older installs kept "Quality away from home" under `quality`; a fixed pick there carries over. */
    private fun streamingDefault(app: NimbusApp): String {
        val s = app.session.current
        val old = s.pref("quality", "original")
        return s.pref("streamQuality", if (old != "original") old else "auto")
    }

    private fun clientId(): String = (application as NimbusApp).session.current.deviceId.filter { it.isLetterOrDigit() || it == '-' }.ifEmpty { "android" }

    /** Loads a film or episode: the downloaded copy if this device has one, else the stream. Resumes where the profile left off. */
    private fun start(path: String, resumeMs: Long? = null) {
        val app = application as NimbusApp
        val api = app.api ?: return
        videoPath = path; ended = false; intro = null; recap = null; credits = null; markersPending = false; markersLate = false; hlsSession = null; adaptiveLoaded = false; ladder = emptyList(); knownDuration = 0.0; skippedIntro = false; streamRetries = 0
        autoDirect = false; wasPlaying = false; stalls.clear(); stallStart = 0L; convertedForFormat = false; convLoadedAt = 0L; autoStep = 0; serverAudio = emptyList(); serverPics = emptyList(); chosenAudio = null; chosenBurn = null
        audioChosen = false; origAskedAt = android.os.SystemClock.elapsedRealtime(); loadOriginalLanguage()
        loadJob?.cancel()
        ui.markerIntro = null; ui.markerCredits = null; ui.markerDraftStart = null; ui.markerNote = null
        if (!app.session.current.standalone) lifecycleScope.launch { ui.canEditMarkers = try { app.api?.libPerms()?.editLibrary ?: false } catch (_: Exception) { false } }
        loadPreviews(path)
        loadMarkers(path)       // asked for straight away, alongside the stream itself, so Skip intro is ready at second 0
        ui.qualityId = "original"; ui.qualities = emptyList(); ui.sourceHeight = 0; ui.playingHeight = 0; ui.local = localOf(path) != null
        app.titles[titleId]?.let { t -> ui.versions = if (t.isShow) emptyList() else t.versions; ui.isShow = t.isShow
            ui.animated = t.genres.any { g -> g.equals("Animation", true) || g.equals("Anime", true) } }
        ui.currentPath = path; ui.episodes = app.titles[titleId]?.episodes?.filter { it.videoPath != null } ?: emptyList()
        ui.art = { api.abs(it) }; ui.downloaded = { p -> p != null && localOf(p) != null }
        app.titles[titleId]?.let { t -> ui.title = t.title; ui.subtitle = t.episodes.firstOrNull { it.videoPath == path }?.let { e -> "S${e.season} E${e.episode}  ${e.title}" } ?: "" }
        val saved = app.sync?.get("progress/$path").obj()
        val t = saved?.get("t").dbl() ?: 0.0
        val d = saved?.get("d").dbl() ?: 0.0
        val startMs = resumeMs ?: if (t > 30 && (d <= 0 || t < d * 0.95)) (t * 1000).toLong() else 0L
        val localDl = localDownload(path)
        val local = localDl?.let { java.io.File(it.file) }
        // Settings → Streaming quality: Auto (default: no buffering), Highest available, a fixed step, or the Original file
        val wanted = streamingDefault(app)
        sideSubs = emptyList(); subsChosen = false; ui.switching = false
        subFiles = emptyList(); extraSubs = emptyList(); manualSub = null; saveOffsetJob?.cancel(); engine.setManualSubtitles(null, 0)
        ui.subSyncing = false; ui.subNote = null; ui.subFind = emptyList(); ui.subFindNote = null
        ui.canFindSubs = !app.session.current.standalone && app.session.current.role.let { it == null || it == "owner" || it == "admin" || it == "coowner" }
        val onPhone = if (app.session.current.standalone) app.local.uris[path] else null      // "Nimbus on this phone": play the file where it is
        if (onPhone != null) { ui.local = true; engine.load(onPhone.toString(), startMs) }
        else if (local != null) {
            sideSubs = app.downloads.localSubs(localDl.videoPath).map { (f, label, lang) -> SideSub(android.net.Uri.fromFile(f).toString(), label, lang) }
            subFiles = sideSubs.map { SubFile(it.url, it.url, it.label, it.lang, null, 0.0) }
            ui.canFindSubs = false
            engine.load(android.net.Uri.fromFile(local).toString(), startMs, sideSubs)
        } else {
            ui.switching = true
            if (wanted != "original") ui.qualityId = wanted
            loadJob = lifecycleScope.launch { try {
                // subtitle files next to the video have to be known before loading; don't hold playback up for a slow answer.
                // (subtitleFilesTimed: each file's saved timing fix is already applied)
                // Asked for at the same time as the stream (they used to go one after the other, adding up to 1.5 s to Play).
                val subsQ = async { kotlinx.coroutines.withTimeoutOrNull(1500) { try { api.subtitleFilesInfo(path, cacheDir) } catch (e: Exception) { emptyList() } } }
                // Auto says "this phone can play the file": at home the server may send it untouched, and we move to the ladder on stalls
                val rQ = async { if (wanted == "original") null else try { api.streamStart(path, "auto", startMs / 1000.0, clientId(), direct = wanted == "auto") } catch (e: Exception) { null } }
                subFiles = subsQ.await() ?: emptyList()
                sideSubs = subFiles.map { SideSub(it.url, it.label, it.lang) }
                val r = rQ.await()
                if (videoPath != path) return@launch
                ui.switching = false
                if (r == null || r.direct) {
                    autoDirect = r != null && r.auto && wanted == "auto"
                    ui.qualityId = if (autoDirect) "auto" else "original"
                    engine.load(api.mediaUrl(path, app.session.current.token), startMs, sideSubs)
                }
                else if (!hasLadder(r) && wanted != "auto" && wanted != r.quality) {
                    // an older server (no Auto ladder): it converts one fixed quality, so ask for the one Settings picked
                    val fixed = try { api.streamStart(path, oldServerQuality(wanted), startMs / 1000.0, clientId()) } catch (e: Exception) { r }
                    if (videoPath != path) return@launch
                    playConverted(fixed, wanted, startMs)
                }
                else playConverted(r, wanted, startMs)
            } finally { if (videoPath == path) ui.switching = false } }
        }
        if (local == null && onPhone == null) lifecycleScope.launch {
            val (height, opts) = try { api.qualityInfo(path) } catch (e: Exception) { 0 to emptyList() }
            if (videoPath == path) { ui.sourceHeight = height; ui.qualities = opts.filter { it.id != "auto" } }
        }
    }

    /** Phones often can't decode TrueHD/DTS audio (or some video): ask the server to convert on the fly, from where we were. */
    private fun convertOnServer(): Boolean {
        val app = application as NimbusApp
        if (hlsSession != null || localOf(videoPath) != null || app.session.current.standalone) return false      // already converted, or an offline file
        // the server's Auto ladder: steps this device can decode, switching by itself to avoid buffering
        convertedForFormat = true
        changeQuality("auto", announce = false, reload = autoDirect)      // Auto that was playing the file untouched: onto the ladder now
        return true
    }

    private var warmedNext: String? = null
    private fun seekSeconds(to: Double) { lastSeek = android.os.SystemClock.elapsedRealtime(); engine.seekTo((to * 1000).toLong()) }
    private var lastSeek = 0L

    private fun playNext(): Boolean {
        val next = queue.removeFirstOrNull() ?: return false
        (application as NimbusApp).syncNow()
        start(next)
        return true
    }

    // Writes this file's progress to sync under progress/<path>. Under 5 s is ignored so a stray open leaves no entry.
    // "w" (seconds really watched) comes from ContinueRules, so Continue Watching matches the web.
    private fun saveProgress() {
        val app = application as NimbusApp
        val pos = engine.positionMs / 1000.0
        val dur = (engine.durationMs / 1000.0).takeIf { it > 0 } ?: knownDuration
        if (pos < 5 && !ended) return
        // Continue Watching needs over half really played (ContinueRules, same as the web): "w" = watched seconds
        val prev = app.sync?.get("progress/$videoPath") as? kotlinx.serialization.json.JsonObject
        val now = System.currentTimeMillis()
        val w = ContinueRules.watched(prev, if (ended && dur > 0) dur else pos, dur, now)
        val finished = ended && ContinueRules.mayFinish(prev, w, dur)
        app.sync?.set("progress/$videoPath", buildJsonObject {
            put("t", if (finished && dur > 0) dur else pos); put("d", dur); put("at", now); put("w", w)
            if (titleId.isNotEmpty()) put("title", titleId)
            if (finished) put("done", true)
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
        ConnHealth.mediaFlowing = false
        upscaler?.stop()
        hlsSession?.let { sid -> (application as NimbusApp).let { app -> app.scope.launch(kotlinx.coroutines.Dispatchers.IO) { app.api?.streamStop(sid) } } }
        partySync?.stop()
        caster?.stop()
        if (this::engine.isInitialized) engine.release()
        super.onDestroy()
    }

    companion object {
        const val EXTRA_VIDEO = "video"
        const val EXTRA_TITLE_ID = "titleId"
        const val EXTRA_QUEUE = "queue"
        /** the player on screen, so a watch party moving to another title can close it */
        var current: java.lang.ref.WeakReference<PlayerActivity>? = null
        /** `queue`: the episodes that follow, so "Next episode" and auto-play work. */
        fun intent(ctx: Context, videoPath: String, titleId: String, queue: List<String> = emptyList()): Intent =
            Intent(ctx, PlayerActivity::class.java).putExtra(EXTRA_VIDEO, videoPath).putExtra(EXTRA_TITLE_ID, titleId).putStringArrayListExtra(EXTRA_QUEUE, ArrayList(queue))
    }
}
