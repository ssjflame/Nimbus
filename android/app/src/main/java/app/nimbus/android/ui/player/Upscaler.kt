// Optional live upscaling pass on the video (OpenGL via Media3 effects) and the controller that turns it on or off.

package app.nimbus.android.ui.player

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.opengl.GLES20
import android.os.BatteryManager
import android.os.Build
import android.os.PowerManager
import android.os.SystemClock
import androidx.annotation.OptIn
import androidx.core.content.ContextCompat
import androidx.media3.common.VideoFrameProcessingException
import androidx.media3.common.util.GlProgram
import androidx.media3.common.util.GlUtil
import androidx.media3.common.util.Size
import androidx.media3.common.util.UnstableApi
import androidx.media3.effect.BaseGlShaderProgram
import androidx.media3.effect.GlEffect
import androidx.media3.effect.GlShaderProgram
import kotlin.math.max
import kotlin.math.min
import kotlin.math.roundToInt

/**
 * Live upscaling on the phone / TV GPU (schema in API_NOTES.md "Upscaling settings schema").
 *
 * One GL pass between the decoder and the screen: the frame is drawn at the size it will be shown (bilinear), then a
 * contrast-adaptive sharpen (AMD CAS) restores edges, measured on the source pixel grid so it doesn't just sharpen the
 * blur of the stretch. "Animation" only touches real edges and leaves flat colour flat (no grain). It's a light pass
 * meant to run on battery; it is not a neural upscaler.
 *
 * Everything the menu changes (preset, on/off) is read by the shader every frame, so switching never reloads the video.
 */
class UpscaleState {
    @Volatile var strength = 0f          // 0 = plain stretch (off)
    @Volatile var anime = false
    @Volatile var screenW = 1920         // the player's size in pixels, landscape-normalised
    @Volatile var screenH = 1080

    /** How much the picture is enlarged to fit the screen (1 = already fills it). */
    fun scaleFor(w: Int, h: Int): Float {
        if (w <= 0 || h <= 0) return 1f
        val sw = max(screenW, screenH).toFloat(); val sh = min(screenW, screenH).toFloat()
        val portrait = h > w
        return if (portrait) min(sh / w, sw / h) else min(sw / w, sh / h)
    }

    fun outputFor(w: Int, h: Int): Size {
        val s0 = scaleFor(w, h)
        if (s0 <= 1.1f) return Size(w, h)
        val s = minOf(s0, 3840f / max(w, h), 2160f / min(w, h))       // at most 4K, keeping the shape
        if (s <= 1.1f) return Size(w, h)
        val ow = (w * s).roundToInt() and 1.inv()
        val oh = (h * s).roundToInt() and 1.inv()
        return Size(max(ow, 2), max(oh, 2))
    }
}

@OptIn(UnstableApi::class)
class UpscaleEffect(private val st: UpscaleState) : GlEffect {
    override fun toGlShaderProgram(context: Context, useHdr: Boolean): GlShaderProgram = UpscaleProgram(st, useHdr)
}

@OptIn(UnstableApi::class)
private class UpscaleProgram(private val st: UpscaleState, useHdr: Boolean) : BaseGlShaderProgram(useHdr, 1) {
    private val program: GlProgram
    private var inW = 1
    private var inH = 1

    init {
        try {
            program = GlProgram(VERTEX, FRAGMENT)
            program.setBufferAttribute("aFramePosition", GlUtil.getNormalizedCoordinateBounds(), GlUtil.HOMOGENEOUS_COORDINATE_VECTOR_SIZE)
        } catch (e: Exception) { throw VideoFrameProcessingException(e) }
    }

    override fun configure(inputWidth: Int, inputHeight: Int): Size {
        inW = max(inputWidth, 1); inH = max(inputHeight, 1)
        return st.outputFor(inW, inH)
    }

    override fun drawFrame(inputTexId: Int, presentationTimeUs: Long) {
        try {
            program.use()
            program.setSamplerTexIdUniform("uTexSampler", inputTexId, 0)
            program.setFloatsUniform("uTexel", floatArrayOf(1f / inW, 1f / inH))
            program.setFloatUniform("uStrength", st.strength)
            program.setFloatUniform("uAnime", if (st.anime) 1f else 0f)
            program.bindAttributesAndUniforms()
            GLES20.glTexParameteri(GLES20.GL_TEXTURE_2D, GLES20.GL_TEXTURE_MIN_FILTER, GLES20.GL_LINEAR)
            GLES20.glTexParameteri(GLES20.GL_TEXTURE_2D, GLES20.GL_TEXTURE_MAG_FILTER, GLES20.GL_LINEAR)
            GLES20.glDrawArrays(GLES20.GL_TRIANGLE_STRIP, 0, 4)
            GlUtil.checkGlError()
        } catch (e: Exception) { throw VideoFrameProcessingException(e, presentationTimeUs) }
    }

    override fun release() {
        super.release()
        try { program.delete() } catch (e: Exception) { throw VideoFrameProcessingException(e) }
    }

    companion object {
        const val VERTEX = """
attribute vec4 aFramePosition;
varying vec2 vTexSamplingCoord;
void main() {
  gl_Position = aFramePosition;
  vTexSamplingCoord = vec2(aFramePosition.x * 0.5 + 0.5, aFramePosition.y * 0.5 + 0.5);
}
"""
        const val FRAGMENT = """
#ifdef GL_FRAGMENT_PRECISION_HIGH
precision highp float;
#else
precision mediump float;
#endif
uniform sampler2D uTexSampler;
uniform vec2 uTexel;
uniform float uStrength;
uniform float uAnime;
varying vec2 vTexSamplingCoord;
float luma(vec3 c) { return dot(c, vec3(0.299, 0.587, 0.114)); }
void main() {
  vec2 p = vTexSamplingCoord;
  vec4 cc = texture2D(uTexSampler, p);
  vec3 c = cc.rgb;
  vec3 n = texture2D(uTexSampler, p + vec2(0.0, -uTexel.y)).rgb;
  vec3 s = texture2D(uTexSampler, p + vec2(0.0, uTexel.y)).rgb;
  vec3 e = texture2D(uTexSampler, p + vec2(uTexel.x, 0.0)).rgb;
  vec3 w = texture2D(uTexSampler, p + vec2(-uTexel.x, 0.0)).rgb;
  vec3 mn = min(c, min(min(n, s), min(e, w)));
  vec3 mx = max(c, max(max(n, s), max(e, w)));
  vec3 amp = sqrt(clamp(min(mn, 2.0 - mx) / max(mx, vec3(0.0001)), 0.0, 1.0));
  vec3 wgt = amp * (-1.0 / mix(8.0, 5.0, clamp(uStrength, 0.0, 1.0)));
  vec3 outc = (c + (n + s + e + w) * wgt) / (1.0 + 4.0 * wgt);
  float edge = clamp((luma(mx) - luma(mn)) * 6.0, 0.0, 1.0);
  outc = mix(outc, mix(c, outc, edge), uAnime);
  outc = mix(c, clamp(outc, vec3(0.0), max(mx, vec3(1.0))), step(0.001, uStrength));
  gl_FragColor = vec4(outc, cc.a);
}
"""
    }
}

/**
 * Decides when the pass runs and drives the menu. Device-local settings (session prefs): upscale.mode / .preset / .when.
 * Calls `evaluate()` often (the player's tick); it only touches the engine when something changes.
 */
class UpscaleController(
    private val ctx: Context,
    private val engine: PlayerEngine,
    private val ui: PlayerUiState,
    private val pref: (String, String) -> String,
    private val save: (String, String) -> Unit,
    private val notice: (String) -> Unit,
) {
    val state = UpscaleState()
    private val isTv = ctx.isTvDevice()
    private var installed = false
    private var charging = false
    private var hot = false
    private var stepDown = 0                 // backoff for this video: 1 = sharp instead of the heavier preset, 2 = off
    private var path = ""
    private val drops = ArrayDeque<Pair<Long, Int>>()

    private val battery = object : BroadcastReceiver() {
        override fun onReceive(c: Context, i: Intent) {
            val now = i.getIntExtra(BatteryManager.EXTRA_PLUGGED, 0) != 0
            if (now != charging) { charging = now; evaluate(path) }
        }
    }
    private var thermal: Any? = null

    fun defaultWhen() = if (isTv) "always" else "charging"
    fun mode() = pref("upscale.mode", "auto")
    fun preset() = pref("upscale.preset", "auto")
    fun whenKey() = pref("upscale.when", defaultWhen())

    fun start() {
        ContextCompat.registerReceiver(ctx, battery, IntentFilter(Intent.ACTION_BATTERY_CHANGED), ContextCompat.RECEIVER_NOT_EXPORTED)
            ?.let { charging = it.getIntExtra(BatteryManager.EXTRA_PLUGGED, 0) != 0 }
        if (Build.VERSION.SDK_INT >= 29) {
            val pm = ctx.getSystemService(PowerManager::class.java)
            val l = PowerManager.OnThermalStatusChangedListener { s ->
                val was = hot
                hot = if (hot) s > PowerManager.THERMAL_STATUS_MODERATE else s >= PowerManager.THERMAL_STATUS_SEVERE
                if (hot && !was && ui.upscaleActive) notice("Upscaling paused: the device is getting warm")
                evaluate(path)
            }
            pm?.addThermalStatusListener(ContextCompat.getMainExecutor(ctx), l)
            thermal = l
        }
        syncUi()
    }

    fun stop() {
        try { ctx.unregisterReceiver(battery) } catch (e: Exception) {}
        if (Build.VERSION.SDK_INT >= 29) (thermal as? PowerManager.OnThermalStatusChangedListener)?.let { ctx.getSystemService(PowerManager::class.java)?.removeThermalStatusListener(it) }
    }

    /**
     * Just before a video is prepared: put the pass in (or take it out) now, while it is free to do so. With it in place
     * every later change (menu, charger, warmth, backoff) is a value the shader reads, so nothing reloads.
     */
    fun beforeLoad() {
        stepDown = 0; drops.clear()
        val want = mode() != "off" && (whenKey() == "always" || charging) && !hot
        if (want != installed) installed = engine.setUpscale(if (want) state else null) && want
        state.strength = 0f
    }

    /** The player's size changed (rotation, fold, split screen). Takes effect when the picture size next changes. */
    fun setScreen(w: Int, h: Int) { if (w > 0 && h > 0) { state.screenW = max(w, h); state.screenH = min(w, h) } }

    /** From the menu or Settings. */
    fun set(key: String, value: String) {
        save("upscale.$key", value)
        stepDown = 0                                    // the person chose: try again from their choice
        syncUi(); evaluate(path)
    }

    private fun syncUi() { ui.upscaleMode = mode(); ui.upscalePreset = preset(); ui.upscaleWhen = whenKey() }

    private fun resolvedPreset(): String {
        val p = preset().let { if (it == "auto" || it == "apple") (if (ui.animated) "animation" else "natural") else it }
        return when (stepDown) { 0 -> p; else -> "sharp" }
    }

    fun evaluate(currentPath: String) {
        if (currentPath != path) { path = currentPath; stepDown = 0; drops.clear() }
        val now = SystemClock.elapsedRealtime()
        watchDrops(now)
        val mode = mode()
        val h = engine.videoHeight; val w = engine.videoWidth
        val low = h > 0 && state.scaleFor(if (w > 0) w else h * 16 / 9, h) >= 1.33f
        val gate = whenKey() == "always" || charging
        val active = mode != "off" && gate && !hot && stepDown < 2 && h > 0 && (mode == "always" || low)
        val p = resolvedPreset()
        state.anime = p == "animation"
        state.strength = if (!active) 0f else when (p) { "sharp" -> 0.9f; "animation" -> 1f; else -> 0.45f }
        // turned on mid-video (charger plugged in, or Off -> on in the menu): add the pass now; if this engine only takes it at
        // the next video, it starts there. Turned off mid-video: strength 0 (a plain copy) until the next video drops the pass.
        if (active && !installed) installed = engine.setUpscale(state)
        val on = active && installed
        if (ui.upscaleActive != on) ui.upscaleActive = on
        val label = mapOf("natural" to "Natural", "sharp" to "Sharp", "animation" to "Animation")[p] ?: p
        val note = when {
            mode == "off" -> null
            on -> "On · $label" + if (stepDown > 0) " (lighter, to keep playback smooth)" else ""
            stepDown >= 2 -> "Paused to keep playback smooth"
            hot -> "Paused: the device is getting warm"
            !gate -> "Starts when this device is charging"
            h <= 0 -> "Starts with the picture"
            mode == "auto" && !low -> "Not needed: the picture already fills the screen"
            else -> "Not available for this video"
        }
        if (ui.upscaleNote != note) ui.upscaleNote = note
    }

    /** Backoff: more than 5 dropped frames in 2 s while upscaling -> one step lighter for this video (heavy -> sharp -> off). */
    private fun watchDrops(now: Long) {
        if (!ui.upscaleActive) { drops.clear(); return }
        drops.addLast(now to engine.droppedFrames)
        while (drops.size > 1 && now - drops.first().first > 2_000) drops.removeFirst()
        if (drops.size < 2 || now - drops.first().first < 1_500) return
        val dropped = drops.last().second - drops.first().second
        if (dropped > 5) {
            val heavy = resolvedPreset() != "sharp"
            stepDown = if (heavy && stepDown == 0) 1 else 2
            drops.clear()
            notice(if (stepDown >= 2) "Upscaling paused to keep playback smooth" else "Upscaling switched to Sharp to keep playback smooth")
        }
    }
}

private fun Context.isTvDevice(): Boolean =
    (resources.configuration.uiMode and android.content.res.Configuration.UI_MODE_TYPE_MASK) == android.content.res.Configuration.UI_MODE_TYPE_TELEVISION ||
        packageManager.hasSystemFeature(android.content.pm.PackageManager.FEATURE_LEANBACK)
