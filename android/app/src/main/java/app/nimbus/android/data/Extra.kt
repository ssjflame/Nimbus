// More NimbusApi calls and models: errors, limits, devices, members/permissions, profile cards and
// attach (handoff) requests. Used by the People, Devices and Bring-a-profile screens.

package app.nimbus.android.data

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import okhttp3.Request

/* People, devices, PINs and bringing a profile along: the newer account API. Everything here reads the server's
   answers forgivingly, so an older server (which lacks an endpoint or a field) simply shows less. */

/** Like ApiException, but keeps the server's whole answer: the app needs its hints (`pin`, `password`, `attach`…). */
class ApiError(val code: Int, message: String, val body: JsonObject = JsonObject(emptyMap())) : Exception(message) {
    /** "required" = enter the profile's PIN, "setup-required" = this profile must get a PIN first. */
    val pin: String? get() = body.s("pin")
    val needsPassword: Boolean get() = body.s("password") == "required"
    val offline: Boolean get() = code < 0
    val missing: Boolean get() = code == 404 || code == 405
}

/** One request with any method. Throws ApiError with a readable message. */
suspend fun NimbusApi.send(method: String, path: String, body: JsonObject? = null): JsonObject = withContext(Dispatchers.IO) {
    val b = Request.Builder().url(baseUrl + path)
    when (method) {
        "GET" -> b.get()
        "DELETE" -> if (body != null) b.delete(Http.body(body)) else b.delete()
        else -> b.method(method, Http.body(body ?: JsonObject(emptyMap())))
    }
    try {
        client.newCall(b.build()).execute().use { res ->
            val text = res.body?.string() ?: ""
            val o = try { Http.json.parseToJsonElement(text).obj() } catch (e: Exception) { null } ?: JsonObject(emptyMap())
            if (!res.isSuccessful) {
                val msg = o.s("error") ?: when (res.code) {
                    401 -> "Please sign in again"
                    403 -> "You don't have permission to do that"
                    404 -> "This server doesn't support that yet. Update Nimbus on the server"
                    429 -> "Too many tries. Wait a few minutes and try again"
                    else -> "The server answered with an error (${res.code})"
                }
                throw ApiError(res.code, msg, o)
            }
            o
        }
    } catch (e: ApiError) {
        throw e
    } catch (e: java.io.IOException) {
        throw ApiError(-1, "Can't reach the server. Check that it's on and you're connected")
    }
}

data class Limits(val profiles: List<String>? = null, val noAdd: Boolean = false, val noSettings: Boolean = false, val kids: Boolean = false) {
    val any: Boolean get() = profiles != null || noAdd || noSettings || kids

    /** In plain words, for "This device" and the device list. */
    fun describe(profileNames: Map<String, String> = emptyMap()): List<String> = buildList {
        if (kids) add("Kids device: only Kids profiles")
        if (profiles != null) add("Only these profiles: " + profiles.joinToString(", ") { profileNames[it] ?: "a profile" })
        if (noAdd) add("Can't add to, change or delete from the library")
        if (noSettings) add("Can't change the server's settings, people or devices")
    }

    fun toJson(): JsonObject = buildJsonObject {
        if (profiles != null) put("profiles", JsonArray(profiles.map { JsonPrimitive(it) }))
        if (noAdd) put("noAdd", true)
        if (noSettings) put("noSettings", true)
        if (kids) put("kids", true)
    }

    companion object {
        fun from(o: JsonObject?): Limits {
            if (o == null) return Limits()
            val ps = ((o["profiles"] ?: o["allowedProfiles"]) as? JsonArray)?.mapNotNull { it.str() }
            return Limits(ps, o["noAdd"].bool() || o["noUpdate"].bool(), o["noSettings"].bool(), o["kids"].bool() || o["kidsDevice"].bool())
        }
    }
}

data class DeviceInfo(
    val id: String, val name: String, val platform: String, val current: Boolean, val limits: Limits,
    val trusted: Boolean, val profiles: List<String>?, val mayUpdate: Boolean, val canChange: Boolean,
    val userId: String?, val userName: String?, val userRole: String?, val via: String?, val lastSeen: Long?,
) {
    companion object {
        fun from(o: JsonObject): DeviceInfo? {
            val id = o.s("id") ?: return null
            val u = o["user"].obj()
            return DeviceInfo(
                id, o.s("name") ?: "Device", o.s("platform") ?: "", o["current"].bool(), Limits.from(o["limits"].obj()),
                o["trusted"].bool(), (o["profiles"] as? JsonArray)?.mapNotNull { it.str() }, o["mayUpdate"].bool(), o["canChange"].bool(),
                u?.s("id"), u?.s("name"), u?.s("role"), o.s("via"), o["lastSeen"].long(),
            )
        }
    }
}

data class ProfileRef(val id: String, val name: String, val kids: Boolean, val owner: String?)

/** Someone with an account on the server. `perms`: every permission switch the server reports, by its key. */
data class Member(
    val id: String, val name: String, val role: String, val perms: Map<String, Boolean>, val canEdit: Boolean,
    val pending: Boolean, val devices: Int, val invite: String?, val requirePin: Boolean?,
) {
    val isAdmin: Boolean get() = role == "admin" || role == "coowner"
    val isOwner: Boolean get() = role == "owner"

    companion object {
        fun from(o: JsonObject): Member? {
            val id = o.s("id") ?: return null
            val perms = o["perms"].obj()?.mapNotNull { (k, v) -> (v as? JsonPrimitive)?.let { k to v.bool() } }?.toMap() ?: emptyMap()
            return Member(
                id, o.s("name") ?: "", (o.s("role") ?: "member").let { if (it == "coowner") "admin" else it }, perms, o["canEdit"].bool(),
                o["pending"].bool(), o["devices"].int() ?: 0, o["invite"].obj()?.s("code"),
                if (o.containsKey("requirePin")) o["requirePin"].bool() else null,
            )
        }
    }
}

/** What an owner or admin can switch on for a member. The server decides which of these exist; the app only names them. */
object PermLabels {
    val known: List<Pair<String, String>> = listOf(
        "download" to "Send downloads to this server",
        "upload" to "Add files",
        "editLibrary" to "Edit library & subtitles",
        "approveRequests" to "Approve requests",
        "convert" to "Shrink files",
    )
    private const val LEGACY = "canAddToServer"
    fun isLegacy(key: String): Boolean = key.startsWith("can")

    /** The switches to show for a person, in a fixed order: (key, label, on). */
    fun switches(perms: Map<String, Boolean>): List<Triple<String, String, Boolean>> {
        val fine = known.filter { perms.containsKey(it.first) }.map { Triple(it.first, it.second, perms[it.first] == true) }
        if (fine.isNotEmpty()) return fine
        // an older server has one combined switch
        if (!perms.containsKey(LEGACY)) return emptyList()
        return listOf(Triple(LEGACY, "Add to the library (downloads, files, edits)", perms[LEGACY] == true))
    }

    fun summary(m: Member): String = when {
        m.isOwner -> "Owner"
        m.isAdmin -> "Admin"
        else -> {
            val on = switches(m.perms).count { it.third }
            if (on == 0) "Member" else "Member · $on extra permission" + (if (on == 1) "" else "s")
        }
    }
}

/** A request to put a profile on a device, waiting for someone to approve it. */
data class AttachRequest(
    val id: String, val state: String, val code: String?, val deviceName: String, val userName: String,
    val profileId: String?, val profileName: String?, val expires: Long,
    /** The last digits of the code the new device shows, to compare by eye. */
    val hint: String? = null,
    /** Came from the earlier attach endpoints: approving needs the code typed in. */
    val old: Boolean = true,
) {
    companion object {
        fun from(o: JsonObject?): AttachRequest? {
            val id = o?.s("id") ?: return null
            val p = o["profile"].obj()
            return AttachRequest(id, o.s("state") ?: "pending", o.s("code"), o["device"].obj()?.s("name") ?: "A new device",
                o["user"].obj()?.s("name") ?: "", p?.s("id"), p?.s("name"), o["expires"].long() ?: 0L)
        }
    }
}

data class ProfileCard(val id: String, val name: String, val color: Int, val face: Int, val kids: Boolean, val avatar: String?, val hasPin: Boolean, val uuid: String?, val pinSetup: Boolean)

suspend fun NimbusApi.profileCards(): List<ProfileCard> = send("GET", "/api/profiles")["profiles"].arr().mapNotNull {
    val o = it.obj() ?: return@mapNotNull null
    ProfileCard(o.s("id") ?: return@mapNotNull null, o.s("name") ?: "Profile", o["color"].int() ?: 0, o["face"].int() ?: 0, o["kids"].bool(),
        o.s("avatar"), o["hasPin"].bool() || o["pin"].bool(), o.s("uuid"), o["pinSetup"].bool() || o.s("pin") == "setup-required")
}

/** Tries each way of asking in turn: a server that doesn't know one (404 / 405) gets the next. */
private suspend fun <T> firstThat(vararg ways: suspend () -> T): T {
    var last: ApiError? = null
    for (w in ways) {
        try { return w() } catch (e: ApiError) { if (!e.missing) throw e; last = e }
    }
    throw last ?: ApiError(404, "This server doesn't support that yet. Update Nimbus on the server")
}
private suspend fun NimbusApi.quiet(method: String, path: String): JsonObject? = try { send(method, path) } catch (e: ApiError) { null }
private fun ids(list: List<String>) = JsonArray(list.map { JsonPrimitive(it) })

// ---- devices
/** Devices (your own; `all` = everyone's, owners and admins only) and the profiles that can be put on them. */
suspend fun NimbusApi.deviceList(all: Boolean = false): Pair<List<DeviceInfo>, List<ProfileRef>> {
    val o = send("GET", "/api/devices" + if (all) "?all=1" else "")
    var devs = o["devices"].arr().mapNotNull { it.obj()?.let(DeviceInfo::from) }
    var profs = o["profiles"].arr().mapNotNull { p -> val po = p.obj() ?: return@mapNotNull null; ProfileRef(po.s("id") ?: return@mapNotNull null, po.s("name") ?: "Profile", po["kids"].bool(), po.s("owner")) }
    // newer servers keep limits and "which profiles" in their own places: lay those over the list
    val lim = quiet("GET", "/api/limits/devices")?.get("devices").arr().mapNotNull { it.obj() }.associateBy { it.s("id") ?: "" }
    val hand = (if (all) quiet("GET", "/api/handoff/devices") else null)?.get("devices").arr().mapNotNull { it.obj() }.associateBy { it.s("id") ?: "" }
    devs = devs.map { d ->
        var x = d
        lim[d.id]?.let { l -> x = x.copy(trusted = l["trusted"].bool(), limits = Limits.from(l["limits"].obj())) }
        hand[d.id]?.let { h -> x = x.copy(profiles = if (h.s("mode") == "listed") (h["profiles"] as? JsonArray)?.mapNotNull { it.str() } ?: emptyList() else null, userId = x.userId ?: h.s("userId"), userName = x.userName ?: h.s("userName")) }
        x
    }
    if (profs.isEmpty()) profs = try { profileCards().map { ProfileRef(it.id, it.name, it.kids, null) } } catch (e: ApiError) { emptyList() }
    return devs to profs
}

suspend fun NimbusApi.renameDevice(id: String, name: String): JsonObject = send("PATCH", "/api/devices/${enc(id)}", buildJsonObject { put("name", name) })
suspend fun NimbusApi.removeDevice(id: String): JsonObject = send("DELETE", "/api/devices/${enc(id)}")

/** Owner / admin: what a device may not do. */
suspend fun NimbusApi.setDeviceLimits(id: String, l: Limits, password: String? = null): JsonObject = firstThat(
    { send("POST", "/api/limits/device", buildJsonObject { put("device", id); put("noUpdate", l.noAdd); put("noSettings", l.noSettings); put("kidsDevice", l.kids); if (!password.isNullOrEmpty()) put("password", password) }) },
    { send("PATCH", "/api/devices/${enc(id)}", buildJsonObject { put("limits", l.toJson()); if (!password.isNullOrEmpty()) put("password", password) }) },
)

/** Owner / admin: which profiles a device shows. null = every profile of its account. */
suspend fun NimbusApi.setDeviceProfiles(id: String, profiles: List<String>?, password: String? = null): JsonObject = firstThat(
    { send("PUT", "/api/handoff/devices/${enc(id)}", buildJsonObject { put("mode", if (profiles == null) "all" else "listed"); put("profiles", ids(profiles ?: emptyList())) }) },
    { send("PATCH", "/api/devices/${enc(id)}", buildJsonObject { put("profiles", if (profiles == null) JsonNull else ids(profiles)); if (!password.isNullOrEmpty()) put("password", password) }) },
)

/** Owner / admin: one permission on one device of a member. Asks for the caller's password (403 `password: required`). */
suspend fun NimbusApi.setDeviceGrant(id: String, perm: String, on: Boolean, password: String?): JsonObject =
    send("PATCH", "/api/devices/${enc(id)}", buildJsonObject { put("grants", buildJsonObject { put(perm, on) }); if (!password.isNullOrEmpty()) put("password", password) })

/** "This is my personal device": profile PINs aren't asked on it. */
suspend fun NimbusApi.trustDevice(id: String, on: Boolean): JsonObject = firstThat(
    { send("POST", "/api/limits/trust", buildJsonObject { put("device", id); put("trusted", on) }) },
    { send("PATCH", "/api/devices/${enc(id)}", buildJsonObject { put("trusted", on) }) },
)

// ---- people
suspend fun NimbusApi.members(): List<Member> = send("GET", "/api/users")["users"].arr().mapNotNull { it.obj()?.let(Member::from) }
suspend fun NimbusApi.invite(name: String, admin: Boolean): Pair<Member?, String?> {
    val o = send("POST", "/api/users", buildJsonObject { put("name", name); put("role", if (admin) "admin" else "member") })
    return o["user"].obj()?.let(Member::from) to o["invite"].obj()?.s("code")
}
suspend fun NimbusApi.newInvite(userId: String): String? = send("POST", "/api/users/${enc(userId)}/invite")["invite"].obj()?.s("code")
suspend fun NimbusApi.setRole(userId: String, admin: Boolean): JsonObject = send("PATCH", "/api/users/${enc(userId)}", buildJsonObject { put("role", if (admin) "admin" else "member") })
/** One permission for a member. The old combined switch goes the old way. */
suspend fun NimbusApi.setPerm(userId: String, key: String, on: Boolean): JsonObject =
    send("PATCH", "/api/users/${enc(userId)}", buildJsonObject { put(if (PermLabels.isLegacy(key)) "perms" else "grants", buildJsonObject { put(key, on) }) })
suspend fun NimbusApi.removeMember(userId: String): JsonObject = send("DELETE", "/api/users/${enc(userId)}")

/** Who I am here and what THIS device may do (the person's permissions, narrowed by the device's limits). */
data class Rights(val me: Member?, val device: Map<String, Boolean>?, val deviceId: String?) {
    /** True unless the server says this device may not. Older servers say nothing: then the role decides, as before. */
    fun may(perm: String, otherwise: Boolean): Boolean = device?.get(perm) ?: me?.perms?.get(perm) ?: otherwise
    val manager: Boolean get() = me?.isOwner == true || me?.isAdmin == true
}
suspend fun NimbusApi.rights(): Rights {
    val o = send("GET", "/api/auth/state")
    val d = o["device"].obj()
    return Rights(o["user"].obj()?.let(Member::from), d?.get("perms").obj()?.mapNotNull { (k, v) -> (v as? JsonPrimitive)?.let { k to v.bool() } }?.toMap(), d?.s("id"))
}
suspend fun NimbusApi.me(): Member? = rights().me

// ---- PINs
/** This device's standing: is it personal (no PINs asked), what is it limited to, and the owner/admin PIN rule. */
data class DeviceStanding(
    val deviceId: String?, val trusted: Boolean, val limits: Limits, val requirePin: Boolean?, val canSetLimits: Boolean,
    val hasPin: Map<String, Boolean>, val needsSetup: Set<String>,
    /** false: the server has profile PINs switched off, so no PIN controls are shown */
    val pins: Boolean = true,
)
suspend fun NimbusApi.standing(): DeviceStanding? {
    val o = quiet("GET", "/api/limits/state")
    if (o != null) {
        val d = o["device"].obj()
        val ps = o["profiles"].arr().mapNotNull { it.obj() }
        return DeviceStanding(
            d?.s("id"), d?.get("trusted").bool(), Limits.from(d?.get("limits").obj()),
            o["settings"].obj()?.let { if (it.containsKey("requirePinForAdmins")) it["requirePinForAdmins"].bool() else null }, o["canSetLimits"].bool(),
            ps.mapNotNull { p -> p.s("id")?.let { it to p["hasPin"].bool() } }.toMap(), ps.filter { it["needsSetup"].bool() }.mapNotNull { it.s("id") }.toSet(),
            if (o.containsKey("pins")) o["pins"].bool() else true,
        )
    }
    // the earlier shape: the rule sits on the person, trust and limits on the device
    return try {
        val me = me()
        val dev = deviceList().first.firstOrNull { it.current }
        val cards = profileCards()
        if (dev == null && me?.requirePin == null && cards.none { it.hasPin }) null
        else DeviceStanding(dev?.id, dev?.trusted == true, dev?.limits ?: Limits(), me?.requirePin, me?.isOwner == true || me?.isAdmin == true,
            cards.associate { it.id to it.hasPin }, cards.filter { it.pinSetup }.map { it.id }.toSet())
    } catch (e: ApiError) { null }
}

sealed class Enter {
    object Ok : Enter()
    data class NeedsPin(val message: String?) : Enter()
    data class NeedsSetup(val message: String?) : Enter()
    object SignedOut : Enter()
    data class Failed(val message: String?) : Enter()
}

/** Opens a profile's door on this device. A profile with a PIN answers NeedsPin until the right one is sent. */
suspend fun NimbusApi.enterProfile(profile: String, pin: String? = null): Enter = try {
    send("POST", "/api/limits/open", buildJsonObject { put("profile", profile); if (pin != null) put("pin", pin) })
    Enter.Ok
} catch (e: ApiError) {
    when {
        e.code == 401 -> Enter.SignedOut
        e.missing || e.offline -> Enter.Ok          // an older server, or offline: no door to open
        e.pin == "setup-required" -> Enter.NeedsSetup(e.message)
        e.pin == "wrong" -> Enter.NeedsPin(e.body["triesLeft"].int()?.let { "Wrong PIN. $it " + (if (it == 1) "try" else "tries") + " left." } ?: "Wrong PIN. Try again.")
        e.pin == "required" -> Enter.NeedsPin(if (pin != null) e.message else null)
        e.code == 429 -> Enter.NeedsPin(e.message)
        else -> Enter.Failed(e.message)
    }
}

/** Sets or changes a profile's PIN. Proof: the current PIN when there is one, otherwise the account password. */
suspend fun NimbusApi.setProfilePin(profile: String, pin: String, current: String? = null, password: String? = null): JsonObject {
    fun body(clearKey: Boolean) = buildJsonObject {
        put("profile", profile); put("pin", pin)
        if (pin.isEmpty() && clearKey) put("clearPin", true)
        if (!current.isNullOrEmpty()) put("currentPin", current)
        if (!password.isNullOrEmpty()) put("password", password)
    }
    return firstThat({ send("POST", "/api/limits/pin", body(false)) }, { send("POST", "/api/parental/profile", body(true)) })
}
suspend fun NimbusApi.clearProfilePin(profile: String, current: String?, password: String?): JsonObject = setProfilePin(profile, "", current, password)
/** Forgot the PIN: the account password removes it. */
suspend fun NimbusApi.resetProfilePin(profile: String, password: String): JsonObject =
    send("POST", "/api/limits/pin/reset", buildJsonObject { put("profile", profile); put("password", password) })

/** Owner / admin: whether their profiles must have a PIN on devices that aren't marked personal. */
suspend fun NimbusApi.requirePins(on: Boolean, password: String? = null): JsonObject = firstThat(
    { send("POST", "/api/limits/settings", buildJsonObject { put("requirePinForAdmins", on); if (!on) put("iUnderstand", true); if (!password.isNullOrEmpty()) put("password", password) }) },
    { send("POST", "/api/auth/pin-requirement", buildJsonObject { put("require", on); if (!on) put("confirm", "I understand the risk"); if (!password.isNullOrEmpty()) put("password", password) }) },
)

// ---- profiles onto devices ("Add my profile to this device")
/** The new device asks; it gets a short code to show. */
suspend fun NimbusApi.handoffStart(profile: String? = null): AttachRequest? {
    val body = buildJsonObject { if (profile != null) put("profile", profile) }
    var old = false
    val o = firstThat({ send("POST", "/api/handoff/request", body) }, { old = true; send("POST", "/api/profiles/attach", body) })
    return AttachRequest(o.s("id") ?: return null, "pending", o.s("code"), "", "", profile, null, o["expires"].long() ?: 0L, null, old)
}
/** The new device waits: (state, the profile it was given). States: pending, approved, denied, expired. */
suspend fun NimbusApi.handoffPoll(req: AttachRequest): Pair<String, String?> {
    if (!req.old) {
        val o = send("GET", "/api/handoff/request?id=${enc(req.id)}")
        return (o.s("status") ?: "pending") to o["profile"].obj()?.s("id")
    }
    val mine = send("GET", "/api/profiles/attach")["mine"].obj()
    return if (mine == null || mine.s("id") != req.id) "expired" to null else (mine.s("state") ?: "pending") to mine["profile"].obj()?.s("id")
}
/** Requests this device could approve. Empty on servers without the feature. */
suspend fun NimbusApi.handoffPending(): List<AttachRequest> = firstThat(
    {
        send("GET", "/api/handoff/pending")["requests"].arr().mapNotNull { r ->
            val o = r.obj() ?: return@mapNotNull null
            val p = o["profile"].obj()
            AttachRequest(o.s("id") ?: return@mapNotNull null, "pending", null, o.s("deviceName") ?: "A new device", o.s("userName") ?: "", p?.s("id") ?: o.s("profile"), p?.s("name"), o["expires"].long() ?: 0L, o.s("hint"), false)
        }
    },
    { send("GET", "/api/profiles/attach")["pending"].arr().mapNotNull { AttachRequest.from(it.obj()) } },
)
suspend fun NimbusApi.handoffApprove(req: AttachRequest, code: String?, profile: String): JsonObject =
    if (req.old) send("POST", "/api/profiles/attach/${enc(req.id)}/approve", buildJsonObject { put("code", code ?: ""); put("profile", profile) })
    else send("POST", "/api/handoff/approve", buildJsonObject { if (code.isNullOrEmpty()) put("id", req.id) else put("code", code); put("profile", profile) })
suspend fun NimbusApi.handoffDeny(req: AttachRequest): JsonObject =
    if (req.old) send("POST", "/api/profiles/attach/${enc(req.id)}/deny") else send("POST", "/api/handoff/deny", buildJsonObject { put("id", req.id) })

// ---- a profile that travels between servers ("Bring my profile")
suspend fun NimbusApi.exportProfile(profile: String): JsonObject = firstThat(
    { send("GET", "/api/profiles/export?p=${enc(profile)}").let { it["bundle"].obj() ?: it } },
    { send("GET", "/api/profiles/${enc(profile)}/export") },
)
/** Returns the id of the profile on this server. A profile that exists here but isn't on this device answers 409 `attach`. */
suspend fun NimbusApi.importProfile(bundle: JsonObject): String? {
    val o = send("POST", "/api/profiles/import", if (bundle.containsKey("kind")) buildJsonObject { put("bundle", bundle) } else bundle)
    return o["profile"].obj()?.s("id") ?: o.s("profile")
}
/** Does this server already know the profile with this uuid: (known, usable on this device now). null = can't tell. */
suspend fun NimbusApi.findProfile(uuid: String): Pair<Boolean, Boolean>? =
    quiet("GET", "/api/profiles/find?uuid=${enc(uuid)}")?.let { it["known"].bool() to it["here"].bool() }

suspend fun NimbusApi.portablePull(profile: String, since: String?): JsonObject =
    send("GET", "/api/sync?p=${enc(profile)}&portable=1&limit=1000" + (if (since != null) "&since=${enc(since)}" else ""))
suspend fun NimbusApi.portablePush(profile: String, body: JsonObject): JsonObject = send("POST", "/api/sync?p=${enc(profile)}&portable=1", body)
