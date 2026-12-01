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
    private lateinit var skip: Button
    private var queue = arrayListOf<String>()
    private var intro: Pair<Double, Double>? = null
    private var credits: Double? = null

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

        engine = ExoEngine(this, api.client)
        val root = FrameLayout(this).apply { setBackgroundColor(0xFF000000.toInt()) }
        videoView = engine.createView(this)
        root.addView(videoView, FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))
        setContentView(root)

        engine.onEnded = { ended = true; saveProgress(); if (!playNext()) finish() }
        engine.onError = { msg -> Toast.makeText(this, msg, Toast.LENGTH_LONG).show() }

        // "Skip intro" / "Next episode" pill, bottom right above the seek bar
        skip = Button(this).apply {
            visibility = View.GONE; isAllCaps = false; textSize = 15f
            setTextColor(0xFF0F1218.toInt()); setBackgroundColor(0xFFFFFFFF.toInt()); setPadding(48, 20, 48, 20)
        }
        root.addView(skip, FrameLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT, Gravity.BOTTOM or Gravity.END).apply { setMargins(0, 0, 64, 220) })

        queue = intent.getStringArrayListExtra(EXTRA_QUEUE) ?: arrayListOf()
        start(videoPath)

        // once a second: show Skip intro while inside the intro, Next episode once the credits start
        lifecycleScope.launch {
            while (isActive) {
                delay(1000)
                val pos = engine.positionMs / 1000.0
                val i = intro; val c = credits
                when {
                    i != null && pos >= i.first && pos < i.second - 1 -> showSkip("Skip intro") { engine.seekTo((i.second * 1000).toLong()) }
                    c != null && pos >= c && queue.isNotEmpty() -> showSkip("Next episode") { ended = true; saveProgress(); playNext() }
                    else -> skip.visibility = View.GONE
                }
            }
        }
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
                }
            }
        }
    }

    private fun showSkip(label: String, action: () -> Unit) {
        skip.text = label; skip.visibility = View.VISIBLE
        skip.setOnClickListener { skip.visibility = View.GONE; action() }
    }

    /** Loads a film or episode: the downloaded copy if this device has one, else the stream. Resumes where the profile left off. */
    private fun start(path: String) {
        val app = application as NimbusApp
        val api = app.api ?: return
        videoPath = path; ended = false; intro = null; credits = null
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

    private fun playNext(): Boolean {
        val next = queue.removeFirstOrNull() ?: return false
        (application as NimbusApp).syncNow()
        start(next)
        return true
    }

    private fun saveProgress() {
        val app = application as NimbusApp
        val pos = engine.positionMs / 1000.0
        val dur = engine.durationMs / 1000.0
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
