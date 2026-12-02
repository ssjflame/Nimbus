package app.nimbus.android.data

import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow

/**
 * Is the server reachable? Decided by what really happens to requests on the address the app is using right now,
 * not by one failed call.
 *
 * - Any request that gets an answer from the active address (even an error status) means it's reachable: clears at once.
 * - A failed request to some other address (an old IP, plain http after the https upgrade, a probe of a home address
 *   while on mobile data) is ignored: the app isn't using that address.
 * - [Status.Reconnecting] after one network failure on the active address: the app tries again quietly, no banner.
 * - [Status.Down] ("Can't reach …") only after [FAILS] failures in a row spanning at least [WINDOW_MS], with no
 *   answer in between, and never while a video is playing fine.
 */
object ConnHealth {
    enum class Status { Ok, Reconnecting, Down }

    const val FAILS = 3
    const val WINDOW_MS = 10_000L

    private val _status = MutableStateFlow(Status.Ok)
    val status: StateFlow<Status> = _status

    @Volatile var active: String? = null
        private set
    private var fails = 0
    private var firstFail = 0L
    /** Set by the player while video is arriving (buffered ahead / playing). */
    @Volatile var mediaFlowing = false
        set(v) { field = v; if (v) markOk() }

    @Synchronized fun setActive(base: String?) {
        if (base == active) return
        active = base
        reset()
    }

    /** A request to [base] got an answer from the server. */
    @Synchronized fun ok(base: String?) {
        if (base != null && active != null && base != active) return
        markOk()
    }

    /** A request to [base] couldn't reach the server (network error, timeout, TLS failure). */
    @Synchronized fun fail(base: String?, now: Long = System.currentTimeMillis()) {
        if (base == null || (active != null && base != active)) return
        if (mediaFlowing) return
        if (fails == 0) firstFail = now
        fails++
        _status.value = if (fails >= FAILS && now - firstFail >= WINDOW_MS) Status.Down else Status.Reconnecting
    }

    @Synchronized private fun markOk() { fails = 0; firstFail = 0; _status.value = Status.Ok }
    @Synchronized fun reset() { markOk() }
}
