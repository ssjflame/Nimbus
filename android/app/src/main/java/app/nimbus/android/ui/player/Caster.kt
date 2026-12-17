// Chromecast support: finds TVs and asks the server for a cast ticket (POST /api/cast/start) for the receiver to play.

package app.nimbus.android.ui.player

import android.content.Context
import android.net.Uri
import android.view.ContextThemeWrapper
import androidx.mediarouter.app.MediaRouteChooserDialog
import androidx.mediarouter.media.MediaRouter
import app.nimbus.android.data.NimbusApi
import app.nimbus.android.data.s
import com.google.android.gms.cast.MediaInfo
import com.google.android.gms.cast.MediaLoadRequestData
import com.google.android.gms.cast.MediaMetadata
import com.google.android.gms.cast.MediaSeekOptions
import com.google.android.gms.cast.framework.CastContext
import com.google.android.gms.cast.framework.CastOptions
import com.google.android.gms.cast.framework.CastSession
import com.google.android.gms.cast.framework.CastState
import com.google.android.gms.cast.framework.OptionsProvider
import com.google.android.gms.cast.framework.SessionManagerListener
import com.google.android.gms.cast.framework.SessionProvider
import com.google.android.gms.common.images.WebImage
import kotlinx.serialization.json.buildJsonObject

/** Chromecast: the default media receiver (no app of our own on the TV). Registered in AndroidManifest.xml. */
class CastOptionsProvider : OptionsProvider {
    override fun getCastOptions(context: Context): CastOptions =
        CastOptions.Builder().setReceiverApplicationId(com.google.android.gms.cast.CastMediaControlIntent.DEFAULT_MEDIA_RECEIVER_APPLICATION_ID).build()
    override fun getAdditionalSessionProviders(context: Context): List<SessionProvider>? = null
}

/**
 * Casting from the player to a Chromecast / Google TV. The TV fetches the video itself, from an address the server
 * hands out for the home network (POST /api/cast/start, see server-rs/src/cast.rs). While casting, the player on
 * the phone is the remote: play / pause / skip / the seek bar control the TV; "Stop casting" goes on here from
 * where the TV was. Phones without Google Play services (some TVs, Fire tablets) simply don't show the button.
 */
class Caster(private val ctx: Context, private val ui: PlayerUiState, private val hooks: Hooks) {
    interface Hooks {
        /** what's playing: (video path, title, subtitle, picture url, position in seconds) */
        fun now(): Media?
        fun api(): NimbusApi?
        fun launch(block: suspend () -> Unit)
        /** casting started (pause here) / ended at this position (carry on here) */
        fun started()
        fun ended(at: Double)
        fun note(message: String)
    }
    data class Media(val path: String, val title: String, val subtitle: String, val art: String?, val position: Double)

    private val cast: CastContext? = try { CastContext.getSharedInstance(ctx) } catch (e: Throwable) { null }
    private val router: MediaRouter? = if (cast != null) MediaRouter.getInstance(ctx) else null
    private var ticket: String? = null
    private val routerCb = object : MediaRouter.Callback() {}
    private val stateCb = { s: Int -> ui.castAvailable = s != CastState.NO_DEVICES_AVAILABLE }

    val casting: Boolean get() = ui.castingTo != null

    private val listener = object : SessionManagerListener<CastSession> {
        override fun onSessionStarted(s: CastSession, id: String) = load(s)
        override fun onSessionResumed(s: CastSession, wasSuspended: Boolean) { if (!casting) load(s) }
        override fun onSessionEnded(s: CastSession, error: Int) = finished()
        override fun onSessionSuspended(s: CastSession, reason: Int) {}
        override fun onSessionStarting(s: CastSession) {}
        override fun onSessionStartFailed(s: CastSession, error: Int) { hooks.note("Couldn't connect to the TV") }
        override fun onSessionEnding(s: CastSession) { lastPos = position() ?: lastPos }
        override fun onSessionResuming(s: CastSession, id: String) {}
        override fun onSessionResumeFailed(s: CastSession, error: Int) {}
    }
    private var lastPos = 0.0

    /** while the player is open: look for TVs, follow sessions */
    fun start() {
        val c = cast ?: return
        router?.addCallback(c.mergedSelector ?: return, routerCb, MediaRouter.CALLBACK_FLAG_REQUEST_DISCOVERY)
        c.addCastStateListener(stateCb)
        ui.castAvailable = c.castState != CastState.NO_DEVICES_AVAILABLE
        c.sessionManager.addSessionManagerListener(listener, CastSession::class.java)
    }

    fun stop() {
        val c = cast ?: return
        router?.removeCallback(routerCb)
        c.removeCastStateListener(stateCb)
        c.sessionManager.removeSessionManagerListener(listener, CastSession::class.java)
    }

    /** the Cast button: pick a TV (or stop casting) */
    fun pick(activity: Context) {
        val c = cast ?: return
        if (casting) { c.sessionManager.endCurrentSession(true); return }
        val themed = ContextThemeWrapper(activity, androidx.appcompat.R.style.Theme_AppCompat_NoActionBar)
        MediaRouteChooserDialog(themed).apply { routeSelector = c.mergedSelector ?: return }.show()
    }

    private fun load(s: CastSession) {
        val m = hooks.now() ?: return
        val api = hooks.api() ?: return
        hooks.launch {
            try {
                val j = api.post("/api/cast/start?v=" + Uri.encode(m.path), buildJsonObject { })
                val url = j.s("url") ?: return@launch
                val md = MediaMetadata(MediaMetadata.MEDIA_TYPE_MOVIE).apply {
                    putString(MediaMetadata.KEY_TITLE, m.title)
                    if (m.subtitle.isNotBlank()) putString(MediaMetadata.KEY_SUBTITLE, m.subtitle)
                    m.art?.let { addImage(WebImage(Uri.parse(it))) }
                }
                val info = MediaInfo.Builder(url).setStreamType(MediaInfo.STREAM_TYPE_BUFFERED)
                    .setContentType(j.s("contentType") ?: "video/mp4").setMetadata(md).build()
                val req = MediaLoadRequestData.Builder().setMediaInfo(info).setAutoplay(true)
                    .setCurrentTime((m.position * 1000).toLong()).build()
                s.remoteMediaClient?.load(req) ?: return@launch
                ticket = j.s("ticket")
                ui.castingTo = s.castDevice?.friendlyName ?: "your TV"
                hooks.started()
            } catch (e: Exception) {
                hooks.note((e as? app.nimbus.android.data.ApiException)?.message ?: "Couldn't cast this video")
                try { cast?.sessionManager?.endCurrentSession(true) } catch (_: Exception) {}
            }
        }
    }

    private fun finished() {
        if (!casting) return
        val at = position() ?: lastPos
        ui.castingTo = null
        ticket?.let { t -> hooks.api()?.let { api -> hooks.launch { try { api.post("/api/cast/stop", buildJsonObject { put("ticket", kotlinx.serialization.json.JsonPrimitive(t)) }) } catch (_: Exception) {} } } }
        ticket = null
        hooks.ended(at)
    }

    private fun client() = cast?.sessionManager?.currentCastSession?.remoteMediaClient

    /** the TV's position in seconds (for the seek bar here) */
    fun position(): Double? = client()?.approximateStreamPosition?.takeIf { it >= 0 }?.let { it / 1000.0 }?.also { lastPos = it }
    fun duration(): Double? = client()?.streamDuration?.takeIf { it > 0 }?.let { it / 1000.0 }
    fun playing(): Boolean = client()?.isPlaying == true
    fun toggle() { client()?.togglePlayback() }
    fun seekTo(seconds: Double) { client()?.seek(MediaSeekOptions.Builder().setPosition((seconds.coerceAtLeast(0.0) * 1000).toLong()).build()) }
}
