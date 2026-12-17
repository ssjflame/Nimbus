// Colors, accents, shapes and typography for the Nimbus look; NimbusTheme wraps every screen.

package app.nimbus.android.ui.theme

import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Shapes
import androidx.compose.material3.Typography
import androidx.compose.material3.darkColorScheme
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp

/** Accent choices for Settings → Appearance. The first is the Nimbus wordmark's own sky → blue → violet. */
val Accents: List<Triple<String, String, List<Color>>> = listOf(
    Triple("nimbus", "Nimbus", listOf(Color(0xFF5AB8FF), Color(0xFF5A9BFF), Color(0xFF8F8CFF))),
    Triple("aurora", "Aurora", listOf(Color(0xFF4CD9C0), Color(0xFF37B8E8), Color(0xFF5A8BFF))),
    Triple("sunset", "Sunset", listOf(Color(0xFFFFB05A), Color(0xFFFF7A6B), Color(0xFFE85AA8))),
    Triple("rose", "Rose", listOf(Color(0xFFFF8FB1), Color(0xFFF0629A), Color(0xFFB36BF2))),
    Triple("forest", "Forest", listOf(Color(0xFF9BE86A), Color(0xFF4CC98A), Color(0xFF2FA7A0))),
    Triple("gold", "Gold", listOf(Color(0xFFFFE08A), Color(0xFFF5B942), Color(0xFFF08A3C))),
    Triple("mono", "Mono", listOf(Color(0xFFFFFFFF), Color(0xFFD5DAE3), Color(0xFFAAB2C0))),
)

/** Nimbus look: near-black blue background, sky → blue → violet accent (same as the desktop wordmark).
 *  Accent and background follow the user's Appearance settings, so they are state-backed. */
object Nimbus {
    var Bg by mutableStateOf(Color(0xFF0C0F14))
    var Surface by mutableStateOf(Color(0xFF151920))
    var SurfaceHigh by mutableStateOf(Color(0xFF1D222B))
    val Line = Color(0x17FFFFFF)
    val Text = Color(0xFFFFFFFF)
    val Dim = Color(0xFFA4ACB9)
    val Faint = Color(0xFF6F7785)
    var Sky by mutableStateOf(Color(0xFF5AB8FF))
    var Blue by mutableStateOf(Color(0xFF5A9BFF))
    var Violet by mutableStateOf(Color(0xFF8F8CFF))
    val Red = Color(0xFFE5484D)
    val Ok = Color(0xFF4CD98A)
    val Accent: Brush get() = Brush.linearGradient(listOf(Sky, Blue, Violet))

    /** Transparent appearance is on (Settings → Appearance; GlassWindow.kt makes the window see-through). */
    var Glass by mutableStateOf(false)

    /** [glass] = the Transparent appearance's background opacity (0.4–0.85), or null when it is off. On a TV there is
     *  no wallpaper behind the app, so only panels turn translucent there (frosted over the artwork) — [pageToo]=false. */
    fun apply(accent: String, background: String, glass: Float? = null, pageToo: Boolean = true) {
        val a = Accents.firstOrNull { it.first == accent } ?: Accents[0]
        Sky = a.third[0]; Blue = a.third[1]; Violet = a.third[2]
        var bg: Color; var surface: Color; var high: Color
        when (background) {
            "black" -> { bg = Color(0xFF000000); surface = Color(0xFF101114); high = Color(0xFF1A1C21) }
            "graphite" -> { bg = Color(0xFF121212); surface = Color(0xFF1B1B1D); high = Color(0xFF26262A) }
            else -> { bg = Color(0xFF0C0F14); surface = Color(0xFF151920); high = Color(0xFF1D222B) }
        }
        Glass = glass != null
        if (glass != null) {
            val g = glass.coerceIn(0.4f, 0.85f)
            if (pageToo) bg = bg.copy(alpha = g)
            surface = surface.copy(alpha = (g + 0.15f).coerceAtMost(0.92f))
            high = high.copy(alpha = (g + 0.22f).coerceAtMost(0.95f))
        }
        Bg = bg; Surface = surface; SurfaceHigh = high
    }
}

private fun colors() = darkColorScheme(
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
        labelLarge = TextStyle(fontWeight = FontWeight.SemiBold, fontSize = 16.sp),
    )
}

@Composable
fun NimbusTheme(content: @Composable () -> Unit) {
    MaterialTheme(
        colorScheme = colors(), typography = Type,
        shapes = Shapes(extraSmall = RoundedCornerShape(6.dp), small = RoundedCornerShape(10.dp), medium = RoundedCornerShape(14.dp), large = RoundedCornerShape(20.dp), extraLarge = RoundedCornerShape(28.dp)),
        content = content,
    )
}
