package app.nimbus.android.ui.player

/**
 * What the player's corner button offers at a moment of playback: Skip recap, Skip intro or Next episode.
 * Same rules as the web player: a skip shows from one second before the marker's start until just before its end;
 * Next episode shows from the credits marker, or for the last 30 seconds when the file has none (and runs over 3 minutes).
 * All times in seconds.
 */
data class SkipOffer(val kind: Int, val to: Double) {
    companion object {
        const val INTRO = 1
        const val RECAP = 2
        const val NEXT = 3
        private const val LEAD = 1.0
        private const val TAIL = 0.8

        fun at(pos: Double, duration: Double, intro: Pair<Double, Double>?, recap: Pair<Double, Double>?, credits: Double?, hasNext: Boolean): SkipOffer? {
            fun inside(r: Pair<Double, Double>?) = r != null && r.second > r.first && pos >= r.first - LEAD && pos < r.second - TAIL
            if (recap != null && inside(recap)) return SkipOffer(RECAP, recap.second)
            if (intro != null && inside(intro)) return SkipOffer(INTRO, intro.second)
            if (!hasNext) return null
            val from = when {
                credits != null && credits > 0 -> if (duration > 0) minOf(credits, duration - 1) else credits
                duration > 180 -> duration - 30
                else -> return null
            }
            return if (pos >= from - 0.5) SkipOffer(NEXT, duration) else null
        }
    }
}
