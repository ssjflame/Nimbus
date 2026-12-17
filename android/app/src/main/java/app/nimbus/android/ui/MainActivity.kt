// Launcher activity: shows the splash until first paint, loads the session, hosts the Compose UI and handles pairing links.

package app.nimbus.android.ui

import android.content.Intent
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.core.splashscreen.SplashScreen.Companion.installSplashScreen
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.material3.windowsizeclass.ExperimentalMaterial3WindowSizeClassApi
import androidx.compose.material3.windowsizeclass.calculateWindowSizeClass
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.lifecycle.lifecycleScope
import app.nimbus.android.NimbusApp
import app.nimbus.android.data.PairLink
import app.nimbus.android.ui.main.MainShell
import app.nimbus.android.ui.onboarding.Onboarding
import app.nimbus.android.ui.onboarding.ProfilePicker
import app.nimbus.android.ui.theme.Nimbus
import app.nimbus.android.ui.theme.NimbusTheme
import app.nimbus.android.ui.theme.GlassWindow
import app.nimbus.android.ui.tv.TvHost
import app.nimbus.android.ui.tv.isTv
import kotlinx.coroutines.launch

/** Set once the first real content is on screen (cached or fresh Home rows, or a message to show). */
object FirstPaint { @Volatile var ready = false }

class MainActivity : ComponentActivity() {
    private var loaded by mutableStateOf(false)
    private var pendingLink by mutableStateOf<PairLink?>(null)

    @OptIn(ExperimentalMaterial3WindowSizeClassApi::class)
    override fun onCreate(savedInstanceState: Bundle?) {
        // the launch screen (Nimbus mark) stays until there is something real to show — never an empty skeleton of
        // Home — or 1.5 s at most, then fades into the content
        val splash = installSplashScreen()
        val started = android.os.SystemClock.uptimeMillis()
        val app = application as NimbusApp
        splash.setKeepOnScreenCondition {
            if (android.os.SystemClock.uptimeMillis() - started > 1500) return@setKeepOnScreenCondition false
            val s = app.session.current
            !(loaded && (!s.signedIn || s.profileId == null || FirstPaint.ready))
        }
        splash.setOnExitAnimationListener { v: androidx.core.splashscreen.SplashScreenViewProvider ->
            v.view.animate().alpha(0f).setDuration(220).withEndAction { v.remove() }.start()
        }
        enableEdgeToEdge()
        super.onCreate(savedInstanceState)
        lifecycleScope.launch { app.session.load(); kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.IO) { app.ensureLocal() }; loaded = true }
        handle(intent)
        setContent {
            NimbusTheme {
                val session by app.session.state.collectAsState()
                androidx.compose.runtime.LaunchedEffect(session.prefs) {
                    // Transparent appearance (this device): wallpaper behind the app on phones; frosted panels on TV
                    val glassOn = session.pref("glass", "0") == "1"
                    val opacity = (session.pref("glassOpacity", "65").toIntOrNull() ?: 65) / 100f
                    val tv = isTv()
                    Nimbus.apply(session.pref("accent", "nimbus"), session.pref("bg", "navy"), if (glassOn) opacity else null, pageToo = !tv)
                    GlassWindow.apply(this@MainActivity, glassOn && !tv, session.pref("glassBlur", "1") == "1")
                }
                val size = calculateWindowSizeClass(this)     // recalculated on fold / unfold / rotate / resize
                TvHost {      // TV remotes: focus ring, focus never lost (no-op on phones)
                    when {
                        !loaded -> androidx.compose.foundation.layout.Box(androidx.compose.ui.Modifier.fillMaxSize())     // under the launch screen
                        !session.signedIn -> Onboarding(pendingLink) { pendingLink = null }
                        session.profileId == null -> ProfilePicker()
                        else -> MainShell(size)
                    }
                }
            }
        }
    }

    override fun onNewIntent(intent: Intent) { super.onNewIntent(intent); handle(intent) }

    /** A `nimbus://pair?...` link opened from the camera app or a browser. */
    private fun handle(intent: Intent?) {
        intent?.dataString?.let { PairLink.parse(it) }?.let { pendingLink = it }
    }

    private val askNotifications = registerForActivityResult(androidx.activity.result.contract.ActivityResultContracts.RequestPermission()) { }

    /** Android 13+: ask once (after sign-in) so download progress can show in the notification shade. */
    private fun maybeAskNotifications() {
        val app = application as NimbusApp
        if (android.os.Build.VERSION.SDK_INT < 33 || !app.session.current.signedIn || app.session.current.flag("askedNotif", false)) return
        if (checkSelfPermission(android.Manifest.permission.POST_NOTIFICATIONS) == android.content.pm.PackageManager.PERMISSION_GRANTED) return
        if (isTv()) return
        app.session.setPref("askedNotif", "1")
        try { askNotifications.launch(android.Manifest.permission.POST_NOTIFICATIONS) } catch (e: Exception) { }
    }

    override fun onResume() { super.onResume(); (application as NimbusApp).let { if (loaded) { it.networkChanged(); it.syncNow(); maybeAskNotifications() } } }
}
