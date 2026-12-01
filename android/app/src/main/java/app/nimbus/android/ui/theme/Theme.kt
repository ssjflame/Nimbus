package app.nimbus.android.ui.theme

import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Shapes
import androidx.compose.material3.Typography
import androidx.compose.material3.darkColorScheme
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp

/** Nimbus look: near-black blue background, sky → blue → violet accent (same as the desktop wordmark). */
object Nimbus {
    val Bg = Color(0xFF0B0F17)
    val Surface = Color(0xFF141A26)
    val SurfaceHigh = Color(0xFF1D2535)
    val Line = Color(0xFF2A3347)
    val Text = Color(0xFFF2F5FA)
    val Dim = Color(0xFF9AA6BC)
    val Sky = Color(0xFF38C6F4)
    val Blue = Color(0xFF4F7BFF)
    val Violet = Color(0xFF7B5CFF)
    val Red = Color(0xFFE5484D)
    val Accent = Brush.linearGradient(listOf(Sky, Blue, Violet))
}

private val Colors = darkColorScheme(
    primary = Nimbus.Blue, onPrimary = Color.White, secondary = Nimbus.Sky, tertiary = Nimbus.Violet,
    background = Nimbus.Bg, onBackground = Nimbus.Text, surface = Nimbus.Surface, onSurface = Nimbus.Text,
    surfaceVariant = Nimbus.SurfaceHigh, onSurfaceVariant = Nimbus.Dim, outline = Nimbus.Line, error = Nimbus.Red,
    surfaceContainer = Nimbus.Surface, surfaceContainerHigh = Nimbus.SurfaceHigh, surfaceContainerLow = Nimbus.Bg,
)

private val Type = Typography().let {
    it.copy(
        displaySmall = it.displaySmall.copy(fontWeight = FontWeight.ExtraBold, letterSpacing = (-0.5).sp),
        headlineMedium = it.headlineMedium.copy(fontWeight = FontWeight.Bold),
        titleLarge = it.titleLarge.copy(fontWeight = FontWeight.Bold),
        titleMedium = it.titleMedium.copy(fontWeight = FontWeight.SemiBold),
        labelLarge = TextStyle(fontWeight = FontWeight.SemiBold, fontSize = 15.sp),
    )
}

@Composable
fun NimbusTheme(content: @Composable () -> Unit) {
    MaterialTheme(
        colorScheme = Colors, typography = Type,
        shapes = Shapes(extraSmall = RoundedCornerShape(6.dp), small = RoundedCornerShape(10.dp), medium = RoundedCornerShape(14.dp), large = RoundedCornerShape(20.dp), extraLarge = RoundedCornerShape(28.dp)),
        content = content,
    )
}
