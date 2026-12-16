package app.nimbus.android.data

import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject

/**
 * Continue Watching rules shared with the web (app.js tinyProg / watchedDelta / cwOff):
 * a title shows once two minutes of it were really played (seeking ahead doesn't count; a short clip needs half);
 * marking it finished still needs half really played. "w" in a progress entry is the
 * real watched seconds (seeking forward doesn't count); "t" stays the resume position. Entries saved before "w"
 * existed keep the old behaviour. "pref/cwoff.<titleId>" = "1" hides a title from the row (per profile, synced).
 */
object ContinueRules {
    /** Seconds actually played between the last save and now: forward progress no faster than real time (+ slack). */
    fun watchedDelta(prev: JsonObject?, t: Double, nowMs: Long): Double {
        if (prev == null || prev["done"]?.toString() == "true") return 0.0
        val pt = prev["t"].dbl() ?: return 0.0
        val at = prev["at"].dbl() ?: return 0.0
        val dt = t - pt
        val wall = (nowMs - at) / 1000.0
        return if (dt > 0 && dt <= wall * 2.2 + 3) dt else 0.0
    }

    /** New "w" for a save at position t of a d-second video. */
    fun watched(prev: JsonObject?, t: Double, d: Double, nowMs: Long): Double {
        val base = if (prev != null && prev["done"]?.toString() != "true") prev["w"].dbl() ?: 0.0 else 0.0
        return minOf(if (d > 0) d else Double.MAX_VALUE, base + watchedDelta(prev, t, nowMs))
    }

    /** Whether reaching the end may count as finished: half was really watched (or it's a pre-"w" entry). */
    fun mayFinish(prev: JsonObject?, w: Double, d: Double): Boolean = w >= 0.5 * d || (prev != null && prev["w"] == null)

    /** Whether this progress entry earns a place in Continue Watching: 2 minutes really played (half of a short clip).
     *  It used to need half the film, which kept almost everything off the row. */
    fun halfWatched(o: JsonObject?): Boolean {
        if (o == null) return false
        val d = o["d"].dbl() ?: return false
        val w = o["w"].dbl() ?: return true      // older entry: unchanged behaviour
        return d > 0 && w >= minOf(MIN_WATCHED, 0.5 * d)
    }
    const val MIN_WATCHED = 120.0

    fun hiddenKey(titleId: String) = "pref/cwoff.$titleId"
    fun hidden(v: JsonElement?): Boolean = v.str() == "1"
}
