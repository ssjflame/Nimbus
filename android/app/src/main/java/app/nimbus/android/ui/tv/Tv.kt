// Android TV helpers: TV detection, safe margins and focus memory for remote navigation.

@file:OptIn(ExperimentalFoundationApi::class, ExperimentalComposeUiApi::class, ExperimentalMaterial3Api::class)

package app.nimbus.android.ui.tv

import kotlinx.coroutines.launch
import androidx.compose.runtime.rememberCoroutineScope
import android.content.Context
import android.content.res.Configuration
import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.focusGroup
import androidx.compose.foundation.gestures.BringIntoViewSpec
import androidx.compose.foundation.gestures.LocalBringIntoViewSpec
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.onFocusedBoundsChanged
import androidx.compose.material.ripple.RippleAlpha
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.LocalRippleConfiguration
import androidx.compose.material3.RippleConfiguration
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.compositionLocalOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.runtime.withFrameNanos
import androidx.compose.ui.ExperimentalComposeUiApi
import androidx.compose.ui.Modifier
import androidx.compose.ui.composed
import androidx.compose.ui.draw.drawWithContent
import androidx.compose.ui.focus.FocusDirection
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusProperties
import androidx.compose.ui.focus.focusRestorer
import androidx.compose.foundation.focusable
import androidx.compose.ui.input.key.Key
import androidx.compose.ui.input.key.KeyEventType
import androidx.compose.ui.input.key.key
import androidx.compose.ui.input.key.onPreviewKeyEvent
import androidx.compose.ui.input.key.onKeyEvent
import androidx.compose.ui.input.key.type
import androidx.compose.ui.platform.LocalSoftwareKeyboardController
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.focus.onFocusChanged
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Rect
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.layout.LayoutCoordinates
import androidx.compose.ui.layout.layout
import androidx.compose.ui.layout.onGloballyPositioned
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.delay

/**
 * Android TV / Google TV / Fire TV support in one place.
 *
 * A TV has no touch: everything is done with a remote's D-pad, OK, Back and the media keys. The rules, enforced here so
 * that individual screens can't get them wrong:
 *  - whatever has focus is always visibly marked (a white ring drawn over the whole window by [TvHost]);
 *  - every screen gives focus to something sensible when it appears ([tvInitialFocus], [tvEnter]);
 *  - focus is never lost: if the focused thing disappears, [TvHost] puts focus back on screen;
 *  - closing a title returns to the card it was opened from ([tvRemember] + [TvFocus.restoreLast]);
 *  - important content stays inside the TV-safe area (48dp at the sides, 27dp top and bottom: [tvSafe]).
 * On phones and tablets every one of these is a no-op.
 */
val LocalTv = compositionLocalOf { false }

/** Which page the named focus places ([tvFocusKey]) belong to, so two pages can both have a row called the same thing. */
val LocalTvScope = compositionLocalOf { "you" }

/** True on Android TV, Google TV and Fire TV boxes and sets. */
fun Context.isTv(): Boolean =
    packageManager.hasSystemFeature("android.software.leanback") || packageManager.hasSystemFeature("amazon.hardware.fire_tv") ||
        (resources.configuration.uiMode and Configuration.UI_MODE_TYPE_MASK) == Configuration.UI_MODE_TYPE_TELEVISION

/** TV-safe margins: some sets cut off the picture's edge (overscan), so nothing you need to read or select sits in it. */
object TvSafe {
    val Horizontal = 48.dp
    val Vertical = 27.dp
}

/** Where focus was, so it can go back there. */
object TvFocus {
    /** The last remembered element (a title card, usually) that had focus. */
    internal var last: FocusRequester? = null
    /** The rail's entry for the page you are on. Left from the left edge of a page goes here. */
    val rail = FocusRequester()
    /** True until Home has put focus on its hero once; after that, changing page leaves focus on the rail. */
    var autoHome = true
    private val live = HashMap<String, FocusRequester>()
    private val lastKey = HashMap<String, String>()

    internal fun register(scope: String, key: String, r: FocusRequester) { live["$scope/$key"] = r }
    internal fun unregister(scope: String, key: String, r: FocusRequester) { if (live["$scope/$key"] === r) live.remove("$scope/$key") }
    fun focused(scope: String, key: String) { lastKey[scope] = key }

    /** Focus the element that last had focus within `scope`, if it is on screen again. */
    fun restore(scope: String): Boolean {
        val k = lastKey[scope] ?: return false
        val r = live["$scope/$k"] ?: return false
        return request(r)
    }

    /** Focus the last remembered card again (after the title opened from it is closed). */
    fun restoreLast(): Boolean = last?.let { request(it) } ?: false

    /** Note what has focus now (before opening something over it) … */
    fun mark(): Any? = last
    /** … and give it focus again afterwards. */
    fun restoreTo(mark: Any?): Boolean = (mark as? FocusRequester)?.let { request(it) } ?: false

    internal fun request(r: FocusRequester): Boolean = try { r.requestFocus(); true } catch (e: IllegalStateException) { false }

    /** Tests start from a clean slate. */
    fun reset() { last = null; live.clear(); lastKey.clear(); autoHome = true }
}

/** Remembers this element as "where the user was", so closing a title brings focus back to it. */
fun Modifier.tvRemember(): Modifier = composed {
    if (!LocalTv.current) return@composed Modifier
    val r = remember { FocusRequester() }
    Modifier.focusRequester(r).onFocusChanged { if (it.isFocused) TvFocus.last = r }
}

/** Like [tvRemember], but by name: pages that are rebuilt (settings lists) can find "the same row" again with [tvEnter]. */
fun Modifier.tvFocusKey(key: String, scope: String? = null): Modifier = composed {
    if (!LocalTv.current) return@composed Modifier
    val scope = scope ?: LocalTvScope.current
    val r = remember(scope, key) { FocusRequester() }
    DisposableEffect(scope, key) { TvFocus.register(scope, key, r); onDispose { TvFocus.unregister(scope, key, r) } }
    Modifier.focusRequester(r).onFocusChanged { if (it.isFocused) TvFocus.focused(scope, key) }
}

/** On a TV this element takes focus when it appears (and again whenever `key` changes). */
fun Modifier.tvInitialFocus(key: Any? = Unit, enabled: Boolean = true): Modifier = composed {
    if (!LocalTv.current || !enabled) return@composed Modifier
    val r = remember { FocusRequester() }
    val got = remember { booleanArrayOf(false) }
    // a panel that slides in, or a new window, can't take focus on its first frames: keep asking (for about a second) until it has it once
    LaunchedEffect(key) { got[0] = false; repeat(2) { withFrameNanos { } }; var n = 0; while (!got[0] && n++ < 60) { TvFocus.request(r); withFrameNanos { } } }
    Modifier.focusRequester(r).onFocusChanged { if (it.isFocused) got[0] = true }
}

/** On TV, Down from here goes to `down` (when the nearest thing below isn't the next thing in reading order). */
fun Modifier.tvNext(down: FocusRequester): Modifier = composed {
    if (!LocalTv.current) return@composed Modifier
    Modifier.focusProperties { this.down = down }
}

/** The end of a line of buttons on TV: the D-pad stops here instead of jumping to something unrelated further away. */
fun Modifier.tvEdge(left: Boolean = false, right: Boolean = false): Modifier = composed {
    if (!LocalTv.current) return@composed Modifier
    Modifier.focusProperties { if (left) this.left = FocusRequester.Cancel; if (right) this.right = FocusRequester.Cancel }
}

/**
 * A container that, on a TV, pulls focus inside itself when it appears: back to where the user was in `scope` if that is
 * known, otherwise to its first (top-left) focusable child. Use it on pages and panels that replace what had focus.
 */
fun Modifier.tvEnter(key: Any? = Unit, scope: String? = null, steal: Boolean = true): Modifier = composed {
    if (!LocalTv.current) return@composed Modifier
    val r = remember { FocusRequester() }
    val inside = remember { booleanArrayOf(false) }
    // steal = false: only go back to a remembered place; otherwise leave focus where it is (on the rail, typically).
    // If something inside already took focus for itself (a number pad's first key), that stands.
    LaunchedEffect(key) { repeat(2) { withFrameNanos { } }; if ((scope == null || !TvFocus.restore(scope)) && steal && !inside[0]) TvFocus.request(r) }
    Modifier.onFocusChanged { inside[0] = it.hasFocus }.focusRequester(r).focusGroup()
}

/** A modal panel on TV: the D-pad can't wander out of it onto whatever is behind. Back closes it. */
fun Modifier.tvTrap(): Modifier = composed {
    if (!LocalTv.current) return@composed Modifier
    Modifier.focusProperties { exit = { d -> if (d == FocusDirection.Enter || d == FocusDirection.Exit) FocusRequester.Default else FocusRequester.Cancel } }
}

/** Extra padding on TVs so the content clears the overscan area. `h` and `v` are what the element already has. */
fun Modifier.tvSafe(h: Int = 0, v: Int = 0): Modifier = composed {
    if (!LocalTv.current) return@composed Modifier
    Modifier.padding(horizontal = (TvSafe.Horizontal.value - h).coerceAtLeast(0f).dp, vertical = (TvSafe.Vertical.value - v).coerceAtLeast(0f).dp)
}

/** Home's Play button: takes focus the first time Home appears, and not again when you come back to Home from the rail. */
fun Modifier.tvHomeFocus(): Modifier = composed {
    if (!LocalTv.current || !TvFocus.autoHome) return@composed Modifier
    val r = remember { FocusRequester() }
    LaunchedEffect(Unit) { repeat(2) { withFrameNanos { } }; if (TvFocus.autoHome && TvFocus.request(r)) TvFocus.autoHome = false }
    Modifier.focusRequester(r)
}

/**
 * A text field on TV. Focus alone never opens the keyboard; OK does. The D-pad always moves on from the field (Compose only does that for some remotes, and not for
 * `adb shell input`; the on-screen keyboard has its own arrows for moving within the text), and OK opens the keyboard.
 */
fun Modifier.tvField(): Modifier = composed {
    if (!LocalTv.current) return@composed Modifier
    val fm = LocalFocusManager.current
    val keyboard = LocalSoftwareKeyboardController.current
    val scope = rememberCoroutineScope()
    val asked = remember { booleanArrayOf(false) }
    // passing over a box with the D-pad must not open the keyboard (Fire TV opens it on focus): hide it unless OK was pressed
    Modifier.onFocusChanged { st ->
        if (st.isFocused && !asked[0]) scope.launch { repeat(3) { withFrameNanos { }; if (!asked[0]) keyboard?.hide() } }
        if (!st.isFocused) asked[0] = false
    }.onPreviewKeyEvent { e ->
        when (e.key) {
            Key.DirectionUp -> { if (e.type == KeyEventType.KeyDown) fm.moveFocus(FocusDirection.Up); true }
            Key.DirectionDown -> { if (e.type == KeyEventType.KeyDown) fm.moveFocus(FocusDirection.Down); true }
            Key.DirectionLeft -> { if (e.type == KeyEventType.KeyDown) fm.moveFocus(FocusDirection.Left); true }
            Key.DirectionRight -> { if (e.type == KeyEventType.KeyDown) fm.moveFocus(FocusDirection.Right); true }
            Key.DirectionCenter, Key.Enter, Key.NumPadEnter -> { if (e.type == KeyEventType.KeyUp) { asked[0] = true; keyboard?.show() }; true }
            else -> false
        }
    }
}

/** The leftmost thing on a page: Left from here goes to the rail, whatever else happens to sit slightly further left. */
fun Modifier.tvLeftToRail(): Modifier = composed {
    if (!LocalTv.current) return@composed Modifier
    Modifier.focusProperties { left = TvFocus.rail }
}

/** A page whose natural starting point isn't its nearest element (Search: the box, not the chips). Moving into the page lands on `first`. */
fun Modifier.tvEntry(first: FocusRequester): Modifier = composed {
    if (!LocalTv.current) return@composed Modifier
    Modifier.focusProperties { enter = { d -> if (d == FocusDirection.Enter || d == FocusDirection.Exit) FocusRequester.Default else first } }.focusGroup()
}

/**
 * The player's seek bar on TV: it can take focus, and Left / Right then skip back / forward. Holding the key skips in
 * bigger and bigger steps (up to six times `step`), like the same keys do while the controls are hidden.
 */
fun Modifier.tvSeek(step: Int, seekBy: (Int) -> Unit): Modifier = composed {
    if (!LocalTv.current) return@composed Modifier
    Modifier.onKeyEvent { e ->
        if (e.key != Key.DirectionLeft && e.key != Key.DirectionRight) return@onKeyEvent false
        if (e.type == KeyEventType.KeyDown) { val s = step * (1 + e.nativeKeyEvent.repeatCount / 6).coerceAtMost(6); seekBy(if (e.key == Key.DirectionLeft) -s else s) }
        true
    }.focusable()
}

/** Something to read, not to press: on TV it can take focus, so the D-pad can scroll it into view. */
fun Modifier.tvReadable(): Modifier = composed {
    if (!LocalTv.current) return@composed Modifier
    Modifier.focusable()
}

/** A horizontal row of cards on TV: coming back into the row lands on the card you left, not the nearest one. */
fun Modifier.tvRow(): Modifier = composed {
    if (!LocalTv.current) return@composed Modifier
    Modifier.focusRestorer()
}

/** TV-only padding with each side given separately (dp). */
fun Modifier.tvPad(start: Int = 0, top: Int = 0, end: Int = 0, bottom: Int = 0): Modifier = composed {
    if (!LocalTv.current) return@composed Modifier
    Modifier.padding(start = start.dp, top = top.dp, end = end.dp, bottom = bottom.dp)
}

/**
 * Keeps its content composed (scroll position, loaded data, remembered focus) while something covers it, but takes it
 * off screen and out of the D-pad's reach. Used for Home under an open title, so Back returns to exactly the same place.
 */
fun Modifier.keepAlive(visible: Boolean): Modifier = layout { measurable, constraints ->
    val p = measurable.measure(constraints)
    layout(p.width, p.height) { if (visible) p.place(0, 0) }
}

/**
 * Wraps a whole screen. On a TV it draws the focus ring, makes Material's own focus highlight strong enough to see from
 * the sofa, and never leaves the screen without a focused element. Elsewhere it does nothing.
 */
@Composable
fun TvHost(content: @Composable () -> Unit) {
    val ctx = LocalContext.current
    val tv = remember { ctx.isTv() }
    if (!tv) { content(); return }
    val focusManager = LocalFocusManager.current
    var root by remember { mutableStateOf<LayoutCoordinates?>(null) }
    var ring by remember { mutableStateOf<Rect?>(null) }
    var hasFocus by remember { mutableStateOf(true) }
    // nothing on screen has focus (its element was removed, or a page changed): give the screen's own rules a moment, then pick the first focusable
    LaunchedEffect(hasFocus) { if (!hasFocus) { delay(220); focusManager.moveFocus(FocusDirection.Next) } }
    val ripple = remember { RippleConfiguration(color = Color.White, rippleAlpha = RippleAlpha(draggedAlpha = 0.2f, focusedAlpha = 0.32f, hoveredAlpha = 0.1f, pressedAlpha = 0.24f)) }
    // whatever scrolls to show the focused element keeps it clear of the screen's edge (overscan), not flush against it
    val margin = with(LocalDensity.current) { (TvSafe.Horizontal + 16.dp).toPx() }      // 16dp more than the margin: a focused card grows, and has a ring
    val intoView = remember(margin) {
        object : BringIntoViewSpec {
            // a soft glide to the next card rather than a jump (still interruptible when a key is held down)
            @Suppress("OVERRIDE_DEPRECATION")
            override val scrollAnimationSpec: androidx.compose.animation.core.AnimationSpec<Float> =
                androidx.compose.animation.core.spring(dampingRatio = 1f, stiffness = 420f)
            override fun calculateScrollDistance(offset: Float, size: Float, containerSize: Float): Float {
                val m = minOf(margin, ((containerSize - size) / 2f).coerceAtLeast(0f))
                val before = offset - m; val after = offset + size + m - containerSize
                return when { before < 0f && after > 0f -> 0f; before < 0f -> before; after > 0f -> after; else -> 0f }
            }
        }
    }
    CompositionLocalProvider(LocalTv provides true, LocalRippleConfiguration provides ripple, LocalBringIntoViewSpec provides intoView) {
        Box(
            Modifier.fillMaxSize()
                .onGloballyPositioned { root = it }
                .onFocusChanged { hasFocus = it.hasFocus }
                .onFocusedBoundsChanged { c ->
                    val r = root
                    ring = if (c != null && c.isAttached && r != null && r.isAttached) r.localBoundingBoxOf(c, clipBounds = false) else null
                }
                .drawWithContent {
                    drawContent()
                    val r = ring
                    if (r != null && hasFocus && r.width > 0f && r.height > 0f) {
                        val gap = 3.dp.toPx(); val w = 3.dp.toPx()
                        val corner = (minOf(r.width, r.height) / 2f).coerceAtMost(14.dp.toPx()) + gap
                        drawRoundRect(Color(0x99000000), Offset(r.left - gap - w, r.top - gap - w), Size(r.width + (gap + w) * 2, r.height + (gap + w) * 2), CornerRadius(corner + w), style = Stroke(w))
                        drawRoundRect(Color.White, Offset(r.left - gap, r.top - gap), Size(r.width + gap * 2, r.height + gap * 2), CornerRadius(corner), style = Stroke(w))
                    }
                },
        ) { content() }
    }
}
