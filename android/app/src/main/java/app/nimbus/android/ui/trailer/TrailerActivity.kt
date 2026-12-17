// Full-screen trailer playback using YouTube's IFrame player in a WebView.

package app.nimbus.android.ui.trailer

import android.annotation.SuppressLint
import android.content.Context
import android.content.Intent
import android.graphics.Color
import android.net.Uri
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.view.Gravity
import android.view.ViewGroup
import android.webkit.JavascriptInterface
import android.webkit.WebChromeClient
import android.webkit.WebResourceRequest
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.FrameLayout
import android.widget.TextView
import androidx.activity.ComponentActivity
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.WindowInsetsControllerCompat

/**
 * A title's trailer, played inside Nimbus with YouTube's own embedded player (the official IFrame player in a WebView;
 * nothing is downloaded from YouTube). If the video can't be embedded (the owner turned that off, error 101/150/152/153),
 * the WebView is missing, or it hasn't started after a while, the trailer opens in the YouTube app (or the browser) instead.
 */
class TrailerActivity : ComponentActivity() {
    private var web: WebView? = null
    private var ready = false
    private var left = false
    private val main = Handler(Looper.getMainLooper())

    @SuppressLint("SetJavaScriptEnabled")
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val key = intent.getStringExtra(EXTRA_KEY)?.takeIf { KEY.matches(it) } ?: run { finish(); return }
        WindowCompat.setDecorFitsSystemWindows(window, false)
        WindowInsetsControllerCompat(window, window.decorView).apply {
            hide(WindowInsetsCompat.Type.systemBars())
            systemBarsBehavior = WindowInsetsControllerCompat.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
        }
        val root = FrameLayout(this).apply { setBackgroundColor(Color.BLACK) }
        val w = try { WebView(this) } catch (e: Throwable) { null }       // some TV boxes ship without a working WebView
        if (w == null) { openInYouTube(key); return }
        web = w
        w.setBackgroundColor(Color.BLACK)
        w.settings.javaScriptEnabled = true
        w.settings.mediaPlaybackRequiresUserGesture = false
        w.settings.domStorageEnabled = true
        w.webChromeClient = WebChromeClient()
        w.webViewClient = object : WebViewClient() {
            // the page never leaves the trailer: a tap on the YouTube logo or a suggestion goes to the YouTube app instead
            override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean {
                if (!request.isForMainFrame) return false
                openInYouTube(key); return true
            }
        }
        w.addJavascriptInterface(Bridge(key), "NimbusTrailer")
        root.addView(w, FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))
        val yt = TextView(this).apply {
            text = "Open in YouTube"; setTextColor(Color.WHITE); textSize = 13f
            setPadding(28, 16, 28, 16); setBackgroundColor(0x66000000)
            isFocusable = true
            setOnClickListener { openInYouTube(key) }
        }
        root.addView(yt, FrameLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT, Gravity.TOP or Gravity.END).apply { setMargins(0, 36, 36, 0) })
        setContentView(root)
        w.loadDataWithBaseURL(ORIGIN + "/", page(key), "text/html", "utf-8", null)
        main.postDelayed({ if (!ready && !left) openInYouTube(key) }, 15_000)      // never a black screen forever
    }

    private inner class Bridge(private val key: String) {
        @JavascriptInterface fun ready() { main.post { ready = true } }
        @JavascriptInterface fun error(code: Int) { main.post { if (!left) openInYouTube(key) } }
        @JavascriptInterface fun ended() { main.post { finish() } }
    }

    private fun openInYouTube(key: String) {
        if (left) return
        left = true
        try { startActivity(Intent(Intent.ACTION_VIEW, Uri.parse("https://www.youtube.com/watch?v=$key"))) } catch (e: Exception) { }
        finish()
    }

    override fun onPause() { super.onPause(); web?.onPause() }
    override fun onResume() { super.onResume(); web?.onResume() }
    override fun onDestroy() {
        main.removeCallbacksAndMessages(null)
        web?.apply { loadUrl("about:blank"); (parent as? ViewGroup)?.removeView(this); destroy() }
        web = null
        super.onDestroy()
    }

    companion object {
        const val EXTRA_KEY = "trailer_key"
        private val KEY = Regex("^[A-Za-z0-9_-]{6,20}$")
        private const val ORIGIN = "https://nimbus.app.local"

        fun start(ctx: Context, key: String) {
            val i = Intent(ctx, TrailerActivity::class.java).putExtra(EXTRA_KEY, key)
            if (ctx !is android.app.Activity) i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            ctx.startActivity(i)
        }

        /** YouTube's IFrame player filling the screen; it reports ready / errors / the end back through NimbusTrailer. */
        private fun page(key: String) = """
            <!doctype html><html><head><meta name="viewport" content="width=device-width,initial-scale=1">
            <style>html,body{margin:0;height:100%;background:#000;overflow:hidden}#p{position:absolute;top:0;left:0;width:100%;height:100%}</style>
            </head><body><div id="p"></div>
            <script>
              function onYouTubeIframeAPIReady(){
                new YT.Player('p',{videoId:'$key',width:'100%',height:'100%',
                  playerVars:{autoplay:1,playsinline:1,rel:0,fs:0,origin:'$ORIGIN'},
                  events:{onReady:function(e){NimbusTrailer.ready();e.target.playVideo();},
                          onError:function(e){NimbusTrailer.error(e.data|0);},
                          onStateChange:function(e){if(e.data===0)NimbusTrailer.ended();}}});
              }
            </script>
            <script src="https://www.youtube.com/iframe_api"></script>
            </body></html>
        """.trimIndent()
    }
}
