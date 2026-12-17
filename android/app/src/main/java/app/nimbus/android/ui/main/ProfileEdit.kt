// Profile editing: avatar picker and crop, and the PIN number pad and dialog.

package app.nimbus.android.ui.main

import app.nimbus.android.ui.pin.PinSection
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.detectTransformGestures
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.interaction.collectIsFocusedAsState
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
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
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Slider
import androidx.compose.material3.SliderDefaults
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.IntOffset
import androidx.compose.ui.unit.IntSize
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import app.nimbus.android.data.ApiException
import app.nimbus.android.data.Profile
import app.nimbus.android.data.arr
import app.nimbus.android.data.int
import app.nimbus.android.data.obj
import app.nimbus.android.data.s
import app.nimbus.android.ui.Avatar
import app.nimbus.android.ui.ErrorText
import app.nimbus.android.ui.Loading
import app.nimbus.android.ui.PrimaryButton
import app.nimbus.android.ui.app
import app.nimbus.android.ui.theme.Nimbus
import app.nimbus.android.ui.tv.*
import coil.compose.AsyncImage
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import java.io.ByteArrayOutputStream

/** One built-in avatar: the desktop app's gradient tile with a white face (`color` 0-7 x `face` 0-5 are the classic ones). */
private data class AvatarTile(val id: String, val cat: String, val url: String, val color: Int, val face: Int)

/**
 * A number pad that works with a finger AND a TV remote (every key takes focus): used for the profile PIN and, on TVs,
 * for the 6-digit pairing code, where an on-screen keyboard is clumsy.
 */
@Composable
fun NumberPad(onDigit: (Char) -> Unit, onDelete: () -> Unit, onDone: (() -> Unit)? = null, keySize: Int = 60) {
    Column(horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(10.dp)) {
        listOf("123", "456", "789", "<0>").forEach { rowKeys ->
            Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                rowKeys.forEach { ch ->
                    val src = remember { MutableInteractionSource() }
                    val focused by src.collectIsFocusedAsState()
                    val label = when (ch) { '<' -> "⌫"; '>' -> "OK"; else -> ch.toString() }
                    val enabled = ch != '>' || onDone != null
                    Box(
                        Modifier.size(width = (keySize * 1.25f).dp, height = keySize.dp).clip(RoundedCornerShape(14.dp))
                            .background(if (focused) Color.White else if (ch == '>') Nimbus.Blue.copy(alpha = if (enabled) 1f else 0.35f) else Nimbus.SurfaceHigh)
                            .border(2.dp, if (focused) Nimbus.Sky else Color.Transparent, RoundedCornerShape(14.dp))
                            .tvInitialFocus(enabled = ch == '1')
                            .then(if (ch == '0' && onDone == null) Modifier.tvEdge(right = true) else Modifier)      // OK is greyed out: Right from 0 stays on 0
                            .clickable(interactionSource = src, indication = null, enabled = enabled) {
                                when (ch) { '<' -> onDelete(); '>' -> onDone?.invoke(); else -> onDigit(ch) }
                            },
                        contentAlignment = Alignment.Center,
                    ) { Text(label, color = if (focused) Color(0xFF0F1218) else Nimbus.Text, fontSize = if (ch == '>') 16.sp else 22.sp, fontWeight = FontWeight.SemiBold) }
                }
            }
        }
    }
}

/** Asks for a profile's PIN (4-8 digits). Dots instead of digits; the pad works with touch, keyboard-less TVs and remotes. */
@Composable
fun PinDialog(title: String, message: String, error: String?, busy: Boolean, onSubmit: (String) -> Unit, onCancel: () -> Unit) {
    var pin by remember { mutableStateOf("") }
    LaunchedEffect(error) { if (error != null) pin = "" }
    AlertDialog(
        onDismissRequest = onCancel, containerColor = Nimbus.SurfaceHigh,
        title = { Text(title, textAlign = TextAlign.Center, modifier = Modifier.fillMaxWidth()) },
        text = {
            Column(Modifier.fillMaxWidth(), horizontalAlignment = Alignment.CenterHorizontally) {
                Text(message, color = Nimbus.Dim, textAlign = TextAlign.Center, fontSize = 13.sp)
                Spacer(Modifier.height(14.dp))
                Row(horizontalArrangement = Arrangement.spacedBy(10.dp), modifier = Modifier.height(18.dp), verticalAlignment = Alignment.CenterVertically) {
                    repeat(pin.length.coerceAtLeast(4)) { i -> Box(Modifier.size(12.dp).clip(CircleShape).background(if (i < pin.length) Nimbus.Text else Nimbus.Line)) }
                }
                if (error != null) Text(error, color = Nimbus.Red, fontSize = 13.sp, textAlign = TextAlign.Center, modifier = Modifier.padding(top = 10.dp))
                Spacer(Modifier.height(14.dp))
                NumberPad(
                    onDigit = { if (pin.length < 8 && !busy) pin += it }, onDelete = { pin = pin.dropLast(1) },
                    onDone = if (pin.length >= 4 && !busy) ({ onSubmit(pin) }) else null, keySize = 52,
                )
            }
        },
        confirmButton = {}, dismissButton = { TextButton(onClick = onCancel) { Text("Cancel") } },
    )
}

private fun decodeSampled(ctx: android.content.Context, uri: android.net.Uri): Bitmap? = try {
    val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
    ctx.contentResolver.openInputStream(uri)?.use { BitmapFactory.decodeStream(it, null, bounds) }
    var sample = 1
    while (bounds.outWidth / sample > 2048 || bounds.outHeight / sample > 2048) sample *= 2
    ctx.contentResolver.openInputStream(uri)?.use { BitmapFactory.decodeStream(it, null, BitmapFactory.Options().apply { inSampleSize = sample }) }
} catch (e: Exception) { null }

/** The square the user framed, as a 512 px JPEG in base64 (what the server's upload expects). */
private fun cropSquare(src: Bitmap, zoom: Float, panX: Float, panY: Float): String {
    val side = (minOf(src.width, src.height) / zoom).toInt().coerceAtLeast(16)
    val cx = (src.width / 2f + panX * src.width).coerceIn(side / 2f, src.width - side / 2f)
    val cy = (src.height / 2f + panY * src.height).coerceIn(side / 2f, src.height - side / 2f)
    val cut = Bitmap.createBitmap(src, (cx - side / 2f).toInt().coerceIn(0, src.width - side), (cy - side / 2f).toInt().coerceIn(0, src.height - side), side, side)
    val out = Bitmap.createScaledBitmap(cut, 512, 512, true)
    val bytes = ByteArrayOutputStream().also { out.compress(Bitmap.CompressFormat.JPEG, 88, it) }.toByteArray()
    return android.util.Base64.encodeToString(bytes, android.util.Base64.NO_WRAP)
}

/** Drag to move, pinch or use the slider to zoom; the bright square is what becomes the profile picture. */
@Composable
private fun CropDialog(src: Bitmap, busy: Boolean, error: String?, onUse: (String) -> Unit, onCancel: () -> Unit) {
    var zoom by remember { mutableFloatStateOf(1f) }
    var panX by remember { mutableFloatStateOf(0f) }      // fraction of the picture's width / height, from its centre
    var panY by remember { mutableFloatStateOf(0f) }
    val image = remember(src) { src.asImageBitmap() }
    fun clamp() { val m = (1f - 1f / zoom) / 2f + 0.5f * kotlin.math.abs(src.width - src.height) / maxOf(src.width, src.height).toFloat(); panX = panX.coerceIn(-m, m); panY = panY.coerceIn(-m, m) }
    AlertDialog(
        onDismissRequest = onCancel, containerColor = Nimbus.SurfaceHigh,
        title = { Text("Frame your photo") },
        text = {
            Column(horizontalAlignment = Alignment.CenterHorizontally) {
                Canvas(
                    Modifier.fillMaxWidth().aspectRatio(1f).clip(RoundedCornerShape(26.dp)).background(Color.Black)
                        .pointerInput(src) {
                            detectTransformGestures { _, pan, z, _ ->
                                zoom = (zoom * z).coerceIn(1f, 5f)
                                panX -= pan.x / size.width / zoom; panY -= pan.y / size.height / zoom
                                clamp()
                            }
                        },
                ) {
                    // same maths as cropSquare(), so what you see is what is saved
                    val side = minOf(src.width, src.height) / zoom
                    val cx = (src.width / 2f + panX * src.width).coerceIn(side / 2f, src.width - side / 2f)
                    val cy = (src.height / 2f + panY * src.height).coerceIn(side / 2f, src.height - side / 2f)
                    drawImage(
                        image, srcOffset = IntOffset((cx - side / 2f).toInt(), (cy - side / 2f).toInt()), srcSize = IntSize(side.toInt().coerceAtLeast(1), side.toInt().coerceAtLeast(1)),
                        dstOffset = IntOffset.Zero, dstSize = IntSize(size.width.toInt(), size.height.toInt()),
                    )
                }
                Spacer(Modifier.height(10.dp))
                Slider(value = zoom, onValueChange = { zoom = it; clamp() }, valueRange = 1f..5f, colors = SliderDefaults.colors(thumbColor = Color.White, activeTrackColor = Nimbus.Sky))
                Text("Drag to move. Pinch or slide to zoom.", color = Nimbus.Faint, fontSize = 12.sp, lineHeight = 16.sp)
                if (error != null) Text(error, color = Nimbus.Red, fontSize = 13.sp, modifier = Modifier.padding(top = 8.dp))
            }
        },
        confirmButton = { TextButton(enabled = !busy, onClick = { onUse(cropSquare(src, zoom, panX, panY)) }) { Text(if (busy) "Saving…" else "Use photo", color = Nimbus.Sky) } },
        dismissButton = { TextButton(onClick = onCancel) { Text("Cancel") } },
    )
}

/** You → Edit profile: pick one of the built-in faces (the same ones as the desktop app, in more colours) or upload a photo. */
@OptIn(ExperimentalLayoutApi::class)
@Composable
internal fun ProfileEditPage(onBack: () -> Unit) {
    val app = app()
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    val s = app.session.state.collectAsState().value
    var me by remember { mutableStateOf<Profile?>(null) }
    var tiles by remember { mutableStateOf<List<AvatarTile>?>(null) }
    var cats by remember { mutableStateOf<List<Pair<String, String>>>(emptyList()) }
    var cat by rememberSaveable { mutableStateOf("") }
    var error by remember { mutableStateOf<String?>(null) }
    var busy by remember { mutableStateOf(false) }
    var photo by remember { mutableStateOf<Bitmap?>(null) }

    fun keep(p: Profile?) {
        me = p ?: return
        app.session.update { it.copy(profileName = p.name, profileKids = p.kids, profileAvatar = app.api?.avatarUrl(p.avatar), prefs = it.prefs + ("pColor" to p.color.toString()) + ("pFace" to p.face.toString())) }
    }
    suspend fun reload() { keep(app.api?.profiles()?.firstOrNull { it.id == s.profileId }) }

    LaunchedEffect(Unit) {
        try {
            reload()
            val api = app.api ?: return@LaunchedEffect
            val o = api.get("/api/avatars")
            cats = o["categories"].arr().mapNotNull { c -> c.obj()?.let { (it.s("id") ?: return@mapNotNull null) to (it.s("name") ?: "") } }
            tiles = o["avatars"].arr().mapNotNull { a ->
                val t = a.obj() ?: return@mapNotNull null
                AvatarTile(t.s("id") ?: return@mapNotNull null, t.s("cat") ?: "", api.abs(t.s("url")) ?: return@mapNotNull null, t["color"].int() ?: 0, t["face"].int() ?: 0)
            }
        } catch (e: Exception) { tiles = emptyList(); error = if ((e as? ApiException)?.code == 404) "Update Nimbus on the server to get more avatars." else e.message }
    }

    fun act(block: suspend () -> Unit) {
        if (busy) return
        busy = true; error = null
        scope.launch { try { block(); reload() } catch (e: Exception) { error = e.message ?: "That didn't work. Try again." } finally { busy = false } }
    }
    fun choose(t: AvatarTile) = act {
        val p = me ?: return@act
        val classic = t.color in 0..7 && t.face in 0..5       // the original tiles are stored as plain colour + face, so every client can draw them
        app.api?.updateProfile(p.id, buildJsonObject {
            put("name", p.name); put("kids", p.kids)
            put("color", if (classic) t.color else p.color); put("face", if (classic) t.face else p.face)
            put("avatar", if (classic) "" else "lib:${t.id}")
        })
    }
    val picker = rememberLauncherForActivityResult(ActivityResultContracts.GetContent()) { uri ->
        if (uri != null) scope.launch {
            val bmp = withContext(Dispatchers.IO) { decodeSampled(ctx, uri) }
            if (bmp == null || bmp.width < 32 || bmp.height < 32) error = "That picture couldn't be opened. Try another one." else photo = bmp
        }
    }

    SubPage("Edit profile", onBack, scroll = true) {
        val p = me
        Column(Modifier.fillMaxWidth().padding(top = 18.dp), horizontalAlignment = Alignment.CenterHorizontally) {
            if (p == null) Box(Modifier.size(96.dp)) { Loading() }
            else Avatar(p.name, p.color, p.face, app.api?.avatarUrl(p.avatar), 96.dp)
            Spacer(Modifier.height(10.dp))
            Text(p?.name ?: s.profileName ?: "", color = Nimbus.Text, fontWeight = FontWeight.SemiBold, fontSize = 18.sp)
            Spacer(Modifier.height(14.dp))
            Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                Chip("Upload a photo", primary = true) { try { picker.launch("image/*") } catch (e: Exception) { error = "No photo picker on this device" } }
                if (p?.avatar?.startsWith("up:") == true) Chip("Remove photo") { act { app.api?.removeAvatar(p.id) } }
            }
            ErrorText(error)
        }
        Spacer(Modifier.height(18.dp))
        val all = tiles
        if (all == null) Box(Modifier.fillMaxWidth().height(120.dp)) { Loading() }
        else if (all.isNotEmpty()) {
            Row(Modifier.horizontalScroll(rememberScrollState()).padding(horizontal = 16.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Chip("All", selected = cat.isEmpty()) { cat = "" }
                cats.forEach { (id, name) -> Chip(name, selected = cat == id) { cat = id } }
            }
            Spacer(Modifier.height(14.dp))
            BoxWithConstraints(Modifier.fillMaxWidth().padding(horizontal = 16.dp)) {
                val per = (maxWidth / 84.dp).toInt().coerceIn(4, 12)
                val size = (maxWidth - 12.dp * (per - 1) - 1.dp) / per      // 1 dp of slack so rounding never pushes the last tile to the next row
                FlowRow(horizontalArrangement = Arrangement.spacedBy(12.dp), verticalArrangement = Arrangement.spacedBy(12.dp), maxItemsInEachRow = per) {
                    all.filter { cat.isEmpty() || it.cat == cat }.forEach { t ->
                        val current = p != null && (p.avatar == "lib:${t.id}" || (p.avatar.isNullOrEmpty() && p.color == t.color && p.face == t.face))
                        val src = remember { MutableInteractionSource() }
                        val focused by src.collectIsFocusedAsState()
                        Box(
                            Modifier.size(size).border(3.dp, if (current || focused) Color.White else Color.Transparent, RoundedCornerShape(size * 0.22f)).padding(if (current || focused) 5.dp else 0.dp)
                                .clip(RoundedCornerShape(size * 0.18f)).background(Nimbus.SurfaceHigh).clickable(interactionSource = src, indication = null) { choose(t) },
                        ) { AsyncImage(model = t.url, contentDescription = null, contentScale = ContentScale.Crop, modifier = Modifier.fillMaxSize()) }
                    }
                }
            }
        }
        PinSection()
        Spacer(Modifier.height(24.dp))
    }
    photo?.let { bmp ->
        CropDialog(bmp, busy, error, onUse = { b64 -> act { app.api?.uploadAvatar(me?.id ?: return@act, b64); photo = null } }, onCancel = { photo = null })
    }
}

@Composable
private fun Chip(text: String, selected: Boolean = false, primary: Boolean = false, onClick: () -> Unit) {
    val src = remember { MutableInteractionSource() }
    val focused by src.collectIsFocusedAsState()
    val on = selected || primary || focused
    Text(
        text, color = if (on) Color(0xFF0F1218) else Nimbus.Text, fontSize = 13.sp, fontWeight = FontWeight.SemiBold,
        modifier = Modifier.clip(RoundedCornerShape(50)).background(if (on) Color.White else Nimbus.SurfaceHigh)
            .border(2.dp, if (focused) Nimbus.Sky else Color.Transparent, RoundedCornerShape(50))
            .clickable(interactionSource = src, indication = null, onClick = onClick).padding(horizontal = 16.dp, vertical = 9.dp),
    )
}

/** For screenshots: the page as it opens from You → Edit profile. */
@Composable
fun ProfileEditPreview() = ProfileEditPage { }
