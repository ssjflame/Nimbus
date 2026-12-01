//! The permission rules for every Python-server route that has no Rust port yet.
//!
//! Until an area is ported its endpoints answer "404 not in the Rust server yet", but WHO may reach them is decided
//! here exactly as the Python server decides it (server/API_NOTES.md, "Role matrix"): a member must get a 403 on an
//! owner-only route even when the route itself is still missing. This module is the LAST line in routes::dispatch,
//! so a module that ports an endpoint simply answers first; remove its row here when you do (not required).
//! compat/roles_matrix.py checks every row against the running binary.
use crate::http::Resp;
use crate::routes::Ctx;
use serde_json::json;

#[derive(Clone, Copy, PartialEq, Debug)]
pub enum Level {
    /// anyone who passed the sign-in gate
    User,
    /// canAddToServer (before accounts: this computer)
    Add,
    /// canAddToServer + canDeleteFromServer
    Delete,
    /// owner / co-owner (before accounts: this computer)
    Admin,
    /// the "convert" permission: owner, admins and members given it (before accounts: this computer)
    Convert,
    /// this computer itself, as owner / co-owner
    Local,
    /// the linked files of another device: any signed-in account (and nobody else once accounts exist)
    SignedIn,
}

const GET_USER: &[&str] = &[
    "/api/art/candidates", "/api/epthumb", "/api/library/filter", "/api/link/hidden", "/api/link/info", "/api/link/play",
    "/api/link/targets", "/api/markers", "/api/markers/prefetch", "/api/markers/status", "/api/mediainfo", "/api/play",
    "/api/recs", "/api/recs/profile", "/api/shows/missing", "/api/tidy/status",
];
const GET_ADD: &[&str] = &[
    "/api/prowlarr/complete", "/api/prowlarr/episode", "/api/prowlarr/indexers", "/api/prowlarr/search",
    "/api/tidy/search", "/api/vpn/qbt", "/api/vpn/status",
];
const GET_ADMIN: &[&str] = &["/api/backup", "/api/backups", "/api/link/sharing", "/api/link/status", "/api/remote/status"];
const GET_LOCAL: &[&str] = &[];
const POST_USER: &[&str] = &[
    "/api/link/hide", "/api/link/send", "/api/link/unhide", "/api/recs/feedback", "/api/recs/rate", "/api/recs/settings",
];
const POST_ADD: &[&str] = &[
    "/api/art/pin", "/api/autothumb", "/api/episodes", "/api/episodes/tmdb", "/api/markers", "/api/prowlarr/grab",
    "/api/tidy", "/api/tidy/apply", "/api/tidy/undo",
    "/api/titles", "/api/titles/update", "/api/tmdb", "/api/upload", "/api/vpn/ensure",
];
const POST_ADMIN: &[&str] = &[
    "/api/backup/import", "/api/fanart/config", "/api/folders", "/api/link/approve", "/api/link/code", "/api/link/connect",
    "/api/link/grant", "/api/link/join", "/api/link/remove", "/api/link/settings", "/api/link/sharing",
    "/api/prowlarr/config", "/api/prowlarr/indexers",
];
const POST_LOCAL: &[&str] = &[
    "/api/remote/automap", "/api/remote/cert", "/api/remote/publicip", "/api/remote/settings",
    "/api/remote/test", "/api/vpn/connect", "/api/vpn/qbt/bind", "/api/vpn/settings",
];

/// Which rule a not-yet-ported route follows. None = not a known Python route (main.rs answers as before).
pub fn level_for(method: &str, path: &str) -> Option<Level> {
    if path.starts_with("/linked/") {
        return Some(Level::SignedIn);
    }
    let has = |list: &[&str]| list.contains(&path);
    match method {
        "GET" => {
            if has(GET_USER) {
                Some(Level::User)
            } else if has(GET_ADD) {
                Some(Level::Add)
            } else if path.starts_with("/api/encode/") {
                Some(Level::Convert)
            } else if has(GET_ADMIN) {
                Some(Level::Admin)
            } else if has(GET_LOCAL) {
                Some(Level::Local)
            } else {
                None
            }
        }
        "POST" => {
            if has(POST_USER) {
                Some(Level::User)
            } else if has(POST_ADD) {
                Some(Level::Add)
            } else if path == "/api/library/delete" {
                Some(Level::Delete)
            } else if path == "/api/encode/defaults" {
                // saving the default tracks is a server setting
                Some(Level::Admin)
            } else if path.starts_with("/api/encode/") {
                Some(Level::Convert)
            } else if has(POST_ADMIN) {
                Some(Level::Admin)
            } else if has(POST_LOCAL) {
                Some(Level::Local)
            } else {
                None
            }
        }
        _ => None,
    }
}

/// The Python server's refusal for someone below `level`, or None when this caller may use the route.
pub fn refusal(level: Level, can_manage: bool, can_delete: bool, settings_ok: bool, local: bool, signed_in: bool) -> Option<(u16, &'static str)> {
    refusal_c(level, can_manage, can_delete, settings_ok, settings_ok, local, signed_in)
}

/// As `refusal`, with the "convert" permission given separately.
pub fn refusal_c(level: Level, can_manage: bool, can_delete: bool, settings_ok: bool, can_convert: bool, local: bool, signed_in: bool) -> Option<(u16, &'static str)> {
    match level {
        Level::Convert => {
            if can_convert {
                None
            } else {
                Some((403, "Only the host can manage encoding"))
            }
        }
        Level::User => None,
        Level::SignedIn => {
            if signed_in {
                None
            } else {
                Some((401, "Sign in to use this Nimbus server."))
            }
        }
        Level::Add => {
            if can_manage {
                None
            } else {
                Some((403, "Adding and editing titles only works on the computer running Nimbus"))
            }
        }
        Level::Delete => {
            if !can_manage {
                Some((403, "Adding and editing titles only works on the computer running Nimbus"))
            } else if !can_delete {
                Some((403, "Your account isn't allowed to delete from the server."))
            } else {
                None
            }
        }
        Level::Admin => {
            if settings_ok {
                None
            } else {
                Some((403, "Only the server's owner can change that setting."))
            }
        }
        Level::Local => {
            if local && settings_ok {
                None
            } else {
                Some((403, "That only works on the computer running Nimbus"))
            }
        }
    }
}

pub fn endpoints(c: &Ctx) -> Option<Resp> {
    let level = level_for(c.method, c.path)?;
    let can_delete = if c.a.active { c.a.can("delete") } else { c.can_manage };
    let signed_in = !c.a.active || c.a.user.is_some();
    let can_convert = if c.a.active { c.a.can("convert") } else { c.settings_ok() };
    if let Some((code, msg)) = refusal_c(level, c.can_manage, can_delete, c.settings_ok(), can_convert, c.local(), signed_in) {
        return Some(Resp::error(code, msg));
    }
    Some(Resp::json(&json!({"error": "Unknown endpoint - not ported to the Rust server yet (see server-rs/COMPAT.md)", "unported": true}), 404))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn levels() {
        assert_eq!(level_for("GET", "/api/recs"), Some(Level::User));
        assert_eq!(level_for("GET", "/api/prowlarr/search"), Some(Level::Add));
        assert_eq!(level_for("GET", "/api/encode/queue"), Some(Level::Convert));
        assert_eq!(level_for("POST", "/api/encode/control"), Some(Level::Convert));
        assert_eq!(level_for("POST", "/api/encode/defaults"), Some(Level::Admin));
        assert_eq!(level_for("GET", "/api/selfcheck"), None);
        assert_eq!(level_for("POST", "/api/library/delete"), Some(Level::Delete));
        assert_eq!(level_for("POST", "/api/remote/settings"), Some(Level::Local));
        assert_eq!(level_for("GET", "/linked/abc/media/x.mkv"), Some(Level::SignedIn));
        assert_eq!(level_for("GET", "/api/library"), None);
        assert_eq!(level_for("POST", "/api/state"), None);
        assert_eq!(level_for("DELETE", "/api/recs"), None);
    }

    #[test]
    fn refusals() {
        // a member: may use, may not add, delete, change settings
        assert_eq!(refusal(Level::User, false, false, false, false, true), None);
        assert_eq!(refusal(Level::Add, false, false, false, false, true).map(|r| r.0), Some(403));
        assert_eq!(refusal(Level::Delete, false, false, false, false, true).map(|r| r.0), Some(403));
        assert_eq!(refusal(Level::Admin, false, false, false, false, true).map(|r| r.0), Some(403));
        // an admin: adds, but no delete and no settings
        assert_eq!(refusal(Level::Add, true, false, false, false, true), None);
        assert_eq!(refusal(Level::Delete, true, false, false, false, true).map(|r| r.0), Some(403));
        assert_eq!(refusal(Level::Admin, true, false, false, false, true).map(|r| r.0), Some(403));
        // an admin given delete rights
        assert_eq!(refusal(Level::Delete, true, true, false, false, true), None);
        // the owner on another device: everything but this-computer-only
        assert_eq!(refusal(Level::Admin, true, true, true, false, true), None);
        assert_eq!(refusal(Level::Local, true, true, true, false, true).map(|r| r.0), Some(403));
        assert_eq!(refusal(Level::Local, true, true, true, true, true), None);
        // nobody signed in, accounts on: linked files need a sign-in
        assert_eq!(refusal(Level::SignedIn, false, false, false, false, false).map(|r| r.0), Some(401));
    }
}
