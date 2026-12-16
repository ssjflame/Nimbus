package app.nimbus.android.ui.player

import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.detectDragGestures
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.gestures.detectHorizontalDragGestures
import androidx.compose.foundation.border
import androidx.compose.ui.layout.layout
import androidx.compose.ui.unit.Constraints
import androidx.compose.ui.unit.IntOffset
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.interaction.collectIsFocusedAsState
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.filled.CastConnected
import androidx.compose.material.icons.filled.Check
import androidx.compose.material.icons.outlined.Cast
import androidx.compose.material.icons.filled.Forward10
import androidx.compose.material.icons.filled.Pause
import androidx.compose.material.icons.filled.PlayArrow
import androidx.compose.material.icons.filled.Replay10
import androidx.compose.material.icons.filled.SkipNext
import androidx.compose.material.icons.outlined.AspectRatio
import androidx.compose.material.icons.outlined.GraphicEq
import androidx.compose.material.icons.outlined.Subtitles
import androidx.compose.material.icons.outlined.VideoLibrary
import androidx.compose.material.icons.outlined.FileDownload
import androidx.compose.material.icons.filled.ArrowDropDown
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import app.nimbus.android.data.Episode
import androidx.compose.ui.focus.focusProperties
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.input.key.onPreviewKeyEvent
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import app.nimbus.android.ui.theme.Nimbus
import app.nimbus.android.ui.tv.*
import kotlinx.coroutines.delay
import kotlin.math.abs

/** Everything the controls show. The activity owns the engine and writes here; the overlay only reads. */
class PlayerUiState {
    var title by mutableStateOf("")
    var subtitle by mutableStateOf("")
    var position by mutableStateOf(0.0)
    var duration by mutableStateOf(0.0)
    var buffered by mutableStateOf(0.0)       // seconds loaded ahead (the lighter part of the seek bar)
    var previews by mutableStateOf<Previews?>(null)   // progress-bar preview pictures, once the server has made them
    var castAvailable by mutableStateOf(false)        // a Chromecast / Google TV is on the network (shows the Cast button)
    var castingTo by mutableStateOf<String?>(null)    // the TV's name while casting (this screen is the remote)
    var videoTop by mutableStateOf(0)         // px: phone held upright, the picture sits in the top third between these
    var videoBottom by mutableStateOf(0)
    var playing by mutableStateOf(false)
    var buffering by mutableStateOf(false)
    var hasNext by mutableStateOf(false)
    var local by mutableStateOf(false)
    var skipLabel by mutableStateOf<String?>(null)
    var skipAction: (() -> Unit)? = null
    var audio by mutableStateOf<List<TrackOption>>(emptyList())
    var subtitles by mutableStateOf<List<TrackOption>>(emptyList())
    var subSize by mutableStateOf("m")
    var subPos by mutableStateOf("normal")
    var subLook by mutableStateOf("original")   // "original" = File's own (a styled track keeps its look), "nimbus"
    // timing of the subtitle file showing now (Subtitles menu): only for files next to the video
    var subTimed by mutableStateOf(false)
    var subOffset by mutableStateOf(0.0)
    var subPersonal by mutableStateOf(false)    // the fix stays on this device (members, or a downloaded copy)
    var subSyncing by mutableStateOf(false)
    var subNote by mutableStateOf<String?>(null)
    // Find subtitles online (owner / admin)
    var canFindSubs by mutableStateOf(false)
    var subFind by mutableStateOf<List<app.nimbus.android.data.SubResult>>(emptyList())
    var subFindBusy by mutableStateOf(false)
    var subFindNote by mutableStateOf<String?>(null)
    var subFindLang by mutableStateOf("")
    // correcting Skip intro / Next episode times by hand (people who may edit the library), like the web's "Intro & credits"
    var canEditMarkers by mutableStateOf(false)
    var markerIntro by mutableStateOf<Pair<Double, Double>?>(null)
    var markerCredits by mutableStateOf<Double?>(null)
    var markerDraftStart by mutableStateOf<Double?>(null)
    var markerNote by mutableStateOf<String?>(null)
    var speed by mutableStateOf(1f)
    var fill by mutableStateOf(false)
    var qualityId by mutableStateOf("original")
    var qualities by mutableStateOf<List<app.nimbus.android.data.QualityOption>>(emptyList())
    var switching by mutableStateOf(false)    // waiting for the server to start a converted stream
    var sourceHeight by mutableStateOf(0)     // the file's own height (from /api/stream/qualities), 0 = unknown
    var converting by mutableStateOf(false)   // a converted stream that hasn't shown its first picture yet
    var playingHeight by mutableStateOf(0)    // what is on screen now (Auto changes it as it goes)
    var versions by mutableStateOf<List<app.nimbus.android.data.VideoVersion>>(emptyList())
    var isShow by mutableStateOf(false)
    var seekStep by mutableStateOf(10)
    var gestures by mutableStateOf(true)
    var shown by mutableStateOf(true)
    var sheet by mutableStateOf("")           // "", "subs", "audio", "more", "eps"
    var episodes by mutableStateOf<List<Episode>>(emptyList())
    var currentPath by mutableStateOf("")
    var art: (String?) -> String? = { it }
    var downloaded: (String?) -> Boolean = { false }
    var tabletopTop by mutableStateOf(0)      // px: on a half-folded phone the video ends here and controls go below
    // live upscaling (Upscaler.kt): this device's settings, whether the pass is running, and a line for the menu
    var upscaleMode by mutableStateOf("auto")
    var upscalePreset by mutableStateOf("auto")
    var upscaleWhen by mutableStateOf("charging")
    var upscaleActive by mutableStateOf(false)
    var upscaleNote by mutableStateOf<String?>(null)
    var animated by mutableStateOf(false)     // the title is animation (Auto picks the Animation preset)
}

interface PlayerActions {
    fun back()
    fun toggle()
    fun seekBy(seconds: Int)
    fun seekTo(seconds: Double)
    fun skip()
    fun next()
    /** the Cast button: pick a TV, or stop casting */
    fun cast() {}
    fun pickAudio(id: String)
    fun pickSubtitle(id: String?)
    fun setSubSize(v: String)
    fun setSubPos(v: String)
    /** "original" (File's own) or "nimbus". */
    fun setSubLook(v: String) {}
    /** Moves the subtitle showing now by [delta] seconds (positive = later). */
    fun nudgeSub(delta: Double) {}
    fun resetSub() {}
    fun autoSyncSub() {}
    fun findSubs(lang: String) {}
    fun downloadSub(r: app.nimbus.android.data.SubResult) {}
    fun setSpeed(v: Float)
    fun setFill(v: Boolean)
    fun setQuality(id: String)
    /** Plays another copy of the same film (Version section of the Quality menu). */
    fun pickVersion(path: String) {}
    /** Upscaling section of the Quality menu: key "mode" | "preset" | "when". Applies live, saved on this device. */
    fun setUpscale(key: String, value: String) {}
    /** "istart" | "iend" | "cstart" | "iclear" | "cclear" at the current position (saved on the server for everyone). */
    fun editMarker(what: String) {}
    fun brightness(delta: Float): Float
    fun volume(delta: Float): Float
    fun playEpisode(path: String)
    fun downloadEpisode(e: Episode)
}

/** "4K", "1080p", "720p"… for a picture height. */
internal fun resLabel(h: Int): String = when { h >= 1800 -> "4K"; h >= 1000 -> "1080p"; h >= 700 -> "720p"; h >= 560 -> "576p"; h > 0 -> "${h}p"; else -> "" }

/** What the Quality button and the badge at the top right say: "4K", "Auto · 720p", "1080p (converting)". */
internal fun qualityBadge(ui: PlayerUiState): String = qualityBadgeBase(ui) + if (ui.upscaleActive) " · ✦ Upscaled" else ""

private fun qualityBadgeBase(ui: PlayerUiState): String = when {
    ui.local -> "Downloaded"
    ui.qualityId == "original" -> resLabel(ui.sourceHeight).ifEmpty { resLabel(ui.playingHeight) }.ifEmpty { "Original" }
    ui.qualityId == "auto" -> "Auto" + resLabel(ui.playingHeight).let { if (it.isEmpty()) "" else " · $it" } + if (ui.converting || ui.switching) " (converting)" else ""
    ui.qualityId == "highest" -> "Highest" + resLabel(ui.playingHeight).let { if (it.isEmpty()) "" else " · $it" }
    else -> (ui.qualities.firstOrNull { it.id == ui.qualityId }?.label?.takeIf { it.isNotBlank() } ?: if (ui.qualityId == "saver") "Data saver" else ui.qualityId) +
        if (ui.converting || ui.switching) " (converting)" else ""
}

internal fun clock(s: Double): String {
    val t = s.toLong().coerceAtLeast(0)
    return if (t >= 3600) "%d:%02d:%02d".format(t / 3600, t % 3600 / 60, t % 60) else "%d:%02d".format(t / 60, t % 60)
}

/** How big the controls are. Phones in landscape get the smallest set, unfolded foldables and tablets a little more, TV the most. */
private data class Sizes(
    val big: Int, val bigIcon: Int, val side: Int, val sideIcon: Int, val gap: Int,
    val barIcon: Int, val barText: Int, val barPadH: Int, val barPadV: Int, val title: Int, val sub: Int, val edge: Int, val skipText: Int, val time: Int = 12,
)
private val PhoneSizes = Sizes(big = 56, bigIcon = 30, side = 40, sideIcon = 24, gap = 30, barIcon = 20, barText = 12, barPadH = 9, barPadV = 10, title = 15, sub = 12, edge = 14, skipText = 14)
private val TabletSizes = Sizes(big = 64, bigIcon = 34, side = 46, sideIcon = 28, gap = 36, barIcon = 22, barText = 13, barPadH = 11, barPadV = 10, title = 16, sub = 13, edge = 18, skipText = 15, time = 13)
private val TvSizes = Sizes(big = 72, bigIcon = 44, side = 52, sideIcon = 30, gap = 36, barIcon = 22, barText = 13, barPadH = 12, barPadV = 10, title = 16, sub = 13, edge = 18, skipText = 15, time = 13)
private val LocalSizes = androidx.compose.runtime.staticCompositionLocalOf { PhoneSizes }

@Composable
private fun RoundIcon(icon: ImageVector, label: String, big: Boolean = false, modifier: Modifier = Modifier, onClick: () -> Unit) {
    val src = remember { MutableInteractionSource() }
    val focused by src.collectIsFocusedAsState()
    val z = LocalSizes.current
    Box(
        modifier.size((if (big) z.big else z.side).dp).clip(CircleShape).background(if (focused) Color.White else if (big) Color(0x33FFFFFF) else Color.Transparent)
            .clickable(interactionSource = src, indication = null, onClick = onClick),
        contentAlignment = Alignment.Center,
    ) { Icon(icon, label, tint = if (focused) Color(0xFF0F1218) else Color.White, modifier = Modifier.size((if (big) z.bigIcon else z.sideIcon).dp)) }
}

/** −0.5 −0.1 [+0.00 s] +0.1 +0.5 and Reset: moves the subtitle showing now (later = positive, like the web and Mac). */
@OptIn(androidx.compose.foundation.layout.ExperimentalLayoutApi::class)
@Composable
private fun SubTiming(offset: Double, act: PlayerActions) {
    val label = (if (offset > 0) "+" else if (offset < 0) "−" else "") + "%.2f s".format(kotlin.math.abs(offset))
    @Composable fun step(t: String, d: Double) = Text(t, color = Color.White, fontSize = 13.sp, fontWeight = FontWeight.SemiBold,
        modifier = Modifier.clip(RoundedCornerShape(50)).background(Color(0x1FFFFFFF)).clickable { act.nudgeSub(d) }.padding(horizontal = 10.dp, vertical = 7.dp), maxLines = 1)
    androidx.compose.foundation.layout.FlowRow(Modifier.padding(horizontal = 14.dp, vertical = 6.dp), horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
        step("−0.5", -0.5); step("−0.1", -0.1)
        Text(label, color = if (offset == 0.0) Nimbus.Dim else Nimbus.Sky, fontSize = 13.sp, fontWeight = FontWeight.Bold, modifier = Modifier.padding(horizontal = 4.dp))
        step("+0.1", 0.1); step("+0.5", 0.5)
        if (offset != 0.0) Text("Reset", color = Nimbus.Dim, fontSize = 13.sp, modifier = Modifier.clip(RoundedCornerShape(50)).clickable { act.resetSub() }.padding(horizontal = 8.dp, vertical = 7.dp))
    }
    Text("Subtitles too early? Press +. Too late? Press −.", Modifier.padding(horizontal = 14.dp), color = Nimbus.Faint, fontSize = 11.sp)
}

@Composable
private fun SubResultRow(title: String, detail: String, onClick: () -> Unit) {
    val src = remember { MutableInteractionSource() }
    val focused by src.collectIsFocusedAsState()
    Column(Modifier.fillMaxWidth().clip(RoundedCornerShape(10.dp)).background(if (focused) Color(0x33FFFFFF) else Color.Transparent).clickable(interactionSource = src, indication = null, onClick = onClick).padding(horizontal = 14.dp, vertical = 8.dp)) {
        Text(title, color = Color.White, fontSize = 13.sp, maxLines = 2, overflow = TextOverflow.Ellipsis)
        Text(detail, color = Nimbus.Faint, fontSize = 11.sp, maxLines = 1, overflow = TextOverflow.Ellipsis)
    }
}

/**
 * The seek bar, drawn like the web player's: a rounded track (white 25%), the buffered part lighter (white 35%),
 * the played part in the accent gradient, and a small white thumb with an accent ring that grows while you drag.
 * While dragging, a bubble above the thumb shows the time you would jump to, with a rounded preview picture of that
 * moment above it once the server has made them. The track is 6dp thick and the touch area finger-sized (44dp).
 */
@Composable
private fun SeekBar(fraction: Float, buffered: Float, modifier: Modifier = Modifier, label: (Float) -> String, onScrub: (Float) -> Unit, onDone: () -> Unit,
                    previews: Previews? = null, duration: Double = 0.0) {
    var w by remember { mutableStateOf(1f) }
    var dragging by remember { mutableStateOf(false) }
    val scrubNow by androidx.compose.runtime.rememberUpdatedState(onScrub)
    val doneNow by androidx.compose.runtime.rememberUpdatedState(onDone)
    val f = fraction.coerceIn(0f, 1f)
    val b = buffered.coerceIn(f, 1f)
    val thumb by androidx.compose.animation.core.animateDpAsState(if (dragging) 18.dp else 14.dp, androidx.compose.animation.core.tween(150), label = "thumb")
    val track by androidx.compose.animation.core.animateDpAsState(if (dragging) 8.dp else 6.dp, androidx.compose.animation.core.tween(150), label = "track")
    val thumbPx = with(LocalDensity.current) { thumb.toPx() }
    val gapPx = with(LocalDensity.current) { 10.dp.roundToPx() }
    val fill = Brush.horizontalGradient(listOf(Nimbus.Sky, Nimbus.Blue))
    Box(
        modifier.height(44.dp).onSizeChanged { w = it.width.toFloat().coerceAtLeast(1f) }
            .pointerInput(Unit) { detectTapGestures { o -> scrubNow((o.x / w).coerceIn(0f, 1f)); doneNow() } }
            .pointerInput(Unit) {
                detectHorizontalDragGestures(
                    onDragStart = { o -> dragging = true; scrubNow((o.x / w).coerceIn(0f, 1f)) },
                    onDragEnd = { dragging = false; doneNow() }, onDragCancel = { dragging = false; doneNow() },
                ) { change, _ -> scrubNow((change.position.x / w).coerceIn(0f, 1f)); change.consume() }
            },
        contentAlignment = Alignment.CenterStart,
    ) {
        Box(Modifier.fillMaxWidth().height(track).clip(RoundedCornerShape(50)).background(Color(0x40FFFFFF)))
        if (b > 0f) Box(Modifier.fillMaxWidth(b).height(track).clip(RoundedCornerShape(50)).background(Color(0x59FFFFFF)))
        if (f > 0f) Box(Modifier.fillMaxWidth(f).height(track).clip(RoundedCornerShape(50)).background(fill))
        Box(
            Modifier.offset { IntOffset((f * w - thumbPx / 2f).toInt().coerceIn(0, (w - thumbPx).toInt().coerceAtLeast(0)), 0) }.size(thumb)
                .border(3.dp, Nimbus.Blue.copy(alpha = if (dragging) 0.7f else 0.55f), CircleShape).padding(3.dp).background(Color.White, CircleShape),
        )
        if (dragging) Text(
            label(f),
            Modifier.layout { m, _ ->
                val p = m.measure(Constraints())
                layout(0, 0) { p.place((f * w - p.width / 2f).toInt().coerceIn(0, (w - p.width).toInt().coerceAtLeast(0)), -p.height - gapPx) }
            }.background(Nimbus.Bg.copy(alpha = 0.9f), RoundedCornerShape(6.dp)).padding(horizontal = 8.dp, vertical = 4.dp),
            color = Color.White, fontSize = 13.sp, fontWeight = FontWeight.SemiBold, maxLines = 1,
        )
        if (dragging && previews != null && duration > 0) {
            val lift = with(LocalDensity.current) { 34.dp.roundToPx() }
            ScrubPreview(previews, f * duration, Modifier.layout { m, c ->
                val p = m.measure(Constraints())
                layout(0, 0) { p.place((f * w - p.width / 2f).toInt().coerceIn(0, (w - p.width).toInt().coerceAtLeast(0)), -p.height - gapPx - lift) }
            })
            // the small pointer under the picture, aimed at the exact spot on the bar
            val cw = with(LocalDensity.current) { 14.dp.toPx() }
            val ch = with(LocalDensity.current) { 7.dp.toPx() }
            val cgap = with(LocalDensity.current) { 5.dp.roundToPx() }
            androidx.compose.foundation.Canvas(Modifier.layout { m, _ ->
                val p = m.measure(Constraints.fixed(cw.toInt(), ch.toInt()))
                layout(0, 0) { p.place((f * w - cw / 2f).toInt().coerceIn(0, (w - cw).toInt().coerceAtLeast(0)), -gapPx - lift + cgap) }
            }) {
                val tri = androidx.compose.ui.graphics.Path().apply { moveTo(0f, 0f); lineTo(size.width, 0f); lineTo(size.width / 2f, size.height); close() }
                drawPath(tri, Color.White.copy(alpha = 0.92f))
            }
        }
    }
}

@Composable
private fun BarButton(icon: ImageVector, label: String, iconOnly: Boolean = false, key: String = label, modifier: Modifier = Modifier, onClick: () -> Unit) {
    val src = remember { MutableInteractionSource() }
    val focused by src.collectIsFocusedAsState()
    val z = LocalSizes.current
    Row(
        modifier.clip(RoundedCornerShape(10.dp)).background(if (focused) Color.White else Color.Transparent).tvFocusKey(key, "player").clickable(interactionSource = src, indication = null, onClick = onClick).padding(horizontal = z.barPadH.dp, vertical = z.barPadV.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        val c = if (focused) Color(0xFF0F1218) else Color.White
        if (iconOnly) Icon(icon, label, tint = c, modifier = Modifier.size(24.dp))
        else { Icon(icon, null, tint = c, modifier = Modifier.size(z.barIcon.dp)); Spacer(Modifier.width(6.dp)); Text(label, color = c, fontSize = z.barText.sp, fontWeight = FontWeight.SemiBold, maxLines = 1) }
    }
}

/** The Quality control: always shows the current mode as text in a small outlined badge (also when the other buttons are icons). */
@Composable
private fun QualityButton(text: String, modifier: Modifier = Modifier, onClick: () -> Unit) {
    val src = remember { MutableInteractionSource() }
    val focused by src.collectIsFocusedAsState()
    val z = LocalSizes.current
    val c = if (focused) Color(0xFF0F1218) else Color.White
    Row(
        modifier.clip(RoundedCornerShape(10.dp)).background(if (focused) Color.White else Color.Transparent).tvFocusKey("Quality", "player").clickable(interactionSource = src, indication = null, onClick = onClick)
            .padding(horizontal = z.barPadH.dp, vertical = z.barPadV.dp).semantics { contentDescription = "Quality: $text" }.testTag("Quality"),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Text(text, Modifier.widthIn(max = 170.dp).border(1.5.dp, c.copy(alpha = 0.85f), RoundedCornerShape(6.dp)).padding(horizontal = 7.dp, vertical = 2.dp), color = c, fontSize = z.barText.sp, fontWeight = FontWeight.Bold, maxLines = 1, overflow = TextOverflow.Ellipsis)  // "Auto · 720p · ✦ Upscaled" never pushes the other buttons off
    }
}

@Composable
private fun SheetRow(text: String, selected: Boolean, onClick: () -> Unit) {
    val src = remember { MutableInteractionSource() }
    val focused by src.collectIsFocusedAsState()
    Row(Modifier.fillMaxWidth().clip(RoundedCornerShape(10.dp)).background(if (focused) Color(0x33FFFFFF) else Color.Transparent).clickable(interactionSource = src, indication = null, onClick = onClick).padding(horizontal = 14.dp, vertical = 10.dp), verticalAlignment = Alignment.CenterVertically) {
        Text(text, Modifier.weight(1f), color = if (selected) Color.White else Nimbus.Dim, fontSize = 15.sp, lineHeight = 19.sp, fontWeight = if (selected) FontWeight.SemiBold else FontWeight.Normal, maxLines = 2, overflow = TextOverflow.Ellipsis)
        if (selected) Icon(Icons.Filled.Check, null, tint = Nimbus.Sky, modifier = Modifier.size(20.dp))
    }
}

@OptIn(androidx.compose.foundation.layout.ExperimentalLayoutApi::class)
@Composable
private fun Segments(options: List<Pair<String, String>>, value: String, onPick: (String) -> Unit) {
    // wraps onto a second line in the narrow side panel instead of running off its edge
    androidx.compose.foundation.layout.FlowRow(Modifier.padding(horizontal = 14.dp, vertical = 6.dp), horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
        options.forEach { (id, label) ->
            val sel = id == value
            Text(label, color = if (sel) Color(0xFF0F1218) else Color.White, fontSize = 13.sp, fontWeight = FontWeight.SemiBold,
                modifier = Modifier.clip(RoundedCornerShape(50)).background(if (sel) Color.White else Color(0x1FFFFFFF)).clickable { onPick(id) }.padding(horizontal = 11.dp, vertical = 7.dp), maxLines = 1)
        }
    }
}

/**
 * Nimbus player controls, drawn over whichever engine is playing.
 * Casting: a "Playing on <TV>" card sits over the (paused) picture; the controls drive the TV.
 * Touch: tap shows/hides, double-tap a side skips, drag sideways scrubs, drag up/down on the left = brightness, right = volume.
 * Remote / keyboard: every control is focusable (white when focused).
 */
@Composable
fun PlayerOverlay(ui: PlayerUiState, act: PlayerActions) {
    var shown by ui::shown
    var sheet by ui::sheet
    var scrub by remember { mutableStateOf<Double?>(null) }
    var hud by remember { mutableStateOf<String?>(null) }
    var poke by remember { mutableStateOf(0) }
    val density = LocalDensity.current
    val cfg = androidx.compose.ui.platform.LocalConfiguration.current
    val z = when {
        (cfg.uiMode and android.content.res.Configuration.UI_MODE_TYPE_MASK) == android.content.res.Configuration.UI_MODE_TYPE_TELEVISION -> TvSizes
        minOf(cfg.screenWidthDp, cfg.screenHeightDp) < 500 -> PhoneSizes
        else -> TabletSizes
    }
    LaunchedEffect(shown, poke, ui.playing, sheet) { if (shown && ui.playing && sheet.isEmpty()) { delay(3500); shown = false } }
    LaunchedEffect(hud) { if (hud != null && scrub == null) { delay(700); hud = null } }
    // TV: closing a panel puts focus back on the button it belongs to (also when the Menu key opened it)
    val lastSheet = remember { arrayOf("") }
    val skipFocus = remember { androidx.compose.ui.focus.FocusRequester() }; val playFocus = remember { androidx.compose.ui.focus.FocusRequester() }; val seekFocus = remember { androidx.compose.ui.focus.FocusRequester() }
    LaunchedEffect(sheet) {
        val button = when (sheet) { "subs", "subfind" -> "Subtitles"; "audio" -> "Audio"; "more" -> "Quality"; "eps" -> "Episodes"; else -> null }
        if (button != null) TvFocus.focused("player", button) else if (lastSheet[0].isNotEmpty()) TvFocus.restore("player")
        lastSheet[0] = sheet
    }

    androidx.compose.runtime.CompositionLocalProvider(LocalSizes provides z) {
    Box(Modifier.fillMaxSize().onPreviewKeyEvent { poke++; false }) {      // moving around with a remote keeps the controls up
        // gestures live under the controls
        Box(Modifier.fillMaxSize()
            .pointerInput(ui.seekStep) {
                detectTapGestures(
                    onTap = { if (sheet.isNotEmpty()) sheet = "" else shown = !shown; poke++ },
                    onDoubleTap = { o ->
                        val third = size.width / 3f
                        when { o.x < third -> { act.seekBy(-ui.seekStep); hud = "−${ui.seekStep}s" }; o.x > third * 2 -> { act.seekBy(ui.seekStep); hud = "+${ui.seekStep}s" }; else -> act.toggle() }
                    },
                )
            }
            .pointerInput(ui.gestures, ui.duration) {
                if (!ui.gestures) return@pointerInput
                var mode = 0; var startX = 0f; var from = 0.0
                detectDragGestures(
                    onDragStart = { o -> mode = 0; startX = o.x; from = ui.position },
                    onDragEnd = { if (mode == 1) scrub?.let { act.seekTo(it) }; scrub = null; mode = 0 },
                    onDragCancel = { scrub = null; mode = 0 },
                ) { change, drag ->
                    if (mode == 0) mode = if (abs(drag.x) > abs(drag.y)) 1 else if (startX < size.width / 2f) 2 else 3
                    when (mode) {
                        1 -> if (ui.duration > 0) { val to = ((scrub ?: from) + drag.x / size.width * minOf(ui.duration, 600.0)).coerceIn(0.0, ui.duration); scrub = to; hud = clock(to) + "  /  " + clock(ui.duration) }
                        2 -> hud = "Brightness ${(act.brightness(-drag.y / size.height * 1.2f) * 100).toInt()}%"
                        3 -> hud = "Volume ${(act.volume(-drag.y / size.height * 1.2f) * 100).toInt()}%"
                    }
                    change.consume()
                }
            })

        if (ui.buffering) CircularProgressIndicator(Modifier.align(Alignment.Center).size(46.dp), color = Color.White, strokeWidth = 3.dp)
        hud?.let { Text(it, Modifier.align(Alignment.TopCenter).safeDrawingPadding().padding(top = 70.dp).background(Color(0xB3000000), RoundedCornerShape(50)).padding(horizontal = 16.dp, vertical = 8.dp), color = Color.White, fontWeight = FontWeight.Bold, fontSize = 15.sp) }

        AnimatedVisibility(shown, enter = fadeIn(), exit = fadeOut(), modifier = Modifier.fillMaxSize()) {
            val top = with(density) { ui.tabletopTop.toDp() }
            // phone held upright: the picture is in the top third, the buttons sit on it and the bar right under it
            val portrait = ui.videoBottom > 0 && ui.tabletopTop == 0
            val vTop = with(density) { ui.videoTop.toDp() }; val vBot = with(density) { ui.videoBottom.toDp() }
            Box(Modifier.fillMaxSize().background(Brush.verticalGradient(0f to Color(0xB3000000), 0.25f to Color.Transparent, 0.6f to Color.Transparent, 1f to Color(0xCC000000)))) {
                Row(Modifier.align(Alignment.TopStart).fillMaxWidth().safeDrawingPadding().tvSafe(8, 6).padding(horizontal = 8.dp, vertical = 6.dp), verticalAlignment = Alignment.CenterVertically) {
                    RoundIcon(Icons.AutoMirrored.Filled.ArrowBack, "Back") { act.back() }
                    Column(Modifier.weight(1f).padding(horizontal = 6.dp)) {
                        Text(ui.title, color = Color.White, fontWeight = FontWeight.Bold, fontSize = z.title.sp, maxLines = 1, overflow = TextOverflow.Ellipsis)
                        if (ui.subtitle.isNotBlank()) Text(ui.subtitle, color = Nimbus.Dim, fontSize = z.sub.sp, maxLines = 1, overflow = TextOverflow.Ellipsis)
                    }
                    // the resolution badge at the top right opens the same Quality menu as the button in the bar
                    val badge = qualityBadge(ui)
                    Text(badge, Modifier.padding(end = 8.dp).clip(RoundedCornerShape(6.dp)).background(Color(0x33000000)).border(1.dp, Color(0x99FFFFFF), RoundedCornerShape(6.dp))
                        .focusProperties { canFocus = false }.clickable { sheet = "more" }.padding(horizontal = 8.dp, vertical = 3.dp).testTag("qualityBadge"),
                        color = Color.White, fontSize = 12.sp, fontWeight = FontWeight.Bold, maxLines = 1)
                }
                // wide screens: transport controls sit in the bar (left), like the web player. Upright or half-folded: big buttons on the picture
                val wideBar = !portrait && ui.tabletopTop == 0
                if (!wideBar) Row(Modifier.align(if (ui.tabletopTop > 0 || portrait) Alignment.TopCenter else Alignment.Center).padding(top = if (ui.tabletopTop > 0) top + 24.dp else if (portrait) ((vTop + vBot) / 2 - (z.big / 2).dp).coerceAtLeast(0.dp) else 0.dp), horizontalArrangement = Arrangement.spacedBy(z.gap.dp), verticalAlignment = Alignment.CenterVertically) {
                    RoundIcon(Icons.Filled.Replay10, "Back ${ui.seekStep} seconds") { act.seekBy(-ui.seekStep); poke++ }
                    RoundIcon(if (ui.playing) Icons.Filled.Pause else Icons.Filled.PlayArrow, if (ui.playing) "Pause" else "Play", big = true) { act.toggle(); poke++ }
                    RoundIcon(Icons.Filled.Forward10, "Forward ${ui.seekStep} seconds") { act.seekBy(ui.seekStep); poke++ }
                }
                Column(Modifier.then(if (portrait) Modifier.align(Alignment.TopCenter).padding(top = vBot + 4.dp) else Modifier.align(Alignment.BottomCenter).safeDrawingPadding()).fillMaxWidth().tvSafe(z.edge, 4).padding(horizontal = z.edge.dp, vertical = 4.dp)) {
                    val pos = scrub ?: ui.position
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        SeekBar(
                            if (ui.duration > 0) (pos / ui.duration).toFloat() else 0f, if (ui.duration > 0) (ui.buffered / ui.duration).toFloat() else 0f,
                            Modifier.weight(1f).padding(end = if (wideBar) 0.dp else 12.dp)
                                // TV: the bar takes focus (Left / Right skip). Down from it is Play/Pause; Up is Skip intro when that is offered, else the Back arrow
                                .then(if (wideBar) Modifier.focusProperties { down = playFocus; if (ui.skipLabel != null && sheet.isEmpty()) up = skipFocus } else Modifier)
                                .focusRequester(seekFocus)
                                .tvSeek(ui.seekStep) { act.seekBy(it); poke++ }.testTag("seek"), label = { v -> clock(v * ui.duration) },
                            onScrub = { v -> scrub = v * ui.duration; poke++ }, onDone = { scrub?.let { act.seekTo(it) }; scrub = null },
                            previews = ui.previews, duration = ui.duration,
                        )
                        if (!wideBar) Text(clock((ui.duration - pos).coerceAtLeast(0.0)), color = Color.White, fontSize = z.time.sp, textAlign = androidx.compose.ui.text.style.TextAlign.End, modifier = Modifier.widthIn(min = 44.dp))
                    }
                    val quality = qualityBadge(ui)
                    if (wideBar) Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                        // left: play, back, forward, time. right: episodes, next, subtitles, audio, quality, picture size
                        BarButton(if (ui.playing) Icons.Filled.Pause else Icons.Filled.PlayArrow, if (ui.playing) "Pause" else "Play", true, key = "PlayPause", modifier = Modifier.tvInitialFocus().focusRequester(playFocus)) { act.toggle(); poke++ }      // TV: focus starts here
                        BarButton(Icons.Filled.Replay10, "Back ${ui.seekStep} seconds", true) { act.seekBy(-ui.seekStep); poke++ }
                        BarButton(Icons.Filled.Forward10, "Forward ${ui.seekStep} seconds", true) { act.seekBy(ui.seekStep); poke++ }
                        Text(clock(pos) + "  /  " + clock(ui.duration), Modifier.padding(start = 8.dp), color = Color.White, fontSize = z.time.sp, maxLines = 1)
                        Spacer(Modifier.weight(1f))
                        val labelRoom = if (ui.episodes.size > 1 && ui.hasNext) 1040 else 900
                        val icons = (cfg.screenWidthDp < labelRoom) || (cfg.fontScale > 1.15f)      // a phone on its side has no room for words (all six labels need ~1040dp)
                        // series: Next episode is always the last button, Episodes just before it
                        BarButton(Icons.Outlined.AspectRatio, if (ui.fill) "Fill" else "Fit", icons, key = "Fit") { act.setFill(!ui.fill); poke++ }
                        QualityButton(quality) { sheet = "more" }
                        BarButton(Icons.Outlined.Subtitles, "Subtitles", icons) { sheet = "subs" }
                        BarButton(Icons.Outlined.GraphicEq, "Audio", icons) { sheet = "audio" }
                        if (ui.episodes.size > 1) BarButton(Icons.Outlined.VideoLibrary, "Episodes", icons) { sheet = "eps" }
                        if (ui.hasNext) BarButton(Icons.Filled.SkipNext, "Next episode", icons) { act.next() }
                        if (ui.castAvailable || ui.castingTo != null) BarButton(if (ui.castingTo != null) Icons.Filled.CastConnected else Icons.Outlined.Cast, if (ui.castingTo != null) "Stop casting" else "Cast", icons) { act.cast() }
                    } else Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceEvenly, verticalAlignment = Alignment.CenterVertically) {
                        BarButton(Icons.Outlined.AspectRatio, if (ui.fill) "Fill" else "Fit", true) { act.setFill(!ui.fill); poke++ }
                        QualityButton(quality) { sheet = "more" }
                        BarButton(Icons.Outlined.Subtitles, "Subtitles", true) { sheet = "subs" }
                        BarButton(Icons.Outlined.GraphicEq, "Audio", true) { sheet = "audio" }
                        if (ui.episodes.size > 1) BarButton(Icons.Outlined.VideoLibrary, "Episodes", true) { sheet = "eps" }
                        if (ui.hasNext) BarButton(Icons.Filled.SkipNext, "Next episode", true) { act.next() }
                        if (ui.castAvailable || ui.castingTo != null) BarButton(if (ui.castingTo != null) Icons.Filled.CastConnected else Icons.Outlined.Cast, if (ui.castingTo != null) "Stop casting" else "Cast", true) { act.cast() }
                    }
                }
            }
        }

        // casting: this screen is the TV's remote
        ui.castingTo?.let { tv ->
            Row(
                Modifier.align(Alignment.Center).clip(RoundedCornerShape(22.dp)).background(Nimbus.Bg.copy(alpha = 0.85f)).padding(horizontal = 22.dp, vertical = 16.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                androidx.compose.material3.Icon(Icons.Filled.CastConnected, null, tint = Color.White, modifier = Modifier.size(34.dp))
                Column(Modifier.padding(start = 14.dp)) {
                    Text("Playing on $tv", color = Color.White, fontSize = 17.sp, fontWeight = FontWeight.SemiBold)
                    Text("This screen is the remote", color = Color.White.copy(alpha = 0.7f), fontSize = 13.sp)
                }
            }
        }

        // Skip intro / Next episode: always visible when offered, sits above the seek bar
        if (sheet.isEmpty()) ui.skipLabel?.let { label ->
            val src = remember { MutableInteractionSource() }
            // glides down when the controls fade away instead of jumping
            val lift by androidx.compose.animation.core.animateDpAsState(if (shown) (z.barPadV * 2 + 84).dp else 28.dp, androidx.compose.animation.core.tween(220), label = "skip")
            val upright = ui.videoBottom > 0 && ui.tabletopTop == 0
            val below = with(density) { ui.videoBottom.toDp() } + if (shown) 106.dp else 12.dp
            Text(label, Modifier.focusRequester(skipFocus).then(if (shown && !upright) Modifier.focusProperties { down = seekFocus } else Modifier).then(if (upright) Modifier.align(Alignment.TopEnd).padding(top = below) else Modifier.align(Alignment.BottomEnd).safeDrawingPadding().padding(bottom = lift)).tvPad(end = 24, bottom = 24).padding(end = 24.dp).clip(RoundedCornerShape(10.dp)).background(Color.White)
                .clickable(interactionSource = src, indication = null) { act.skip() }.padding(horizontal = 16.dp, vertical = 10.dp), color = Color(0xFF0F1218), fontWeight = FontWeight.Bold, fontSize = z.skipText.sp)
        }

        // Episodes slides over the right edge. Subtitles, Audio and Quality are small menus above their buttons:
        // as wide and tall as what is in them (at most 70% of the height, then they scroll)
        if (sheet.isNotEmpty()) Box(Modifier.fillMaxSize().background(if (sheet == "eps") Color(0x66000000) else Color(0x26000000)).focusProperties { canFocus = false }.clickable(interactionSource = remember { MutableInteractionSource() }, indication = null) { sheet = "" }) {
            val upright = ui.videoBottom > 0 && ui.tabletopTop == 0
            val menu = RoundedCornerShape(14.dp)
            Column(
                (if (sheet != "eps") Modifier.align(Alignment.BottomEnd).safeDrawingPadding().tvPad(end = 30, bottom = 23).padding(end = z.edge.dp, start = z.edge.dp, bottom = if (upright) 12.dp else (z.barPadV * 2 + 76).dp, top = if (upright) 12.dp else 76.dp)  /* never covers the title or its own quality badge at the top */
                    .width(if (sheet == "audio") 240.dp else 280.dp).heightIn(max = (cfg.screenHeightDp * 0.7f).dp).clip(menu).background(Color(0xF7151920)).border(1.dp, Color(0x1FFFFFFF), menu)
                // phone held upright: a bottom sheet of modest height instead of a side panel
                else if (upright) Modifier.align(Alignment.BottomCenter).fillMaxWidth().heightIn(max = (cfg.screenHeightDp * 0.55f).dp)
                    .background(Color(0xF7151920), RoundedCornerShape(topStart = 18.dp, topEnd = 18.dp)).safeDrawingPadding()
                else Modifier.align(Alignment.CenterEnd).fillMaxHeight().width(320.dp).background(Color(0xF2151920)).safeDrawingPadding().tvPad(top = 13, bottom = 13, end = 40))
                    .tvTrap().tvEnter(sheet)      // TV: focus goes into the menu and stays there until Back
                    .focusProperties { canFocus = false }.clickable(interactionSource = remember { MutableInteractionSource() }, indication = null) { }.verticalScroll(rememberScrollState()).padding(vertical = if (sheet == "eps") 14.dp else 6.dp),
            ) {
                @Composable fun head(t: String) = Text(t.uppercase(), Modifier.padding(start = 14.dp, top = 10.dp, bottom = 6.dp), color = Nimbus.Faint, fontSize = 11.sp, fontWeight = FontWeight.Bold, letterSpacing = 1.sp)
                when (sheet) {
                    "eps" -> {
                        var season by remember { mutableStateOf(ui.episodes.firstOrNull { it.videoPath == ui.currentPath }?.season ?: ui.episodes.firstOrNull()?.season ?: 1) }
                        val seasons = ui.episodes.map { it.season }.distinct().sortedBy { if (it == 0) Int.MAX_VALUE else it }
                        var pick by remember { mutableStateOf(false) }
                        Row(Modifier.padding(horizontal = 14.dp, vertical = 4.dp).clip(RoundedCornerShape(10.dp)).background(Color(0x1FFFFFFF)).clickable { pick = !pick }.padding(horizontal = 12.dp, vertical = 8.dp), verticalAlignment = Alignment.CenterVertically) {
                            Text(if (season == 0) "Specials" else "Season $season", color = Color.White, fontWeight = FontWeight.Bold, fontSize = 14.sp)
                            if (seasons.size > 1) Icon(Icons.Filled.ArrowDropDown, null, tint = Color.White, modifier = Modifier.size(20.dp))
                        }
                        if (pick && seasons.size > 1) seasons.forEach { sn -> SheetRow(if (sn == 0) "Specials" else "Season $sn", sn == season) { season = sn; pick = false } }
                        else ui.episodes.filter { it.season == season }.forEach { e ->
                            val cur = e.videoPath == ui.currentPath
                            val src = remember(e.id) { MutableInteractionSource() }
                            val focused by src.collectIsFocusedAsState()
                            Row(Modifier.fillMaxWidth().padding(horizontal = 8.dp, vertical = 2.dp).clip(RoundedCornerShape(10.dp)).background(if (focused) Color(0x33FFFFFF) else if (cur) Color(0x1AFFFFFF) else Color.Transparent)
                                .tvInitialFocus(enabled = cur).clickable(interactionSource = src, indication = null, enabled = e.videoPath != null) { e.videoPath?.let { act.playEpisode(it) }; sheet = "" }.padding(6.dp), verticalAlignment = Alignment.Top) {
                                Box(Modifier.width(96.dp).height(54.dp).clip(RoundedCornerShape(6.dp)).background(Color(0x22FFFFFF))) {
                                    coil.compose.AsyncImage(model = ui.art(e.thumb), contentDescription = null, contentScale = androidx.compose.ui.layout.ContentScale.Crop, modifier = Modifier.fillMaxSize())
                                    if (cur) Box(Modifier.align(Alignment.BottomStart).fillMaxWidth().height(3.dp).background(Nimbus.Accent))
                                }
                                Spacer(Modifier.width(10.dp))
                                Column(Modifier.weight(1f)) {
                                    Text(e.title.ifBlank { "Episode ${e.episode}" }, color = if (cur) Color.White else Color(0xFFE6E9EF), fontWeight = FontWeight.SemiBold, fontSize = 13.sp, maxLines = 1, overflow = TextOverflow.Ellipsis)
                                    Text("E${e.episode}" + (e.runtime?.takeIf { it > 0 }?.let { " · $it min" } ?: ""), color = Nimbus.Faint, fontSize = 11.sp)
                                    if (e.description.isNotBlank()) Text(e.description, color = Nimbus.Dim, fontSize = 11.sp, lineHeight = 14.sp, maxLines = 2, overflow = TextOverflow.Ellipsis)
                                }
                                if (e.videoPath != null) Icon(if (ui.downloaded(e.videoPath)) Icons.Filled.Check else Icons.Outlined.FileDownload, "Download", tint = Nimbus.Dim, modifier = Modifier.padding(top = 2.dp).size(32.dp).clip(CircleShape).clickable { act.downloadEpisode(e) }.padding(6.dp))
                            }
                        }
                    }
                    "subs" -> {
                        head("Subtitles")
                        SheetRow("Off", ui.subtitles.none { it.selected }) { act.pickSubtitle(null) }
                        ui.subtitles.forEach { t -> SheetRow(t.label, t.selected) { act.pickSubtitle(t.id) } }
                        if (ui.subtitles.isEmpty()) Text("This file has no subtitle tracks.", Modifier.padding(14.dp), color = Nimbus.Dim, fontSize = 13.sp)
                        if (ui.canFindSubs) SheetRow("Find subtitles online…", false) {
                            if (ui.subFindLang.isEmpty()) act.findSubs(java.util.Locale.getDefault().language.ifBlank { "en" })
                            sheet = "subfind"
                        }
                        if (ui.subtitles.any { it.selected } && !ui.subtitles.any { it.selected && it.id.startsWith("pic:") }) {
                            head("Timing")
                            if (ui.subTimed) {
                                SubTiming(ui.subOffset, act)
                                Text(if (ui.subPersonal) "Just for you, on this device." else "Saved for everyone who watches this.",
                                    Modifier.padding(horizontal = 14.dp, vertical = 2.dp), color = Nimbus.Faint, fontSize = 11.sp)
                                SheetRow(if (ui.subSyncing) "Listening to the audio…" else "✨ Sync automatically", false) { if (!ui.subSyncing) act.autoSyncSub() }
                                ui.subNote?.let { Text(it, Modifier.padding(horizontal = 14.dp, vertical = 2.dp), color = if (it.startsWith("✓")) Nimbus.Sky else Nimbus.Dim, fontSize = 11.sp) }
                            } else Text("Timing can be changed for subtitle files, not for subtitles inside the video.", Modifier.padding(horizontal = 14.dp, vertical = 4.dp), color = Nimbus.Faint, fontSize = 11.sp)
                        }
                        head("Style"); Segments(listOf("original" to "File's own", "nimbus" to "Nimbus"), ui.subLook) { act.setSubLook(it) }
                        head("Size"); Segments(listOf("s" to "Small", "m" to "Medium", "l" to "Large", "xl" to "XL"), ui.subSize) { act.setSubSize(it) }
                        head("Position"); Segments(listOf("low" to "Low", "normal" to "Normal", "high" to "High"), ui.subPos) { act.setSubPos(it) }
                    }
                    "subfind" -> {
                        head("Find subtitles")
                        val mine = java.util.Locale.getDefault().language.ifBlank { "en" }
                        val langs = listOf(mine, "en").distinct().map { it to (java.util.Locale(it).displayLanguage.ifBlank { it.uppercase() }) }
                        Segments(langs, ui.subFindLang) { act.findSubs(it) }
                        if (ui.subFindBusy) Row(Modifier.padding(14.dp), verticalAlignment = Alignment.CenterVertically) {
                            androidx.compose.material3.CircularProgressIndicator(Modifier.size(16.dp), color = Color.White, strokeWidth = 2.dp)
                            Spacer(Modifier.width(10.dp))
                            Text(ui.subFindNote ?: "Searching…", color = Nimbus.Dim, fontSize = 13.sp)
                        } else ui.subFindNote?.let { Text(it, Modifier.padding(14.dp), color = Nimbus.Dim, fontSize = 13.sp) }
                        if (!ui.subFindBusy) ui.subFind.forEach { r ->
                            val tags = listOfNotNull(r.language, if (r.hashMatch || r.synced) "matches this file" else null, if (r.hi) "SDH" else null, r.provider.takeIf { it.isNotBlank() }).joinToString(" · ")
                            SubResultRow(r.release.ifBlank { r.language }, tags) { act.downloadSub(r) }
                        }
                        SheetRow("Back", false) { sheet = "subs" }
                    }
                    "audio" -> {
                        head("Audio")
                        ui.audio.forEach { t -> SheetRow(t.label, t.selected) { act.pickAudio(t.id) } }
                        if (ui.audio.isEmpty()) Text("One audio track.", Modifier.padding(14.dp), color = Nimbus.Dim, fontSize = 13.sp)
                    }
                    else -> {
                        if (ui.local) { head("Quality"); Text("Playing the copy on this device.", Modifier.padding(14.dp), color = Nimbus.Dim, fontSize = 13.sp) }
                        else {
                            // Version: the same film on another device / in another quality (only when there is a choice)
                            if (ui.versions.size > 1) {
                                head("Version")
                                ui.versions.forEach { v -> SheetRow(v.label + if (v.online) "" else "  ·  offline", v.videoPath == ui.currentPath) { if (v.online && v.videoPath != ui.currentPath) act.pickVersion(v.videoPath); sheet = "" } }
                            }
                            head("Convert to")
                            val steps = ui.qualities.filter { !it.direct && it.id != "auto" }
                            // all of these switch at the next few seconds of video without stopping (one adaptive stream)
                            if (steps.isNotEmpty()) {
                                SheetRow("Auto  ·  adapts to your connection", ui.qualityId == "auto") { if (ui.qualityId != "auto") act.setQuality("auto"); sheet = "" }
                                SheetRow("Highest available", ui.qualityId == "highest") { if (ui.qualityId != "highest") act.setQuality("highest"); sheet = "" }
                                steps.forEach { q -> SheetRow((if (q.id == "saver") "Data saver" else q.label) + (if (q.detail.isNotBlank()) "  ·  " + q.detail else ""), ui.qualityId == q.id) { if (ui.qualityId != q.id) act.setQuality(q.id); sheet = "" } }
                            } else Text("This file can't be converted here.", Modifier.padding(horizontal = 14.dp, vertical = 6.dp), color = Nimbus.Faint, fontSize = 11.sp)
                            val src = resLabel(ui.sourceHeight)
                            SheetRow("Original file" + (if (src.isNotEmpty()) "  ·  $src" else ""), ui.qualityId == "original") { if (ui.qualityId != "original") act.setQuality("original"); sheet = "" }
                            Text("The default is in Settings → Streaming quality.", Modifier.padding(horizontal = 14.dp, vertical = 6.dp), color = Nimbus.Faint, fontSize = 11.sp)
                        }
                        head("Upscaling")
                        Segments(listOf("off" to "Off", "auto" to "Auto", "always" to "Always"), ui.upscaleMode) { act.setUpscale("mode", it) }
                        if (ui.upscaleMode != "off") {
                            Segments(listOf("auto" to "Auto style", "natural" to "Natural", "sharp" to "Sharp", "animation" to "Animation"), ui.upscalePreset.let { if (it == "apple") "auto" else it }) { act.setUpscale("preset", it) }
                            Segments(listOf("always" to "On battery too", "charging" to "Only when charging"), ui.upscaleWhen) { act.setUpscale("when", it) }
                        }
                        ui.upscaleNote?.let { Text(it, Modifier.padding(horizontal = 14.dp, vertical = 4.dp), color = if (ui.upscaleActive) Nimbus.Sky else Nimbus.Faint, fontSize = 11.sp) }
                        head("Speed"); Segments(listOf("0.75" to "0.75×", "1.0" to "1×", "1.25" to "1.25×", "1.5" to "1.5×", "2.0" to "2×"), ui.speed.toString()) { act.setSpeed(it.toFloat()) }
                        if (ui.canEditMarkers && !ui.local) {
                            fun t(s: Double?) = if (s == null) "not set" else "%d:%02d".format(s.toInt() / 60, s.toInt() % 60)
                            head("Intro & credits")
                            Text("Fix Skip intro and Next episode for this ${if (ui.isShow) "episode" else "film"}, at the point playing now.", Modifier.padding(horizontal = 14.dp, vertical = 4.dp), color = Nimbus.Faint, fontSize = 11.sp)
                            SheetRow("Intro starts here  ·  ${t(ui.markerDraftStart ?: ui.markerIntro?.first)}", false) { act.editMarker("istart") }
                            SheetRow("Intro ends here  ·  ${t(ui.markerIntro?.second)}", false) { act.editMarker("iend") }
                            SheetRow("Credits start here  ·  ${t(ui.markerCredits)}", false) { act.editMarker("cstart") }
                            if (ui.markerIntro != null) SheetRow("Clear intro", false) { act.editMarker("iclear") }
                            if (ui.markerCredits != null) SheetRow("Clear credits", false) { act.editMarker("cclear") }
                            ui.markerNote?.let { Text(it, Modifier.padding(horizontal = 14.dp, vertical = 4.dp), color = Nimbus.Sky, fontSize = 11.sp) }
                        }
                    }
                }
            }
        }
    }
    }
}
