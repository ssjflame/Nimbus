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
import app.nimbus.android.data.Row as MediaRow
import app.nimbus.android.data.Title
import app.nimbus.android.ui.theme.Nimbus
import coil.compose.AsyncImage

@Composable
fun app(): NimbusApp = LocalContext.current.applicationContext as NimbusApp

/** The lowercase wordmark, drawn as gradient text so it stays crisp at any size. */
@Composable
fun Wordmark(size: Int = 34, modifier: Modifier = Modifier) {
    Text(
        "nimbus", modifier = modifier,
        style = MaterialTheme.typography.displaySmall.copy(fontSize = size.sp, fontWeight = FontWeight.Black, letterSpacing = (-1).sp, brush = Nimbus.Accent),
    )
}

@Composable
fun PrimaryButton(text: String, modifier: Modifier = Modifier, enabled: Boolean = true, busy: Boolean = false, onClick: () -> Unit) {
    Button(
        onClick = onClick, enabled = enabled && !busy, modifier = modifier.height(54.dp),
        shape = RoundedCornerShape(50), colors = ButtonDefaults.buttonColors(containerColor = Color.White, contentColor = Color(0xFF0F1218), disabledContainerColor = Color(0x33FFFFFF)),
    ) {
        if (busy) CircularProgressIndicator(Modifier.size(22.dp), color = Nimbus.Blue, strokeWidth = 2.5.dp)
        else Text(text, style = MaterialTheme.typography.labelLarge)
    }
}

@Composable
fun QuietButton(text: String, modifier: Modifier = Modifier, onClick: () -> Unit) {
    OutlinedButton(
        onClick = onClick, modifier = modifier.height(52.dp), shape = RoundedCornerShape(50),
        border = BorderStroke(1.dp, Nimbus.Line), colors = ButtonDefaults.outlinedButtonColors(contentColor = Nimbus.Text),
    ) { Text(text, style = MaterialTheme.typography.labelLarge) }
}

@Composable
fun ErrorText(msg: String?) {
    if (!msg.isNullOrEmpty()) Text(msg, color = Nimbus.Red, style = MaterialTheme.typography.bodyMedium, textAlign = TextAlign.Center, modifier = Modifier.fillMaxWidth().padding(top = 12.dp))
}

/** A 16:9 card (the same wide artwork the desktop rows use). Shows a focus ring so D-pad / TV remotes work. */
@Composable
fun TitleCard(t: Title, width: Dp, rank: Int? = null, progress: Float? = null, onClick: () -> Unit) {
    val api = app().api
    val src = remember { MutableInteractionSource() }
    val focused by src.collectIsFocusedAsState()
    Column(Modifier.width(width).scale(if (focused) 1.05f else 1f)) {
        Box(
            Modifier.fillMaxWidth().aspectRatio(16f / 9f).clip(RoundedCornerShape(10.dp)).background(Nimbus.SurfaceHigh)
                .border(if (focused) 2.dp else 0.dp, if (focused) Color.White else Color.Transparent, RoundedCornerShape(10.dp))
                .clickable(interactionSource = src, indication = null, onClick = onClick),
        ) {
            AsyncImage(model = api?.abs(t.wide), contentDescription = t.title, contentScale = ContentScale.Crop, modifier = Modifier.fillMaxSize())
            if (t.card == null) {   // plain backdrop: no title baked in, so write it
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
        Text(row.title, Modifier.padding(horizontal = gutter), style = MaterialTheme.typography.titleMedium, color = Nimbus.Text)
        Spacer(Modifier.height(10.dp))
        LazyRow(contentPadding = PaddingValues(horizontal = gutter), horizontalArrangement = Arrangement.spacedBy(10.dp)) {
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
