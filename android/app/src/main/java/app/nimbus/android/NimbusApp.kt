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

    /** Titles handed between screens (details/player) without re-fetching. */
    val titles = HashMap<String, Title>()

    val deviceName: String get() = listOf(Build.MANUFACTURER, Build.MODEL).filter { !it.isNullOrBlank() }
        .joinToString(" ").replaceFirstChar { it.uppercase() }.ifBlank { "Android device" }

    override fun onCreate() {
        super.onCreate()
        session = SessionStore(this, scope)
    }

    fun clientFor(baseUrl: String, fingerprint: String?, token: () -> String?): NimbusApi {
        lateinit var api: NimbusApi
        val client = Http.client(fingerprint, { api.host }, token)
        api = NimbusApi(baseUrl, client)
        return api
    }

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
        .crossfade(true)
        .build()
}
