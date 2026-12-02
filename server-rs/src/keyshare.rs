//! Sharing this server's API keys with the owner's (and, if the owner says so, admins') devices: the Rust side of
//! server/keyshare.py (read that file's header for the rules; the two are the same line for line).
//!
//!   GET  /api/keys         -> {"share", "keys", "canChange"}   (403 for anyone else)
//!   POST /api/keys/share   {"share": "owner"|"admins"|"off"}   owner only
use crate::http::Resp;
use crate::routes::Ctx;
use serde_json::{json, Map, Value};

const SHARE: [&str; 3] = ["owner", "admins", "off"];
const KEYS: [&str; 4] = ["tmdb_api_key", "fanart_api_key", "os_api_key", "subdl_api_key"]; // never os_username / os_password
const DENIED: &str = "Only the owner, and admins the owner has chosen, can copy this server's API keys.";

pub fn share_of(cfg: &Value) -> &'static str {
    let v = cfg.get("shareKeys").and_then(|v| v.as_str()).unwrap_or("");
    SHARE.iter().copied().find(|s| *s == v).unwrap_or("owner")
}

fn role_of(role: &str) -> &str {
    if role == "coowner" {
        "admin"
    } else {
        role
    }
}

pub fn allowed(role: &str, can_settings: bool, cfg: &Value) -> bool {
    let (role, share) = (role_of(role), share_of(cfg));
    if !can_settings || share == "off" {
        return false;
    }
    role == "owner" || (role == "admin" && share == "admins")
}

/// (status, json) for GET /api/keys
pub fn answer(role: &str, can_settings: bool, cfg: &Value) -> (u16, Value) {
    if !allowed(role, can_settings, cfg) {
        let share = if role_of(role) == "owner" { json!(share_of(cfg)) } else { Value::Null };
        return (403, json!({"error": DENIED, "share": share}));
    }
    let mut keys = Map::new();
    for k in KEYS {
        if let Some(v) = cfg.get(k).and_then(|v| v.as_str()) {
            if !v.trim().is_empty() {
                keys.insert(k.to_string(), json!(v.trim()));
            }
        }
    }
    (200, json!({"share": share_of(cfg), "keys": Value::Object(keys), "canChange": role_of(role) == "owner"}))
}

/// The signed-in person's role when accounts are set up and this device may change server settings, else "".
fn role(c: &Ctx) -> String {
    match (&c.a.user, c.a.active) {
        (Some(u), true) if c.settings_ok() => u.role.clone(),
        _ => String::new(),
    }
}

pub fn endpoints(c: &Ctx) -> Option<Resp> {
    if c.get() && c.path == "/api/keys" {
        let on = c.a.active && c.a.user.is_some();
        let r = if on { c.a.user.as_ref().map(|u| u.role.clone()).unwrap_or_default() } else { String::new() };
        let (st, j) = answer(&r, on && c.settings_ok(), &crate::util::read_json(&c.app.config));
        return Some(Resp::json(&j, st));
    }
    if c.post() && c.path == "/api/keys/share" {
        if c.req.body.len() > 4096 {
            return Some(Resp::error(400, "Request too large."));
        }
        if role_of(&role(c)) != "owner" {
            return Some(Resp::error(403, "Only the owner decides who can copy this server's API keys."));
        }
        let body = c.body(4096).unwrap_or(Value::Null);
        let v = body.get("share").and_then(|v| v.as_str()).unwrap_or("");
        let v = match SHARE.iter().copied().find(|s| *s == v) {
            Some(v) => v,
            None => return Some(Resp::error(400, "Choose owner, admins or off.")),
        };
        let mut cfg = crate::util::read_json(&c.app.config);
        if !cfg.is_object() {
            cfg = json!({});
        }
        if let Some(o) = cfg.as_object_mut() {
            o.insert("shareKeys".into(), json!(v));
        }
        if crate::util::write_json(&c.app.config, &cfg).is_err() {
            return Some(Resp::error(500, "Couldn't save that setting."));
        }
        return Some(Resp::json(&json!({"ok": true, "share": v}), 200));
    }
    None
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn who_gets_the_keys() {
        let cfg = json!({"tmdb_api_key": " k1 ", "fanart_api_key": "", "os_api_key": "o", "os_password": "secret"});
        assert!(allowed("owner", true, &cfg));
        assert!(!allowed("admin", true, &cfg)); // default: the owner's devices only
        assert!(!allowed("member", true, &cfg));
        assert!(!allowed("owner", false, &cfg)); // a device limited away from server settings
        let adm = json!({"shareKeys": "admins", "tmdb_api_key": "k"});
        assert!(allowed("admin", true, &adm) && allowed("coowner", true, &adm) && !allowed("member", true, &adm));
        let off = json!({"shareKeys": "off", "tmdb_api_key": "k"});
        assert!(!allowed("owner", true, &off));
        let (st, j) = answer("owner", true, &cfg);
        assert_eq!(st, 200);
        assert_eq!(j["keys"], json!({"tmdb_api_key": "k1", "os_api_key": "o"})); // trimmed, no blanks, never the password
        assert_eq!(j["canChange"], json!(true));
        let (st, j) = answer("member", true, &adm);
        assert_eq!(st, 403);
        assert!(j.get("keys").is_none() && j["share"].is_null());
        assert_eq!(share_of(&json!({"shareKeys": "everyone"})), "owner");
    }
}
