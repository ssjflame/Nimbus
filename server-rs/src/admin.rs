//! Server settings that live in config.json: the TMDB key, matching (tidy) settings, which subtitle / fanart keys are
//! saved, the library-folder list, ffmpeg details and "Show in Finder". Ported from server/server.py with the same
//! answers and the same who-may-call rules (owner / co-owner for settings once accounts exist).
use crate::http::Resp;
use crate::routes::Ctx;
use crate::tmdb::{clean_key, TmdbError};
use crate::util::{read_json, truthy, write_json};
use serde_json::{json, Map, Value};
use std::path::{Path, PathBuf};
use std::sync::OnceLock;

const NOT_HERE: &str = "Adding and editing titles only works on the computer running Nimbus";
const OWNER_ONLY: &str = "Only the server's owner can change that setting.";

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
fn folder_list(c: &Ctx) -> Value {
    let mut out = vec![];
    for r in c.app.lib.roots() {
        let status = if r.path.exists() { "ok" } else { "missing" };
        if c.can_manage {
            out.push(json!({"id": r.id, "name": r.name, "path": r.path.to_string_lossy(), "kind": r.kind, "rename": r.rename,
                            "main": r.main, "remote": r.remote, "status": status, "count": 0, "error": ""}));
        } else {
            out.push(json!({"id": r.id, "name": r.name, "status": status, "main": r.main, "remote": r.remote}));
        }
    }
    json!({ "folders": out })
}

/// "Show in Finder": open the file manager at a library file or folder. `p` = internal path, title id or episode id.
fn reveal(c: &Ctx, p: &str) -> Value {
    let p = p.split("/~show/").next().unwrap_or("").trim();
    if p.is_empty() {
        return json!({"error": "Nothing to show"});
    }
    let f = match c.app.lib.resolve(p) {
        Some(f) => f,
        None => return json!({"error": "That's outside your library folders"}),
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
    if c.post() && matches!(c.path, "/api/config" | "/api/tidy/config" | "/api/reveal") {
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
