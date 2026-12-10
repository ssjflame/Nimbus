package app.nimbus.android.ui.player

/**
 * What the player's corner button offers at a moment of playback: Skip recap, Skip intro or Next episode.
 * Same rules as the web player and the Mac app (API_NOTES.md "Skip Intro / Next Episode timing"): detected markers
 * tend to land a second or two late, so a skip shows from 2.5 s before the marker's start until just before its end,
 * and Next episode from 4 s before the credits marker — or, when the file has none (and runs over 3 minutes), from the
 * later of "last 60 s" and "92 % through". It never plays the next episode by itself.
 * All times in seconds.
 */
data class SkipOffer(val kind: Int, val to: Double) {
    companion object {
        const val INTRO = 1
        const val RECAP = 2
        const val NEXT = 3
        private const val LEAD = 2.5
        private const val CREDITS_LEAD = 4.0
        private const val TAIL = 0.8

        fun at(pos: Double, duration: Double, intro: Pair<Double, Double>?, recap: Pair<Double, Double>?, credits: Double?, hasNext: Boolean): SkipOffer? {
            fun inside(r: Pair<Double, Double>?) = r != null && r.second > r.first && pos >= r.first - LEAD && pos < r.second - TAIL
            if (recap != null && inside(recap)) return SkipOffer(RECAP, recap.second)
            if (intro != null && inside(intro)) return SkipOffer(INTRO, intro.second)
            if (!hasNext) return null
            val from = when {
                credits != null && credits > 0 -> (if (duration > 0) minOf(credits, duration - 1) else credits) - CREDITS_LEAD
                duration > 180 -> maxOf(duration - 60, duration * 0.92)
                else -> return null
            }
            return if (pos >= from) SkipOffer(NEXT, duration) else null
        }
    }
}
