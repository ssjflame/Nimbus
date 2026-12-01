package app.nimbus.android

import android.app.Application
import android.os.Build
import app.nimbus.android.data.Http
import app.nimbus.android.data.NimbusApi
import app.nimbus.android.data.Session
import app.nimbus.android.data.SessionStore
import app.nimbus.android.data.Title
import app.nimbus.android.sync.SyncEngine
import app.nimbus.android.sync.SyncPersistence
import app.nimbus.android.sync.SyncTransport
import coil.ImageLoader
import coil.ImageLoaderFactory
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.serialization.json.JsonObject
import okhttp3.OkHttpClient
import java.io.File

/** App-wide singletons (no DI framework: one small container keeps the build simple). */
class NimbusApp : Application(), ImageLoaderFactory {
    val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)
    lateinit var session: SessionStore
        private set

    private var apiFor: Pair<String, String?>? = null
    private var cachedApi: NimbusApi? = null
    private var cachedSync: Pair<String, SyncEngine>? = null
    private val syncLock = Mutex()

    val downloads by lazy { app.nimbus.android.downloads.DownloadStore(this) }

    /** "Nimbus on this phone": the folders the user picked on this device, scanned and served through the same API as a real server. */
    val local by lazy { app.nimbus.android.local.LocalLibrary(this) }
    private var localServer: app.nimbus.android.local.LocalServer? = null
    /** Bumped when the on-device library changes (scan finished, artwork arrived) so the browse screens reload. */
    val libraryVersion = androidx.compose.runtime.mutableStateOf(0)

    /** Makes this phone its own library and signs the app in to it. Keeps whatever was set up here before. */
    fun startStandalone() {
        session.update {
            it.copy(baseUrl = "http://127.0.0.1:${local.port}", token = local.token, fingerprint = null, urls = emptyList(), serverName = "This phone",
                serverId = "local-" + local.token.take(12), userName = "", role = "owner", profileId = null, profileName = null, profileAvatar = null)
        }
        ensureLocal()
    }

    /** Standalone mode needs the loopback server running before any screen asks for data. Safe to call often. */
    @Synchronized fun ensureLocal() {
        if (!session.current.standalone) return
        if (localServer?.isAlive != true) {
            val srv = try { app.nimbus.android.local.LocalServer(this, local, local.port).apply { start(fi.iki.elonen.NanoHTTPD.SOCKET_READ_TIMEOUT, true) } }
                catch (e: Exception) { try { app.nimbus.android.local.LocalServer(this, local, 0).apply { start(fi.iki.elonen.NanoHTTPD.SOCKET_READ_TIMEOUT, true) } } catch (e2: Exception) { return } }
            localServer = srv
            local.port = srv.listeningPort
            local.onChange = { scope.launch { libraryVersion.value++ } }
            rescanLocal()
        }
        val base = "http://127.0.0.1:${localServer?.listeningPort ?: local.port}"
        if (session.current.baseUrl != base) session.update { it.copy(baseUrl = base) }
    }

    /** Walks the chosen folders again and fetches missing artwork, off the main thread. */
    fun rescanLocal() {
        Thread { try { local.scan(); local.enrich() } catch (e: Exception) { } }.apply { isDaemon = true; name = "nimbus-local-scan" }.start()
    }

    /** Downloads make no sense when the films are already on this phone, and are off by default on TV boxes (little storage). */
    val canDownloadHere: Boolean get() = !session.current.standalone &&
        !session.current.flag("noDownloads", packageManager.hasSystemFeature("android.software.leanback"))

    /** Titles handed between screens (details/player) without re-fetching. */
    val titles = HashMap<String, Title>()

    val deviceName: String get() = listOf(Build.MANUFACTURER, Build.MODEL).filter { !it.isNullOrBlank() }
        .joinToString(" ").replaceFirstChar { it.uppercase() }.ifBlank { "Android device" }

    /** Debug builds only: the screen tour (`:tour` process) shows every screen with invented data and never touches the real sign-in. */
    val isTour: Boolean by lazy {
        val name = try { if (Build.VERSION.SDK_INT >= 28) Application.getProcessName() else File("/proc/self/cmdline").readText().trim('\u0000', ' ') } catch (e: Exception) { "" }
        name.endsWith(":tour")
    }

    override fun onCreate() {
        super.onCreate()
        session = SessionStore(this, scope, ephemeral = isTour)
        if (!isTour) watchNetwork()
        // debug builds: log slow work on the main thread (disk, network) so it gets fixed before it becomes a freeze
        if ((applicationInfo.flags and android.content.pm.ApplicationInfo.FLAG_DEBUGGABLE) != 0) try {
            android.os.StrictMode.setThreadPolicy(android.os.StrictMode.ThreadPolicy.Builder().detectNetwork().detectCustomSlowCalls().penaltyLog().build())
        } catch (e: Exception) { }
    }

    fun clientFor(baseUrl: String, fingerprint: String?, connectSeconds: Long = 8, token: () -> String?): NimbusApi {
        lateinit var api: NimbusApi
        val client = Http.client(fingerprint, { api.host }, token, { session.current.profileId }, connectSeconds)
        api = NimbusApi(baseUrl, client)
        return api
    }

    private val reconnectLock = Mutex()
    private var lastReconnect = 0L

    /**
     * Finds an address of the signed-in server that answers right now and switches to it: the current one first, then
     * the rest in the server's own order (home Wi-Fi, direct over the internet, Tailscale). An address only counts when
     * the Nimbus behind it has our server's id, and https ones only with the certificate we pinned when pairing.
     */
    suspend fun reconnect(): Boolean = reconnectLock.withLock {
        val s = session.current
        if (s.standalone) { ensureLocal(); return@withLock true }
        val base = s.baseUrl ?: return@withLock false
        lastReconnect = System.currentTimeMillis()
        for (u in (listOf(base) + s.urls).distinct()) {
            if (u.startsWith("https://") && s.fingerprint == null) continue
            val ok = try {
                val id = kotlinx.coroutines.withTimeoutOrNull(4500) { clientFor(u, s.fingerprint, 3) { null }.ping() }
                id != null && (s.serverId.isNullOrEmpty() || id == s.serverId)
            } catch (e: Exception) { false }
            if (!ok) continue
            if (u != base) session.update { it.copy(baseUrl = u) }
            refreshServerInfo()
            return@withLock true
        }
        false
    }

    /** Keeps the list of addresses fresh (the server's IP changes, remote access gets switched on later…). */
    private suspend fun refreshServerInfo() {
        try {
            val info = api?.serverInfo() ?: return
            if (info.id.isNotEmpty() && !session.current.serverId.isNullOrEmpty() && info.id != session.current.serverId) return
            session.update {
                it.copy(
                    urls = (listOfNotNull(it.baseUrl) + info.urls + it.urls).distinct().take(8),
                    fingerprint = it.fingerprint ?: info.fingerprint,      // never replaces a certificate we already pinned
                    serverName = info.name.ifBlank { it.serverName ?: "" },
                )
            }
        } catch (e: Exception) { }
    }

    /** Wi-Fi ↔ mobile data ↔ VPN: look for the server again whenever the network changes. */
    private fun watchNetwork() {
        try {
            val cm = getSystemService(CONNECTIVITY_SERVICE) as android.net.ConnectivityManager
            cm.registerDefaultNetworkCallback(object : android.net.ConnectivityManager.NetworkCallback() {
                override fun onAvailable(network: android.net.Network) { networkChanged() }
                override fun onLost(network: android.net.Network) { networkChanged() }
            })
        } catch (e: Exception) { }
    }

    /** Also called when the app comes back to the front. */
    fun networkChanged() {
        if (!this::session.isInitialized || !session.current.signedIn) return
        scope.launch(Dispatchers.IO) {
            kotlinx.coroutines.delay(800)        // let the new network settle (and collapse bursts of callbacks)
            if (System.currentTimeMillis() - lastReconnect < 700) return@launch
            if (reconnect()) syncNow()
        }
    }

    /** True when the phone's current connection goes through a VPN (shown before downloads to the server are started). */
    val vpnActive: Boolean get() = try {
        val cm = getSystemService(CONNECTIVITY_SERVICE) as android.net.ConnectivityManager
        cm.getNetworkCapabilities(cm.activeNetwork)?.hasTransport(android.net.NetworkCapabilities.TRANSPORT_VPN) == true
    } catch (e: Exception) { false }

    /** Not on the server's own network: on mobile data, or reaching it over the internet / Tailscale. "Quality away from home" applies. */
    val awayFromHome: Boolean get() {
        val host = api?.host ?: return false
        val lan = host.endsWith(".local") || host.startsWith("192.168.") || host.startsWith("10.") || Regex("""172\.(1[6-9]|2\d|3[01])\..*""").matches(host)
        return !lan || !onUnmetered
    }

    /** True on Wi-Fi / ethernet (not metered mobile data): used by "Download on Wi-Fi only". */
    val onUnmetered: Boolean get() = try {
        val cm = getSystemService(CONNECTIVITY_SERVICE) as android.net.ConnectivityManager
        cm.getNetworkCapabilities(cm.activeNetwork)?.hasCapability(android.net.NetworkCapabilities.NET_CAPABILITY_NOT_METERED) == true
    } catch (e: Exception) { true }

    /** The API for the signed-in server (rebuilt when the server or its pinned certificate changes). */
    val api: NimbusApi?
        get() {
            val s: Session = session.current
            val base = s.baseUrl ?: return null
            val key = base to s.fingerprint
            if (apiFor != key || cachedApi == null) {
                cachedApi = clientFor(base, s.fingerprint) { session.current.token }
                apiFor = key
            }
            return cachedApi
        }

    val httpClient: OkHttpClient get() = api?.client ?: OkHttpClient()

    /** The synced copy of the current profile's state (progress, lists, ratings). */
    val sync: SyncEngine?
        get() {
            val s = session.current
            val pid = s.profileId ?: return null
            val key = "${s.serverId ?: s.baseUrl}:$pid"
            cachedSync?.let { if (it.first == key) return it.second }
            val file = File(filesDir, "sync-" + key.hashCode().toUInt().toString(16) + ".json")
            val eng = SyncEngine(object : SyncPersistence {
                override fun read(): String? = try { if (file.exists()) file.readText() else null } catch (e: Exception) { null }
                override fun write(text: String) { try { val tmp = File(file.path + ".tmp"); tmp.writeText(text); tmp.renameTo(file) } catch (e: Exception) { } }
            }, s.deviceId)
            cachedSync = key to eng
            return eng
        }

    fun syncNow() {
        if (session.current.standalone) return       // one device, nothing to sync with: the local copy is the truth
        val api = api ?: return
        val eng = sync ?: return
        val pid = session.current.profileId ?: return
        scope.launch(Dispatchers.IO) {
            syncLock.withLock {
                eng.sync(object : SyncTransport {
                    override suspend fun pull(since: String?): JsonObject = api.syncPull(pid, since)
                    override suspend fun push(body: JsonObject): JsonObject = api.syncPush(pid, body)
                })
            }
        }
    }

    override fun newImageLoader(): ImageLoader = ImageLoader.Builder(this)
        .okHttpClient { httpClient }      // adds the token for the server's own images, pins its certificate
        .components { add(coil.decode.SvgDecoder.Factory()) }      // the built-in avatar library is SVG
        .crossfade(true)
        .build()
}
