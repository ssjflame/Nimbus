// Per-episode "Get" flow: picks releases via Prowlarr, sends the grab and polls progress (/api/epget/*).

package app.nimbus.android.ui.main

import android.content.Context
import android.content.Intent
import android.net.Uri
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.FileDownload
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import app.nimbus.android.NimbusApp
import app.nimbus.android.data.*
import app.nimbus.android.data.Row as MediaRow
import app.nimbus.android.prowlarr.Release
import app.nimbus.android.prowlarr.ReleaseFilters
import app.nimbus.android.prowlarr.ReleasePreset
import app.nimbus.android.prowlarr.ReleaseSort
import app.nimbus.android.prowlarr.SaveTarget
import app.nimbus.android.prowlarr.prowlarrEpisode
import app.nimbus.android.prowlarr.saveTargets
import app.nimbus.android.prowlarr.sendRelease
import app.nimbus.android.ui.theme.Nimbus
import coil.compose.AsyncImage
import kotlinx.coroutines.async
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import java.time.LocalDate

/* Show page: every season and episode TMDB knows, the ones not on the server clearly "Not downloaded", and a one-tap
   Get (episode) / Get season: space check → Prowlarr search → 3 quick choices (or the best one, if choices are off in
   Settings → Downloads) → "Download S02E05 (1080p WEB-DL, 1.4 GB) to <server ▾>?" → "Downloading 42%".
   Same endpoints as the web (/api/prowlarr/episode, /api/prowlarr/grab, /api/epget/space|progress — Rust core). */

/** One episode TMDB lists for a season. */
data class TmdbEpisode(val episode: Int, val title: String, val description: String, val thumb: String?, val runtime: Int?, val airDate: String?) {
    val future: Boolean get() = airDate?.let { runCatching { LocalDate.parse(it).isAfter(LocalDate.now()) }.getOrDefault(false) } ?: false
}

suspend fun NimbusApi.catalogSeason(tmdbId: Int, season: Int): List<TmdbEpisode> {
    val k = "season:$tmdbId:$season"
    @Suppress("UNCHECKED_CAST")
    (memo.fresh(k) as? List<TmdbEpisode>)?.let { return it }
    val list = get("/api/catalog/season?id=$tmdbId&s=$season")["episodes"].arr().mapNotNull { e ->
        val o = e.obj() ?: return@mapNotNull null
        TmdbEpisode(o["episode"].int() ?: return@mapNotNull null, o.s("title") ?: "", o.s("description") ?: "", o.s("thumb"), o["runtime"].int(), o.s("airDate"))
    }
    memo.put(k, list)
    return list
}

/** Free space where new episodes land. null = the server can't tell; throws ApiException 404 on the Python core. */
data class Space(val free: Long?, val where: String)
suspend fun NimbusApi.epgetSpace(): Space { val o = get("/api/epget/space"); return Space(o["freeBytes"].long(), o.s("where") ?: "the server") }

/** qBittorrent's torrents (name → progress 0..1), empty when it isn't set up. */
suspend fun NimbusApi.epgetProgress(): Map<String, Double> = try {
    get("/api/epget/progress")["torrents"].arr().mapNotNull { t -> t.obj()?.let { (it.s("name") ?: return@mapNotNull null) to (it["progress"].dbl() ?: 0.0) } }.toMap()
} catch (_: Exception) { emptyMap() }

/** May this person send downloads to this server's torrent app? (role, permissions, parental limits — the server decides) */
suspend fun NimbusApi.canGrabHere(): Boolean {
    (memo.fresh("canGrab") as? Boolean)?.let { return it }
    val ok = try { val o = get("/api/prowlarr/config"); o["configured"].bool() && o["canGrab"].bool() } catch (_: Exception) { false }
    memo.put("canGrab", ok)
    return ok
}

private fun kotlinx.serialization.json.JsonElement?.dbl(): Double? =
    (this as? kotlinx.serialization.json.JsonPrimitive)?.content?.toDoubleOrNull()

private fun code(s: Int, e: Int?): String = if (e == null) "S%02d".format(s) else "S%02dE%02d".format(s, e)
private fun norm(s: String) = s.lowercase().filter { it.isLetterOrDigit() }
fun Release.qualityText(): String = listOfNotNull(tags.resolution, tags.source, tags.hdr.firstOrNull()).joinToString(" ").ifBlank { "Unknown quality" }

/**
 * The 3 quick choices: the best match for your filters (best available at or below what you picked; nothing picked =
 * the highest quality), the best seeded, the smallest healthy one — with a reason each. Ranked like the finder.
 */
fun pickThree(rows: List<Release>, f: ReleaseFilters = ReleaseFilters()): List<Pair<Release, String>> {
    if (rows.isEmpty()) return emptyList()
    val ranked = f.copy(sort = ReleaseSort.Best, indexer = null, pack = null).apply(rows)
    val usable = ranked.ifEmpty { rows }
    val bySeed = usable.sortedByDescending { it.seeders ?: 0 }
    val pool = usable.filter { (it.seeders ?: 0) >= 3 }.ifEmpty { usable }
    val best = ranked.firstOrNull { (it.seeders ?: 0) >= 3 } ?: pool.first()
    val small = pool.filter { it.size != null }.minByOrNull { it.size ?: Long.MAX_VALUE }
    val out = mutableListOf<Pair<Release, String>>()
    fun add(r: Release?, why: String) { if (r != null && out.none { it.first === r }) out += r to why }
    val miss = f.missOf(best.tags)
    add(best, if (miss.isEmpty()) "Best match for your filters" else "Closest to your filters (" + miss.joinToString(", ") + ")")
    add(bySeed.first(), "Most people sharing it: fastest to download")
    add(small, "Smallest download")
    for (r in bySeed) { if (out.size >= 3) break; add(r, "Well seeded") }
    return out.take(3)
}

/* ------------------------------------------------------------ pending downloads (this device), for "Downloading 42%" */
private fun prefs(ctx: Context) = ctx.getSharedPreferences("epget", Context.MODE_PRIVATE)
private fun pendingKey(t: Title, s: Int, e: Int?) = "${t.tmdbId ?: t.id}:$s:${e ?: "all"}"
private fun pendingRelease(ctx: Context, t: Title, s: Int, e: Int?): String? =
    prefs(ctx).getString(pendingKey(t, s, e), null)?.let { v -> val at = v.substringBefore('|').toLongOrNull() ?: 0; if (System.currentTimeMillis() - at > 3 * 86_400_000L) null else v.substringAfter('|') }
private fun setPending(ctx: Context, t: Title, s: Int, e: Int?, release: String) = prefs(ctx).edit().putString(pendingKey(t, s, e), "${System.currentTimeMillis()}|$release").apply()

/** Settings → Downloads: show the 3 choices (default) or go straight to the confirmation with the best match. */
fun showGetChoices(app: NimbusApp): Boolean = app.session.current.pref("epget.choices", "1") != "0"

/**
 * One season's episode list: the episodes on the server (drawn by [ownedRow]) and every other episode TMDB lists for
 * that season, in order, with "Not downloaded" and Get. [onSummary] gets "3 of 8 downloaded" for the season header.
 */
@Composable
fun SeasonEpisodeList(app: NimbusApp, t: Title, season: Int, owned: List<Episode>, ownedRow: @Composable (Episode) -> Unit) {
    val api = app.api
    val ctx = LocalContext.current
    var tmdb by remember(t.tmdbId, season) { mutableStateOf<List<TmdbEpisode>?>(null) }
    var canGet by remember { mutableStateOf(false) }
    var getFor by remember { mutableStateOf<Pair<TmdbEpisode?, List<TmdbEpisode>>?>(null) }
    var progress by remember { mutableStateOf<Map<String, Double>>(emptyMap()) }
    var tick by remember { mutableIntStateOf(0) }
    LaunchedEffect(t.tmdbId, season) {
        val id = t.tmdbId ?: return@LaunchedEffect
        tmdb = try { api?.catalogSeason(id, season) } catch (_: Exception) { emptyList() }
        canGet = try { api?.canGrabHere() == true } catch (_: Exception) { false }
    }
    val covered = remember(owned) { owned.flatMap { e -> (e.episode..(e.episodeEnd ?: e.episode)).toList() }.toSet() }
    val missing = tmdb.orEmpty().filter { it.episode !in covered }
    val aired = missing.filter { !it.future }
    // while something from this season is on its way, ask the torrent app how far along it is
    LaunchedEffect(t.tmdbId, season, tick) {
        while (true) {
            val any = tmdb.orEmpty().any { pendingRelease(ctx, t, season, it.episode) != null } || pendingRelease(ctx, t, season, null) != null
            if (!any) break
            progress = api?.epgetProgress() ?: emptyMap()
            delay(10_000)
        }
    }
    fun stateOf(e: Int?): GetState? {
        val rel = pendingRelease(ctx, t, season, e) ?: pendingRelease(ctx, t, season, null) ?: return null
        val n = norm(rel)
        val p = progress.entries.firstOrNull { (k, _) -> val m = norm(k); m.isNotEmpty() && (m == n || m.startsWith(n) || n.startsWith(m)) }?.value
        return GetState(p?.toFloat())
    }

    // season summary + Get season
    val total = tmdb?.size ?: 0
    if (total > 0) {
        val have = total - missing.size
        val downloading = missing.count { stateOf(it.episode) != null }
        val leftToGet = aired.count { stateOf(it.episode) == null }
        Row(Modifier.fillMaxWidth().padding(top = 4.dp, bottom = 6.dp), verticalAlignment = Alignment.CenterVertically) {
            Row(Modifier.weight(1f), verticalAlignment = Alignment.CenterVertically) {
                Text(
                    when { have >= total -> "All downloaded"; have == 0 -> "Not downloaded"; else -> "$have of $total downloaded" },
                    color = when { have >= total -> Nimbus.Ok; have == 0 -> Color(0xFFF0B35A); else -> Nimbus.Dim }, fontSize = 13.sp, fontWeight = FontWeight.SemiBold, maxLines = 1,
                )
                if (downloading > 0) Text(" · +$downloading downloading", color = Nimbus.Faint, fontSize = 12.sp, maxLines = 1)
            }
            // nothing to offer once the whole season (or every missing episode) is already on its way
            if (canGet && aired.isNotEmpty() && pendingRelease(ctx, t, season, null) == null && leftToGet > 0) {
                FilledTonalButton(onClick = { getFor = null to aired.filter { stateOf(it.episode) == null } }, contentPadding = PaddingValues(horizontal = 14.dp, vertical = 4.dp), modifier = Modifier.heightIn(min = 36.dp)) {
                    Icon(Icons.Outlined.FileDownload, null, Modifier.size(16.dp)); Spacer(Modifier.width(6.dp))
                    Text(if (have == 0 && downloading == 0) "Get season" else "Get $leftToGet missing", fontSize = 13.sp, maxLines = 1)
                }
            }
        }
    }
    // the merged list, in episode order
    val rows: List<Pair<Int, Any>> = (owned.map { it.episode to (it as Any) } + missing.map { it.episode to (it as Any) }).sortedBy { it.first }
    rows.forEach { (_, item) ->
        when (item) {
            is Episode -> ownedRow(item)
            is TmdbEpisode -> MissingEpisodeRow(api, item, canGet, stateOf(item.episode)) { getFor = item to listOf(item) }
        }
    }
    getFor?.let { (ep, list) ->
        GetSheet(app, t, season, ep, list, onDone = { getFor = null; tick++ }, onDismiss = { getFor = null })
    }
}

@Composable
private fun MissingEpisodeRow(api: NimbusApi?, e: TmdbEpisode, canGet: Boolean, state: GetState?, onGet: () -> Unit) {
    Row(Modifier.fillMaxWidth().padding(vertical = 7.dp), verticalAlignment = Alignment.CenterVertically) {
        Box(Modifier.width(124.dp).aspectRatio(16f / 9f).clip(RoundedCornerShape(8.dp)).background(Nimbus.SurfaceHigh)) {
            AsyncImage(model = api?.abs(e.thumb), contentDescription = null, contentScale = ContentScale.Crop, modifier = Modifier.fillMaxSize().alpha(0.45f))
        }
        Spacer(Modifier.width(12.dp))
        Column(Modifier.weight(1f)) {
            Text("${e.episode}. ${e.title.ifBlank { "Episode ${e.episode}" }}", color = Nimbus.Dim, fontWeight = FontWeight.SemiBold, fontSize = 14.sp, maxLines = 1, overflow = TextOverflow.Ellipsis)
            if (e.description.isNotBlank()) Text(e.description, color = Nimbus.Faint, fontSize = 12.sp, lineHeight = 16.sp, maxLines = 2, overflow = TextOverflow.Ellipsis)
            Spacer(Modifier.height(6.dp))
            if (state == null) Text(
                if (e.future) "Coming ${e.airDate}" else "Not downloaded",
                Modifier.border(1.dp, Nimbus.Faint, RoundedCornerShape(50)).padding(horizontal = 8.dp, vertical = 2.dp),
                color = Nimbus.Faint, fontSize = 11.sp, fontWeight = FontWeight.Bold, maxLines = 1,
            ) else GetProgress(state)
        }
        if (canGet && !e.future && state == null) {
            Spacer(Modifier.width(8.dp))
            FilledTonalButton(onClick = onGet, contentPadding = PaddingValues(horizontal = 12.dp, vertical = 4.dp), modifier = Modifier.heightIn(min = 40.dp)) {
                Icon(Icons.Outlined.FileDownload, null, Modifier.size(16.dp)); Spacer(Modifier.width(4.dp)); Text("Get", fontSize = 13.sp)
            }
        }
    }
}

private sealed interface GetStep {
    data object Loading : GetStep
    data class Message(val text: String, val anyQuality: Boolean = false) : GetStep
    data class Choices(val list: List<Pair<Release, String>>, val note: String) : GetStep
    data class Confirm(val r: Release, val targets: List<SaveTarget>, val phone: Boolean) : GetStep
}

@Composable
private fun GetSheet(app: NimbusApp, t: Title, season: Int, ep: TmdbEpisode?, list: List<TmdbEpisode>, onDone: () -> Unit, onDismiss: () -> Unit) {
    val api = app.api ?: return
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    val what = if (ep != null) code(season, ep.episode) else if (season == 0) "Specials" else "Season $season"
    var step by remember { mutableStateOf<GetStep>(GetStep.Loading) }
    var space by remember { mutableStateOf<Space?>(null) }
    var all by remember { mutableStateOf<List<Release>>(emptyList()) }
    var busy by remember { mutableStateOf(false) }
    var vpnOff by remember { mutableStateOf(false) }
    fun fits(r: Release) = space?.free == null || r.size == null || r.size + 500_000_000L < (space?.free ?: 0)
    val filtersKey = "prowlarr.filters." + (app.session.current.profileId ?: "_")
    var filters by remember { mutableStateOf(ReleaseFilters.decode(app.session.current.pref(filtersKey, ""))) }
    fun choose(rows: List<Release>, relaxed: Boolean) {
        val three = pickThree(rows, if (relaxed) ReleaseFilters() else filters)
        if (three.isEmpty()) {
            step = GetStep.Message(if (all.isEmpty()) "No release of $what found yet. Indexers can lag a few hours after airing." else "Nothing usable found for $what.")
            return
        }
        if (!showGetChoices(app) && !relaxed) {   // choices off: the best match that fits, straight to the confirmation
            val r = three.firstOrNull { fits(it.first) }?.first ?: three.first().first
            step = GetStep.Loading
            scope.launch { step = confirmStep(api, r) }
            return
        }
        step = GetStep.Choices(three, (if (relaxed) "Any quality" else "Best matches") + (space?.free?.let { " · ${gb(it)} free on ${space?.where}" } ?: ""))
    }
    LaunchedEffect(Unit) {
        try {
            coroutineScope {
                val sp = async { try { api.epgetSpace() } catch (e: ApiException) { if (e.code == 404) null else Space(null, "the server") } }
                val found = async {
                    if (ep != null) api.prowlarrEpisode(t, season, ep.episode)
                    else api.prowlarrEpisode(t, season, list.firstOrNull()?.episode ?: 1, packs = true)
                }
                val s = sp.await()
                if (s == null) { step = GetStep.Message("Getting episodes from here needs the Rust core on the server."); return@coroutineScope }
                space = s
                all = found.await().filter { it.canDownload && (it.seeders == null || it.seeders > 0) }
                choose(all, false)
            }
        } catch (e: Exception) { step = GetStep.Message(e.message ?: "Prowlarr search failed.") }
    }
    Dialog(onDismissRequest = onDismiss, properties = DialogProperties(usePlatformDefaultWidth = false)) {
        Surface(shape = RoundedCornerShape(18.dp), color = Nimbus.Surface, modifier = Modifier.padding(16.dp).widthIn(max = 560.dp).fillMaxWidth()) {
            Column(Modifier.verticalScroll(rememberScrollState()).padding(20.dp)) {
                Text("Get $what", color = Nimbus.Text, fontSize = 20.sp, fontWeight = FontWeight.Bold)
                Text(t.title + (ep?.title?.takeIf { it.isNotBlank() }?.let { " · $it" } ?: ""), color = Nimbus.Dim, fontSize = 13.sp, maxLines = 1, overflow = TextOverflow.Ellipsis)
                Spacer(Modifier.height(14.dp))
                when (val s = step) {
                    GetStep.Loading -> Row(verticalAlignment = Alignment.CenterVertically) {
                        CircularProgressIndicator(Modifier.size(18.dp), strokeWidth = 2.dp, color = Nimbus.Sky); Spacer(Modifier.width(10.dp))
                        Text("Checking space and searching…", color = Nimbus.Dim, fontSize = 14.sp)
                    }
                    is GetStep.Message -> {
                        Text(s.text, color = Nimbus.Dim, fontSize = 14.sp)
                        Spacer(Modifier.height(12.dp))
                        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.End) { TextButton(onClick = onDismiss) { Text("Close") } }
                    }
                    is GetStep.Choices -> {
                        // the same quick choices as the finder and Complete this series, saved with the shared filters
                        Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            val cur = filters.preset
                            ReleasePreset.values().forEach { p ->
                                val on = cur == p
                                Text(
                                    p.label, Modifier.clip(RoundedCornerShape(50)).background(if (on) Nimbus.Sky.copy(alpha = 0.16f) else Color.Transparent)
                                        .border(1.dp, if (on) Nimbus.Sky else Nimbus.Line, RoundedCornerShape(50))
                                        .clickable { filters = p.apply(filters).copy(sort = ReleaseSort.Best); app.session.setPref(filtersKey, filters.encode()); choose(all, false) }
                                        .padding(horizontal = 12.dp, vertical = 7.dp),
                                    color = Nimbus.Text, fontSize = 13.sp, fontWeight = if (on) FontWeight.SemiBold else FontWeight.Normal,
                                )
                            }
                        }
                        Spacer(Modifier.height(10.dp))
                        Text(s.note, color = Nimbus.Dim, fontSize = 13.sp)
                        Spacer(Modifier.height(10.dp))
                        s.list.forEach { (r, why) ->
                            val ok = fits(r)
                            Column(
                                Modifier.fillMaxWidth().padding(bottom = 10.dp).clip(RoundedCornerShape(14.dp)).background(Nimbus.SurfaceHigh)
                                    .clickable(enabled = ok) { scope.launch { step = confirmStep(api, r) } }.alpha(if (ok) 1f else 0.55f).padding(14.dp),
                            ) {
                                Row(verticalAlignment = Alignment.CenterVertically) {
                                    Text(r.qualityText(), color = Nimbus.Text, fontWeight = FontWeight.Bold, fontSize = 16.sp, modifier = Modifier.weight(1f))
                                    Text(listOfNotNull(r.size?.let(::gb), r.seeders?.let { "$it seeders" }).joinToString(" · "), color = Nimbus.Dim, fontSize = 12.sp)
                                }
                                Text(if (ok) why else "Won't fit: ${gb(r.size ?: 0)} needed, ${gb(space?.free ?: 0)} free", color = if (ok) Nimbus.Sky else Nimbus.Red, fontSize = 12.sp)
                                Text(r.title, color = Nimbus.Faint, fontSize = 11.sp, maxLines = 1, overflow = TextOverflow.Ellipsis)
                            }
                        }
                    }
                    is GetStep.Confirm -> {
                        val r = s.r
                        val opts = s.targets.map { it.id to (it.name + (it.free?.let { f -> " · ${gb(f)} free" } ?: "")) } + (if (s.phone) listOf("phone" to "This phone (its torrent app)") else emptyList())
                        var dest by remember { mutableStateOf(opts.firstOrNull()?.first ?: "local") }
                        var open by remember { mutableStateOf(false) }
                        Text("Download $what (${r.qualityText()}${r.size?.let { ", ${gb(it)}" } ?: ""}) to", color = Nimbus.Text, fontSize = 16.sp)
                        Box {
                            Text(
                                (opts.firstOrNull { it.first == dest }?.second ?: "this server") + "  ▾",
                                Modifier.clickable { open = true }.padding(vertical = 6.dp), color = Nimbus.Sky, fontSize = 16.sp, fontWeight = FontWeight.Bold,
                            )
                            DropdownMenu(expanded = open, onDismissRequest = { open = false }) {
                                opts.forEach { (id, label) -> DropdownMenuItem(text = { Text(label) }, onClick = { dest = id; open = false }) }
                            }
                        }
                        Text(r.title, color = Nimbus.Faint, fontSize = 11.sp, maxLines = 2, overflow = TextOverflow.Ellipsis)
                        if (vpnOff) Text("The VPN on the server isn't connected.", color = Nimbus.Red, fontSize = 12.sp, modifier = Modifier.padding(top = 8.dp))
                        Spacer(Modifier.height(14.dp))
                        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.End, verticalAlignment = Alignment.CenterVertically) {
                            TextButton(onClick = { choose(all, false) }) { Text("Back") }
                            Spacer(Modifier.width(8.dp))
                            Button(enabled = !busy, onClick = {
                                busy = true
                                scope.launch {
                                    try {
                                        if (dest == "phone") {
                                            ctx.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(r.magnet ?: "")).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
                                        } else {
                                            val target = s.targets.firstOrNull { it.id == dest } ?: SaveTarget("local", "the server", true, null)
                                            val res = api.sendRelease(target, r, anyway = vpnOff)
                                            if (!res.ok) {
                                                if (res.vpn && !vpnOff) { vpnOff = true; busy = false; return@launch }
                                                step = GetStep.Message(res.message); busy = false; return@launch
                                            }
                                        }
                                        setPending(ctx, t, season, ep?.episode, r.title)
                                        onDone()
                                    } catch (e: Exception) { step = GetStep.Message(e.message ?: "Couldn't start that download."); busy = false }
                                }
                            }) { Text(if (vpnOff) "Download anyway" else "Download") }
                        }
                    }
                }
            }
        }
    }
}

private suspend fun confirmStep(api: NimbusApi, r: Release): GetStep {
    val targets = try { api.saveTargets().targets.map { if (it.here) it.copy(id = "local") else it } } catch (_: Exception) { emptyList() }
    return GetStep.Confirm(r, targets.ifEmpty { listOf(SaveTarget("local", "This server", true, null)) }, phone = !r.magnet.isNullOrEmpty() && r.magnet.startsWith("magnet:"))
}

/** What a sent episode shows instead of "Not downloaded" + Get: "Queued", or a thin bar with "Downloading 42%". */
internal data class GetState(val progress: Float?)

@Composable
private fun GetProgress(st: GetState) {
    val p = st.progress
    if (p == null) {
        Text("Queued", Modifier.clip(RoundedCornerShape(50)).background(Nimbus.Text.copy(alpha = 0.08f)).padding(horizontal = 9.dp, vertical = 3.dp),
            color = Nimbus.Dim, fontSize = 11.sp, fontWeight = FontWeight.Bold, maxLines = 1)
        return
    }
    val done = p >= 1f
    val c = if (done) Nimbus.Ok else Nimbus.Sky
    Column(Modifier.width(140.dp)) {
        Text(if (done) "Finishing…" else "Downloading ${(p * 100).toInt().coerceIn(0, 99)}%", color = c, fontSize = 12.sp, fontWeight = FontWeight.Bold, maxLines = 1)
        Spacer(Modifier.height(4.dp))
        Box(Modifier.fillMaxWidth().height(3.dp).clip(RoundedCornerShape(2.dp)).background(Nimbus.Text.copy(alpha = 0.12f))) {
            Box(Modifier.fillMaxWidth(p.coerceIn(0f, 1f)).height(3.dp).clip(RoundedCornerShape(2.dp)).background(c))
        }
    }
}
