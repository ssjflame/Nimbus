// Full-screen WebView showing a Disqus comments thread for a film, show or episode (config from CommentsUi.kt).

package app.nimbus.android.ui.comments

import android.annotation.SuppressLint
import android.content.Context
import android.content.Intent
import android.graphics.Color
import android.net.Uri
import android.os.Bundle
import android.util.Base64
import android.view.Gravity
import android.view.ViewGroup
import android.webkit.CookieManager
import android.webkit.WebChromeClient
import android.webkit.WebResourceRequest
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.TextView
import androidx.activity.ComponentActivity
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat
import java.security.SecureRandom

/**
 * One Disqus thread (a film, a whole show or one episode), full screen. The page is the server's own embed page
 * (server/static/embed/comments.tmpl, bundled as an asset), loaded locally at https://nimbus.invalid/ so Disqus sees
 * the same address from every Nimbus. The WebView here has no bridge to the app and none of Nimbus's sign-in, so
 * Disqus can't see your library or account. Links that leave Disqus open in the browser.
 */
class CommentsActivity : ComponentActivity() {
    private var web: WebView? = null

    @SuppressLint("SetJavaScriptEnabled")
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val params = intent.getStringExtra(EXTRA_PARAMS)?.takeIf { SAFE.matches(it) } ?: run { finish(); return }
        val heading = intent.getStringExtra(EXTRA_TITLE) ?: "Comments"
        val root = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setBackgroundColor(0xFF0E1117.toInt()) }
        val bar = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL; setPadding(24, 20, 24, 20) }
        val title = TextView(this).apply { text = heading; setTextColor(Color.WHITE); textSize = 16f; maxLines = 1; ellipsize = android.text.TextUtils.TruncateAt.END }
        val close = TextView(this).apply {
            text = "Done"; setTextColor(0xFF7CC4FF.toInt()); textSize = 15f; setPadding(24, 12, 8, 12); isFocusable = true
            setOnClickListener { finish() }
        }
        bar.addView(title, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
        bar.addView(close)
        root.addView(bar)
        val note = TextView(this).apply {
            text = "Comments are hosted by Disqus."; setTextColor(0xFF8A8F98.toInt()); textSize = 12f; setPadding(24, 0, 24, 12)
        }
        root.addView(note)
        val w = try { WebView(this) } catch (e: Throwable) { null }
        if (w == null) {
            root.addView(TextView(this).apply { text = "Comments need Android System WebView, which this device doesn't have."; setTextColor(Color.WHITE); setPadding(24, 24, 24, 24) })
            setContentView(root); return
        }
        web = w
        w.setBackgroundColor(0xFF0E1117.toInt())
        w.settings.javaScriptEnabled = true
        w.settings.domStorageEnabled = true            // Disqus keeps its own sign-in here, never Nimbus's
        w.settings.allowFileAccess = false
        w.settings.allowContentAccess = false
        w.settings.setSupportMultipleWindows(false)
        CookieManager.getInstance().setAcceptThirdPartyCookies(w, true)   // signing in to Disqus inside the thread
        w.webChromeClient = WebChromeClient()
        w.webViewClient = object : WebViewClient() {
            override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean {
                val host = request.url.host ?: return true
                if (!request.isForMainFrame) return false
                // sign-in pages of Disqus (and the accounts it offers) stay here; anything else opens in the browser
                if (host == "disqus.com" || host.endsWith(".disqus.com") || host.endsWith(".google.com") || host.endsWith(".facebook.com") ||
                    host == "twitter.com" || host == "x.com" || host.endsWith(".twitter.com")) return false
                try { startActivity(Intent(Intent.ACTION_VIEW, request.url)) } catch (e: Exception) { }
                return true
            }
        }
        root.addView(w, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f))
        ViewCompat.setOnApplyWindowInsetsListener(root) { v, insets ->
            val b = insets.getInsets(WindowInsetsCompat.Type.systemBars() or WindowInsetsCompat.Type.displayCutout())
            v.setPadding(b.left, b.top, b.right, b.bottom); insets
        }
        setContentView(root)
        val html = page(this, params) ?: run { finish(); return }
        w.loadDataWithBaseURL("https://nimbus.invalid/embed/comments", html, "text/html", "utf-8", null)
    }

    override fun onDestroy() {
        web?.destroy(); web = null
        super.onDestroy()
    }

    companion object {
        private const val EXTRA_PARAMS = "params"
        private const val EXTRA_TITLE = "title"
        private val SAFE = Regex("^[A-Za-z0-9%._~=&-]{1,2000}$")

        fun start(ctx: Context, params: String, heading: String) {
            ctx.startActivity(Intent(ctx, CommentsActivity::class.java).putExtra(EXTRA_PARAMS, params).putExtra(EXTRA_TITLE, heading))
        }

        /** The embed page with this thread filled in and a policy that only lets its own script and Disqus run. */
        internal fun page(ctx: Context, params: String): String? {
            if (!SAFE.matches(params)) return null
            val tmpl = try { ctx.assets.open("comments.tmpl").bufferedReader().use { it.readText() } } catch (e: Exception) { return null }
            val nonce = ByteArray(18).also { SecureRandom().nextBytes(it) }.let { Base64.encodeToString(it, Base64.NO_WRAP or Base64.NO_PADDING or Base64.URL_SAFE) }
            val csp = "default-src 'none'; script-src 'nonce-$nonce' https://*.disqus.com https://*.disquscdn.com; style-src 'unsafe-inline' https://*.disquscdn.com; " +
                "img-src https: data:; font-src https://*.disquscdn.com data:; frame-src https://disqus.com https://*.disqus.com https://*.google.com https://*.facebook.com; " +
                "connect-src https://disqus.com https://*.disqus.com https://*.disquscdn.com; base-uri 'none'"
            return tmpl.replace("__NONCE__", nonce).replace("__PARAMS__", params)
                .replace("<meta name=\"referrer\" content=\"origin\">", "<meta name=\"referrer\" content=\"origin\"><meta http-equiv=\"Content-Security-Policy\" content=\"$csp\">")
        }
    }
}
