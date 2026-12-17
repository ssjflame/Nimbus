// NimbusApi calls for Prowlarr search and download (/api/prowlarr/*, /api/link/*, /api/vpn/ensure).

package app.nimbus.android.prowlarr

import app.nimbus.android.data.ApiException
import app.nimbus.android.data.NimbusApi
import app.nimbus.android.data.Title
import app.nimbus.android.data.arr
import app.nimbus.android.data.bool
import app.nimbus.android.data.enc
import app.nimbus.android.data.long
import app.nimbus.android.data.obj
import app.nimbus.android.data.s
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put

/** Whether this person may search with Prowlarr on the server (the server decides: role, permissions, parental limits). */
data class ProwlarrAccess(val allowed: Boolean, val configured: Boolean, val message: String? = null)

/** A device a new download can be saved to. `id` is "local" for the server this phone is signed in to. */
data class SaveTarget(val id: String, val name: String, val here: Boolean, val free: Long?)

data class SaveTargets(val targets: List<SaveTarget>, val default: String)

suspend fun NimbusApi.prowlarrAccess(): ProwlarrAccess {
    (memo.fresh("prowlarrAccess") as? ProwlarrAccess)?.let { return it }     // asked on every title page: remember it for a few minutes
    val a = try {
        val o = get("/api/prowlarr/config")
        ProwlarrAccess(true, o["configured"].bool())
    } catch (e: ApiException) {
        ProwlarrAccess(false, false, if (e.code == 403 || e.code == 401) null else e.message)
    }
    if (a.message == null) memo.put("prowlarrAccess", a)                    // don't remember a network error
    return a
}

private fun showRef(t: Title): String = "id=${enc(t.id)}" + (t.tmdbId?.let { "&tmdb=$it" } ?: "")

suspend fun NimbusApi.prowlarrSearch(query: String, show: Boolean, year: Int?): List<Release> =
    Release.list(get("/api/prowlarr/search?q=${enc(query)}&kind=${if (show) "show" else "movie"}" + (year?.let { "&year=$it" } ?: "")))

suspend fun NimbusApi.prowlarrEpisode(t: Title, season: Int, episode: Int, packs: Boolean = false): List<Release> =
    Release.list(get("/api/prowlarr/episode?${showRef(t)}&season=$season&episode=$episode" + (if (packs) "&packs=1" else "")))

suspend fun NimbusApi.prowlarrComplete(t: Title, season: Int? = null): List<ReleaseGroup> =
    ReleaseGroup.list(get("/api/prowlarr/complete?${showRef(t)}" + (season?.let { "&season=$it" } ?: "")))

/** Aired episodes that aren't on the server (all of them when the show isn't there at all), newest first. */
suspend fun NimbusApi.airedEpisodes(t: Title): List<AiredEpisode> = AiredEpisode.list(get("/api/shows/missing?${showRef(t)}"))

/** Where this person may save a new download. Empty = nowhere (they can still open it on this phone, or request it). */
suspend fun NimbusApi.saveTargets(): SaveTargets = try {
    val o = get("/api/link/targets")
    SaveTargets(
        o["targets"].arr().mapNotNull { t ->
            val to = t.obj() ?: return@mapNotNull null
            SaveTarget(to.s("id") ?: return@mapNotNull null, to.s("name") ?: "Server", to["here"].bool(), to["free"].long())
        },
        o.s("default") ?: "",
    )
} catch (e: ApiException) {
    SaveTargets(emptyList(), "")
}

/** What happened when a release was handed over. `vpn`: the server refused because its VPN is off. */
data class SendResult(val ok: Boolean, val message: String, val vpn: Boolean = false, val magnet: String? = null)

/**
 * Hands a release to a device's torrent app. "local" = the server this phone is signed in to (its own VPN guard
 * applies: a 409 comes back as `vpn = true`); any other id = a linked device that lets this person save to it.
 */
suspend fun NimbusApi.sendRelease(target: SaveTarget, r: Release, anyway: Boolean = false): SendResult = try {
    if (target.id == "local") {
        val o = post("/api/prowlarr/grab", buildJsonObject {
            if (!r.grab.isNullOrEmpty()) put("id", r.grab) else put("magnet", r.magnet ?: "")
            if (anyway) put("anyway", true)
        })
        // Prowlarr sometimes answers a .torrent link with a magnet: the server can't open that for us, so pass it back
        val magnet = o.s("magnet")
        if (magnet != null && !o["opened"].bool()) SendResult(false, "This release is a magnet link. Open it on this phone, or ask the server's owner.", magnet = magnet)
        else SendResult(true, "Sent to ${target.name}")
    } else {
        post("/api/link/send", buildJsonObject {
            put("target", target.id); put("title", r.title)
            if (!r.grab.isNullOrEmpty()) put("grab", r.grab) else put("magnet", r.magnet ?: "")
        })
        SendResult(true, "Sent to ${target.name}")
    }
} catch (e: ApiException) {
    if (target.id == "local" && r.grab.isNullOrEmpty() && e.code == 400)
        SendResult(false, "${target.name} can't take magnet links from another device yet. Open it on this phone instead.", magnet = r.magnet)
    else SendResult(false, if (e.code == 409) "The VPN on ${target.name} isn't connected." else (e.message ?: "Couldn't send it"), vpn = e.code == 409)
}

/** Asks the server to switch its VPN on (when it can) before a download is handed to its torrent app. True = connected, or not needed. */
suspend fun NimbusApi.vpnConnect(): Boolean = try {
    val o = post("/api/vpn/ensure", buildJsonObject { put("kind", "grab"); put("connect", true) })
    o["ok"].bool()
} catch (e: ApiException) { false }
