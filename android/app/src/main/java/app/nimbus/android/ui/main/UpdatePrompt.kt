// Checks GitHub Releases for a newer app version and asks once a day whether to download the .apk.

package app.nimbus.android.ui.main

import android.content.Context
import android.content.Intent
import android.net.Uri
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.platform.LocalContext
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL

/** A newer Nimbus on GitHub Releases: version, the .apk to download, and the release page. */
data class AppUpdate(val version: String, val apkUrl: String?, val pageUrl: String)

object UpdateCheck {
    private const val LATEST = "https://api.github.com/repos/ssjflame/Nimbus/releases/latest"
    private const val DAY_MS = 24L * 60 * 60 * 1000

    /** "0.10.0" > "0.9.3"; anything after '-' or '+' is ignored. */
    fun isNewer(a: String, b: String): Boolean {
        fun parts(v: String) = v.trim().removePrefix("v").split('-', '+')[0].split('.').take(3).map { it.toIntOrNull() ?: 0 }
        val x = parts(a); val y = parts(b)
        for (i in 0 until maxOf(x.size, y.size)) {
            val l = x.getOrElse(i) { 0 }; val r = y.getOrElse(i) { 0 }
            if (l != r) return l > r
        }
        return false
    }

    fun installedVersion(ctx: Context): String? = try {
        @Suppress("DEPRECATION") ctx.packageManager.getPackageInfo(ctx.packageName, 0).versionName
    } catch (_: Exception) { null }

    /** At most once a day, never for local development builds ("…-dev"), never throws. */
    suspend fun check(ctx: Context): AppUpdate? {
        val mine = installedVersion(ctx) ?: return null
        if (mine.contains("dev")) return null
        val prefs = ctx.getSharedPreferences("nimbus.updates", Context.MODE_PRIVATE)
        val now = System.currentTimeMillis()
        if (now - prefs.getLong("checkedAt", 0) < DAY_MS) return null
        return withContext(Dispatchers.IO) {
            try {
                val c = (URL(LATEST).openConnection() as HttpURLConnection).apply {
                    connectTimeout = 8000; readTimeout = 8000
                    setRequestProperty("Accept", "application/vnd.github+json")
                }
                if (c.responseCode != 200) return@withContext null
                val j = JSONObject(c.inputStream.bufferedReader().use { it.readText() })
                prefs.edit().putLong("checkedAt", now).apply()
                val tag = j.optString("tag_name").removePrefix("v")
                if (tag.isEmpty() || !isNewer(tag, mine) || prefs.getString("skipped", null) == tag) return@withContext null
                val assets = j.optJSONArray("assets")
                var apk: String? = null
                if (assets != null) for (i in 0 until assets.length()) {
                    val a = assets.getJSONObject(i)
                    if (a.optString("name").endsWith(".apk")) { apk = a.optString("browser_download_url"); break }
                }
                AppUpdate(tag, apk, j.optString("html_url", "https://github.com/ssjflame/Nimbus/releases/latest"))
            } catch (_: Exception) { null }
        }
    }

    fun skip(ctx: Context, version: String) =
        ctx.getSharedPreferences("nimbus.updates", Context.MODE_PRIVATE).edit().putString("skipped", version).apply()
}

/** Asks once when a newer Nimbus is out: Download opens the .apk (Android installs it), Not now asks again tomorrow,
 *  Skip this version stays quiet until the next one. */
@Composable
fun UpdatePrompt() {
    val ctx = LocalContext.current
    var update by remember { mutableStateOf<AppUpdate?>(null) }
    LaunchedEffect(Unit) { update = UpdateCheck.check(ctx) }
    val u = update ?: return
    AlertDialog(
        onDismissRequest = { update = null },
        title = { Text("Nimbus ${u.version} is available") },
        text = { Text("You have ${UpdateCheck.installedVersion(ctx) ?: "an older version"}. Download the update and open it to install; your servers, profiles and downloads stay as they are.") },
        confirmButton = {
            TextButton(onClick = {
                update = null
                try { ctx.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(u.apkUrl ?: u.pageUrl)).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)) } catch (_: Exception) {}
            }) { Text("Download") }
        },
        dismissButton = {
            TextButton(onClick = { UpdateCheck.skip(ctx, u.version); update = null }) { Text("Skip this version") }
        },
    )
}
