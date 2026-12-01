package app.nimbus.android.ui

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

@Composable
fun reduceMotion(): Boolean = app().session.state.collectAsState().value.flag("reduceMotion", false)

/** Cards and buttons give a little under the finger: a soft, critically damped spring (no bounce). */
fun Modifier.pressScale(src: MutableInteractionSource, to: Float = 0.96f): Modifier = composed {
    val pressed by src.collectIsPressedAsState()
    val still = reduceMotion()
    val s by animateFloatAsState(if (pressed && !still) to else 1f, spring(dampingRatio = 1f, stiffness = 700f), label = "press")
    graphicsLayer { scaleX = s; scaleY = s }
}

/** Content arrives with a fade and a slight rise. `key` restarts it (a new page, a new title). */
@Composable
fun Appear(key: Any?, modifier: Modifier = Modifier, rise: Float = 28f, content: @Composable () -> Unit) {
    val still = reduceMotion()
    var shown by remember(key) { mutableStateOf(still) }
    LaunchedEffect(key) { shown = true }
    val a by animateFloatAsState(if (shown) 1f else 0f, tween(if (still) 0 else Motion.Base), label = "appear")
    Box(modifier.graphicsLayer { alpha = a; translationY = (1f - a) * rise }) { content() }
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
