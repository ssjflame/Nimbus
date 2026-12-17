// Keeps the player in step with a watch party (seek, pause, catch-up) and draws who is in it.

package app.nimbus.android.ui.player

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import app.nimbus.android.data.Party
import app.nimbus.android.data.PartyMath
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlin.math.abs

/**
 * Keeps this player on the watch party's clock (same rules as the web's party.js): wait while anyone buffers (a new
 * title or a seek), start at the shared instant, nudge the speed by 2.5–10 % for drift under a second, and when
 * further off pause, jump to where the party will be 2 s from now and start exactly then. Nothing is corrected
 * while the player is buffering (that only made it stutter more). The user's own
 * play / pause / seek go to the party instead of acting locally (or are undone when only the leader may control).
 */
class PartySync(private val engine: PlayerEngine, private val scope: CoroutineScope, private val say: (String) -> Unit) {
    var waiting by mutableStateOf("")
        private set
    private var job: Job? = null
    private var quietUntil = 0L
    private var readySeq = 0L
    private var seekedSeq = -1L
    private var startFor = -1.0
    private var nudge = 0.0
    private var lastRate = 1.0
    /** server time (ms) a catch-up jump starts playing at; 0 = none pending */
    private var joinAt = 0.0
    private var joinSeq = -1L
    private var seekedAt = 0L

    fun start() {
        job?.cancel()
        job = scope.launch { while (isActive && Party.active) { tick(); delay(250) } ; waiting = "" ; engine.setSpeed(1f) }
    }
    fun stop() { job?.cancel(); job = null }

    private inline fun quiet(fn: () -> Unit) { quietUntil = System.currentTimeMillis() + 500; fn() }

    private fun tick() {
        val v = Party.view ?: return
        val p = v.play
        if (v.blocked) { if (engine.isPlaying) quiet { engine.pause() }; waiting = "This title isn't available on your profile."; return }
        val now = Party.serverNow()
        val cur = engine.positionMs / 1000.0
        val early = p.state == "playing" && now < p.refMs - 30
        if (p.state == "loading" || early) {
            if (engine.isPlaying) quiet { engine.pause() }
            if (seekedSeq != p.seq && abs(cur - p.pos) > 0.3) { seekedSeq = p.seq; quiet { engine.seekTo((p.pos * 1000).toLong()) } }
            if (p.state == "loading" && readySeq < p.seq && !engine.isBuffering && abs(cur - p.pos) < 0.5) {
                val ahead = engine.bufferedMs - (p.pos * 1000).toLong()
                val dur = engine.durationMs
                if (ahead >= 2000 || (dur > 0 && engine.bufferedMs >= dur - 500)) { readySeq = p.seq; scope.launch { Party.beat(p.seq) } }
            }
            // start exactly on the shared instant, not on the next 250 ms tick
            if (early && p.refMs - now < 300 && startFor != p.refMs) {
                startFor = p.refMs
                scope.launch { delay((p.refMs - Party.serverNow()).toLong().coerceAtLeast(0)); quiet { engine.setSpeed(p.rate.toFloat()); engine.play() } }
            }
            waiting = if (p.state == "loading") (if (p.waiting.isEmpty()) "Starting…" else "Waiting for " + p.waiting.take(3).joinToString(", ") + if (p.waiting.size > 3) "…" else "…") else ""
            return
        }
        waiting = ""
        when (p.state) {
            "paused" -> if (now >= p.refMs) {
                if (engine.isPlaying) quiet { engine.pause() }
                if (abs(cur - p.pos) > 0.1) quiet { engine.seekTo((p.pos * 1000).toLong()) }
            }
            "playing" -> {
                // a catch-up jump is waiting for its instant: hold there, start exactly on time
                if (joinAt > 0 && joinSeq == p.seq) {
                    if (now < joinAt - 30) { if (engine.isPlaying) quiet { engine.pause() }; return }
                    joinAt = 0.0
                    quiet { engine.setSpeed(p.rate.toFloat()); engine.play() }
                    return
                }
                joinAt = 0.0
                val target = PartyMath.target(p, now)
                // far off (joined late, opened slowly, fell behind): jump to where the party will be in 2 s, start then
                if (abs(cur - target) > PartyMath.HARD_SEEK && System.currentTimeMillis() - seekedAt > 4000) {
                    catchUp(p, now); return
                }
                if (!engine.isPlaying) { if (!engine.isBuffering) quiet { engine.setSpeed(p.rate.toFloat()); engine.play() }; return }
                if (engine.isBuffering) return
                when (val fix = PartyMath.correct(cur - target, target, nudge)) {
                    is PartyMath.Fix.Seek -> catchUp(p, now)
                    is PartyMath.Fix.Rate -> if (fix.nudge != nudge || lastRate != p.rate) { nudge = fix.nudge; lastRate = p.rate; engine.setSpeed((p.rate * (1 + nudge)).toFloat()) }
                }
            }
        }
    }

    private fun catchUp(p: app.nimbus.android.data.PartyPlay, now: Double) {
        if (System.currentTimeMillis() - seekedAt < 4000) return      // give the last jump time to land
        seekedAt = System.currentTimeMillis()
        nudge = 0.0
        joinAt = now + 2000; joinSeq = p.seq
        quiet { engine.pause(); engine.setSpeed(p.rate.toFloat()); engine.seekTo((PartyMath.target(p, joinAt) * 1000).toLong()) }
    }

    private fun mayControl(): Boolean {
        if (Party.view?.canControl == true) return true
        say("Only the party leader controls playback.")
        return false
    }

    /** the play/pause button; true = handled here */
    fun toggle(): Boolean {
        val p = Party.view?.play ?: return false
        if (!mayControl()) return true
        val playing = p.state == "playing" || (p.state == "loading" && p.resume == "playing")
        val pos = engine.positionMs / 1000.0
        scope.launch { if (!Party.act(if (playing) "pause" else "play", pos = pos)) Party.lastError?.let(say) }
        return true
    }

    /** a seek from the controls; true = handled here */
    fun seek(seconds: Double): Boolean {
        if (Party.view == null) return false
        if (System.currentTimeMillis() < quietUntil) return false
        if (!mayControl()) return true
        scope.launch { if (!Party.act("seek", pos = seconds.coerceAtLeast(0.0))) Party.lastError?.let(say) }
        return true
    }
}

private val AV = listOf(Color(0xFFE50914) to Color(0xFFB20710), Color(0xFF2E86DE) to Color(0xFF1B4F8A), Color(0xFF27AE60) to Color(0xFF1E8449),
    Color(0xFFF39C12) to Color(0xFFD35400), Color(0xFF8E44AD) to Color(0xFF5B2C6F), Color(0xFF16A085) to Color(0xFF0E6655))

/** Everyone in the party (top corner) and "Waiting for …" while someone buffers. */
@Composable
fun PartyOverlay(sync: PartySync?) {
    val v = Party.view ?: return
    Box(Modifier.fillMaxSize()) {
        Row(Modifier.align(Alignment.TopEnd).padding(top = 18.dp, end = 18.dp).clip(RoundedCornerShape(50)).background(Color(0x99141418)).padding(4.dp),
            horizontalArrangement = Arrangement.spacedBy(3.dp)) {
            v.members.forEach { m ->
                val (a, b) = AV[((m.color % AV.size) + AV.size) % AV.size]
                Box(Modifier.size(28.dp).alpha(if (m.stale) 0.5f else 1f).clip(CircleShape).background(Brush.linearGradient(listOf(a, b)))
                    .border(2.dp, if (m.host) Color(0xFFFFD34D) else Color(0xE6141418), CircleShape), contentAlignment = Alignment.Center) {
                    Text(m.name.take(1).uppercase(), color = Color.White, fontSize = 13.sp, fontWeight = FontWeight.Bold)
                }
            }
        }
        val w = sync?.waiting.orEmpty()
        if (w.isNotEmpty()) Text(w, Modifier.align(Alignment.Center).clip(RoundedCornerShape(12.dp)).background(Color(0xB8000000)).padding(horizontal = 22.dp, vertical = 14.dp), color = Color.White, fontSize = 16.sp)
    }
}
