// Application class: holds the app-wide singletons (session, API client, sync, saved servers, the on-phone
// library/server, image loader) that screens reach through app().

package app.nimbus.android

import app.nimbus.android.ui.tv.isTv
import android.app.Application
import android.os.Build
import app.nimbus.android.data.Anywhere
import app.nimbus.android.data.ConnHealth
import app.nimbus.android.data.Failover
import app.nimbus.android.data.Http
import app.nimbus.android.data.KeyVault
import app.nimbus.android.data.NimbusApi
import app.nimbus.android.data.PortableRelay
import app.nimbus.android.data.SavedServer
import app.nimbus.android.data.ServerBook
import app.nimbus.android.data.arr
import app.nimbus.android.data.exportProfile
import app.nimbus.android.data.importProfile
import app.nimbus.android.data.s
import app.nimbus.android.data.portablePull
import app.nimbus.android.data.portablePush
import app.nimbus.android.data.profileCards
import app.nimbus.android.data.Session
import app.nimbus.android.ui.tv.*
import app.nimbus.android.data.SessionStore
import app.nimbus.android.data.Title
import app.nimbus.android.sync.SyncEngine
import app.nimbus.android.sync.SyncPersistence
import app.nimbus.android.sync.SyncTransport
import coil.ImageLoader
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull
import coil.ImageLoaderFactory
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.async
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.collectLatest
import kotlinx.coroutines.flow.distinctUntilChangedBy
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

    /** Every server this app is signed in to. The session holds the one in use; the others wait here. */
    val servers by lazy { ServerBook(if (isTour) null else File(filesDir, "servers.json")) }

    /** Keeps the current server signed in (in the book) and shows the connect screens for one more. */
    fun addServer() {
        servers.remember(session.current)
        session.update { Session(deviceId = it.deviceId, gridColumns = it.gridColumns, prefs = it.prefs) }
    }

    /** Makes another saved server the one in use, with the profile that was open there. */
    fun switchServer(key: String) {
        val to = servers.get(key) ?: return
        scope.launch(Dispatchers.IO) { Anywhere.stop() }
        servers.remember(session.current)
        session.update { to.toSession(it) }
        syncNow()
    }

    /** Signs this device out of a saved server that isn't the one in use, and forgets it. */
    fun forgetServer(key: String) {
        val o = servers.get(key) ?: return
        servers.remove(key)
        scope.launch(Dispatchers.IO) { try { apiOf(o).logout() } catch (e: Exception) { } }
    }

    internal fun apiOf(o: SavedServer): NimbusApi {
        lateinit var a: NimbusApi
        a = NimbusApi(o.baseUrl, Http.client(o.fingerprint, { a.host }, { o.token }, { o.profileId }, 8))
        return a
    }

    /** "Bring my profile": copies a profile from another server this app is signed in to onto the one in use. Returns its id here. */
    suspend fun bringProfile(from: SavedServer): String? = kotlinx.coroutines.withContext(Dispatchers.IO) {
        val bundle = apiOf(from).exportProfile(from.profileId ?: return@withContext null)
        val id = api?.importProfile(bundle)
        bundle.s("uuid")?.let { uuid -> servers.put(from.copy(profileUuid = uuid)) }
        id
    }

    private val relayLock = Mutex()

    /**
     * A roaming profile: the same person's profile on several servers. Ratings, lists and the profile's look are carried
     * between them by this app (the servers never talk to each other). Watch progress stays per server.
     */
    fun relayPortable() {
        val s = session.current
        if (s.standalone || isTour) return
        val pid = s.profileId ?: return
        val here = api ?: return
        scope.launch(Dispatchers.IO) {
            relayLock.withLock {
                try {
                    val key = SavedServer.keyOf(s)
                    if (servers.get(key)?.profileUuid == null || servers.get(key)?.profileId != pid) servers.remember(s, here.profileCards().firstOrNull { it.id == pid }?.uuid)
                    val uuid = servers.get(key)?.profileUuid ?: return@withLock
                    for (o in servers.others(s)) {
                        val opid = o.profileId ?: continue
                        if (o.profileUuid != uuid) continue
                        try {
                            val there = apiOf(o)
                            var rec = o
                            // this server -> that one, then back; marks stop a change from bouncing between the two for ever
                            for ((from, fromPid, to, toPid, cur) in listOf(Hop(here, pid, there, opid, "in:$key"), Hop(there, opid, here, pid, "out:$key"))) {
                                val page = from.portablePull(fromPid, rec.cursors[cur])
                                val (body, marks) = PortableRelay.plan(page["changes"].arr(), rec.relayed, s.deviceId, System.currentTimeMillis())
                                if (body != null) to.portablePush(toPid, body)
                                val next = (page["cursor"] as? kotlinx.serialization.json.JsonPrimitive)?.content
                                rec = rec.copy(relayed = marks, cursors = if (next != null) rec.cursors + (cur to next) else rec.cursors)
                                servers.put(rec)
                            }
                        } catch (e: Exception) { /* that server is off or out of reach: next time */ }
                    }
                } catch (e: Exception) { }
            }
        }
    }
    private data class Hop(val from: NimbusApi, val fromPid: String, val to: NimbusApi, val toPid: String, val cursor: String)

    /** "Nimbus on this phone": the folders the user picked on this device, scanned and served through the same API as a real server. */
    val local: app.nimbus.android.local.LocalLibrary by lazy { app.nimbus.android.local.LocalLibrary(this).also { l -> l.remoteFiles = { storage.libraryFiles().map { Triple(it.path, it.size, it.modified) } } } }
    /** Storage on this phone: copy / move to Google Drive, folders and other apps (local/LocalStorage.kt). */
    val storage: app.nimbus.android.local.LocalStorage by lazy { app.nimbus.android.local.LocalStorage(this, local) }
    private var localServer: app.nimbus.android.local.LocalServer? = null
    /** Bumped when the on-device library changes (scan finished, artwork arrived) so the browse screens reload. */
    val libraryVersion = androidx.compose.runtime.mutableStateOf(0)

    /** Makes this phone its own library and signs the app in to it. Keeps whatever was set up here before. */
    fun startStandalone() {
        session.update {
            it.copy(baseUrl = "http://127.0.0.1:${local.port}", token = local.token, fingerprint = null, secure = false, urls = emptyList(), serverName = "This phone",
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
        !session.current.flag("noDownloads", isTv())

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
        app.nimbus.android.data.Party.currentApi = { api }
        app.nimbus.android.data.Party.onTrouble = { networkChanged() }
        if (!isTour) {
            watchNetwork()
            syncSharedKeys()
        }
        // debug builds: log slow work on the main thread (disk, network) so it gets fixed before it becomes a freeze
        if ((applicationInfo.flags and android.content.pm.ApplicationInfo.FLAG_DEBUGGABLE) != 0) try {
            android.os.StrictMode.setThreadPolicy(android.os.StrictMode.ThreadPolicy.Builder().detectNetwork().detectCustomSlowCalls().penaltyLog().build())
        } catch (e: Exception) { }
    }

    private fun syncSharedKeys() = scope.launch(Dispatchers.IO) {
        session.state.distinctUntilChangedBy {
            listOf(it.serverId, it.baseUrl, it.token, it.fingerprint, it.secure)
        }.collectLatest { signedIn ->
            val base = signedIn.baseUrl ?: return@collectLatest
            if (!signedIn.signedIn || signedIn.standalone) return@collectLatest
            val server = signedIn.serverId ?: base
            val client = clientFor(base, signedIn.fingerprint, secure = { signedIn.secure }) { signedIn.token }
            while (true) {
                val before = KeyVault.get(this@NimbusApp, "tmdb_api_key")
                val synced = KeyVault.sync(this@NimbusApp, client, server)
                if (before != KeyVault.get(this@NimbusApp, "tmdb_api_key") && local.tmdbKey.isEmpty() && local.configured) {
                    rescanLocal()
                }
                delay(if (synced == KeyVault.Outcome.KEEP) 20_000L else 5 * 60_000L)
            }
        }
    }

    fun clientFor(baseUrl: String, fingerprint: String?, connectSeconds: Long = 8, secure: () -> Boolean = { false }, token: () -> String?): NimbusApi {
        lateinit var api: NimbusApi
        val client = Http.client(fingerprint, { api.host }, token, { session.current.profileId }, connectSeconds, secure)
        api = NimbusApi(baseUrl, client)
        return api
    }

    /** Set when the server answers only over plain http but we've pinned its https: says why we won't connect. */
    val secureDownHint = kotlinx.coroutines.flow.MutableStateFlow<String?>(null)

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
        // https first; once this server has answered over https, plain http on a network is never used for it again
        val real = Failover.order(base, s.urls, s.p2pId, s.secure).filter { !(it.startsWith("https://") && s.fingerprint == null) }
        run {
            // every address at once (a few seconds at most, not a few seconds each); on mobile data the tunnel starts
            // alongside, since the home addresses almost never answer there
            // (started on the app's scope: a slow probe never holds up the answer once a better address has replied)
            val probes = real.map { u -> scope.async(Dispatchers.IO) { answers(u, s.fingerprint, s.serverId) } }
            val warm = s.p2pId?.takeIf { !onUnmetered }?.let { id -> scope.async(Dispatchers.IO) { openTunnel(id, s.p2pRelay, s.serverId) } }
            for ((i, u) in real.withIndex()) {
                if (!probes[i].await()) continue
                probes.forEach { it.cancel() }
                secureDownHint.value = null
                val pinned = u.startsWith("https://") && s.fingerprint != null
                if (u != base || (pinned && !s.secure)) session.update { it.copy(baseUrl = u, secure = it.secure || pinned) }
                if (Failover.isTunnel(base) || warm != null) stopTunnelLater()
                refreshServerInfo()
                return@run true
            }
            // nothing direct answered (mobile data, someone else's Wi-Fi…): the zero-setup tunnel, if the server has one
            val id = s.p2pId ?: return@run noSecureRoute(s)
            val tunnel = (warm?.await() ?: openTunnel(id, s.p2pRelay, s.serverId)) ?: return@run noSecureRoute(s)
            secureDownHint.value = null
            if (tunnel != session.current.baseUrl) session.update { it.copy(baseUrl = tunnel) }
            refreshServerInfo()
            true
        }
    }

    /** Nothing encrypted answered. If our server still answers over plain http on the home network, say why we
     *  won't use it (its secure connection isn't running) instead of a bare "can't reach". Always returns false. */
    private suspend fun noSecureRoute(s: app.nimbus.android.data.Session): Boolean {
        if (s.secure) {
            val plain = s.urls.filter { it.startsWith("http://") && !Failover.privateHttp(it) && !(s.p2pId != null && Failover.isTunnel(it)) }
            val up = plain.any { answers(it, null, s.serverId, 3000) }
            secureDownHint.value = if (up) "Its secure connection isn't running — update or restart Nimbus on that computer." else null
        }
        return false
    }

    /** True when the Nimbus at `u` answers and is our server. */
    private suspend fun answers(u: String, fingerprint: String?, serverId: String?, ms: Long = 4500): Boolean = try {
        val id = kotlinx.coroutines.withTimeoutOrNull(ms) { clientFor(u, if (u.startsWith("https://")) fingerprint else null, 3) { null }.ping() }
        id != null && (serverId.isNullOrEmpty() || id == serverId)
    } catch (e: Exception) { false }

    /** The tunnel's base URL once our server answers through it (restarted once if an old tunnel went stale), or null. */
    suspend fun openTunnel(id: String, relay: String?, serverId: String?): String? = kotlinx.coroutines.withContext(Dispatchers.IO) {
        if (!Anywhere.available) return@withContext null
        for (fresh in listOf(false, true)) {
            val b = kotlinx.coroutines.withTimeoutOrNull(30_000) { kotlinx.coroutines.runInterruptible { Anywhere.open(id, relay, fresh) } } ?: continue
            if (answers(b, null, serverId, 15_000)) return@withContext b
        }
        null
    }

    private var tunnelStop: kotlinx.coroutines.Job? = null

    /** Back on a real address: close the tunnel in a few minutes (a film already playing through it keeps going). */
    private fun stopTunnelLater() {
        tunnelStop?.cancel()
        tunnelStop = scope.launch(Dispatchers.IO) {
            kotlinx.coroutines.delay(5 * 60_000L)
            if (!Failover.isTunnel(session.current.baseUrl)) Anywhere.stop()
        }
    }

    /** Keeps the list of addresses fresh (the server's IP changes, remote access gets switched on later…). */
    private suspend fun refreshServerInfo() {
        try {
            val info = api?.serverInfo() ?: return
            if (info.id.isNotEmpty() && !session.current.serverId.isNullOrEmpty() && info.id != session.current.serverId) return
            session.update {
                it.copy(
                    urls = Failover.keep(listOfNotNull(it.baseUrl) + info.urls + it.urls, info.p2pId ?: it.p2pId),
                    p2pId = info.p2pId ?: it.p2pId, p2pRelay = if (info.p2pId != null) info.p2pRelay else it.p2pRelay,
                    // never replaces a certificate we already pinned — except over the tunnel, where iroh has already
                    // proved this is our server (its id is the tunnel's key), so a server that made a new certificate
                    // can't lock its own apps out of the home network
                    fingerprint = if (it.p2pId != null && Failover.isTunnel(it.baseUrl) && info.fingerprint != null) info.fingerprint else it.fingerprint ?: info.fingerprint,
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
            ConnHealth.setActive(base)
            val key = base to s.fingerprint
            if (apiFor != key || cachedApi == null) {
                cachedApi = clientFor(base, s.fingerprint, secure = { session.current.secure }) { session.current.token }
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

    /** The profile's named lists (My List and the ones the person made), on top of [sync]. */
    val lists: app.nimbus.android.data.UserLists? get() = sync?.let { app.nimbus.android.data.UserLists(it) }

    fun syncNow() {
        if (session.current.standalone) return       // one device, nothing to sync with: the local copy is the truth
        val api = api ?: return
        val eng = sync ?: return
        val pid = session.current.profileId ?: return
        scope.launch(Dispatchers.IO) {
            val ok = syncLock.withLock {
                eng.sync(object : SyncTransport {
                    override suspend fun pull(since: String?): JsonObject = api.syncPull(pid, since)
                    override suspend fun push(body: JsonObject): JsonObject = api.syncPush(pid, body)
                })
            }
            if (ok) { syncRetryDelay = 0L; relayPortable() }
            else if (eng.pendingCount() > 0) retrySync()      // a save the server didn't get (Wi-Fi blip, server restarting): keep trying
        }
    }

    /** Unsent changes are kept on the phone; this tries again by itself, 3 s then doubling up to a minute, instead of waiting for the next tap. */
    private var syncRetryDelay = 0L
    private var syncRetryJob: kotlinx.coroutines.Job? = null
    private fun retrySync() {
        if (syncRetryJob?.isActive == true) return
        syncRetryDelay = app.nimbus.android.sync.SyncRetry.next(syncRetryDelay)
        val wait = syncRetryDelay
        syncRetryJob = scope.launch { kotlinx.coroutines.delay(wait); syncRetryJob = null; syncNow() }
    }

    /** For pictures from anywhere but the server (TMDB covers, avatars): the ordinary certificate checks. */
    private val publicImageClient by lazy { OkHttpClient() }

    override fun newImageLoader(): ImageLoader = ImageLoader.Builder(this)
        // The server's own images go through its client (adds the token, pins its certificate). Everything else
        // (image.tmdb.org covers and backdrops) must NOT: that client trusts only the paired server's certificate,
        // so every TMDB picture failed on phones while names and descriptions (from the server) loaded fine.
        .callFactory {
            okhttp3.Call.Factory { req ->
                val a = api
                val serverHost = a?.baseUrl?.toHttpUrlOrNull()?.host
                if (a != null && req.url.host == serverHost) a.client.newCall(req) else publicImageClient.newCall(req)
            }
        }
        .components { add(coil.decode.SvgDecoder.Factory()) }      // the built-in avatar library is SVG
        .crossfade(180)
        // TV sticks are short of memory and decode slowly: 16-bit pictures halve both (posters look the same at TV distance)
        .allowRgb565(isTv())
        .build()
}
