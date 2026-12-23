// Settings -> Folders: list, add, rename and remove the server's library folders (/api/folders, /api/browse).

package app.nimbus.android.ui.main

import app.nimbus.android.ui.tv.tvField
import androidx.activity.compose.BackHandler
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.KeyboardArrowRight
import androidx.compose.material.icons.outlined.Add
import androidx.compose.material.icons.outlined.Cloud
import androidx.compose.material.icons.outlined.Folder
import androidx.compose.material.icons.outlined.Lock
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import app.nimbus.android.data.*
import app.nimbus.android.ui.*
import app.nimbus.android.ui.theme.Nimbus
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put

/*
 * Library folders on the server (Settings → Library → Folders), like the web's: see each folder and how many titles
 * it has, rescan, choose whether Nimbus may tidy & rename files there, remove it (files are never touched), and add a
 * folder by browsing the server computer's disks. Adding and removing is for the owner / admins; the server checks.
 */

data class LibFolder(val id: String, val name: String, val path: String, val kind: String, val rename: Boolean, val main: Boolean,
                     val remote: Boolean, val status: String, val count: Int, val error: String) {
    companion object {
        fun from(o: JsonObject) = LibFolder(o.s("id") ?: "", o.s("name") ?: "Folder", o.s("path") ?: "", o.s("kind") ?: "auto",
            o["rename"].bool(), o["main"].bool(), o["remote"].bool(), o.s("status") ?: "ok", o["count"].int() ?: 0, o.s("error") ?: "")
    }
}

data class BrowseDir(val name: String, val path: String, val dirs: Int, val videos: Int, val locked: Boolean, val hint: String?)
data class BrowseResult(val path: String, val parent: String?, val crumbs: List<Pair<String, String>>, val dirs: List<BrowseDir>,
                        val shortcuts: List<Pair<String, String>>, val videos: Int, val error: String?, val hint: String?)

suspend fun NimbusApi.folders(): List<LibFolder> = get("/api/folders")["folders"].arr().mapNotNull { it.obj()?.let(LibFolder::from) }
/** /api/folders with extra fields (rescan / remove / update / add). */
suspend fun NimbusApi.folderPost(fields: Map<String, Any?>): JsonObject = post("/api/folders", buildJsonObject {
    fields.forEach { (k, v) -> when (v) { is String -> put(k, v); is Boolean -> put(k, v); is Number -> put(k, v); null -> {} } }
})

suspend fun NimbusApi.browseDirs(path: String?): BrowseResult {
    val o = get("/api/browse" + (if (path.isNullOrEmpty()) "" else "?path=" + enc(path)))
    fun pairs(k: String, a: String, b: String) = o[k].arr().mapNotNull { it.obj()?.let { x -> (x.s(a) ?: return@mapNotNull null) to (x.s(b) ?: "") } }
    return BrowseResult(
        path = o.s("path") ?: "", parent = o.s("parent"),
        crumbs = pairs("crumbs", "name", "path"),
        dirs = o["dirs"].arr().mapNotNull { it.obj()?.let { d -> BrowseDir(d.s("name") ?: return@mapNotNull null, d.s("path") ?: "", d["dirs"].int() ?: 0, d["videos"].int() ?: 0, d["locked"].bool(), d.s("hint")) } },
        shortcuts = pairs("shortcuts", "name", "path"),
        videos = o["videos"].int() ?: 0, error = o.s("error"), hint = o.s("hint"),
    )
}

private fun kindLabel(k: String) = when (k) { "movies" -> "Films"; "shows" -> "TV shows"; else -> "Films & shows" }

@Composable
fun FoldersPage(admin: Boolean, onBack: () -> Unit, onChanged: () -> Unit) {
    val api = app().api
    val scope = rememberCoroutineScope()
    var list by remember { mutableStateOf<List<LibFolder>?>(null) }
    var error by remember { mutableStateOf<String?>(null) }
    var note by remember { mutableStateOf<String?>(null) }
    var busy by remember { mutableStateOf<String?>(null) }
    var removing by remember { mutableStateOf<LibFolder?>(null) }
    var adding by remember { mutableStateOf(false) }
    var bump by remember { mutableStateOf(0) }
    LaunchedEffect(bump) { try { list = api?.folders(); error = null } catch (e: Exception) { error = e.message ?: "Couldn't load the folders" } }
    if (adding) { AddFolderFlow(onBack = { adding = false }, onAdded = { msg -> adding = false; note = msg; bump++; onChanged() }); return }
    SubPage("Folders", onBack, ready = list != null || error != null) {
        error?.let { Text(it, Modifier.padding(20.dp), color = Nimbus.Red, fontSize = 13.sp) }
        note?.let { Text(it, Modifier.padding(horizontal = 20.dp, vertical = 10.dp), color = Nimbus.Dim, fontSize = 13.sp, lineHeight = 18.sp) }
        val l = list
        if (l == null && error == null) SkeletonList(3)
        if (l != null) Group("On the server") {
            l.forEachIndexed { i, f ->
                if (i > 0) Hairline()
                Column(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 12.dp)) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Icon(if (f.remote) Icons.Outlined.Cloud else Icons.Outlined.Folder, null, tint = Nimbus.Dim, modifier = Modifier.size(22.dp))
                        Spacer(Modifier.width(14.dp))
                        Column(Modifier.weight(1f)) {
                            Text(if (f.main) "Library" else f.name, color = Nimbus.Text, fontSize = 15.sp, maxLines = 1, overflow = TextOverflow.Ellipsis)
                            val st = when (f.status) { "missing" -> "Not connected"; "scanning" -> "Scanning…"; "error" -> f.error.ifBlank { "Couldn't read it" }; else -> "${f.count} title${if (f.count == 1) "" else "s"}" }
                            Text(listOf(kindLabel(f.kind), st).joinToString(" · "), color = if (f.status == "missing" || f.status == "error") Nimbus.Red else Nimbus.Faint, fontSize = 12.sp, maxLines = 2, overflow = TextOverflow.Ellipsis)
                            if (f.path.isNotBlank()) Text(f.path, color = Nimbus.Faint, fontSize = 11.sp, maxLines = 1, overflow = TextOverflow.Ellipsis)
                        }
                    }
                    if (admin) {
                        Box(Modifier.padding(start = 20.dp)) {
                            Toggle("Tidy & rename files here", null, f.rename) { on ->
                                if (busy != null) return@Toggle
                                busy = f.id
                                scope.launch {
                                    try { api?.folderPost(mapOf("action" to "update", "id" to f.id, "rename" to on)); note = if (on) "Nimbus may tidy & rename files in “${f.name}” (you can undo)" else "Files in “${f.name}” will never be renamed"; bump++ }
                                    catch (e: Exception) { note = e.message }
                                    busy = null
                                }
                            }
                        }
                        Row(Modifier.padding(start = 36.dp, top = 4.dp), horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                            QuietButton(if (busy == "scan:" + f.id) "Scanning…" else "Rescan") {
                                if (busy != null) return@QuietButton
                                busy = "scan:" + f.id
                                scope.launch {
                                    try { val r = api?.folderPost(mapOf("action" to "rescan", "id" to f.id)); note = if (r?.s("job") != null) "Rescanned — Nimbus is identifying new titles" else "Folder rescanned ✓"; bump++; onChanged() }
                                    catch (e: Exception) { note = e.message }
                                    busy = null
                                }
                            }
                            if (!f.main) QuietButton("Remove") { removing = f }
                        }
                    }
                }
            }
        }
        if (l != null && admin) {
            Group { Item(Icons.Outlined.Add, "Add folder", "Browse the server computer's disks") { adding = true } }
        }
        if (l != null && !admin) Text("Folders are added and removed by the owner or an admin.", Modifier.padding(horizontal = 24.dp, vertical = 14.dp), color = Nimbus.Faint, fontSize = 12.sp, lineHeight = 16.sp)
    }
    removing?.let { f ->
        AlertDialog(onDismissRequest = { removing = null }, containerColor = Nimbus.SurfaceHigh,
            title = { Text("Remove “${f.name}” from Nimbus?", color = Nimbus.Text) },
            text = { Text("Its titles leave the library. The files themselves aren't touched, and you can add the folder again later.", color = Nimbus.Dim) },
            confirmButton = { TextButton(onClick = {
                removing = null
                scope.launch {
                    try { api?.folderPost(mapOf("action" to "remove", "id" to f.id)); note = "Removed — the files themselves weren't touched"; bump++; onChanged() }
                    catch (e: Exception) { note = e.message }
                }
            }) { Text("Remove", color = Nimbus.Red) } },
            dismissButton = { TextButton(onClick = { removing = null }) { Text("Cancel", color = Nimbus.Text) } })
    }
}

/** Two steps, like the web: browse the server's folders, then say what's in it (mix / films / shows), name and tidy. */
@Composable
private fun AddFolderFlow(onBack: () -> Unit, onAdded: (String) -> Unit) {
    val api = app().api
    val scope = rememberCoroutineScope()
    var cur by remember { mutableStateOf<BrowseResult?>(null) }
    var loading by remember { mutableStateOf(true) }
    var failed by remember { mutableStateOf<String?>(null) }
    var step2 by remember { mutableStateOf(false) }
    fun go(path: String?) { loading = true; scope.launch { try { cur = api?.browseDirs(path); failed = null } catch (e: Exception) { failed = e.message ?: "Couldn't open that folder" }; loading = false } }
    LaunchedEffect(Unit) { go(null) }
    val c = cur
    if (step2 && c != null) { FolderDetailsStep(c, onBack = { step2 = false }, onAdded = onAdded); return }
    SubPage("Add a folder", { val up = c?.parent; if (c != null && up != null && c.path != c.shortcuts.firstOrNull()?.second) go(up) else onBack() }, ready = !loading) {      // Back goes up a folder first
        failed?.let { Text(it, Modifier.padding(20.dp), color = Nimbus.Red, fontSize = 13.sp) }
        if (c != null) {
            Row(Modifier.horizontalScroll(rememberScrollState()).padding(horizontal = 16.dp, vertical = 6.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                c.shortcuts.forEach { (name, path) ->
                    val on = path == c.path
                    Text(name, color = if (on) Color(0xFF0F1218) else Nimbus.Text, fontSize = 13.sp, fontWeight = FontWeight.SemiBold,
                        modifier = Modifier.clip(RoundedCornerShape(50)).background(if (on) Color.White else Nimbus.SurfaceHigh).clickable { go(path) }.padding(horizontal = 14.dp, vertical = 8.dp))
                }
            }
            Text(c.crumbs.takeLast(4).joinToString("  ›  ") { it.first }.ifBlank { c.path }, Modifier.padding(horizontal = 20.dp, vertical = 8.dp), color = Nimbus.Dim, fontSize = 13.sp, maxLines = 2, overflow = TextOverflow.Ellipsis)
            c.error?.let { Text(listOfNotNull(it, c.hint).joinToString("\n"), Modifier.padding(horizontal = 20.dp, vertical = 6.dp), color = Nimbus.Red, fontSize = 13.sp) }
            Group {
                c.parent?.let { p -> Item(Icons.Outlined.Folder, "Up one folder") { go(p) }; if (c.dirs.isNotEmpty()) Hairline() }
                if (loading) SkeletonList(3)
                else if (c.dirs.isEmpty() && c.error == null) Text("No folders in here" + (if (c.videos > 0) " — but there ${if (c.videos == 1) "is 1 video" else "are ${c.videos} videos"}." else "."), Modifier.padding(16.dp), color = Nimbus.Faint, fontSize = 13.sp)
                else c.dirs.forEachIndexed { i, d ->
                    if (i > 0) Hairline()
                    val detail = if (d.locked) "Needs permission on the server computer" else listOf(if (d.dirs > 0) "${d.dirs} folder${if (d.dirs == 1) "" else "s"}" else "", if (d.videos > 0) "${d.videos} video${if (d.videos == 1) "" else "s"}" else "").filter { it.isNotEmpty() }.joinToString(" · ").ifEmpty { "Empty" }
                    Item(if (d.locked) Icons.Outlined.Lock else Icons.Outlined.Folder, d.name, detail) { go(d.path) }
                }
            }
            Spacer(Modifier.height(16.dp))
            Box(Modifier.fillMaxWidth().padding(horizontal = 16.dp)) {
                PrimaryButton("Use “${c.crumbs.lastOrNull()?.first ?: c.path}”" + (if (c.videos > 0) " · ${c.videos} video${if (c.videos == 1) "" else "s"}" else ""), Modifier.fillMaxWidth(), enabled = c.error == null && !loading) { step2 = true }
            }
        }
    }
}

@Composable
private fun FolderDetailsStep(c: BrowseResult, onBack: () -> Unit, onAdded: (String) -> Unit) {
    val api = app().api
    val scope = rememberCoroutineScope()
    val base = c.crumbs.lastOrNull()?.first ?: "Folder"
    var kind by remember { mutableStateOf("auto") }
    var name by remember { mutableStateOf(base.take(40)) }
    var rename by remember { mutableStateOf(false) }
    var busy by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf<String?>(null) }
    SubPage("What's in “$base”?", onBack) {
        Text(c.path, Modifier.padding(horizontal = 20.dp, vertical = 4.dp), color = Nimbus.Faint, fontSize = 12.sp, maxLines = 2, overflow = TextOverflow.Ellipsis)
        Group {
            listOf(Triple("auto", "A mix", "Nimbus works out what's a film and what's a show — great for Downloads."),
                   Triple("movies", "Films", "Every file or folder is a film."),
                   Triple("shows", "TV shows", "Every folder is a show (seasons inside).")).forEachIndexed { i, (id, title, hint) ->
                if (i > 0) Hairline()
                Row(Modifier.fillMaxWidth().clickable { kind = id }.padding(horizontal = 16.dp, vertical = 12.dp), verticalAlignment = Alignment.CenterVertically) {
                    RadioButton(selected = kind == id, onClick = { kind = id }, colors = RadioButtonDefaults.colors(selectedColor = Nimbus.Blue))
                    Column(Modifier.weight(1f).padding(start = 6.dp)) { Text(title, color = Nimbus.Text, fontSize = 15.sp); Text(hint, color = Nimbus.Faint, fontSize = 12.sp, lineHeight = 16.sp) }
                }
            }
        }
        Group {
            OutlinedTextField(name, { name = it.take(40) }, Modifier.tvField().fillMaxWidth().padding(12.dp), label = { Text("Name") }, singleLine = true)
            Toggle("Tidy & rename files here", "Off: files are never touched — Nimbus still recognises them. On: renames and files them like your library (undoable).", rename) { rename = it }
        }
        error?.let { Text("⚠️ $it", Modifier.padding(horizontal = 20.dp, vertical = 8.dp), color = Nimbus.Red, fontSize = 13.sp) }
        Spacer(Modifier.height(16.dp))
        Box(Modifier.fillMaxWidth().padding(horizontal = 16.dp)) {
            PrimaryButton(if (busy) "Scanning…" else "Add folder", Modifier.fillMaxWidth(), enabled = !busy && name.isNotBlank(), busy = busy) {
                busy = true; error = null
                scope.launch {
                    try {
                        val r = api?.folderPost(mapOf("action" to "add", "path" to c.path, "kind" to kind, "name" to name.trim(), "rename" to rename))
                        val n = r?.get("count").int() ?: 0
                        onAdded("Added “${name.trim()}” — $n title${if (n == 1) "" else "s"} found" + (if (r?.s("job") != null) ". Nimbus is identifying them now." else ""))
                    } catch (e: Exception) { error = e.message ?: "Couldn't add the folder"; busy = false }
                }
            }
        }
    }
}
