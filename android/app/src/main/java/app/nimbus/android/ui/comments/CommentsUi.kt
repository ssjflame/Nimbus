// Comments entry points on Details: the title section, the per-episode link, and the profile/device opt-out check.

package app.nimbus.android.ui.comments

import androidx.compose.foundation.layout.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import app.nimbus.android.data.*
import app.nimbus.android.ui.SectionTitle
import app.nimbus.android.ui.app
import app.nimbus.android.ui.theme.Nimbus

/* Comments on Android phones and tablets (TV leaves them out: there's no typing on a remote, and a thread is
   mostly typing). The thread opens full screen in CommentsActivity; nothing loads from Disqus before that. */

/** This server's comment settings for the profile in use; null while loading or when comments are unavailable here. */
@Composable
fun rememberComments(): CommentsConfig? {
    val app = app()
    val api = app.api
    val pid = app.session.current.profileId
    var cfg by remember(api, pid) { mutableStateOf<CommentsConfig?>(null) }
    LaunchedEffect(api, pid) {
        cfg = if (api == null || app.session.current.standalone) CommentsConfig.UNSUPPORTED
        else try { api.commentsConfig(pid) } catch (e: Exception) { null }
    }
    return cfg
}

/** Comments are hidden by this profile's or this device's own choice. */
@Composable
fun commentsOptedOut(): Boolean {
    val app = app()
    return app.sync?.get(Comments.PROFILE_PREF).bool() == true || app.session.current.pref(Comments.DEVICE_PREF, "0") == "1"
}

/** The title page's "Comments" section for a film or a whole show. */
@Composable
fun CommentsSection(cfg: CommentsConfig?, tmdbId: Int?, isShow: Boolean, title: String, year: Int?, tv: Boolean) {
    if (tv || cfg == null || cfg.unsupported) return
    val ctx = LocalContext.current
    val off = commentsOptedOut()
    val thread = Comments.thread(tmdbId, isShow, title, year) ?: return
    if (!cfg.available) {
        if (cfg.canChange && cfg.reason == "no-shortname") {
            Spacer(Modifier.height(24.dp))
            SectionTitle("Comments")
            Text("Add a Disqus shortname in Settings → Watching → Comments to turn on comments.", color = Nimbus.Faint, fontSize = 13.sp, lineHeight = 18.sp)
        }
        return
    }
    if (off) return
    val params = cfg.shortname?.let { Comments.params(it, thread) } ?: return
    Spacer(Modifier.height(24.dp))
    SectionTitle("Comments")
    Spacer(Modifier.height(8.dp))
    Row(verticalAlignment = Alignment.CenterVertically) {
        OutlinedButton(onClick = { CommentsActivity.start(ctx, params, thread.title) }) { Text("Show comments") }
        Spacer(Modifier.width(12.dp))
        Text("Hosted by Disqus", color = Nimbus.Faint, fontSize = 12.sp)
    }
}

/** A small "Comments" link under one episode; asks first when the episode hasn't been watched (spoilers). */
@Composable
fun EpisodeCommentsLink(cfg: CommentsConfig?, tmdbId: Int?, showTitle: String, season: Int, episode: Int, episodeTitle: String, watched: Boolean, tv: Boolean) {
    if (tv || cfg == null || !cfg.available || commentsOptedOut()) return
    val ctx = LocalContext.current
    val thread = Comments.thread(tmdbId, true, showTitle, null, season, episode, episodeTitle) ?: return
    val params = cfg.shortname?.let { Comments.params(it, thread) } ?: return
    var ask by remember { mutableStateOf(false) }
    TextButton(onClick = { if (watched) CommentsActivity.start(ctx, params, thread.title) else ask = true },
        contentPadding = PaddingValues(horizontal = 0.dp, vertical = 0.dp), modifier = Modifier.heightIn(min = 32.dp)) {
        Text("💬 Comments", color = Nimbus.Faint, fontSize = 12.sp)
    }
    if (ask) AlertDialog(
        onDismissRequest = { ask = false }, containerColor = Nimbus.SurfaceHigh,
        title = { Text("Spoilers ahead?") },
        text = { Text("You haven't watched this episode yet — comments may contain spoilers.") },
        confirmButton = { TextButton(onClick = { ask = false; CommentsActivity.start(ctx, params, thread.title) }) { Text("Show anyway") } },
        dismissButton = { TextButton(onClick = { ask = false }) { Text("Cancel") } },
    )
}
