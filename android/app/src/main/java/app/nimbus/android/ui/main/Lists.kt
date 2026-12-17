// The Lists screens (My List and named lists), their dialogs and the helpers that turn lists into Home rows.

package app.nimbus.android.ui.main

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxScope
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.Check
import androidx.compose.material.icons.filled.ChevronLeft
import androidx.compose.material.icons.filled.ChevronRight
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.MoreVert
import androidx.compose.material.icons.filled.Star
import androidx.compose.material.icons.outlined.StarBorder
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Checkbox
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import app.nimbus.android.NimbusApp
import app.nimbus.android.data.Row as MediaRow
import app.nimbus.android.data.Title
import app.nimbus.android.data.UserList
import app.nimbus.android.data.UserLists
import app.nimbus.android.ui.TitleCard
import app.nimbus.android.ui.app
import app.nimbus.android.ui.theme.Nimbus
import app.nimbus.android.ui.tv.LocalTv
import app.nimbus.android.ui.tv.tvField
import app.nimbus.android.ui.tv.tvSafe

/** Every title the lists mention that the app can show: by its own id and by its catalogue id. */
internal fun listTitles(app: NimbusApp, data: BrowseData): Map<String, Title> {
    val out = HashMap<String, Title>()
    val known = knownTitles(app, data)
    known.values.forEach { t -> UserLists.keysOf(t).forEach { k -> if (out[k]?.available != true) out[k] = t } }
    known.forEach { (k, t) -> out[k] = t }
    return out
}

/** The titles of a list, in its order. Catalogue titles the app hasn't seen yet are looked up (a few at a time). */
@Composable
internal fun titlesOf(list: UserList?, data: BrowseData): List<Pair<String, Title>> {
    val app = app()
    var tick by remember { mutableStateOf(0) }
    val keys = list?.items?.map { it.key } ?: emptyList()
    LaunchedEffect(keys) {
        val api = app.api ?: return@LaunchedEffect
        val known = listTitles(app, data)
        for (k in keys) {
            if (known.containsKey(k) || app.titles.containsKey(k)) continue
            val (type, id) = UserLists.catalogRef(k) ?: continue
            try { Title.from(api.details(type, id))?.let { app.titles[k] = it.copy(id = k); tick++ } } catch (e: Exception) { }
        }
    }
    return remember(keys, data.library, data.rows, tick) { listTitles(app, data).let { m -> keys.mapNotNull { k -> m[k]?.let { k to it } } } }
}

/** Lists switched on with "Show on Home", as Home rows (the same rows the web's Home shows). */
internal fun homeListRows(app: NimbusApp, data: BrowseData): List<MediaRow> {
    val lists = app.lists?.all()?.filter { it.showOnHome && it.items.isNotEmpty() } ?: return emptyList()
    val m = listTitles(app, data)
    return lists.mapNotNull { l -> l.items.mapNotNull { m[it.key] }.distinctBy { it.id }.takeIf { it.isNotEmpty() }?.let { MediaRow("list:" + l.id, l.title, it, false) } }
}

@Composable
private fun CheckRow(label: String, sub: String?, on: Boolean, star: Boolean = false, onToggle: () -> Unit) {
    Row(Modifier.fillMaxWidth().clip(RoundedCornerShape(10.dp)).clickable(onClick = onToggle).padding(vertical = 2.dp), verticalAlignment = Alignment.CenterVertically) {
        Checkbox(checked = on, onCheckedChange = null, modifier = Modifier.padding(10.dp))
        Column(Modifier.weight(1f)) {
            Text(label, color = Nimbus.Text, fontSize = 15.sp, fontWeight = FontWeight.Medium, maxLines = 1, overflow = TextOverflow.Ellipsis)
            if (!sub.isNullOrBlank()) Text(sub, color = Nimbus.Faint, fontSize = 12.sp, maxLines = 1, overflow = TextOverflow.Ellipsis)
        }
        if (star) Icon(Icons.Filled.Star, "Priority list", tint = Nimbus.Sky, modifier = Modifier.padding(end = 6.dp).size(16.dp))
    }
}

/** Name + optional subtitle for a new list or a rename. */
@Composable
internal fun ListNameDialog(heading: String, title0: String, subtitle0: String, confirm: String, onSave: (String, String) -> Unit, onDismiss: () -> Unit) {
    var title by rememberSaveable { mutableStateOf(title0) }
    var subtitle by rememberSaveable { mutableStateOf(subtitle0) }
    AlertDialog(
        onDismissRequest = onDismiss, containerColor = Nimbus.SurfaceHigh, title = { Text(heading) },
        text = {
            Column {
                OutlinedTextField(title, { title = it.take(40) }, label = { Text("List name, e.g. MCU") }, singleLine = true, modifier = Modifier.fillMaxWidth().tvField().testTag("list-name"))
                Spacer(Modifier.height(8.dp))
                OutlinedTextField(subtitle, { subtitle = it.take(80) }, label = { Text("Subtitle (optional)") }, singleLine = true, modifier = Modifier.fillMaxWidth().tvField())
            }
        },
        confirmButton = { TextButton(enabled = title.isNotBlank(), onClick = { onSave(title.trim(), subtitle.trim()) }) { Text(confirm) } },
        dismissButton = { TextButton(onClick = onDismiss) { Text("Cancel") } },
    )
}

/** Shown right after a title goes into a priority list (only when "Priority lists" is on). */
@Composable
internal fun PriorityAskDialog(title: String, list: String, onAnswer: (Boolean) -> Unit) {
    AlertDialog(
        onDismissRequest = { onAnswer(false) }, containerColor = Nimbus.SurfaceHigh,
        icon = { Icon(Icons.Filled.Star, null, tint = Nimbus.Sky) },
        title = { Text("Is $title a priority?") },
        text = { Text("Priorities in $list count much more for your recommendations.", color = Nimbus.Dim, fontSize = 13.sp, lineHeight = 18.sp) },
        confirmButton = { TextButton(onClick = { onAnswer(true) }) { Text("Priority") } },
        dismissButton = { TextButton(onClick = { onAnswer(false) }) { Text("Not a priority") } },
    )
}

/**
 * "Save to…": tick the lists this title belongs in, or make a new list for it. Every tick is saved at once (and kept
 * and sent again if the server can't be reached), so there is nothing to confirm; Done just closes.
 */
@Composable
fun SaveToListDialog(t: Title, data: BrowseData, onDismiss: () -> Unit) {
    val app = app()
    @Suppress("UNUSED_VARIABLE") val v = data.version
    val store = app.lists
    if (store == null) { LaunchedEffect(Unit) { onDismiss() }; return }
    val lists = store.all()
    val prioOn = store.priorityOn
    var naming by remember { mutableStateOf(false) }
    var ask by remember { mutableStateOf<UserList?>(null) }
    val changed = { data.version++; app.syncNow() }
    when {
        ask != null -> PriorityAskDialog(t.title.ifBlank { "this" }, ask!!.title) { yes ->
            val l = ask!!
            if (yes) { store.get(l.id)?.items?.firstOrNull { it.key in UserLists.keysOf(t) }?.let { store.setPrio(l.id, it.key, true) }; changed() }
            ask = null
        }
        naming -> ListNameDialog("New list", "", "", "Create", onSave = { name, sub ->
            store.create(name, sub)?.let { id -> store.add(id, t) }
            changed(); naming = false
        }, onDismiss = { naming = false })
        else -> AlertDialog(
            onDismissRequest = onDismiss, containerColor = Nimbus.SurfaceHigh,
            title = { Column { Text("Save to…"); Text(t.title, color = Nimbus.Dim, fontSize = 13.sp, maxLines = 1, overflow = TextOverflow.Ellipsis) } },
            text = {
                Column(Modifier.heightIn(max = 380.dp).verticalScroll(rememberScrollState())) {
                    lists.forEach { l ->
                        val on = store.has(l, t)
                        CheckRow(l.title, l.subtitle.ifBlank { if (l.items.isEmpty()) "Empty" else "${l.items.size} " + (if (l.items.size == 1) "title" else "titles") }, on, star = prioOn && l.prioList) {
                            if (on) store.remove(l.id, t) else store.add(l.id, t)
                            changed()
                            if (!on && prioOn && l.prioList) ask = l
                        }
                    }
                    if (lists.size < UserLists.MAX_LISTS) Row(Modifier.fillMaxWidth().clip(RoundedCornerShape(10.dp)).clickable { naming = true }.padding(vertical = 2.dp), verticalAlignment = Alignment.CenterVertically) {
                        Icon(Icons.Filled.Add, null, tint = Nimbus.Sky, modifier = Modifier.padding(10.dp).size(24.dp))
                        Text("New list…", color = Nimbus.Sky, fontSize = 15.sp, fontWeight = FontWeight.Medium)
                    }
                }
            },
            confirmButton = { TextButton(onClick = onDismiss) { Text("Done") } },
        )
    }
}

@Composable
private fun MenuRow(text: String, sub: String? = null, checked: Boolean? = null, danger: Boolean = false, onClick: () -> Unit) {
    Row(Modifier.fillMaxWidth().clip(RoundedCornerShape(10.dp)).clickable(onClick = onClick).padding(horizontal = 6.dp, vertical = 10.dp), verticalAlignment = Alignment.CenterVertically) {
        Column(Modifier.weight(1f)) {
            Text(text, color = if (danger) Nimbus.Red else Nimbus.Text, fontSize = 15.sp)
            if (sub != null) Text(sub, color = Nimbus.Faint, fontSize = 12.sp, lineHeight = 16.sp)
        }
        if (checked != null) Switch(checked = checked, onCheckedChange = null)
    }
}

/** A list's options: rename, Home row, priority flags, order among the lists, delete (asked first). */
@Composable
private fun ListOptionsDialog(l: UserList, store: UserLists, changed: () -> Unit, onDismiss: () -> Unit) {
    var renaming by remember { mutableStateOf(false) }
    var deleting by remember { mutableStateOf(false) }
    val prioOn = store.priorityOn
    when {
        renaming -> ListNameDialog("Rename list", l.title, l.subtitle, "Save", onSave = { name, sub -> store.update(l.id, title = name, subtitle = sub); changed(); renaming = false; onDismiss() }, onDismiss = { renaming = false })
        deleting -> AlertDialog(
            onDismissRequest = { deleting = false }, containerColor = Nimbus.SurfaceHigh, title = { Text("Delete “${l.title}”?") },
            text = { Text(if (l.items.isEmpty()) "The list is removed from every device you use this profile on." else "The list and the ${l.items.size} " + (if (l.items.size == 1) "title" else "titles") + " saved in it are removed from every device you use this profile on. The films and shows themselves stay.", color = Nimbus.Dim, fontSize = 13.sp, lineHeight = 18.sp) },
            confirmButton = { TextButton(onClick = { store.delete(l.id); changed(); deleting = false; onDismiss() }) { Text("Delete list", color = Nimbus.Red) } },
            dismissButton = { TextButton(onClick = { deleting = false }) { Text("Keep it") } },
        )
        else -> AlertDialog(
            onDismissRequest = onDismiss, containerColor = Nimbus.SurfaceHigh, title = { Text(l.title, maxLines = 1, overflow = TextOverflow.Ellipsis) },
            text = {
                Column(Modifier.heightIn(max = 420.dp).verticalScroll(rememberScrollState())) {
                    MenuRow("Rename", if (l.subtitle.isBlank()) "Name and subtitle" else l.subtitle) { renaming = true }
                    MenuRow("Show on Home", "A row with this list on your Home page", checked = l.showOnHome) { store.update(l.id, showOnHome = !l.showOnHome); changed() }
                    if (prioOn) MenuRow("Priority list", "Adding a title asks “Is this a priority?”", checked = l.prioList) { store.update(l.id, prioList = !l.prioList); changed() }
                    if (prioOn && l.prioList && l.items.any { it.prio }) MenuRow("Move priorities to the front") { store.sortPrio(l.id); changed(); onDismiss() }
                    MenuRow("Leave out of recommendations", "Titles here don't shape what Nimbus suggests", checked = l.noRecs) { store.update(l.id, noRecs = !l.noRecs); changed() }
                    if (!l.isDefault) {
                        MenuRow("Move up") { store.moveList(l.id, -1); changed() }
                        MenuRow("Move down") { store.moveList(l.id, 1); changed() }
                        MenuRow("Delete list…", danger = true) { deleting = true }
                    }
                }
            },
            confirmButton = { TextButton(onClick = onDismiss) { Text("Done") } },
        )
    }
}

@Composable
private fun TileButton(icon: ImageVector, label: String, tint: Color = Color.White, onClick: () -> Unit) {
    Box(Modifier.size(38.dp).clip(CircleShape).background(Color(0xCC000000)).clickable(onClickLabel = label, onClick = onClick), contentAlignment = Alignment.Center) {
        Icon(icon, label, tint = tint, modifier = Modifier.size(20.dp))
    }
}

/** One list as a page: its titles in a grid; "Edit" puts remove / move / priority controls on every tile. */
@Composable
private fun ListPage(l: UserList, data: BrowseData, layout: Layout, root: Boolean, open: (Title) -> Unit, onNew: () -> Unit, onSettings: () -> Unit, onBack: () -> Unit) {
    val app = app()
    val store = app.lists ?: return
    val tv = LocalTv.current
    val titles = titlesOf(l, data)
    var edit by rememberSaveable(l.id) { mutableStateOf(false) }
    var options by remember { mutableStateOf(false) }
    val changed = { data.version++; app.syncNow() }
    val prio = store.priorityOn && l.prioList
    if (!root) BackHandler { if (edit) edit = false else onBack() }
    else BackHandler(edit) { edit = false }
    if (options) ListOptionsDialog(l, store, changed) { options = false }
    val quiet = tv && root && l.items.isEmpty()        // TV, nothing saved yet: nothing to move focus to (the rail keeps it)
    Column(Modifier.fillMaxSize()) {
        Row(Modifier.fillMaxWidth().statusBarsPadding().tvSafe().padding(start = if (root) layout.gutter else 4.dp, end = 6.dp, top = if (root) 12.dp else 4.dp), verticalAlignment = Alignment.CenterVertically) {
            if (!root && !tv) IconButton(onClick = onBack) { Icon(Icons.AutoMirrored.Filled.ArrowBack, "Back", tint = Nimbus.Text) }
            Column(Modifier.weight(1f).padding(vertical = 6.dp)) {
                Text(l.title, style = if (root) MaterialTheme.typography.headlineMedium else MaterialTheme.typography.titleLarge, color = Nimbus.Text, maxLines = 1, overflow = TextOverflow.Ellipsis)
                if (l.subtitle.isNotBlank()) Text(l.subtitle, color = Nimbus.Dim, fontSize = 13.sp, maxLines = 1, overflow = TextOverflow.Ellipsis)
            }
            if (!quiet) {
                if (l.items.size > 0) TextButton(onClick = { edit = !edit }) { Text(if (edit) "Done" else "Edit", color = Nimbus.Sky) }
                if (root) IconButton(onClick = onNew) { Icon(Icons.Filled.Add, "New list", tint = Nimbus.Text) }
                IconButton(onClick = { options = true }) { Icon(Icons.Filled.MoreVert, "List options", tint = Nimbus.Text) }
                if (root) TextButton(onClick = onSettings) { Text("Lists", color = Nimbus.Dim) }
            }
        }
        when {
            l.items.isEmpty() -> Text(if (l.isDefault) "Tap My List on anything you want to keep." else "Nothing in this list yet. Tap My List on a film or show and tick “${l.title}”.", Modifier.padding(layout.gutter), color = Nimbus.Dim)
            titles.isEmpty() -> Text("This list has ${l.items.size} " + (if (l.items.size == 1) "title" else "titles") + ". They'll show when the server can be reached.", Modifier.padding(layout.gutter), color = Nimbus.Dim)
            else -> {
                val byId = titles.associate { it.second.id to it.first }
                val items = titles.map { it.second }.distinctBy { it.id }
                val badge: (@Composable BoxScope.(Title) -> Unit) = { t ->
                    val key = byId[t.id]
                    val item = l.items.firstOrNull { it.key == key }
                    if (key != null && item != null) {
                        val at = l.items.indexOf(item)
                        // two short rows, so the four controls fit a narrow poster tile (three columns on a phone)
                        if (edit) Column(Modifier.align(Alignment.Center), verticalArrangement = Arrangement.spacedBy(6.dp), horizontalAlignment = Alignment.CenterHorizontally) {
                            Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                                if (at > 0) TileButton(Icons.Filled.ChevronLeft, "Move earlier") { store.move(l.id, key, at - 1); changed() }
                                if (at < l.items.size - 1) TileButton(Icons.Filled.ChevronRight, "Move later") { store.move(l.id, key, at + 1); changed() }
                            }
                            Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                                if (prio) TileButton(if (item.prio) Icons.Filled.Star else Icons.Outlined.StarBorder, if (item.prio) "Not a priority" else "Priority", if (item.prio) Nimbus.Sky else Color.White) { store.setPrio(l.id, key, !item.prio); changed() }
                                TileButton(Icons.Filled.Close, "Remove from ${l.title}") { store.removeKey(l.id, key); changed() }
                            }
                        } else if (prio && item.prio) Icon(Icons.Filled.Star, "Priority", tint = Nimbus.Sky, modifier = Modifier.align(Alignment.TopEnd).padding(6.dp).size(22.dp).background(Color(0xB3000000), CircleShape).padding(3.dp))
                    }
                }
                TitleGrid(items, layout, badge = badge, open = { if (!edit) open(it) })
            }
        }
    }
}

/** What applies to every list: the opt-in "Priority lists". */
@Composable
private fun ListsSettingsDialog(store: UserLists, changed: () -> Unit, onDismiss: () -> Unit) {
    AlertDialog(
        onDismissRequest = onDismiss, containerColor = Nimbus.SurfaceHigh, title = { Text("Lists") },
        text = {
            Column {
                MenuRow("Priority lists", "Mark a list as a priority list in its options. Adding a title to it asks “Is this a priority?”, and priorities count much more for your recommendations.", checked = store.priorityOn) { store.priorityOn = !store.priorityOn; changed() }
            }
        },
        confirmButton = { TextButton(onClick = onDismiss) { Text("Done") } },
    )
}

/**
 * The My List tab: every list of the profile in use. With only My List it is that list's grid; with more, each list
 * is a strip that opens into its own page. New list, rename, order, Home row, priority and delete are all here.
 */
@Composable
fun ListsScreen(data: BrowseData, layout: Layout, open: (Title) -> Unit) {
    val app = app()
    @Suppress("UNUSED_VARIABLE") val v = data.version
    val store = app.lists
    if (store == null) { Column(Modifier.fillMaxSize()) { PageTitle("My List", layout); Text("Pick a profile to see its lists.", Modifier.padding(layout.gutter), color = Nimbus.Dim) }; return }
    val lists = store.all()
    val tv = LocalTv.current
    var opened by rememberSaveable { mutableStateOf<String?>(null) }
    var naming by remember { mutableStateOf(false) }
    var settings by remember { mutableStateOf(false) }
    var options by remember { mutableStateOf<String?>(null) }
    val changed = { data.version++; app.syncNow() }
    if (naming) ListNameDialog("New list", "", "", "Create", onSave = { name, sub -> store.create(name, sub); changed(); naming = false }, onDismiss = { naming = false })
    if (settings) ListsSettingsDialog(store, changed) { settings = false }
    lists.firstOrNull { it.id == options }?.let { l -> ListOptionsDialog(l, store, changed) { options = null } }
    val one = lists.firstOrNull { it.id == opened }
    when {
        one != null -> ListPage(one, data, layout, false, open, { naming = true }, { settings = true }) { opened = null }
        lists.size <= 1 -> ListPage(lists.first(), data, layout, true, open, { naming = true }, { settings = true }) { }
        else -> {
            val known = remember(data.version, data.library, data.rows) { listTitles(app, data) }
            Column(Modifier.fillMaxSize()) {
                Row(Modifier.fillMaxWidth().statusBarsPadding().tvSafe().padding(start = layout.gutter, end = 6.dp, top = 12.dp), verticalAlignment = Alignment.CenterVertically) {
                    Text("My List", Modifier.weight(1f).padding(vertical = 6.dp), style = MaterialTheme.typography.headlineMedium, color = Nimbus.Text)
                    IconButton(onClick = { naming = true }) { Icon(Icons.Filled.Add, "New list", tint = Nimbus.Text) }
                    TextButton(onClick = { settings = true }) { Text("Lists", color = Nimbus.Dim) }
                }
                LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(bottom = 28.dp + LocalBarInset.current)) {      // clear of the floating bar
                    items(lists, key = { it.id }) { l ->
                        val shown = titlesOf(l, data).map { it.second }.distinctBy { it.id }.ifEmpty { l.items.mapNotNull { known[it.key] }.distinctBy { it.id } }
                        Column(Modifier.padding(top = 14.dp)) {
                            Row(Modifier.fillMaxWidth().padding(start = layout.gutter, end = 6.dp), verticalAlignment = Alignment.CenterVertically) {
                                Column(Modifier.weight(1f).clip(RoundedCornerShape(8.dp)).clickable { opened = l.id }.padding(vertical = 6.dp)) {
                                    Row(verticalAlignment = Alignment.CenterVertically) {
                                        Text(l.title, color = Nimbus.Text, fontSize = 18.sp, fontWeight = FontWeight.SemiBold, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f, fill = false))
                                        if (store.priorityOn && l.prioList) Icon(Icons.Filled.Star, "Priority list", tint = Nimbus.Sky, modifier = Modifier.padding(start = 6.dp).size(16.dp))
                                        Icon(Icons.Filled.ChevronRight, null, tint = Nimbus.Dim, modifier = Modifier.size(20.dp))
                                    }
                                    Text(listOfNotNull(l.subtitle.takeIf { it.isNotBlank() }, if (l.items.isEmpty()) "Empty" else "${l.items.size} " + (if (l.items.size == 1) "title" else "titles"), if (l.showOnHome) "On Home" else null).joinToString(" · "), color = Nimbus.Faint, fontSize = 12.sp, maxLines = 1, overflow = TextOverflow.Ellipsis)
                                }
                                if (!tv || l.items.isNotEmpty()) IconButton(onClick = { options = l.id }) { Icon(Icons.Filled.MoreVert, "Options for ${l.title}", tint = Nimbus.Dim) }
                            }
                            if (shown.isNotEmpty()) LazyRow(contentPadding = PaddingValues(horizontal = layout.gutter), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                items(shown.take(24), key = { it.id }) { t -> TitleCard(t, layout.card) { open(t) } }
                            }
                        }
                    }
                }
            }
        }
    }
}
