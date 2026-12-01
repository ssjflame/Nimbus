package app.nimbus.android.ui

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.interaction.collectIsFocusedAsState
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.scale
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import app.nimbus.android.NimbusApp
import app.nimbus.android.R
import app.nimbus.android.data.Row as MediaRow
import app.nimbus.android.data.Title
import app.nimbus.android.ui.theme.Nimbus
import coil.compose.AsyncImage

@Composable
fun app(): NimbusApp = LocalContext.current.applicationContext as NimbusApp

/** The real Nimbus wordmark (same artwork as the desktop app). `size` is roughly its cap height in sp. */
@Composable
fun Wordmark(size: Int = 34, modifier: Modifier = Modifier) {
    androidx.compose.foundation.Image(
        painter = androidx.compose.ui.res.painterResource(R.drawable.wordmark), contentDescription = "Nimbus",
        modifier = modifier.height((size * 1.05f).dp).aspectRatio(2557f / 820f),
    )
}

@Composable
fun PrimaryButton(text: String, modifier: Modifier = Modifier, enabled: Boolean = true, busy: Boolean = false, onClick: () -> Unit) {
    Button(
        onClick = onClick, enabled = enabled && !busy, modifier = modifier.height(50.dp),
        shape = RoundedCornerShape(12.dp), colors = ButtonDefaults.buttonColors(containerColor = Color.White, contentColor = Color(0xFF0F1218), disabledContainerColor = Color(0x33FFFFFF)),
    ) {
        if (busy) CircularProgressIndicator(Modifier.size(22.dp), color = Nimbus.Blue, strokeWidth = 2.5.dp)
        else Text(text, style = MaterialTheme.typography.labelLarge)
    }
}

@Composable
fun QuietButton(text: String, modifier: Modifier = Modifier, onClick: () -> Unit) {
    OutlinedButton(
        onClick = onClick, modifier = modifier.height(50.dp), shape = RoundedCornerShape(12.dp),
        border = BorderStroke(1.dp, Nimbus.Line), colors = ButtonDefaults.outlinedButtonColors(contentColor = Nimbus.Text),
    ) { Text(text, style = MaterialTheme.typography.labelLarge) }
}

@Composable
fun ErrorText(msg: String?) {
    if (!msg.isNullOrEmpty()) Text(msg, color = Nimbus.Red, style = MaterialTheme.typography.bodyMedium, textAlign = TextAlign.Center, modifier = Modifier.fillMaxWidth().padding(top = 12.dp))
}

/** A 16:9 card (the same wide artwork the desktop rows use). Shows a focus ring so D-pad / TV remotes work. */
@Composable
fun TitleCard(t: Title, width: Dp, rank: Int? = null, progress: Float? = null, poster: Boolean = false, fill: Boolean = false, onClick: () -> Unit) {
    val api = app().api
    val src = remember { MutableInteractionSource() }
    val focused by src.collectIsFocusedAsState()
    val usePoster = poster && t.poster != null
    Column((if (fill) Modifier.fillMaxWidth() else Modifier.width(width)).scale(if (focused) 1.06f else 1f)) {
        Box(
            Modifier.fillMaxWidth().aspectRatio(if (usePoster) 2f / 3f else 16f / 9f).clip(RoundedCornerShape(8.dp)).background(Nimbus.SurfaceHigh)
                .border(if (focused) 3.dp else 0.dp, if (focused) Color.White else Color.Transparent, RoundedCornerShape(8.dp))
                .clickable(interactionSource = src, indication = null, onClick = onClick),
        ) {
            AsyncImage(model = api?.abs(if (usePoster) t.poster else t.wide), contentDescription = t.title, contentScale = ContentScale.Crop, modifier = Modifier.fillMaxSize())
            if (t.card == null && !usePoster) {   // plain backdrop: no title baked in, so write it
                Box(Modifier.fillMaxSize().background(Brush.verticalGradient(listOf(Color.Transparent, Color(0xCC000000)))))
                Text(t.title, Modifier.align(Alignment.BottomStart).padding(10.dp), color = Color.White, fontWeight = FontWeight.Bold, fontSize = 14.sp, maxLines = 2, overflow = TextOverflow.Ellipsis)
            }
            if (rank != null) Text("$rank", Modifier.align(Alignment.TopStart).padding(8.dp).background(Color(0xCC000000), RoundedCornerShape(8.dp)).padding(horizontal = 8.dp, vertical = 2.dp), color = Color.White, fontWeight = FontWeight.Black, fontSize = 16.sp)
            if (t.recommended) Text("RECOMMENDED", Modifier.align(Alignment.TopStart).padding(8.dp).background(Color(0xB3000000), RoundedCornerShape(6.dp)).padding(horizontal = 6.dp, vertical = 2.dp), color = Color.White, fontSize = 9.sp, fontWeight = FontWeight.Bold, letterSpacing = 0.8.sp)
            if (t.available && !t.recommended && rank == null) Box(Modifier.align(Alignment.TopEnd).padding(8.dp).size(9.dp).background(Color(0xFF3DDC84), CircleShape))
            if (progress != null && progress > 0f) {
                Box(Modifier.align(Alignment.BottomStart).fillMaxWidth().height(4.dp).background(Color(0x66FFFFFF))) {
                    Box(Modifier.fillMaxWidth(progress.coerceIn(0f, 1f)).height(4.dp).background(Nimbus.Accent))
                }
            }
        }
    }
}

@Composable
fun RowSection(row: MediaRow, cardWidth: Dp, gutter: Dp, progressOf: (Title) -> Float? = { null }, onOpen: (Title) -> Unit) {
    Column(Modifier.padding(top = 22.dp)) {
        Text(row.title, Modifier.padding(horizontal = gutter), style = MaterialTheme.typography.titleMedium, color = Nimbus.Text, maxLines = 1, overflow = TextOverflow.Ellipsis)
        Spacer(Modifier.height(10.dp))
        LazyRow(contentPadding = PaddingValues(horizontal = gutter), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            itemsIndexed(row.items, key = { i, t -> "${row.key}:${t.id}:$i" }) { i, t ->
                TitleCard(t, cardWidth, rank = if (row.top10) i + 1 else null, progress = progressOf(t)) { onOpen(t) }
            }
        }
    }
}

@Composable
fun Loading(modifier: Modifier = Modifier) {
    Box(modifier.fillMaxSize(), contentAlignment = Alignment.Center) { CircularProgressIndicator(color = Nimbus.Blue) }
}

@Composable
fun Pill(text: String, modifier: Modifier = Modifier) {
    Row(modifier.background(Nimbus.SurfaceHigh, RoundedCornerShape(50)).padding(horizontal = 10.dp, vertical = 4.dp)) {
        Text(text, color = Nimbus.Dim, fontSize = 12.sp, fontWeight = FontWeight.SemiBold)
    }
}


/** Original Nimbus avatar faces, drawn in code (no artwork needed): a soft rounded square, two eyes and a mouth.
 *  `face` picks the expression, `color` the palette. A server avatar image or custom photo replaces it when set. */
val AvatarPalettes: List<Pair<Color, Color>> = listOf(
    Color(0xFF5AB8FF) to Color(0xFF3F6FE8), Color(0xFFFF8A65) to Color(0xFFE5484D), Color(0xFF7BE0A2) to Color(0xFF2FA77A),
    Color(0xFFFFD166) to Color(0xFFF08A3C), Color(0xFFC6A2FF) to Color(0xFF7B5CF0), Color(0xFFFF9EC4) to Color(0xFFE0569A),
    Color(0xFF6FE3E1) to Color(0xFF2F8FB8), Color(0xFFB8C2D6) to Color(0xFF5E6B85),
)

@Composable
fun Avatar(name: String, color: Int, face: Int, imageUrl: String?, size: Dp, modifier: Modifier = Modifier, corner: Float = 0.24f) {
    val pal = AvatarPalettes[color.mod(AvatarPalettes.size)]
    Box(modifier.size(size).clip(RoundedCornerShape(size * corner)).background(Brush.linearGradient(listOf(pal.first, pal.second)))) {
        if (!imageUrl.isNullOrEmpty()) AsyncImage(model = imageUrl, contentDescription = name, contentScale = ContentScale.Crop, modifier = Modifier.fillMaxSize())
        else androidx.compose.foundation.Canvas(Modifier.fillMaxSize()) {
            val w = this.size.width; val ink = Color(0xE6101420)
            val f = face.mod(6)
            val eyeY = w * 0.42f; val ex = w * 0.17f; val r = w * 0.055f
            if (f == 3) {   // happy closed eyes
                for (sx in listOf(-1f, 1f)) drawArc(ink, 200f, 140f, false, topLeft = androidx.compose.ui.geometry.Offset(w / 2 + sx * ex - r * 1.6f, eyeY - r), size = androidx.compose.ui.geometry.Size(r * 3.2f, r * 2.6f), style = androidx.compose.ui.graphics.drawscope.Stroke(w * 0.04f, cap = androidx.compose.ui.graphics.StrokeCap.Round))
            } else {
                drawCircle(ink, r, androidx.compose.ui.geometry.Offset(w / 2 - ex, eyeY)); drawCircle(ink, if (f == 4) r * 0.5f else r, androidx.compose.ui.geometry.Offset(w / 2 + ex, eyeY))
            }
            val mw = w * (if (f == 1) 0.2f else 0.34f); val my = w * 0.56f
            val stroke = androidx.compose.ui.graphics.drawscope.Stroke(w * 0.045f, cap = androidx.compose.ui.graphics.StrokeCap.Round)
            when (f) {
                2 -> drawLine(ink, androidx.compose.ui.geometry.Offset(w / 2 - mw / 2, my + w * 0.08f), androidx.compose.ui.geometry.Offset(w / 2 + mw / 2, my + w * 0.05f), w * 0.045f, androidx.compose.ui.graphics.StrokeCap.Round)
                5 -> drawCircle(ink, w * 0.05f, androidx.compose.ui.geometry.Offset(w / 2, my + w * 0.1f))
                else -> drawArc(ink, 20f, 140f, false, topLeft = androidx.compose.ui.geometry.Offset(w / 2 - mw / 2, my - mw * 0.35f), size = androidx.compose.ui.geometry.Size(mw, mw * 0.8f), style = stroke)
            }
        }
    }
}

/** A quiet icon + tiny label action (My List, Rate, Request…) for the row under the main buttons. */
@Composable
fun IconAction(icon: androidx.compose.ui.graphics.vector.ImageVector, label: String, modifier: Modifier = Modifier, tint: Color = Nimbus.Text, onClick: () -> Unit) {
    Column(modifier.clip(RoundedCornerShape(12.dp)).clickable(onClick = onClick).padding(horizontal = 10.dp, vertical = 8.dp), horizontalAlignment = Alignment.CenterHorizontally) {
        androidx.compose.material3.Icon(icon, label, tint = tint, modifier = Modifier.size(24.dp))
        Spacer(Modifier.height(4.dp))
        Text(label, color = Nimbus.Dim, fontSize = 11.sp, maxLines = 1)
    }
}

/** UK-style age badge: a thin outlined box, never a filled pill. */
@Composable
fun AgeBadge(text: String) {
    Text(text, Modifier.border(1.dp, Nimbus.Faint, RoundedCornerShape(4.dp)).padding(horizontal = 5.dp, vertical = 1.dp), color = Nimbus.Dim, fontSize = 11.sp, fontWeight = FontWeight.SemiBold)
}

/** Wide rounded button with an icon, for Play / Download on details. */
@Composable
fun WideButton(text: String, icon: androidx.compose.ui.graphics.vector.ImageVector?, primary: Boolean, modifier: Modifier = Modifier, enabled: Boolean = true, onClick: () -> Unit) {
    Button(
        onClick = onClick, enabled = enabled, modifier = modifier.height(50.dp), shape = RoundedCornerShape(12.dp),
        colors = ButtonDefaults.buttonColors(containerColor = if (primary) Color.White else Nimbus.SurfaceHigh, contentColor = if (primary) Color(0xFF0F1218) else Nimbus.Text, disabledContainerColor = Nimbus.SurfaceHigh, disabledContentColor = Nimbus.Dim),
        contentPadding = PaddingValues(horizontal = 14.dp),
    ) {
        if (icon != null) { androidx.compose.material3.Icon(icon, null, modifier = Modifier.size(22.dp)); Spacer(Modifier.width(6.dp)) }
        Text(text, style = MaterialTheme.typography.labelLarge, maxLines = 1, overflow = TextOverflow.Ellipsis)
    }
}

@Composable
fun SectionTitle(text: String, modifier: Modifier = Modifier) {
    Text(text, modifier, style = MaterialTheme.typography.titleMedium, color = Nimbus.Text)
}
