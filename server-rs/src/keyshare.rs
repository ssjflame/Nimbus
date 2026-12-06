//! Copy keys to the owner’s devices, or artwork keys to individually approved accounts.
//!
//! Account grants are managed by PATCH /api/users/<id>. The old POST /api/keys/share remains a no-op.
use crate::http::Resp;
use crate::routes::Ctx;
use serde_json::{json, Map, Value};

const KEYS: [&str; 4] = ["tmdb_api_key", "fanart_api_key", "os_api_key", "subdl_api_key"]; // never os_username / os_password
const ARTWORK_KEYS: [&str; 2] = ["tmdb_api_key", "fanart_api_key"];
const DENIED: &str = "The owner has not shared API keys with this device.";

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
pub fn answer(role: &str, can_settings: bool, share_artwork: bool, cfg: &Value) -> (u16, Value) {
    let owner = allowed(role, can_settings);
    if !owner && !(share_artwork && can_settings && matches!(role_of(role), "admin" | "member")) {
        return (403, json!({"error": DENIED}));
    }
    let mut keys = Map::new();
    for &k in if owner { KEYS.as_slice() } else { ARTWORK_KEYS.as_slice() } {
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
        let shared = c.a.user.as_ref().and_then(|u| u.extra.get("shareArtworkKeys")).and_then(Value::as_bool).unwrap_or(false);
        let can_copy = on && crate::limits::device_allows(c.a, "settings");
        let (st, j) = answer(&r, can_copy, shared, &crate::util::read_json(&c.app.config));
        return Some(Resp::json(&j, st));
    }
    if c.post() && c.path == "/api/keys/share" {
        let owner = c.a.active && c.settings_ok() && c.a.user.as_ref().map(|u| role_of(&u.role) == "owner").unwrap_or(false);
        if !owner {
            return Some(Resp::error(403, DENIED));
        }
        return Some(Resp::json(&json!({"ok": true, "note": "Use People settings to share artwork keys with an account."}), 200));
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
        let (st, j) = answer("owner", true, false, &cfg);
        assert_eq!(st, 200);
        assert_eq!(j["keys"], json!({"tmdb_api_key": "k1", "os_api_key": "o"})); // trimmed, no blanks, never the password
        let (st, j) = answer("admin", true, false, &cfg);
        assert_eq!(st, 403);
        assert!(j.get("keys").is_none());
        assert_eq!(answer("member", true, true, &cfg).1["keys"], json!({"tmdb_api_key": "k1"}));
        assert_eq!(answer("member", false, true, &cfg).0, 403);
        assert_eq!(answer("", true, true, &cfg).0, 403);
    }
}
