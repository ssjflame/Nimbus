// Shared animation timings and modifiers (press scale, appear, shimmer), switched off by the reduce-motion setting.

package app.nimbus.android.ui

import androidx.compose.animation.core.FastOutSlowInEasing
import androidx.compose.animation.core.LinearEasing
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.spring
import androidx.compose.animation.core.tween
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.interaction.collectIsPressedAsState
import androidx.compose.foundation.layout.Box
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.composed
import androidx.compose.ui.draw.drawWithContent
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.graphicsLayer

/**
 * One motion system for the whole app (see design/android/SPEC.md → Motion):
 * quick and quiet, 150–300 ms, nothing bouncy. Everything here stands still when "Reduce motion" is on.
 */
object Motion {
    const val Fast = 150      // press states, colour changes
    const val Base = 220      // content appearing, tab changes
    const val Slow = 300      // panels and pages sliding in
}

/** Settings → Appearance → Animations, like the web: "full", "subtle" (gentle fades, smaller presses) or "off".
 *  The older "Reduce motion" switch counts as Off. */
fun motionModeOf(pref: (String, String) -> String): String =
    pref("motion", "").takeIf { it in setOf("full", "subtle", "off") } ?: if (pref("reduceMotion", "0") == "1") "off" else "full"

@Composable
fun motionMode(): String { val s = app().session.state.collectAsState().value; return motionModeOf { k, d -> s.pref(k, d) } }

@Composable
fun reduceMotion(): Boolean = motionMode() == "off"

/** Cards and buttons give under the finger, the same as the web and Mac apps: a quick dip (90 ms) while held and a
 *  soft spring back on release. Small controls 0.955, cards 0.975, wide rows 0.985. */
fun Modifier.pressScale(src: MutableInteractionSource, to: Float = 0.96f): Modifier = composed {
    val pressed by src.collectIsPressedAsState()
    val mode = motionMode()
    val still = mode == "off"
    val depth = if (mode == "subtle") 1f - (1f - to) / 2f else to
    val s by animateFloatAsState(
        if (pressed && !still) depth else 1f,
        if (pressed) tween(90, easing = FastOutSlowInEasing) else spring(dampingRatio = 0.62f, stiffness = 520f),
        label = "press",
    )
    graphicsLayer { scaleX = s; scaleY = s }
}

/** Content arrives with a fade and a slight rise. `key` restarts it (a new page, a new title). */
@Composable
fun Appear(key: Any?, modifier: Modifier = Modifier, rise: Float = 28f, content: @Composable () -> Unit) {
    val mode = motionMode()
    val still = mode == "off"
    val lift = if (mode == "subtle") 0f else rise
    var shown by remember(key) { mutableStateOf(still) }
    LaunchedEffect(key) { shown = true }
    val a by animateFloatAsState(if (shown) 1f else 0f, tween(if (still) 0 else Motion.Base), label = "appear")
    Box(modifier.graphicsLayer { alpha = a; translationY = (1f - a) * lift }) { content() }
}

/** A soft light sweeping across placeholders while something loads. */
fun Modifier.shimmer(): Modifier = composed {
    if (reduceMotion()) return@composed this
    val x by rememberInfiniteTransition(label = "shimmer").animateFloat(0f, 1f, infiniteRepeatable(tween(1200, easing = LinearEasing), RepeatMode.Restart), label = "x")
    drawWithContent {
        drawContent()
        val w = size.width
        drawRect(Brush.linearGradient(listOf(Color.Transparent, Color.White.copy(alpha = 0.07f), Color.Transparent), start = Offset(w * (x * 2f - 1f), 0f), end = Offset(w * (x * 2f - 0.4f), size.height)))
    }
}

/** Where the card the user just tapped sits on screen, so the page it opens can grow out of it. */
object CardOrigin { var rect: androidx.compose.ui.geometry.Rect? = null }

/**
 * A details page opening from the card that was tapped: it starts as that card (same place, same width, rounded) and
 * grows to fill the window while fading in. Without a tapped card (a link inside another page) it rises in like [Appear].
 */
@Composable
fun GrowFrom(key: Any?, content: @Composable () -> Unit) {
    val still = motionMode() != "full"      // Subtle: a plain fade, nothing grows
    val from = remember(key) { CardOrigin.rect.also { CardOrigin.rect = null } }
    if (from == null || still) { Appear(key, rise = 40f, content = content); return }
    var shown by remember(key) { mutableStateOf(false) }
    LaunchedEffect(key) { shown = true }
    val p by animateFloatAsState(if (shown) 1f else 0f, tween(Motion.Slow, easing = androidx.compose.animation.core.FastOutSlowInEasing), label = "grow")
    Box(Modifier.graphicsLayer {
        val start = if (size.width > 0f) (from.width / size.width).coerceIn(0.05f, 1f) else 1f
        val sc = start + (1f - start) * p
        transformOrigin = androidx.compose.ui.graphics.TransformOrigin(0f, 0f)
        scaleX = sc; scaleY = sc
        translationX = from.left * (1f - p); translationY = from.top * (1f - p)
        alpha = (p * 2.5f).coerceAtMost(1f)
        clip = p < 1f
        shape = androidx.compose.foundation.shape.RoundedCornerShape((1f - p) * 28f)
    }) { content() }
}
