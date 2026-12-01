//! Profiles, per-profile state (progress, ratings, prefs) and named lists: the same files as the Python server
//! (DATA/profiles.json, DATA/state/<pid>.json), same shapes, same rules.
use crate::accounts::MAX_PROFILES_PER_ACCOUNT;
use crate::util::*;
use serde_json::{json, Map, Value};
use sha2::{Digest, Sha256};
use std::collections::HashSet;
use std::path::{Path, PathBuf};
use std::sync::{Mutex, MutexGuard};

const MAX_PROFILES: usize = 8;
const AVATAR_COLORS: i64 = 8;
const AVATAR_FACES: i64 = 6;
const LIST_DEFAULT_ID: &str = "mylist";
const MAX_LISTS: usize = 50;
const MAX_LIST_ITEMS: usize = 2000;

static STATE_LOCK: Mutex<()> = Mutex::new(());

pub fn lock() -> MutexGuard<'static, ()> {
    STATE_LOCK.lock().unwrap_or_else(|e| e.into_inner())
}

pub fn load_profiles(data: &Path) -> Vec<Value> {
    let f = data.join("profiles.json");
    if !f.exists() {
        return vec![];
    }
    read_json(&f).get("profiles").and_then(|v| v.as_array()).cloned().unwrap_or_default()
}

pub fn save_profiles(data: &Path, profiles: &[Value]) {
    let _ = std::fs::create_dir_all(data);
    let _ = write_json(&data.join("profiles.json"), &json!({ "profiles": profiles }));
}

/// Every profile gets a stable uuid once (32 hex digits; server/handoff.py ensure_uuids). Returns the profile list.
pub fn ensure_uuids(data: &Path) -> Vec<Value> {
    fn has(p: &Value) -> bool {
        p.get("uuid").and_then(|v| v.as_str()).map(|u| u.len() == 32 && u.bytes().all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))).unwrap_or(false)
    }
    let ps = load_profiles(data);
    if ps.iter().all(has) {
        return ps;
    }
    let _l = lock();
    let mut ps = load_profiles(data);
    let mut changed = false;
    for p in ps.iter_mut() {
        if !has(p) && p.is_object() {
            p["uuid"] = json!(crate::util::token_hex(16));
            changed = true;
        }
    }
    if changed {
        save_profiles(data, &ps);
    }
    ps
}

pub fn state_file(data: &Path, pid: &str) -> Option<PathBuf> {
    let ok = pid.len() >= 2 && pid.len() <= 13 && pid.starts_with('p') && pid[1..].chars().all(|c| c.is_ascii_digit());
    if ok {
        Some(data.join("state").join(format!("{}.json", pid)))
    } else {
        None
    }
}

/// Remove a profile and everything it watched (used when its account is deleted).
pub fn drop_profile(data: &Path, pid: &str) {
    let _l = lock();
    let profiles: Vec<Value> = load_profiles(data).into_iter().filter(|p| p.get("id").and_then(|v| v.as_str()) != Some(pid)).collect();
    save_profiles(data, &profiles);
    if let Some(f) = state_file(data, pid) {
        let _ = std::fs::remove_file(f);
        let _ = std::fs::remove_file(data.join("sync").join(format!("{}.json", pid)));
    }
}

fn clean_text(v: Option<&Value>, n: usize) -> String {
    let s = if truthy(v) { py_str(v) } else { String::new() };
    let s: String = s.chars().filter(|c| !((*c as u32) < 0x20 || *c == '\u{7f}')).collect();
    truncate_chars(s.trim(), n)
}

fn clean_key(v: Option<&Value>) -> Result<String, String> {
    let k = if truthy(v) { py_str(v) } else { String::new() };
    if k.is_empty() || k.chars().count() > 500 || k.chars().any(|c| (c as u32) < 0x20 || c == '\u{7f}') {
        return Err("Bad title".into());
    }
    Ok(k)
}

fn int_of(v: Option<&Value>) -> Result<i64, String> {
    match v {
        None | Some(Value::Null) => Ok(0),
        Some(Value::Number(n)) => n.as_i64().or_else(|| n.as_f64().map(|f| f as i64)).ok_or_else(|| "Bad number".to_string()),
        Some(Value::Bool(b)) => Ok(*b as i64),
        Some(Value::String(s)) => s.trim().parse::<i64>().map_err(|_| format!("invalid literal for int() with base 10: '{}'", s)),
        Some(_) => Err("Bad number".into()),
    }
}

pub fn profile_action(data: &Path, body: &Value, owner: Option<&str>) -> Result<Value, String> {
    let _l = lock();
    let everyone = load_profiles(data);
    let is_mine = |p: &Value| p.get("owner").and_then(|v| v.as_str()) == owner;
    let (mut profiles, others): (Vec<Value>, Vec<Value>) = if owner.is_some() { everyone.iter().cloned().partition(|p| is_mine(p)) } else { (everyone.clone(), vec![]) };
    let action = body.get("action").and_then(|v| v.as_str()).unwrap_or("");
    let name: String = py_str(body.get("name")).chars().filter(|c| !((*c as u32) < 0x20 || *c == '<' || *c == '>')).collect();
    let name = truncate_chars(name.trim(), 20);
    let color = int_of(body.get("color"))?.rem_euclid(AVATAR_COLORS);
    let face = int_of(body.get("face"))?.rem_euclid(AVATAR_FACES);
    let kids = truthy(body.get("kids"));
    match action {
        "create" => {
            let cap = if owner.is_some() { MAX_PROFILES_PER_ACCOUNT } else { MAX_PROFILES };
            if profiles.len() >= cap {
                return Err(format!("You can have up to {} profiles", cap));
            }
            if name.is_empty() {
                return Err("Give the profile a name".into());
            }
            let ms = format!("{}", (now() * 1000.0) as i64);
            let mut pid = format!("p{}", &ms[ms.len().saturating_sub(9)..]);
            while everyone.iter().any(|p| p.get("id").and_then(|v| v.as_str()) == Some(pid.as_str())) {
                let n: i64 = pid[1..].parse().unwrap_or(0) + 1;
                let s = n.to_string();
                pid = format!("p{}", &s[s.len().saturating_sub(9)..]);
            }
            let mut p = json!({"id": pid, "name": name, "color": color, "face": face, "kids": kids});
            if truthy(body.get("avatar")) {
                p["avatar"] = json!(crate::avatars::clean_ref(body.get("avatar"), "")?);
            }
            if let Some(o) = owner {
                p["owner"] = json!(o);
            }
            profiles.push(p);
        }
        "update" => {
            let id = body.get("id").and_then(|v| v.as_str()).unwrap_or("");
            for p in profiles.iter_mut() {
                if p.get("id").and_then(|v| v.as_str()) == Some(id) {
                    if !name.is_empty() {
                        p["name"] = json!(name);
                    }
                    p["color"] = json!(color);
                    p["face"] = json!(face);
                    p["kids"] = json!(kids);
                    if body.get("avatar").is_some() {
                        let current = p.get("avatar").and_then(|v| v.as_str()).unwrap_or("").to_string();
                        p["avatar"] = json!(crate::avatars::clean_ref(body.get("avatar"), &current)?);
                    }
                }
            }
        }
        "delete" => {
            let pid = body.get("id").and_then(|v| v.as_str()).unwrap_or("").to_string();
            let mine = profiles.iter().any(|p| p.get("id").and_then(|v| v.as_str()) == Some(pid.as_str()));
            profiles.retain(|p| p.get("id").and_then(|v| v.as_str()) != Some(pid.as_str()));
            if mine {
                if let Some(f) = state_file(data, &pid) {
                    let _ = std::fs::remove_file(f);
                    let _ = std::fs::remove_file(data.join("sync").join(format!("{}.json", pid)));
                }
            }
        }
        _ => return Err("Unknown action".into()),
    }
    let mut all = others;
    all.extend(profiles.iter().cloned());
    save_profiles(data, &all);
    crate::avatars::sweep(data, &all);
    if action == "delete" {
        if let Some(id) = body.get("id").and_then(|v| v.as_str()) {
            crate::parental::forget_profile(id);
            crate::limits::forget_profile(id);
        }
    }
    Ok(json!({"ok": true, "profiles": profiles}))
}

fn norm_lists(lists: Option<&Value>, mylist: Option<&Value>) -> Vec<Value> {
    let mut out: Vec<Value> = vec![];
    let mut seen: HashSet<String> = HashSet::new();
    if let Some(Value::Array(ls)) = lists {
        for l in ls {
            let lo = match l.as_object() {
                Some(o) => o,
                None => continue,
            };
            if !truthy(lo.get("id")) {
                continue;
            }
            let id = py_str(lo.get("id"));
            if seen.contains(&id) {
                continue;
            }
            let mut items: Vec<Value> = vec![];
            let mut keys: HashSet<String> = HashSet::new();
            if let Some(Value::Array(its)) = lo.get("items") {
                for it in its {
                    let k = match it {
                        Value::Object(o) => o.get("key").and_then(|v| v.as_str()).map(|s| s.to_string()),
                        Value::String(s) => Some(s.clone()),
                        _ => None,
                    };
                    if let Some(k) = k {
                        if !k.is_empty() && !keys.contains(&k) {
                            keys.insert(k.clone());
                            let added = it.get("added").filter(|v| truthy(Some(*v))).cloned().unwrap_or(json!(0));
                            let mut item = json!({"key": k, "added": added});
                            if it.get("prio") == Some(&Value::Bool(true)) {
                                item["prio"] = json!(true);
                            }
                            items.push(item);
                        }
                    }
                }
            }
            seen.insert(id.clone());
            items.truncate(MAX_LIST_ITEMS);
            let mut title = clean_text(lo.get("title"), 40);
            if title.is_empty() {
                title = "Untitled list".into();
            }
            let mut nl = json!({"id": id, "title": title, "subtitle": clean_text(lo.get("subtitle"), 80), "items": items,
                                "showOnHome": lo.get("showOnHome") == Some(&Value::Bool(true))});
            if lo.get("prioList") == Some(&Value::Bool(true)) {
                nl["prioList"] = json!(true);
            }
            if lo.get("noRecs") == Some(&Value::Bool(true)) {
                nl["noRecs"] = json!(true);
            }
            out.push(nl);
        }
    }
    let pos = out.iter().position(|l| l["id"] == LIST_DEFAULT_ID);
    let default = match pos {
        Some(i) => out.remove(i),
        None => {
            let now = now_i();
            let mut keys: Vec<String> = vec![];
            if let Some(Value::Array(ml)) = mylist {
                for x in ml {
                    if let Some(s) = x.as_str() {
                        if !s.is_empty() && !keys.iter().any(|k| k == s) {
                            keys.push(s.to_string());
                        }
                    }
                }
            }
            let items: Vec<Value> = keys.iter().map(|k| json!({"key": k, "added": now})).collect();
            json!({"id": LIST_DEFAULT_ID, "title": "My List", "subtitle": "", "showOnHome": false, "items": items})
        }
    };
    out.insert(0, default);
    for (i, l) in out.iter_mut().enumerate() {
        l["order"] = json!(i);
    }
    out
}

fn list_keys(l: &Value) -> Vec<Value> {
    l["items"].as_array().map(|a| a.iter().map(|i| i["key"].clone()).collect()).unwrap_or_default()
}

fn obj_or_empty(v: Option<&Value>) -> Value {
    match v {
        Some(Value::Object(_)) => v.cloned().unwrap_or_default(),
        _ => json!({}),
    }
}

fn get_state_raw(data: &Path, pid: &str) -> Value {
    let st = match state_file(data, pid) {
        Some(f) if f.exists() => read_json(&f),
        _ => json!({}),
    };
    let mylist = st.get("mylist").cloned().unwrap_or(json!([]));
    let lists = norm_lists(st.get("lists"), Some(&mylist));
    let likes = st.get("likes").cloned().unwrap_or(json!({}));
    let mut ratings = Map::new();
    if let Some(Value::Object(r)) = st.get("ratings") {
        for (k, v) in r {
            if let Some(n) = v.as_i64() {
                if v.is_i64() || v.is_u64() {
                    if (1..=10).contains(&n) {
                        ratings.insert(k.clone(), json!(n));
                    }
                }
            }
        }
    }
    let migrated = truthy(st.get("ratingsMigrated"));
    if !migrated {
        if let Value::Object(l) = &likes {
            for (k, v) in l {
                if truthy(Some(v)) && !ratings.contains_key(k) {
                    ratings.insert(k.clone(), json!(8));
                }
            }
        }
    }
    let rated_at = if truthy(st.get("ratedAt")) { st.get("ratedAt").cloned().unwrap_or(json!({})) } else { json!({}) };
    json!({
        "progress": st.get("progress").cloned().unwrap_or(json!({})),
        "mylist": list_keys(&lists[0]),
        "likes": likes,
        "plays": st.get("plays").cloned().unwrap_or(json!({})),
        "prefs": st.get("prefs").cloned().unwrap_or(json!({})),
        "lists": lists,
        "ratings": Value::Object(ratings),
        "ratedAt": rated_at,
        "ratingsMigrated": true,
    })
}

pub fn get_state(data: &Path, pid: &str) -> Value {
    get_state_raw(data, pid)
}

/// Write back a state that sync.rs merged device changes into (caller holds the lock).
pub fn save_synced_state(data: &Path, pid: &str, st: &mut Value) -> std::io::Result<()> {
    let f = state_file(data, pid).ok_or_else(|| std::io::Error::new(std::io::ErrorKind::InvalidInput, "Unknown profile"))?;
    let lists = norm_lists(st.get("lists"), None);
    st["mylist"] = Value::Array(list_keys(&lists[0]));
    st["lists"] = Value::Array(lists);
    write_json(&f, st)
}

fn known_profile(data: &Path, pid: &str) -> bool {
    load_profiles(data).iter().any(|p| p.get("id").and_then(|v| v.as_str()) == Some(pid))
}

pub fn patch_state(data: &Path, pid: &str, patch: &Value) -> Result<Value, String> {
    let f = match state_file(data, pid) {
        Some(f) if known_profile(data, pid) => f,
        _ => return Err("Unknown profile".into()),
    };
    let _l = lock();
    let mut st = get_state_raw(data, pid);
    for key in ["progress", "prefs"] {
        if let Some(Value::Object(p)) = patch.get(key) {
            let mut cur = obj_or_empty(st.get(key));
            if let Some(o) = cur.as_object_mut() {
                for (k, v) in p {
                    o.insert(k.clone(), v.clone());
                }
            }
            st[key] = cur;
        }
    }
    for k in ["likes", "plays"] {
        if let Some(v) = patch.get(k) {
            st[k] = v.clone();
        }
    }
    let mut ratings = obj_or_empty(st.get("ratings"));
    let mut rated_at = obj_or_empty(st.get("ratedAt"));
    if let (Some(Value::Object(l)), None) = (patch.get("likes"), patch.get("ratings")) {
        for (k, v) in l {
            let k = truncate_chars(k, 500);
            if v == &Value::Bool(true) && ratings.get(&k).is_none() {
                ratings[&k] = json!(8);
            }
        }
    }
    if let Some(Value::Object(r)) = patch.get("ratings") {
        for (k, v) in r {
            let k = truncate_chars(k, 500);
            let n = if v.is_i64() || v.is_u64() { v.as_i64() } else { None };
            match n {
                Some(n) if (1..=10).contains(&n) => {
                    ratings[&k] = json!(n);
                    rated_at[&k] = json!(now_i());
                }
                _ => {
                    if let Some(o) = ratings.as_object_mut() {
                        o.remove(&k);
                    }
                    if let Some(o) = rated_at.as_object_mut() {
                        o.remove(&k);
                    }
                }
            }
        }
    }
    st["ratings"] = ratings;
    st["ratedAt"] = rated_at;
    let mut lists: Vec<Value> = st["lists"].as_array().cloned().unwrap_or_default();
    if let Some(Value::Array(ml)) = patch.get("mylist") {
        // older clients: keep the default list in sync
        let now = now_i();
        let old: Vec<Value> = lists[0]["items"].as_array().cloned().unwrap_or_default();
        let mut items: Vec<Value> = vec![];
        let mut seen: HashSet<String> = HashSet::new();
        for x in ml {
            if let Some(k) = x.as_str() {
                if !k.is_empty() && seen.insert(k.to_string()) {
                    let prev = old.iter().find(|i| i["key"] == k).cloned();
                    items.push(prev.unwrap_or_else(|| json!({"key": k, "added": now})));
                }
            }
        }
        items.truncate(MAX_LIST_ITEMS);
        lists[0]["items"] = Value::Array(items);
    }
    let lists = norm_lists(Some(&Value::Array(lists)), None);
    st["mylist"] = Value::Array(list_keys(&lists[0]));
    st["lists"] = Value::Array(lists);
    write_json(&f, &st).map_err(|e| e.to_string())?;
    Ok(json!({"ok": true}))
}

pub fn list_action(data: &Path, pid: &str, body: &Value) -> Result<Value, String> {
    let f = match state_file(data, pid) {
        Some(f) if known_profile(data, pid) => f,
        _ => return Err("Unknown profile".into()),
    };
    let action = body.get("action").and_then(|v| v.as_str()).unwrap_or("");
    let _l = lock();
    let mut st = if f.exists() { read_json(&f) } else { json!({}) };
    if !st.is_object() {
        st = json!({});
    }
    let mut lists = norm_lists(st.get("lists"), st.get("mylist"));
    let gone = "That list doesn't exist any more".to_string();
    let find = |lists: &Vec<Value>, lid: Option<&Value>| -> Result<usize, String> {
        let lid = if truthy(lid) { py_str(lid) } else { String::new() };
        lists.iter().position(|l| l["id"] == lid.as_str()).ok_or_else(|| gone.clone())
    };
    let has_key = |l: &Value, key: &str| l["items"].as_array().map(|a| a.iter().any(|i| i["key"] == key)).unwrap_or(false);
    let now = now_i();
    let mut result = json!({});
    match action {
        "create" => {
            if lists.len() >= MAX_LISTS {
                return Err(format!("You can have up to {} lists", MAX_LISTS));
            }
            let title = clean_text(body.get("title"), 40);
            if title.is_empty() {
                return Err("Give the list a name".into());
            }
            let lid = format!("l{}", &hex(&Sha256::digest(format!("{}{}{}", pid, title, crate::util::now()).as_bytes()))[..10]);
            let mut items = vec![];
            if truthy(body.get("key")) {
                items.push(json!({"key": clean_key(body.get("key"))?, "added": now}));
            }
            lists.push(json!({"id": lid, "title": title, "subtitle": clean_text(body.get("subtitle"), 80), "items": items}));
            result = json!({ "created": lid });
        }
        "rename" | "update" => {
            let i = find(&lists, body.get("id"))?;
            if body.get("title").is_some() {
                let t = clean_text(body.get("title"), 40);
                if t.is_empty() {
                    return Err("Give the list a name".into());
                }
                lists[i]["title"] = json!(t);
            }
            if body.get("subtitle").is_some() {
                lists[i]["subtitle"] = json!(clean_text(body.get("subtitle"), 80));
            }
            if body.get("showOnHome").is_some() {
                lists[i]["showOnHome"] = json!(body.get("showOnHome") == Some(&Value::Bool(true)));
            }
            for flag in ["prioList", "noRecs"] {
                if let Some(v) = body.get(flag) {
                    if v == &Value::Bool(true) {
                        lists[i][flag] = json!(true);
                    } else if let Some(o) = lists[i].as_object_mut() {
                        o.remove(flag);
                    }
                }
            }
        }
        "home" => {
            let i = find(&lists, body.get("id"))?;
            lists[i]["showOnHome"] = json!(body.get("on") == Some(&Value::Bool(true)));
        }
        "delete" => {
            let i = find(&lists, body.get("id"))?;
            if lists[i]["id"] == LIST_DEFAULT_ID {
                return Err("My List can't be deleted, but you can rename it".into());
            }
            lists.remove(i);
        }
        "reorderLists" => {
            let ids: Vec<String> = body.get("ids").and_then(|v| v.as_array()).map(|a| a.iter().map(|x| py_str(Some(x))).collect()).unwrap_or_default();
            let first = lists.remove(0);
            lists.sort_by_key(|l| {
                let id = py_str(l.get("id"));
                (ids.iter().position(|x| *x == id).unwrap_or(ids.len()), l["order"].as_i64().unwrap_or(0))
            });
            lists.insert(0, first);
        }
        "add" | "remove" => {
            let key = clean_key(body.get("key"))?;
            let targets: Vec<Value> = match body.get("ids") {
                Some(Value::Array(a)) => a.clone(),
                _ => vec![body.get("id").cloned().unwrap_or(Value::Null)],
            };
            for lid in &targets {
                let i = find(&lists, Some(lid))?;
                let mut items: Vec<Value> = lists[i]["items"].as_array().cloned().unwrap_or_default();
                let prev = items.iter().find(|x| x["key"] == key.as_str()).cloned();
                items.retain(|x| x["key"] != key.as_str());
                if action == "add" {
                    if items.len() >= MAX_LIST_ITEMS {
                        return Err("That list is full".into());
                    }
                    let mut item = json!({"key": key, "added": now});
                    let prio = if body.get("prio").is_some() { body.get("prio").cloned() } else { prev.and_then(|p| p.get("prio").cloned()) };
                    if prio == Some(Value::Bool(true)) {
                        item["prio"] = json!(true);
                    }
                    items.insert(0, item);
                }
                lists[i]["items"] = Value::Array(items);
            }
        }
        "prio" => {
            let i = find(&lists, body.get("id"))?;
            let key = clean_key(body.get("key"))?;
            let on = body.get("on") == Some(&Value::Bool(true));
            let items = lists[i]["items"].as_array_mut().ok_or("That title isn't in this list")?;
            let it = items.iter_mut().find(|x| x["key"] == key.as_str()).ok_or("That title isn't in this list")?;
            if on {
                it["prio"] = json!(true);
            } else if let Some(o) = it.as_object_mut() {
                o.remove("prio");
            }
        }
        "sortPrio" => {
            let i = find(&lists, body.get("id"))?;
            let items: Vec<Value> = lists[i]["items"].as_array().cloned().unwrap_or_default();
            let (mut a, b): (Vec<Value>, Vec<Value>) = items.into_iter().partition(|x| truthy(x.get("prio")));
            a.extend(b);
            lists[i]["items"] = Value::Array(a);
        }
        "move" => {
            let i = find(&lists, body.get("id"))?;
            let key = clean_key(body.get("key"))?;
            let mut items: Vec<Value> = lists[i]["items"].as_array().cloned().unwrap_or_default();
            let pos = items.iter().position(|x| x["key"] == key.as_str()).ok_or("That title isn't in this list")?;
            let it = items.remove(pos);
            let to = int_of(body.get("to"))?.max(0).min(items.len() as i64) as usize;
            items.insert(to, it);
            lists[i]["items"] = Value::Array(items);
        }
        "set" => {
            let key = clean_key(body.get("key"))?;
            let want: HashSet<String> = body.get("ids").and_then(|v| v.as_array()).map(|a| a.iter().map(|x| py_str(Some(x))).collect()).unwrap_or_default();
            for l in lists.iter_mut() {
                let has = has_key(&*l, &key);
                let wanted = want.contains(&py_str(l.get("id")));
                let mut items: Vec<Value> = l["items"].as_array().cloned().unwrap_or_default();
                if wanted && !has {
                    items.insert(0, json!({"key": key, "added": now}));
                } else if !wanted && has {
                    items.retain(|x| x["key"] != key.as_str());
                }
                l["items"] = Value::Array(items);
            }
        }
        _ => return Err("Unknown action".into()),
    }
    let lists = norm_lists(Some(&Value::Array(lists)), None);
    let mylist = list_keys(&lists[0]);
    st["lists"] = Value::Array(lists.clone());
    st["mylist"] = Value::Array(mylist.clone());
    write_json(&f, &st).map_err(|e| e.to_string())?;
    result["ok"] = json!(true);
    result["lists"] = Value::Array(lists);
    result["mylist"] = Value::Array(mylist);
    Ok(result)
}


// ---- HTTP endpoints (plugged in through routes.rs) ----

pub fn endpoints(c: &crate::routes::Ctx) -> Option<crate::http::Resp> {
    if !(matches!(c.path, "/api/profiles" | "/api/state" | "/api/lists") && (c.get() || c.post())) {
        return None;
    }
    Some(crate::routes::ok(endpoints_inner(c)))
}

#[allow(unused_variables, clippy::all)]
fn endpoints_inner(c: &crate::routes::Ctx) -> Result<crate::http::Resp, String> {
    #[allow(unused_imports)]
    use crate::util::*;
    #[allow(unused_imports)]
    use serde_json::{json, Value};
    use crate::http::Resp;
    let (app, req, a, path, can_manage) = (c.app, c.req, c.a, c.path, c.can_manage);
    let (owner, p) = (c.owner.clone(), c.p.clone());
    if c.get() {
        if path == "/api/profiles" {
            if c.a.active {
                // the signed-in person's profiles, narrowed or widened for this device (handoff.rs)
                return Ok(Resp::json(&json!({ "profiles": crate::handoff::visible(&app.accounts, c.a) }), 200));
            }
            let profiles: Vec<Value> = ensure_uuids(&app.data).into_iter().filter(|p| owner.is_none() || p.get("owner").and_then(|v| v.as_str()) == owner.as_deref()).collect();
            return Ok(Resp::json(&json!({ "profiles": profiles }), 200));
        }
        if path == "/api/state" {
            return Ok(Resp::json(&get_state(&app.data, &p), 200));
        }
        if path == "/api/lists" {
            return Ok(Resp::json(&json!({"lists": get_state(&app.data, &p)["lists"]}), 200));
        }
    }
    if c.post() {
        if path == "/api/profiles" {
            let body = crate::body_json(req, 10_000)?;
            if body.get("action").and_then(|v| v.as_str()) == Some("delete") && owner.is_none() && !can_manage {
                return Ok(Resp::error(403, &format!("Profiles can only be deleted on the computer running {}", crate::BRAND)));
            }
            if let Err(e) = crate::handoff::check_profile_action(&app.accounts, c.a, &body) {
                return Ok(Resp::error(403, &e)); // a device limited to chosen profiles (handoff.rs)
            }
            let had: Vec<String> = load_profiles(&app.data).iter().filter_map(|p| p.get("id").and_then(|v| v.as_str()).map(String::from)).collect();
            let res = profile_action(&app.data, &body, owner.as_deref())?;
            // with accounts the answer lists what this device may use, with uuids (handoff.rs after_profile_action)
            let res = crate::handoff::after_profile_action(&app.accounts, c.a, &body, res, &had);
            return Ok(Resp::json(&res, 200));
        }
        if path == "/api/state" {
            return Ok(Resp::json(&patch_state(&app.data, &p, &crate::body_json(req, 2_000_000)?)?, 200));
        }
        if path == "/api/lists" {
            return Ok(Resp::json(&list_action(&app.data, &p, &crate::body_json(req, 100_000)?)?, 200));
        }
    }
    Err("Unknown endpoint".into())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn default_list_is_built_from_old_mylist() {
        let l = norm_lists(None, Some(&json!(["a", "b", "a", ""])));
        assert_eq!(l.len(), 1);
        assert_eq!(l[0]["id"], "mylist");
        assert_eq!(list_keys(&l[0]), vec![json!("a"), json!("b")]);
    }

    #[test]
    fn lists_keep_my_list_first_and_drop_duplicates() {
        let l = norm_lists(Some(&json!([{"id": "x", "title": " T ", "items": ["k", {"key": "k"}, {"key": "z", "prio": true}]}, {"id": "x"}, {"id": "mylist", "items": []}])), None);
        assert_eq!(l.len(), 2);
        assert_eq!(l[0]["id"], "mylist");
        assert_eq!(l[1]["title"], "T");
        assert_eq!(l[1]["items"].as_array().unwrap().len(), 2);
        assert_eq!(l[1]["items"][1]["prio"], true);
        assert_eq!(l[1]["order"], 1);
    }

    #[test]
    fn state_file_only_for_profile_ids() {
        let d = Path::new("/tmp/x");
        assert!(state_file(d, "p123").is_some());
        assert!(state_file(d, "../p1").is_none());
        assert!(state_file(d, "p").is_none());
    }
}
