// Watch party client: models, the clock/drift maths (PartyMath) and the Party object that talks to
// /api/party/* (join, beat, act, leave). The player side is ui/player/PartySync.kt.

package app.nimbus.android.data

import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put

/**
 * Watch parties (the Rust core's party.rs; the web's party.js). One party at a time, held for the whole app. The
 * server keeps the playback record; [PartyMath] turns it into "where should the playhead be right now" on the
 * shared clock, and PartySync (ui/player) steers the player towards it.
 */
data class PartyMember(val id: String, val name: String, val host: Boolean, val stale: Boolean, val ready: Boolean, val blocked: Boolean, val color: Int, val face: Int)

data class PartyPlay(
    val titleId: String, val epId: String, val seq: Long, val state: String, val resume: String,
    val pos: Double, val refMs: Double, val rate: Double, val waiting: List<String>,
)

data class PartyView(
    val code: String, val me: String, val host: Boolean, val canControl: Boolean, val canPick: Boolean,
    val anyoneControl: Boolean, val guestsPick: Boolean, val members: List<PartyMember>, val blocked: Boolean,
    val play: PartyPlay, val version: Long,
) {
    companion object {
        fun from(o: JsonObject): PartyView {
            val p = o["play"].obj() ?: JsonObject(emptyMap())
            val st = o["settings"].obj() ?: JsonObject(emptyMap())
            return PartyView(
                code = o.s("code") ?: "", me = o.s("me") ?: "", host = o["host"].bool(),
                canControl = o["canControl"].bool(), canPick = o["canPick"].bool(),
                anyoneControl = st["anyoneControl"].bool(), guestsPick = st["guestsPick"].bool(),
                members = o["members"].arr().mapNotNull { it.obj() }.map { m ->
                    val look = m["look"].obj()
                    PartyMember(m.s("id") ?: "", m.s("name") ?: "?", m["host"].bool(), m["stale"].bool(), m["ready"].bool(), m["blocked"].bool(),
                        look?.get("color").int() ?: 0, look?.get("face").int() ?: 0)
                },
                blocked = o["blocked"].bool(),
                play = PartyPlay(p.s("titleId") ?: "", p.s("epId") ?: "", p["seq"].long() ?: 0, p.s("state") ?: "idle", p.s("resume") ?: "playing",
                    p["pos"].dbl() ?: 0.0, p["ref"].dbl() ?: 0.0, p["rate"].dbl() ?: 1.0, p["waiting"].arr().mapNotNull { it.str() }),
                version = o["version"].long() ?: 0,
            )
        }
    }
}

/** The sync maths, shared with the unit tests (and the same rules as party.js). */
object PartyMath {
    /** past this the player jumps (pausing to buffer first, see PartySync); below it only the speed is nudged.
     *  It was 0.3 s with a jump to "now + 150 ms": a phone can't buffer that fast, so it landed behind, jumped
     *  again, and kept stuttering. Same as party.js for guests. */
    const val HARD_SEEK = 1.0

    /** media position (s) the party is at, at server time [nowMs] */
    fun target(p: PartyPlay, nowMs: Double): Double =
        if (p.state == "playing" && nowMs > p.refMs) p.pos + (nowMs - p.refMs) / 1000.0 * p.rate else p.pos

    sealed class Fix {
        data class Seek(val to: Double) : Fix()
        /** play at party rate × (1 + nudge) */
        data class Rate(val nudge: Double) : Fix()
    }

    /**
     * What to do about a playhead [drift] seconds ahead (+) or behind (−). Nudges come in a few fixed steps with
     * hysteresis ([nudging] = the nudge in force now), because every speed change can cost the decoder a hiccup.
     */
    fun correct(drift: Double, target: Double, nudging: Double = 0.0): Fix {
        val a = kotlin.math.abs(drift)
        if (a > HARD_SEEK) return Fix.Seek(target)
        // guests catch up briskly (a few seconds at up to 10 %, pitch kept), as party.js
        val step = if (a > 0.25) 0.1 else if (a > 0.12) 0.05 else if (a > (if (nudging != 0.0) 0.015 else 0.04)) 0.025 else 0.0
        return Fix.Rate(if (step == 0.0) 0.0 else -kotlin.math.sign(drift) * step)
    }

    /** clock offset from (sent, server, received) samples: the one with the smallest round trip wins */
    fun offset(samples: List<Triple<Long, Double, Long>>): Double =
        samples.minByOrNull { it.third - it.first }?.let { it.second - (it.first + it.third) / 2.0 } ?: 0.0
}

object Party {
    var view by mutableStateOf<PartyView?>(null)
        private set
    var lastError by mutableStateOf<String?>(null)
    var token = ""
        private set
    private var joinedApi: NimbusApi? = null
    /** The app's connection as it is now. The party must follow it: off home Wi-Fi the phone moves to the tunnel
     *  (a new local address every time it starts), so the connection captured when joining goes dead. */
    var currentApi: (() -> NimbusApi?)? = null
    /** asked to find the server again (another network, the tunnel) after a few failed party calls in a row */
    var onTrouble: (() -> Unit)? = null
    private var failures = 0
    private val api: NimbusApi? get() = currentApi?.invoke() ?: joinedApi
    private var profile: String? = null
    private var offsetMs = 0.0
    private val samples = ArrayDeque<Triple<Long, Double, Long>>()
    private var loop: Job? = null
    /** called when the party starts a title this device isn't showing yet */
    var onMedia: ((PartyView) -> Unit)? = null
    /** called with the reason when the party ends for us */
    var onEnded: ((String) -> Unit)? = null

    val active get() = token.isNotEmpty()
    fun serverNow(): Double = System.currentTimeMillis() + offsetMs

    private fun q() = profile?.let { "?p=" + enc(it) } ?: ""
    private fun body() = buildJsonObject { put("token", token) }

    suspend fun host(api: NimbusApi, profileId: String?, scope: CoroutineScope) = begin(api, profileId, scope, api.post("/api/party/host" + (profileId?.let { "?p=" + enc(it) } ?: ""), buildJsonObject {}))
    suspend fun join(api: NimbusApi, profileId: String?, code: String, scope: CoroutineScope) =
        begin(api, profileId, scope, api.post("/api/party/join" + (profileId?.let { "?p=" + enc(it) } ?: ""), buildJsonObject { put("code", code.filter { it.isDigit() }) }))

    private suspend fun begin(api: NimbusApi, profileId: String?, scope: CoroutineScope, o: JsonObject) {
        joinedApi = api; profile = profileId; token = o.s("token") ?: return; failures = 0
        samples.clear()
        repeat(5) { sample() }
        apply(o)
        loop?.cancel()
        loop = scope.launch {
            launch { while (isActive && active) { delay(10_000); sample() } }
            launch { while (isActive && active) { delay(2_000); beat(null) } }
            while (isActive && active) {
                val tok = token
                try {
                    val a = this@Party.api ?: run { delay(1500); null } ?: continue
                    val r = a.get("/api/party/events?token=" + enc(tok) + "&since=" + (view?.version ?: 0) + q().replace('?', '&'))
                    ok()
                    if (tok == token) apply(r)
                } catch (e: ApiException) {
                    if (e.code == 410 || e.code == 403) { ended(e.message ?: "The party has ended."); return@launch }
                    failed()
                    delay(1500)
                }
            }
        }
    }

    private suspend fun sample() {
        val a = api ?: return
        val t0 = System.currentTimeMillis()
        val t = try { a.get("/api/party/clock")["t"].dbl() } catch (e: ApiException) { null } ?: return
        samples.addLast(Triple(t0, t, System.currentTimeMillis()))
        while (samples.size > 10) samples.removeFirst()
        offsetMs = PartyMath.offset(samples.toList())
    }

    private fun ok() { failures = 0 }

    private fun failed() {
        failures++
        if (failures == 2 || failures % 10 == 0) onTrouble?.invoke()
    }

    private fun apply(o: JsonObject) {
        val v = PartyView.from(o)
        val old = view
        if (old != null && v.version < old.version) return
        view = v
        if (v.play.titleId.isNotEmpty() && (old == null || old.play.titleId != v.play.titleId || old.play.epId != v.play.epId)) onMedia?.invoke(v)
    }

    private fun ended(reason: String) {
        if (!active) return
        token = ""; view = null; loop?.cancel(); loop = null
        onEnded?.invoke(reason)
    }

    suspend fun beat(readySeq: Long?) {
        val a = api ?: return
        if (!active) return
        try { apply(a.post("/api/party/beat" + q(), buildJsonObject { put("token", token); readySeq?.let { put("ready", it) } })); ok() }
        catch (e: ApiException) { if (e.code == 410) ended(e.message ?: "The party has ended.") else failed() }
    }

    suspend fun act(action: String, pos: Double? = null, rate: Double? = null, titleId: String? = null, epId: String? = null): Boolean {
        val a = api ?: return false
        return try {
            apply(a.post("/api/party/act" + q(), buildJsonObject {
                put("token", token); put("action", action)
                pos?.let { put("pos", it); put("at", it) }; rate?.let { put("rate", it) }
                titleId?.let { put("titleId", it) }; epId?.let { put("epId", it) }
            }))
            true
        } catch (e: ApiException) { lastError = e.message; false }
    }

    suspend fun manage(action: String, who: String? = null, anyoneControl: Boolean? = null, guestsPick: Boolean? = null) {
        val a = api ?: return
        try {
            val r = a.post("/api/party/manage" + q(), buildJsonObject {
                put("token", token); put("action", action)
                who?.let { put("who", it) }; anyoneControl?.let { put("anyoneControl", it) }; guestsPick?.let { put("guestsPick", it) }
            })
            if (r["ended"].bool()) ended("You ended the watch party.") else apply(r)
        } catch (e: ApiException) { lastError = e.message }
    }

    suspend fun leave() {
        val a = api ?: return
        try { a.post("/api/party/leave" + q(), body()) } catch (e: ApiException) {}
        ended("You left the watch party.")
    }
}
