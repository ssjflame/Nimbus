//! Server settings that live in config.json: the TMDB key, matching (tidy) settings, which subtitle / fanart keys are
//! saved, the library-folder list, ffmpeg details and "Show in Finder". Ported from server/server.py with the same
//! answers and the same who-may-call rules (owner / co-owner for settings once accounts exist).
use crate::http::Resp;
use crate::routes::Ctx;
use crate::tmdb::{clean_key, TmdbError};
use crate::util::{py_str, read_json, truncate_chars, truthy, write_json};
use serde_json::{json, Map, Value};
use std::path::{Path, PathBuf};
use std::sync::OnceLock;

const NOT_HERE: &str = "Adding and editing titles only works on the computer running Nimbus";
const OWNER_ONLY: &str = "Only the server's owner can change that setting.";
const PRIVACY_HINT: &str = "macOS needs to allow Terminal to access this folder - click Allow on the prompt, or open System Settings → Privacy & Security → Files and Folders (or Full Disk Access) and turn on Terminal.";

fn cfg_str(cfg: &Value, key: &str) -> String {
    cfg.get(key).and_then(|v| v.as_str()).unwrap_or("").to_string()
}

fn cfg_obj(path: &Path) -> Map<String, Value> {
    match read_json(path) {
        Value::Object(m) => m,
        _ => Map::new(),
    }
}

/// Settings → Subtitles: which keys are saved (never the keys themselves) and the language list.
pub fn subs_config(cfg: &Value) -> Value {
    let raw = match cfg.get("sub_langs") {
        Some(Value::String(s)) => s.clone(),
        Some(Value::Null) | None => "en".to_string(),
        Some(v) => v.to_string(),
    };
    let mut langs: Vec<String> = raw.split(',').map(|x| x.trim().to_lowercase()).filter(|x| !x.is_empty()).collect();
    if langs.is_empty() {
        langs.push("en".into());
    }
    let single = match cfg.get("sub_single") {
        None => true,
        v => truthy(v),
    };
    json!({"os": truthy(cfg.get("os_api_key")), "osUser": truthy(cfg.get("os_username")), "subdl": truthy(cfg.get("subdl_api_key")),
           "langs": langs, "auto": truthy(cfg.get("sub_auto")), "single": single})
}

/// Settings → Artwork: which fanart.tv keys are saved.
pub fn fanart_status(cfg: &Value) -> Value {
    let api = !clean_key(&cfg_str(cfg, "fanart_api_key")).is_empty();
    let client = !clean_key(&cfg_str(cfg, "fanart_client_key")).is_empty();
    json!({"fanart": api || client, "apiKey": api, "clientKey": client})
}

pub fn tidy_settings(cfg: &Value) -> Value {
    let level = cfg.get("match_threshold").and_then(|v| v.as_str()).unwrap_or("high").to_string();
    let th = match level.as_str() {
        "medium" => 0.82,
        "low" => 0.74,
        _ => 0.9,
    };
    let auto = cfg.get("auto_rename").cloned().unwrap_or(Value::Bool(true));
    json!({"auto_rename": auto, "threshold": th, "level": cfg.get("match_threshold").cloned().unwrap_or(json!("high"))})
}

/// What POST /api/tidy/config changes: `auto_rename` (any value, by truthiness) and `match_threshold` (three words).
pub fn apply_tidy_config(cfg: &mut Map<String, Value>, body: &Value) {
    if let Some(v) = body.get("auto_rename") {
        cfg.insert("auto_rename".into(), Value::Bool(truthy(Some(v))));
    }
    if let Some(Value::String(s)) = body.get("match_threshold") {
        if matches!(s.as_str(), "high" | "medium" | "low") {
            cfg.insert("match_threshold".into(), Value::String(s.clone()));
        }
    }
}

fn find_bin(name: &str) -> Option<PathBuf> {
    let mut dirs: Vec<PathBuf> = std::env::var_os("PATH").map(|p| std::env::split_paths(&p).collect()).unwrap_or_default();
    dirs.extend(["/opt/homebrew/bin", "/usr/local/bin", "/usr/bin"].iter().map(PathBuf::from));
    dirs.iter().map(|d| d.join(name)).find(|c| c.is_file())
}

/// (ffmpeg path, ffprobe found, hardware encoder) - looked up once, as the Python server does at start.
fn media_tools() -> &'static (Option<PathBuf>, bool, Option<String>) {
    static TOOLS: OnceLock<(Option<PathBuf>, bool, Option<String>)> = OnceLock::new();
    TOOLS.get_or_init(|| {
        let ffmpeg = find_bin("ffmpeg");
        let ffprobe = find_bin("ffprobe").is_some();
        let mut hw = None;
        if let Some(f) = &ffmpeg {
            if let Ok(out) = std::process::Command::new(f).args(["-hide_banner", "-encoders"]).output() {
                if String::from_utf8_lossy(&out.stdout).contains("h264_videotoolbox") {
                    hw = Some("h264_videotoolbox".to_string());
                }
            }
        }
        (ffmpeg, ffprobe, hw)
    })
}

/// Settings → Library folders. People who can't manage the library only get the names and states.
/// Every library folder with its last scan's count / status / error (folder_list in server.py).
fn folder_rows(c: &Ctx) -> Vec<Value> {
    c.app.lib.scan_shared()["folders"].as_array().cloned().unwrap_or_default()
}

fn folder_list(c: &Ctx) -> Value {
    if c.can_manage {
        return json!({ "folders": folder_rows(c) });
    }
    let mut out = vec![];
    for r in c.app.lib.roots() {
        let status = if r.path.exists() { "ok" } else { "missing" };
        out.push(json!({"id": r.id, "name": r.name, "status": status, "main": r.main, "remote": r.remote}));
    }
    json!({ "folders": out })
}

/// _slug in server.py: lower case, runs of anything but a-z0-9 become "-", at most 20 characters.
fn slug(name: &str) -> String {
    let mut s = String::new();
    for ch in name.to_lowercase().chars() {
        if ch.is_ascii_lowercase() || ch.is_ascii_digit() {
            s.push(ch);
        } else if !s.ends_with('-') {
            s.push('-');
        }
    }
    let t: String = s.trim_matches('-').chars().take(20).collect();
    if t.is_empty() {
        "folder".into()
    } else {
        t
    }
}

/// Path(raw).expanduser() as pathlib spells it: "~" expanded, doubled and trailing slashes and "." parts dropped.
fn py_path(raw: &str) -> PathBuf {
    let home = || PathBuf::from(std::env::var("HOME").unwrap_or_else(|_| "/".into()));
    let p = if raw == "~" {
        home()
    } else if let Some(rest) = raw.strip_prefix("~/") {
        home().join(rest)
    } else {
        PathBuf::from(raw)
    };
    p.components().collect()
}

fn cfg_folders(cfg: &Map<String, Value>) -> Vec<Value> {
    cfg.get("library_folders").and_then(|v| v.as_array()).cloned().unwrap_or_default()
}

/// POST /api/folders: add / update / remove / rescan an extra library folder, or register the Google Drive mount.
/// Files are never touched. Same answers as folder_action in server.py; no tidy job is started here (job: null).
fn folder_action(c: &Ctx, body: &Value) -> Result<Value, String> {
    let cfg_path = &c.app.config;
    let mut cfg = cfg_obj(cfg_path);
    let mut folders = cfg_folders(&cfg);
    let act = body.get("action").and_then(|v| v.as_str()).unwrap_or("");
    let save = |cfg: &Map<String, Value>| -> Result<(), String> {
        write_json(cfg_path, &Value::Object(cfg.clone())).map_err(|e| e.to_string())?;
        c.app.lib.invalidate();
        Ok(())
    };
    if act == "drive" {
        let raw = py_str(body.get("path")).trim().to_string();
        if raw.is_empty() {
            return Err("No Drive folder given".into());
        }
        let fp = py_path(&raw);
        let old = folders.iter().find(|x| x.get("id").and_then(|v| v.as_str()) == Some("gdrive")).cloned().unwrap_or(json!({}));
        let mut kept: Vec<Value> = folders.into_iter().filter(|x| x.get("id").and_then(|v| v.as_str()) != Some("gdrive")).collect();
        let name = if truthy(old.get("name")) { old["name"].clone() } else { json!("Google Drive") };
        kept.push(json!({"id": "gdrive", "path": fp.to_string_lossy(), "name": name, "kind": old.get("kind").cloned().unwrap_or(json!("auto")),
                         "rename": old.get("rename").cloned().unwrap_or(json!(true)), "remote": true}));
        cfg.insert("library_folders".into(), Value::Array(kept));
        save(&cfg)?;
        return Ok(json!({"ok": true, "folders": cfg_folders(&cfg_obj(cfg_path))}));
    }
    if act == "add" {
        let raw = py_str(body.get("path")).trim().to_string();
        if raw.is_empty() {
            return Err("Pick a folder first".into());
        }
        let fp = py_path(&raw);
        if !fp.is_dir() {
            return Err("That folder doesn't exist".into());
        }
        if let Err(e) = std::fs::read_dir(&fp) {
            if e.kind() == std::io::ErrorKind::PermissionDenied {
                return Err(PRIVACY_HINT.into());
            }
        }
        let real = fp.canonicalize().unwrap_or_else(|_| fp.clone());
        if let Some(why) = folder_refusal(&real, &c.app.data, &c.app.config) {
            return Err(why);
        }
        for r in c.app.lib.roots() {
            if real == r.real {
                return Err(format!("That folder is already in Nimbus ({})", r.name));
            }
            if real.starts_with(&r.real) {
                return Err(format!("That folder is already inside “{}”", r.name));
            }
            if r.real.starts_with(&real) && !r.main {
                return Err(format!("“{}” is inside that folder - remove it first, then add this one", r.name));
            }
        }
        let given = if truthy(body.get("name")) { py_str(body.get("name")).trim().to_string() } else { String::new() };
        let base_name = if given.is_empty() { fp.file_name().map(|n| n.to_string_lossy().into_owned()).unwrap_or_default() } else { given };
        let name = truncate_chars(&base_name, 40);
        let base = if truthy(body.get("id")) { py_str(body.get("id")) } else { slug(&name) };
        let mut used: std::collections::HashSet<String> = folders.iter().filter_map(|f| f.get("id").map(|v| py_str(Some(v)))).collect();
        used.insert("main".into());
        let (mut rid, mut n) = (base.clone(), 2);
        while used.contains(&rid) {
            rid = format!("{}-{}", base, n);
            n += 1;
        }
        let kind = match body.get("kind").and_then(|v| v.as_str()) {
            Some(k @ ("auto" | "movies" | "shows")) => k,
            _ => "auto",
        };
        folders.push(json!({"id": rid, "path": fp.to_string_lossy(), "name": name, "kind": kind,
                            "rename": truthy(body.get("rename")), "remote": truthy(body.get("remote"))}));
        cfg.insert("library_folders".into(), Value::Array(folders));
        save(&cfg)?;
        let rows = folder_rows(c);
        let row = rows.iter().find(|f| f["id"] == json!(rid)).cloned().unwrap_or(json!({}));
        let st = json!({"status": row.get("status").cloned().unwrap_or(json!("ok")), "count": row.get("count").cloned().unwrap_or(json!(0)),
                        "error": row.get("error").cloned().unwrap_or(json!(""))});
        let job = crate::tidy::folder_tidy(c, &rid);
        return Ok(json!({"ok": true, "id": rid, "count": st["count"], "status": st, "job": job, "folders": folder_rows(c)}));
    }
    let rid = body.get("id").cloned().unwrap_or(Value::Null);
    if rid == json!("main") {
        if act == "update" && body.get("rename").is_some() {
            cfg.insert("auto_rename".into(), Value::Bool(truthy(body.get("rename"))));
            save(&cfg)?;
            return Ok(json!({"ok": true, "folders": folder_rows(c)}));
        }
        if act == "rescan" {
            c.app.lib.invalidate();
            let job = crate::tidy::folder_tidy(c, "main");
            return Ok(json!({"ok": true, "job": job, "folders": folder_rows(c)}));
        }
        return Err("The main library can't be removed".into());
    }
    let idx = match folders.iter().position(|x| x.get("id") == Some(&rid)) {
        Some(i) => i,
        None => return Err("Unknown folder".into()),
    };
    match act {
        "update" => {
            if let Some(f) = folders[idx].as_object_mut() {
                for k in ["name", "kind", "rename"] {
                    if let Some(v) = body.get(k) {
                        f.insert(k.into(), if k == "rename" { Value::Bool(truthy(Some(v))) } else { v.clone() });
                    }
                }
            }
            cfg.insert("library_folders".into(), Value::Array(folders));
            save(&cfg)?;
            Ok(json!({"ok": true, "folders": folder_rows(c)}))
        }
        "remove" => {
            folders.remove(idx);
            cfg.insert("library_folders".into(), Value::Array(folders));
            save(&cfg)?;
            Ok(json!({"ok": true, "folders": folder_rows(c)}))
        }
        "rescan" => {
            c.app.lib.invalidate();
            let job = crate::tidy::folder_tidy(c, &py_str(Some(&rid)));
            Ok(json!({"ok": true, "job": job, "folders": folder_rows(c)}))
        }
        _ => Err("Unknown action".into()),
    }
}

/// One fanart.tv test request (The Matrix): "ok" | "invalid" | "error:<code>" | "unreachable".
fn fanart_try(api: &str, client: &str) -> String {
    let mut ps: Vec<(String, Value)> = vec![];
    if !api.is_empty() {
        ps.push(("api_key".into(), json!(api)));
    }
    if !client.is_empty() {
        ps.push(("client_key".into(), json!(client)));
    }
    let base = std::env::var("FANART_BASE").ok().filter(|s| !s.is_empty()).unwrap_or_else(|| "https://webservice.fanart.tv/v3".to_string());
    let url = format!("{}/movies/603?{}", base, crate::tmdb::urlencode(&ps));
    let agent = ureq::AgentBuilder::new().timeout(std::time::Duration::from_secs(6)).build();
    match agent.get(&url).set("User-Agent", "Nimbus").set("Accept", "application/json").call() {
        Ok(r) => match r.into_string() {
            Ok(t) if t.trim().is_empty() || serde_json::from_str::<Value>(&t).is_ok() => "ok".into(),
            _ => "unreachable".into(),
        },
        Err(ureq::Error::Status(404, _)) => "ok".into(),
        Err(ureq::Error::Status(401 | 403, _)) => "invalid".into(),
        Err(ureq::Error::Status(code, _)) => format!("error:{}", code),
        Err(_) => "unreachable".into(),
    }
}

/// The value for the first of `keys` the body has (like chained dict.get defaults); None when absent or null.
fn first_key(body: &Value, keys: &[&str]) -> Option<String> {
    for k in keys {
        if let Some(v) = body.get(*k) {
            return if v.is_null() { None } else { Some(py_str(Some(v))) };
        }
    }
    None
}

/// POST /api/fanart/config {apiKey, clientKey}: test each key (and try it in the other role), save only keys that work.
fn save_fanart_config(c: &Ctx, body: &Value) -> Result<Value, String> {
    let mut cfg = cfg_obj(&c.app.config);
    let cv = Value::Object(cfg.clone());
    let mut api = match first_key(body, &["apiKey", "key", "fanart_api_key"]) {
        Some(s) => clean_key(&s),
        None => clean_key(&cfg_str(&cv, "fanart_api_key")),
    };
    let mut client = match first_key(body, &["clientKey", "fanart_client_key"]) {
        Some(s) => clean_key(&s),
        None => clean_key(&cfg_str(&cv, "fanart_client_key")),
    };
    let fanart_on = fanart_status(&cv)["fanart"].clone();
    let write = |cfg: &Map<String, Value>| -> Result<(), String> {
        write_json(&c.app.config, &Value::Object(cfg.clone())).map_err(|e| e.to_string())?;
        c.app.cat.clear_art_mem();
        Ok(())
    };
    if api.is_empty() && client.is_empty() {
        cfg.remove("fanart_api_key");
        cfg.remove("fanart_client_key");
        write(&cfg)?;
        return Ok(json!({"ok": true, "fanart": false, "test": {"result": "removed"}}));
    }
    let (mut t_api, mut t_client, mut swapped): (Option<String>, Option<String>, bool) = (None, None, false);
    if !api.is_empty() {
        t_api = Some(fanart_try(&api, ""));
        if t_api.as_deref() == Some("invalid") && client.is_empty() && fanart_try("", &api) == "ok" {
            client = std::mem::take(&mut api);
            t_api = None;
            t_client = Some("ok".into());
            swapped = true;
        }
    }
    if !client.is_empty() && t_client.is_none() {
        if !api.is_empty() && t_api.as_deref() == Some("ok") {
            t_client = Some(fanart_try(&api, &client));
        } else {
            t_client = Some(fanart_try("", &client));
            if t_client.as_deref() == Some("invalid") && api.is_empty() && fanart_try(&client, "") == "ok" {
                api = std::mem::take(&mut client);
                t_api = Some("ok".into());
                t_client = None;
                swapped = true;
            }
        }
    }
    let test = json!({"apiKey": t_api.clone(), "clientKey": t_client.clone(), "swapped": swapped});
    let vals: Vec<&str> = [t_api.as_deref(), t_client.as_deref()].into_iter().flatten().filter(|v| !v.is_empty()).collect();
    if vals.iter().any(|v| v.starts_with("error") || v.starts_with("unreachable")) {
        let msg = if vals.contains(&"unreachable") { "Couldn't reach fanart.tv - check your connection" } else { "fanart.tv answered with an error - try again in a minute" };
        return Ok(json!({"error": msg, "test": test, "fanart": fanart_on}));
    }
    let api_ok = t_api.as_deref() == Some("ok");
    let client_ok = t_client.as_deref() == Some("ok");
    let mut needs_project = !client.is_empty() && !api_ok && !client_ok;
    if !client.is_empty() && api.is_empty() && t_client.as_deref() == Some("invalid") {
        needs_project = true;
    }
    let url = "https://fanart.tv/get-an-api-key/";
    if t_api.as_deref() == Some("invalid") && !client_ok {
        return Ok(json!({"error": "fanart.tv didn't accept that as a project API key. If it's your personal API key, put it in the personal key box - fanart.tv also needs a project key alongside it.",
                         "test": test, "fanart": fanart_on, "needsProjectKey": needs_project, "maybePersonal": client.is_empty(), "projectKeyUrl": url}));
    }
    if needs_project && !api_ok {
        return Ok(json!({"error": "That looks like a personal key - fanart.tv also needs a project API key alongside it.",
                         "test": test, "fanart": fanart_on, "needsProjectKey": true, "projectKeyUrl": url}));
    }
    if api_ok {
        cfg.insert("fanart_api_key".into(), json!(api));
    } else {
        cfg.remove("fanart_api_key");
    }
    if client_ok {
        cfg.insert("fanart_client_key".into(), json!(client));
    } else {
        cfg.remove("fanart_client_key");
    }
    write(&cfg)?;
    let mut kinds = vec![];
    if api_ok {
        kinds.push("project");
    }
    if client_ok {
        kinds.push("personal");
    }
    let mut t = test;
    t["result"] = json!("ok");
    t["worked"] = json!(kinds);
    let mut res = json!({"ok": true, "fanart": true, "test": t, "needsProjectKey": false});
    if !client.is_empty() && !client_ok {
        res["warning"] = json!("The project key works, but fanart.tv didn't accept the personal key - it wasn't saved.");
    }
    Ok(res)
}

fn subs_base(var: &str, default: &str) -> String {
    std::env::var(var).ok().filter(|s| !s.is_empty()).unwrap_or_else(|| default.to_string())
}

/// http_json in server.py: Ok(json) | Err(Some(status)) for an HTTP error | Err(None) with the message for no answer.
fn subs_http(method: &str, url: &str, headers: &[(&str, &str)], body: Option<&Value>) -> Result<Value, (Option<u16>, String)> {
    let agent = ureq::AgentBuilder::new().timeout(std::time::Duration::from_secs(20)).build();
    let mut req = agent.request(method, url).set("Accept", "application/json").set("User-Agent", "Nimbus v1.0");
    for (k, v) in headers {
        req = req.set(k, v);
    }
    let res = match body {
        Some(b) => req.set("Content-Type", "application/json").send_string(&b.to_string()),
        None => req.call(),
    };
    match res {
        Ok(r) => {
            let t = r.into_string().unwrap_or_default();
            Ok(if t.trim().is_empty() { json!({}) } else { serde_json::from_str(&t).unwrap_or(json!({})) })
        }
        Err(ureq::Error::Status(code, _)) => Err((Some(code), String::new())),
        Err(e) => Err((None, format!("Couldn't reach the subtitle service ({})", e))),
    }
}

/// POST /api/subs/config: save the OpenSubtitles / SubDL keys, account, languages and auto / single switches, then
/// check what was just typed (save_subs_config in server.py; the settings stay saved when a check fails, as there).
fn save_subs_config(c: &Ctx, body: &Value) -> Result<Value, String> {
    let mut cfg = cfg_obj(&c.app.config);
    for k in ["os_api_key", "os_username", "os_password", "subdl_api_key"] {
        if let Some(v) = body.get(k).filter(|v| !v.is_null()) {
            let mut s = py_str(Some(v)).trim().to_string();
            if k.ends_with("api_key") {
                s = clean_key(&s);
            }
            if !s.is_empty() || truthy(body.get(&format!("clear_{}", k))) {
                cfg.insert(k.into(), json!(s));
            }
        }
    }
    if let Some(v) = body.get("sub_langs") {
        let raw = py_str(Some(v));
        let langs: Vec<String> = raw.split(',').map(|x| x.trim().to_lowercase()).filter(|x| !x.is_empty()).collect();
        cfg.insert("sub_langs".into(), json!(if langs.is_empty() { "en".to_string() } else { langs.join(",") }));
    }
    for k in ["sub_auto", "sub_single"] {
        if let Some(v) = body.get(k) {
            cfg.insert(k.into(), Value::Bool(truthy(Some(v))));
        }
    }
    let cv = Value::Object(cfg);
    write_json(&c.app.config, &cv).map_err(|e| e.to_string())?;
    let os_base = subs_base("OS_BASE", "https://api.opensubtitles.com/api/v1");
    let os_key = cfg_str(&cv, "os_api_key");
    let mut msgs: Vec<&str> = vec![];
    if truthy(cv.get("os_api_key")) && truthy(body.get("os_api_key")) {
        match subs_http("GET", &format!("{}/infos/formats", os_base), &[("Api-Key", os_key.as_str())], None) {
            Err((Some(401 | 403), _)) => {
                return Err("OpenSubtitles says that API key isn't valid. Copy it again from opensubtitles.com → API consumers.".into())
            }
            Err((None, msg)) => return Err(msg),
            _ => {}
        }
    }
    if truthy(cv.get("os_username")) && (truthy(body.get("os_username")) || truthy(body.get("os_password"))) {
        let creds = json!({"username": cv.get("os_username").cloned().unwrap_or(Value::Null), "password": cv.get("os_password").cloned().unwrap_or(json!(""))});
        match subs_http("POST", &format!("{}/login", os_base), &[("Api-Key", os_key.as_str())], Some(&creds)) {
            Ok(_) => msgs.push("OpenSubtitles account connected"),
            Err((Some(400 | 401), _)) => return Err("OpenSubtitles rejected that username/password.".into()),
            Err((Some(code), _)) => return Err(format!("OpenSubtitles login failed ({}).", code)),
            Err((None, msg)) => return Err(msg),
        }
    }
    if truthy(cv.get("subdl_api_key")) && truthy(body.get("subdl_api_key")) {
        let ps: Vec<(String, Value)> = vec![("api_key".into(), json!(cfg_str(&cv, "subdl_api_key"))), ("tmdb_id".into(), json!(603)),
                                            ("type".into(), json!("movie")), ("languages".into(), json!("EN"))];
        let url = format!("{}/subtitles?{}", subs_base("SUBDL_BASE", "https://api.subdl.com/api/v1"), crate::tmdb::urlencode(&ps));
        match subs_http("GET", &url, &[], None) {
            Ok(r) => {
                if r.get("status") == Some(&Value::Bool(false)) && py_str(r.get("error")).to_lowercase().contains("key") {
                    return Err("SubDL says that API key isn't valid.".into());
                }
            }
            Err((None, msg)) => return Err(msg),
            Err(_) => {}
        }
    }
    Ok(json!({"ok": true, "config": subs_config(&cv), "messages": msgs}))
}

/// "Show in Finder": open the file manager at a library file or folder. `p` = internal path, title id or episode id.
/// Path.resolve(strict=False) + inside a library folder: the deepest existing ancestor is resolved (symlinks), the
/// rest is appended as written ("." dropped, ".." steps back).
fn inside_nonstrict(raw: &Path, roots: &[crate::library::Root]) -> bool {
    let mut base = raw.to_path_buf();
    let mut tail: Vec<std::ffi::OsString> = vec![];
    while !base.exists() {
        match (base.file_name().map(|n| n.to_os_string()), base.parent().map(|p| p.to_path_buf())) {
            (Some(n), Some(parent)) => {
                tail.push(n);
                base = parent;
            }
            _ => return false,
        }
    }
    let mut real = match base.canonicalize() {
        Ok(r) => r,
        Err(_) => return false,
    };
    for part in tail.into_iter().rev() {
        if part == ".." {
            real.pop();
        } else if part != "." {
            real.push(part);
        }
    }
    roots.iter().any(|r| real.starts_with(&r.real))
}

fn reveal(c: &Ctx, p: &str) -> Value {
    let p = p.split("/~show/").next().unwrap_or("").trim();
    if p.is_empty() {
        return json!({"error": "Nothing to show"});
    }
    let f = match c.app.lib.resolve(p) {
        Some(f) => f,
        None => {
            // resolve() needs the file to exist; Python's inside_lib() resolves non-strictly, so a vanished file that
            // was inside a library folder says so instead of "outside"
            let gone = c.app.lib.path_of(p).map(|raw| !raw.exists() && inside_nonstrict(&raw, &c.app.lib.roots())).unwrap_or(false);
            return json!({"error": if gone { "That file isn't there any more (is the drive connected?)" } else { "That's outside your library folders" }});
        }
    };
    if !f.exists() {
        return json!({"error": "That file isn't there any more (is the drive connected?)"});
    }
    let mac = cfg!(target_os = "macos");
    let mut cmd = if mac {
        let mut c = std::process::Command::new("open");
        if !f.is_dir() {
            c.arg("-R");
        }
        c.arg(&f);
        c
    } else {
        let mut c = std::process::Command::new("xdg-open");
        c.arg(if f.is_dir() { f.clone() } else { f.parent().map(|x| x.to_path_buf()).unwrap_or_else(|| f.clone()) });
        c
    };
    match cmd.output() {
        Err(_) => json!({"error": "Opening folders isn't supported on this computer"}),
        Ok(out) if !out.status.success() => {
            if !mac {
                return json!({"error": "Opening folders isn't supported on this computer"});
            }
            let e = String::from_utf8_lossy(&out.stderr).trim().to_string();
            json!({"error": crate::util::truncate_chars(if e.is_empty() { "Couldn't open Finder" } else { &e }, 200)})
        }
        Ok(_) => json!({"ok": true, "path": f.to_string_lossy()}),
    }
}

/// POST /api/config {tmdb_api_key}: save the key and try it straight away, so a mistake shows here, not as empty rows.
fn save_tmdb_key(c: &Ctx, body: &Value) -> Result<Value, String> {
    let raw = match body.as_object().and_then(|o| o.get("tmdb_api_key")) {
        Some(v) => v,
        None => return Err("Nothing to save".into()),   // a body without the key must not wipe it
    };
    let key = clean_key(raw.as_str().unwrap_or(""));
    let mut cfg = cfg_obj(&c.app.config);
    let old = cfg.get("tmdb_api_key").cloned();
    cfg.insert("tmdb_api_key".into(), Value::String(key.clone()));
    write_json(&c.app.config, &Value::Object(cfg.clone())).map_err(|e| e.to_string())?;
    c.app.cat.clear_genres();
    if !key.is_empty() {
        if let Err(TmdbError::Other(msg)) = c.app.cat.tmdb.get("/configuration", &[]) {
            if msg.contains("isn't valid") {
                match old {
                    Some(v) => cfg.insert("tmdb_api_key".into(), v),
                    None => cfg.insert("tmdb_api_key".into(), Value::String(String::new())),
                };
                write_json(&c.app.config, &Value::Object(cfg)).map_err(|e| e.to_string())?;
            }
            return Err(msg);
        }
        crate::warm::head_start(&c.app.cat); // the key works: have the home rows on their way before the page asks
    }
    c.app.lib.invalidate();
    Ok(json!({"ok": true}))
}

pub fn endpoints(c: &Ctx) -> Option<Resp> {
    if c.get() {
        return match c.path {
            "/api/fanart/config" => Some(Resp::json(&fanart_status(&read_json(&c.app.config)), 200)),
            "/api/subs/config" => Some(Resp::json(&subs_config(&read_json(&c.app.config)), 200)),
            "/api/folders" => Some(Resp::json(&folder_list(c), 200)),
            "/api/media-info" => {
                let (ffmpeg, ffprobe, hw) = media_tools();
                let path = if c.settings_ok() { ffmpeg.as_ref().map(|p| p.to_string_lossy().into_owned()) } else { None };
                Some(Resp::json(&json!({"ffmpeg": ffmpeg.is_some(), "ffprobe": ffprobe, "hw": hw, "path": path, "install": "brew install ffmpeg"}), 200))
            }
            _ => None,
        };
    }
    if c.post() && matches!(c.path, "/api/config" | "/api/tidy/config" | "/api/reveal" | "/api/folders" | "/api/fanart/config" | "/api/subs/config") {
        // the same order of refusals as the Python server's do_POST
        if !c.can_manage {
            return Some(Resp::error(403, NOT_HERE));
        }
        if c.path != "/api/reveal" && !c.settings_ok() {
            return Some(Resp::error(403, OWNER_ONLY));
        }
        if c.path == "/api/reveal" && !(c.local() && c.settings_ok()) {
            return Some(Resp::error(403, "That only works on the computer running Nimbus"));
        }
        let body = match c.body(200_000) {
            Ok(b) => b,
            Err(e) => return Some(Resp::error(400, &e)),
        };
        return Some(match c.path {
            "/api/config" => crate::routes::ok_json(save_tmdb_key(c, &body)),
            "/api/folders" => {
                c.app.lib.invalidate();
                crate::routes::ok_json(folder_action(c, &body))
            }
            "/api/fanart/config" => crate::routes::ok_json(save_fanart_config(c, &body)),
            "/api/subs/config" => crate::routes::ok_json(save_subs_config(c, &body)),
            "/api/tidy/config" => {
                let mut cfg = cfg_obj(&c.app.config);
                apply_tidy_config(&mut cfg, &body);
                let cfg = Value::Object(cfg);
                match write_json(&c.app.config, &cfg) {
                    Ok(()) => {
                        c.app.lib.invalidate();
                        Resp::json(&json!({"ok": true, "settings": tidy_settings(&cfg)}), 200)
                    }
                    Err(e) => Resp::error(400, &e.to_string()),
                }
            }
            _ => {
                let p = ["path", "id", "videoPath"].iter().filter_map(|k| body.get(*k).and_then(|v| v.as_str())).find(|s| !s.is_empty()).unwrap_or("");
                Resp::json(&reveal(c, p), 200)
            }
        });
    }
    None
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn subs_and_fanart_status() {
        let c = json!({});
        assert_eq!(subs_config(&c), json!({"os": false, "osUser": false, "subdl": false, "langs": ["en"], "auto": false, "single": true}));
        let c = json!({"os_api_key": "k", "sub_langs": " EN, ro ,,", "sub_auto": true, "sub_single": false, "os_username": ""});
        assert_eq!(subs_config(&c), json!({"os": true, "osUser": false, "subdl": false, "langs": ["en", "ro"], "auto": true, "single": false}));
        assert_eq!(subs_config(&json!({"sub_langs": " , "}))["langs"], json!(["en"]));
        assert_eq!(fanart_status(&json!({})), json!({"fanart": false, "apiKey": false, "clientKey": false}));
        assert_eq!(fanart_status(&json!({"fanart_client_key": " \"abc\" "})), json!({"fanart": true, "apiKey": false, "clientKey": true}));
    }

    #[test]
    fn slugs_and_paths() {
        assert_eq!(slug("My Films!! 2024"), "my-films-2024");
        assert_eq!(slug("   "), "folder");
        assert_eq!(slug("ÉTÉ"), "t");
        assert_eq!(slug("a very long folder name indeed"), "a-very-long-folder-n");
        assert_eq!(py_path("/a//b/./c/"), PathBuf::from("/a/b/c"));
    }

    #[test]
    fn tidy() {
        assert_eq!(tidy_settings(&json!({})), json!({"auto_rename": true, "threshold": 0.9, "level": "high"}));
        let mut cfg = Map::new();
        apply_tidy_config(&mut cfg, &json!({"auto_rename": 0, "match_threshold": "low"}));
        assert_eq!(tidy_settings(&Value::Object(cfg.clone())), json!({"auto_rename": false, "threshold": 0.74, "level": "low"}));
        apply_tidy_config(&mut cfg, &json!({"match_threshold": "silly"}));
        assert_eq!(cfg.get("match_threshold"), Some(&json!("low")));
        assert_eq!(tidy_settings(&json!({"match_threshold": "weird"}))["threshold"], json!(0.9));
    }
}


/// Why a folder can't be a library folder (server.py folder_refusal). A library folder's videos, pictures and
/// subtitles can be watched by everyone allowed on this server, so whole drives, home folders, system folders,
/// private settings folders and Nimbus's own data are refused.
pub(crate) fn folder_refusal(real: &std::path::Path, data: &std::path::Path, config: &std::path::Path) -> Option<String> {
    use std::path::{Path, PathBuf};
    let canon = |p: &Path| p.canonicalize().unwrap_or_else(|_| p.to_path_buf());
    let real = canon(real);
    let home = std::env::var("HOME").or_else(|_| std::env::var("USERPROFILE")).ok().map(|h| canon(Path::new(&h)));
    let mut bad: Vec<PathBuf> = ["/", "/etc", "/bin", "/sbin", "/usr", "/var", "/private", "/System", "/Library", "/dev", "/proc",
        "/sys", "/root", "/boot", "/Applications", "C:\\", "C:\\Windows", "C:\\Program Files", "C:\\Users"]
        .iter().map(PathBuf::from).collect();
    if let Some(h) = &home {
        bad.push(h.clone());
        if let Some(p) = h.parent() {
            bad.push(p.to_path_buf());
        }
    }
    if bad.iter().any(|b| *b == real) || real.components().count() <= 1 {
        return Some("Pick a folder with your films or shows in it, not a whole drive, home or system folder".into());
    }
    if let Some(h) = &home {
        for sub in [".ssh", ".gnupg", ".aws", ".config", ".kube", ".docker", "Library", "AppData", ".local", ".password-store"] {
            if real.starts_with(h.join(sub)) {
                return Some("That folder holds private settings, not films or shows".into());
            }
        }
    }
    for own in [canon(data), config.parent().map(canon).unwrap_or_default()] {
        if own.as_os_str().is_empty() {
            continue;
        }
        if real.starts_with(&own) || own.starts_with(&real) {
            return Some("That folder holds Nimbus's own data".into());
        }
    }
    None
}
