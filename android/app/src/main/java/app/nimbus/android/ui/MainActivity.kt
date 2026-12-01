package app.nimbus.android.ui

import android.content.Intent
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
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
import kotlinx.coroutines.launch

class MainActivity : ComponentActivity() {
    private var loaded by mutableStateOf(false)
    private var pendingLink by mutableStateOf<PairLink?>(null)

    @OptIn(ExperimentalMaterial3WindowSizeClassApi::class)
    override fun onCreate(savedInstanceState: Bundle?) {
        enableEdgeToEdge()
        super.onCreate(savedInstanceState)
        val app = application as NimbusApp
        lifecycleScope.launch { app.session.load(); loaded = true }
        handle(intent)
        setContent {
            NimbusTheme {
                val session by app.session.state.collectAsState()
                androidx.compose.runtime.LaunchedEffect(session.prefs) { Nimbus.apply(session.pref("accent", "nimbus"), session.pref("bg", "navy")) }
                val size = calculateWindowSizeClass(this)     // recalculated on fold / unfold / rotate / resize
                when {
                    !loaded -> Loading()
                    !session.signedIn -> Onboarding(pendingLink) { pendingLink = null }
                    session.profileId == null -> ProfilePicker()
                    else -> MainShell(size)
                }
            }
        }
    }

    override fun onNewIntent(intent: Intent) { super.onNewIntent(intent); handle(intent) }

    /** A `nimbus://pair?...` link opened from the camera app or a browser. */
    private fun handle(intent: Intent?) {
        intent?.dataString?.let { PairLink.parse(it) }?.let { pendingLink = it }
    }

    override fun onResume() { super.onResume(); (application as NimbusApp).let { if (loaded) it.syncNow() } }
}
