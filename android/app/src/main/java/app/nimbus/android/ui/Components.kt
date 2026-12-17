// Shared Compose pieces used across screens: buttons, TitleCard, rows, skeletons and the app() accessor.

package app.nimbus.android.ui

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.clickable
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.interaction.collectIsFocusedAsState
import androidx.compose.foundation.interaction.collectIsPressedAsState
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxScope
import androidx.compose.foundation.layout.fillMaxHeight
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
import androidx.compose.foundation.layout.widthIn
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
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.scale
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.layout.boundsInRoot
import androidx.compose.ui.layout.onGloballyPositioned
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
import app.nimbus.android.ui.tv.*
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
    val src = remember { MutableInteractionSource() }
    Button(
        onClick = onClick, enabled = enabled && !busy, modifier = modifier.widthIn(max = 360.dp).height(50.dp).pressScale(src, 0.97f), interactionSource = src,
        shape = RoundedCornerShape(12.dp), colors = ButtonDefaults.buttonColors(containerColor = Color.White, contentColor = Color(0xFF0F1218), disabledContainerColor = Color(0x33FFFFFF)),
    ) {
        if (busy) CircularProgressIndicator(Modifier.size(22.dp), color = Nimbus.Blue, strokeWidth = 2.5.dp)
        else Text(text, style = MaterialTheme.typography.labelLarge)
    }
}

@Composable
fun QuietButton(text: String, modifier: Modifier = Modifier, onClick: () -> Unit) {
    val src = remember { MutableInteractionSource() }
    OutlinedButton(
        onClick = onClick, modifier = modifier.widthIn(max = 360.dp).height(50.dp).pressScale(src, 0.97f), interactionSource = src, shape = RoundedCornerShape(12.dp),
        border = BorderStroke(1.dp, Nimbus.Line), colors = ButtonDefaults.outlinedButtonColors(contentColor = Nimbus.Text),
    ) { Text(text, style = MaterialTheme.typography.labelLarge) }
}

@Composable
fun ErrorText(msg: String?) {
    if (!msg.isNullOrEmpty()) Text(msg, color = Nimbus.Red, style = MaterialTheme.typography.bodyMedium, textAlign = TextAlign.Center, modifier = Modifier.fillMaxWidth().padding(top = 12.dp))
}

@Composable
private fun BoxScope.CardTitleText(title: String) {
    Box(Modifier.fillMaxSize().background(Brush.verticalGradient(listOf(Color.Transparent, Color(0xCC000000)))))
    Text(title, Modifier.align(Alignment.BottomStart).padding(10.dp), color = Color.White, fontWeight = FontWeight.Bold, fontSize = 14.sp, maxLines = 2, overflow = TextOverflow.Ellipsis)
}

/**
 * The title's logo over a clean card, fitted inside the lower-left of the card with padding (never cropped).
 * The written title shows until the logo is in, and stays if it never loads. A failed load is retried with
 * backoff (1.5 s, 3 s, 6 s); the request key is the logo URL, so a recycled card picks up the cached image.
 */
@Composable
private fun BoxScope.CardLogo(url: String?, title: String) {
    var ok by remember(url) { mutableStateOf(false) }
    var attempt by remember(url) { mutableStateOf(0) }
    var failed by remember(url) { mutableStateOf(false) }
    val ctx = androidx.compose.ui.platform.LocalContext.current
    LaunchedEffect(url, failed) { if (failed && attempt < 3) { kotlinx.coroutines.delay(1500L shl attempt); attempt++; failed = false } }
    if (!ok) CardTitleText(title)
    else Box(Modifier.fillMaxSize().background(Brush.verticalGradient(0.45f to Color.Transparent, 1f to Color(0x99000000))))
    if (url != null && !(failed && attempt >= 3)) {
        val req = remember(url, attempt) {
            coil.request.ImageRequest.Builder(ctx).data(url).memoryCacheKey("logo:$url").diskCacheKey(url)
                .setParameter("attempt", attempt, memoryCacheKey = null).crossfade(150).build()
        }
        AsyncImage(
            model = req, contentDescription = title, contentScale = ContentScale.Fit, alignment = Alignment.BottomStart,
            onSuccess = { ok = true }, onError = { failed = true },
            modifier = Modifier.align(Alignment.BottomStart).fillMaxWidth(0.62f).fillMaxHeight(0.42f).padding(start = 10.dp, bottom = 10.dp, end = 4.dp, top = 4.dp)
                .graphicsLayer { alpha = if (ok) 1f else 0f },
        )
    }
}

/** A 16:9 card (the same wide artwork the desktop rows use). Shows a focus ring so D-pad / TV remotes work. */
@OptIn(androidx.compose.foundation.ExperimentalFoundationApi::class)
@Composable
fun TitleCard(t: Title, width: Dp, rank: Int? = null, progress: Float? = null, poster: Boolean = false, fill: Boolean = false, tag: Boolean = true, onClick: () -> Unit) {      // tag: the RECOMMENDED label (off on For You, where everything is)
    val api = app().api
    val src = remember { MutableInteractionSource() }
    val focused by src.collectIsFocusedAsState()
    val pressed by src.collectIsPressedAsState()
    // warm the title's details the moment a finger lands on the card or the remote's focus reaches it, so its page opens filled in
    val warm = focused || pressed
    LaunchedEffect(warm, t.id) { if (warm) api?.prefetchDetails(t.type, t.tmdbId) }
    val usePoster = poster && t.poster != null
    val bounds = remember { arrayOfNulls<androidx.compose.ui.geometry.Rect>(1) }     // the details page grows out of this card
    Column((if (fill) Modifier.fillMaxWidth() else Modifier.width(width)).scale(if (focused) 1.06f else 1f)) {
        Box(
            Modifier.fillMaxWidth().aspectRatio(if (usePoster) 2f / 3f else 16f / 9f)
                .onGloballyPositioned { bounds[0] = it.boundsInRoot() }
                .clip(RoundedCornerShape(8.dp)).background(Nimbus.SurfaceHigh)
                .border(if (focused) 3.dp else 0.dp, if (focused) Color.White else Color.Transparent, RoundedCornerShape(8.dp))
                .tvRemember().pressScale(src).combinedClickable(interactionSource = src, indication = null, onLongClick = { CardMenu.title = t }) { CardOrigin.rect = bounds[0]; onClick() },      // hold a card: the title's quick menu (CardMenuDialog)
        ) {
            var shown by remember(t.id, usePoster) { mutableStateOf(false) }
            AsyncImage(model = api?.abs(if (usePoster) t.poster else t.wide), contentDescription = t.title, contentScale = ContentScale.Crop, modifier = Modifier.fillMaxSize(), onSuccess = { shown = true })
            if (usePoster && !shown) CardTitleText(t.title)      // poster still loading, or it failed: never a blank tile
            else if (!usePoster && t.cardLogo != null) CardLogo(api?.abs(t.cardLogo), t.title)      // clean art: the title's logo goes on top
            else if (!usePoster && (t.card == null || t.cardNeedsTitle)) CardTitleText(t.title)   // plain backdrop: no title baked in, so write it
            if (rank != null) Text("$rank", Modifier.align(Alignment.TopStart).padding(8.dp).background(Color(0xCC000000), RoundedCornerShape(8.dp)).padding(horizontal = 8.dp, vertical = 2.dp), color = Color.White, fontWeight = FontWeight.Black, fontSize = 16.sp)
            if (t.recommended && tag) Text("RECOMMENDED", Modifier.align(Alignment.TopStart).padding(8.dp).background(Color(0xB3000000), RoundedCornerShape(6.dp)).padding(horizontal = 6.dp, vertical = 2.dp), color = Color.White, fontSize = 9.sp, fontWeight = FontWeight.Bold, letterSpacing = 0.8.sp)
            if (t.available && (!t.recommended || !tag) && rank == null) Box(Modifier.align(Alignment.TopEnd).padding(8.dp).size(9.dp).background(Color(0xFF3DDC84), CircleShape))
            if (progress != null && progress > 0f) {
                Box(Modifier.align(Alignment.BottomStart).fillMaxWidth().height(4.dp).background(Color(0x66FFFFFF))) {
                    Box(Modifier.fillMaxWidth(progress.coerceIn(0f, 1f)).height(4.dp).background(Nimbus.Accent))
                }
            }
        }
    }
}

/** Row title on the left, "View more" on the right on the same baseline. */
@Composable
fun RowHeader(title: String, gutter: Dp, onMore: (() -> Unit)? = null) {
    Row(Modifier.fillMaxWidth().padding(start = gutter, end = gutter - 6.dp, bottom = 10.dp), verticalAlignment = Alignment.CenterVertically) {
        Text(title, Modifier.weight(1f), style = MaterialTheme.typography.titleMedium, color = Nimbus.Text, maxLines = 1, overflow = TextOverflow.Ellipsis)
        if (onMore != null) Text("View more", color = Nimbus.Dim, fontSize = 13.sp, fontWeight = FontWeight.Medium, modifier = Modifier.clip(RoundedCornerShape(8.dp)).tvRemember().clickable(onClick = onMore).padding(horizontal = 6.dp, vertical = 4.dp))
    }
}

/** A row loops (touch screens) once it has this many cards: fewer and the same card would be on screen twice. */
const val LOOP_MIN = 6

/**
 * A strip of cards. With [loop] (phones, foldables, tablets) a row of [LOOP_MIN]+ cards wraps around: scroll past the
 * end and it carries on from the start, in either direction. The scroll position is saved with the page, so coming
 * back from a title lands on the same card. TV rows don't loop (the remote's focus needs real edges).
 */
@Composable
fun RowSection(row: MediaRow, cardWidth: Dp, gutter: Dp, progressOf: (Title) -> Float? = { null }, onOpen: (Title) -> Unit, onMore: (() -> Unit)? = null, loop: Boolean = false) {
    val n = row.items.size
    val looping = loop && n >= LOOP_MIN && row.key != "continue"
    Column(Modifier.padding(top = 22.dp)) {
        RowHeader(row.title, gutter, onMore)
        if (looping) {
            // far from either end: 1,000 turns each way is more than a thumb will ever scroll
            val state = androidx.compose.foundation.lazy.rememberLazyListState(initialFirstVisibleItemIndex = n * 1000)
            LazyRow(state = state, contentPadding = PaddingValues(horizontal = gutter), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                items(n * 2000, key = { it }, contentType = { 0 }) { k ->
                    val i = k % n; val t = row.items[i]
                    TitleCard(t, cardWidth, rank = if (row.top10) i + 1 else null, progress = progressOf(t)) { onOpen(t) }
                }
            }
        } else LazyRow(Modifier.tvRow(), contentPadding = PaddingValues(horizontal = gutter), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            itemsIndexed(row.items, key = { i, t -> "${row.key}:${t.id}:$i" }, contentType = { _, _ -> "card" }) { i, t ->
                TitleCard(t, cardWidth, rank = if (row.top10) i + 1 else null, progress = progressOf(t)) { onOpen(t) }
            }
        }
    }
}

/** Grey cards in the shape of the grid that is about to arrive, so nothing jumps when it does. */
@Composable
fun SkeletonGrid(columns: Int, gutter: Dp, poster: Boolean, rows: Int = 3) {
    Column(Modifier.fillMaxWidth().padding(start = gutter, end = gutter, top = 8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        repeat(rows) {
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                repeat(columns.coerceAtLeast(1)) {
                    Box(Modifier.weight(1f).aspectRatio(if (poster) 2f / 3f else 16f / 9f).clip(RoundedCornerShape(8.dp)).background(Nimbus.SurfaceHigh).shimmer())
                }
            }
        }
    }
}

/** Grey lines in the shape of a list that is loading. */
@Composable
fun SkeletonList(rows: Int = 4) {
    Column(Modifier.fillMaxWidth().padding(horizontal = 20.dp, vertical = 12.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        repeat(rows) { Box(Modifier.fillMaxWidth().height(56.dp).clip(RoundedCornerShape(12.dp)).background(Nimbus.SurfaceHigh).shimmer()) }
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


/** The same profile faces as the desktop and web app (app.js AV_COLORS / AV_FACES): white eyes and mouth on a gradient
 *  tile. `color` and `face` come from the profile. A library avatar or uploaded photo replaces the drawing when set. */
val AvatarPalettes: List<Pair<Color, Color>> = listOf(
    Color(0xFFFF5F6D) to Color(0xFFFFC371), Color(0xFF36D1DC) to Color(0xFF5B86E5), Color(0xFFA18CD1) to Color(0xFFFBC2EB), Color(0xFF43E97B) to Color(0xFF38F9D7),
    Color(0xFFF7971E) to Color(0xFFFFD200), Color(0xFFEE0979) to Color(0xFFFF6A00), Color(0xFF4FACFE) to Color(0xFF00F2FE), Color(0xFFB721FF) to Color(0xFF21D4FD),
)

@Composable
fun Avatar(name: String, color: Int, face: Int, imageUrl: String?, size: Dp, modifier: Modifier = Modifier, corner: Float = 0.18f) {
    val pal = AvatarPalettes[color.mod(AvatarPalettes.size)]
    Box(modifier.size(size).clip(RoundedCornerShape(size * corner)).background(Brush.linearGradient(listOf(pal.first, pal.second)))) {
        if (!imageUrl.isNullOrEmpty()) AsyncImage(model = imageUrl, contentDescription = name, contentScale = ContentScale.Crop, modifier = Modifier.fillMaxSize())
        else androidx.compose.foundation.Canvas(Modifier.fillMaxSize()) {
            val k = this.size.width / 100f; val white = Color.White
            fun o(x: Float, y: Float) = androidx.compose.ui.geometry.Offset(x * k, y * k)
            fun stroke(w: Float) = androidx.compose.ui.graphics.drawscope.Stroke(w * k, cap = androidx.compose.ui.graphics.StrokeCap.Round)
            fun curve(x0: Float, y0: Float, cx: Float, cy: Float, x1: Float, y1: Float, close: Boolean = false) = androidx.compose.ui.graphics.Path().apply {
                moveTo(x0 * k, y0 * k); quadraticTo((x0 + cx) * k, (y0 + cy) * k, (x0 + x1) * k, (y0 + y1) * k); if (close) close()
            }
            when (face.mod(6)) {
                0 -> { drawCircle(white, 6 * k, o(35f, 42f)); drawCircle(white, 6 * k, o(65f, 42f)); drawPath(curve(30f, 62f, 20f, 18f, 40f, 0f), white, style = stroke(6f)) }
                1 -> { drawCircle(white, 7 * k, o(35f, 44f)); drawCircle(white, 7 * k, o(65f, 44f)); drawOval(white, o(41f, 59f), androidx.compose.ui.geometry.Size(18 * k, 14 * k)) }
                2 -> { drawPath(curve(27f, 44f, 8f, -10f, 16f, 0f), white, style = stroke(6f)); drawPath(curve(57f, 44f, 8f, -10f, 16f, 0f), white, style = stroke(6f)); drawPath(curve(32f, 62f, 18f, 14f, 36f, 0f, true), white) }
                3 -> { drawCircle(white, 6 * k, o(35f, 42f)); drawLine(white, o(58f, 42f), o(72f, 42f), 6 * k, androidx.compose.ui.graphics.StrokeCap.Round); drawPath(curve(34f, 64f, 16f, 10f, 32f, -2f), white, style = stroke(6f)) }
                4 -> {
                    drawRoundRect(white, o(24f, 36f), androidx.compose.ui.geometry.Size(22 * k, 14 * k), androidx.compose.ui.geometry.CornerRadius(7 * k)); drawRoundRect(white, o(54f, 36f), androidx.compose.ui.geometry.Size(22 * k, 14 * k), androidx.compose.ui.geometry.CornerRadius(7 * k))
                    drawLine(white, o(46f, 43f), o(54f, 43f), 4 * k); drawLine(white, o(36f, 66f), o(64f, 66f), 6 * k, androidx.compose.ui.graphics.StrokeCap.Round)
                }
                else -> {
                    drawCircle(white, 6 * k, o(35f, 44f)); drawCircle(white, 6 * k, o(65f, 44f)); drawCircle(white.copy(alpha = 0.45f), 5 * k, o(24f, 58f)); drawCircle(white.copy(alpha = 0.45f), 5 * k, o(76f, 58f))
                    drawPath(curve(40f, 62f, 10f, 8f, 20f, 0f), white, style = stroke(5f))
                }
            }
        }
    }
}

/** A quiet icon + tiny label action (My List, Rate, Request…) for the row under the main buttons. */
@Composable
fun IconAction(icon: androidx.compose.ui.graphics.vector.ImageVector, label: String, modifier: Modifier = Modifier, tint: Color = Nimbus.Text, onClick: () -> Unit) {
    val src = remember { MutableInteractionSource() }
    Column(modifier.pressScale(src, 0.94f).clip(RoundedCornerShape(12.dp)).clickable(interactionSource = src, indication = androidx.compose.foundation.LocalIndication.current, onClick = onClick).padding(horizontal = 10.dp, vertical = 8.dp), horizontalAlignment = Alignment.CenterHorizontally) {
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
    val src = remember { MutableInteractionSource() }
    Button(
        onClick = onClick, enabled = enabled, modifier = modifier.height(50.dp).pressScale(src, 0.97f), interactionSource = src, shape = RoundedCornerShape(12.dp),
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

/** The signed-in profile's face (same colour and expression as on the desktop app). */
@Composable
fun ProfileAvatar(size: Dp, modifier: Modifier = Modifier) {
    val s = app().session.state.collectAsState().value
    Avatar(s.profileName ?: "", s.pref("pColor", "0").toIntOrNull() ?: 0, s.pref("pFace", "0").toIntOrNull() ?: 0, s.profileAvatar, size, modifier)
}
