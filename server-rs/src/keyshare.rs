//! This server's API keys for the OWNER's own devices only (e.g. the owner's phone when it runs as its own server).
//! No setting: devices talking to a server never need its keys, admins and members never get them.
//!
//!   GET  /api/keys         -> {"keys"}   owner's signed-in devices that may change server settings; 403 for anyone else
//!   POST /api/keys/share   -> owner: harmless no-op (the old setting is gone); anyone else 403
use crate::http::Resp;
use crate::routes::Ctx;
use serde_json::{json, Map, Value};

const KEYS: [&str; 4] = ["tmdb_api_key", "fanart_api_key", "os_api_key", "subdl_api_key"]; // never os_username / os_password
const DENIED: &str = "Only the owner's own devices can copy this server's API keys.";

fn role_of(role: &str) -> &str {
    if role == "coowner" {
        "admin"
    } else {
        role
    }
}

pub fn allowed(role: &str, can_settings: bool) -> bool {
    can_settings && role_of(role) == "owner"
}

/// (status, json) for GET /api/keys
pub fn answer(role: &str, can_settings: bool, cfg: &Value) -> (u16, Value) {
    if !allowed(role, can_settings) {
        return (403, json!({"error": DENIED}));
    }
    let mut keys = Map::new();
    for k in KEYS {
        if let Some(v) = cfg.get(k).and_then(|v| v.as_str()) {
            if !v.trim().is_empty() {
                keys.insert(k.to_string(), json!(v.trim()));
            }
        }
    }
    (200, json!({"keys": Value::Object(keys)}))
}

pub fn endpoints(c: &Ctx) -> Option<Resp> {
    if c.get() && c.path == "/api/keys" {
        let on = c.a.active && c.a.user.is_some();
        let r = if on { c.a.user.as_ref().map(|u| u.role.clone()).unwrap_or_default() } else { String::new() };
        let (st, j) = answer(&r, on && c.settings_ok(), &crate::util::read_json(&c.app.config));
        return Some(Resp::json(&j, st));
    }
    if c.post() && c.path == "/api/keys/share" {
        // the old "who gets the keys" setting: gone. The owner gets a harmless no-op, everyone else a refusal.
        let owner = c.a.active && c.settings_ok() && c.a.user.as_ref().map(|u| role_of(&u.role) == "owner").unwrap_or(false);
        if !owner {
            return Some(Resp::error(403, DENIED));
        }
        return Some(Resp::json(&json!({"ok": true, "note": "API keys only ever go to the owner's own devices; there is nothing to choose."}), 200));
    }
    None
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_the_owner_gets_the_keys() {
        let cfg = json!({"tmdb_api_key": " k1 ", "fanart_api_key": "", "os_api_key": "o", "os_password": "secret", "shareKeys": "admins"});
        assert!(allowed("owner", true));
        assert!(!allowed("admin", true) && !allowed("coowner", true) && !allowed("member", true));
        assert!(!allowed("owner", false)); // a device limited away from server settings
        let (st, j) = answer("owner", true, &cfg);
        assert_eq!(st, 200);
        assert_eq!(j["keys"], json!({"tmdb_api_key": "k1", "os_api_key": "o"})); // trimmed, no blanks, never the password
        let (st, j) = answer("admin", true, &cfg);
        assert_eq!(st, 403);
        assert!(j.get("keys").is_none());
    }
}
