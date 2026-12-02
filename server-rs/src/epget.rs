//! "Get" on a show's episode list (episodes-ux, Rust core only): before a missing episode or season is sent to the
//! torrent app, the client checks there is room for it, and afterwards shows "Downloading 42%" on the row.
//!
//! GET /api/epget/space            -> {freeBytes, where}     free space on the drive new episodes land on
//! GET /api/epget/progress         -> {configured, torrents:[{name, progress, state, size}]}
//!
//! Searching and sending reuse /api/prowlarr/episode, /api/prowlarr/complete and /api/prowlarr/grab, so the same
//! permission (can_grab_here) and VPN guard apply. Both endpoints here need that permission too.

use crate::http::Resp;
use serde_json::{json, Value};
use std::path::{Path, PathBuf};

/// Where new episodes end up: the main TV-shows folder, else the main library folder, else Nimbus's data folder.
fn landing(app: &crate::App) -> (PathBuf, String) {
    let roots = app.lib.roots();
    let pick = roots
        .iter()
        .filter(|r| !r.remote)
        .find(|r| r.kind == "shows")
        .or_else(|| roots.iter().filter(|r| !r.remote).find(|r| r.main))
        .or_else(|| roots.iter().find(|r| !r.remote));
    match pick {
        Some(r) => (r.real.clone(), if r.name.is_empty() { "your library folder".into() } else { r.name.clone() }),
        None => (app.data.clone(), "this computer".into()),
    }
}

/// Bytes free on the volume holding `p`, or None when the system won't say.
pub fn free_bytes(p: &Path) -> Option<i64> {
    #[cfg(unix)]
    {
        let out = std::process::Command::new("df").arg("-Pk").arg(p).output().ok()?;
        if !out.status.success() {
            return None;
        }
        let text = String::from_utf8_lossy(&out.stdout);
        let kb: i64 = text.lines().nth(1)?.split_whitespace().nth(3)?.parse().ok()?;
        Some(kb * 1024)
    }
    #[cfg(windows)]
    {
        // `fsutil volume diskfree C:\` needs no admin rights and prints the free byte count first
        let drive: String = p.to_string_lossy().chars().take(2).collect();
        let vol = format!("{}\\", drive);
        let out = std::process::Command::new("fsutil").args(["volume", "diskfree", vol.as_str()]).output().ok()?;
        let text = String::from_utf8_lossy(&out.stdout);
        let line = text.lines().find(|l| l.to_lowercase().contains("avail"))?;
        let digits: String = line.split(':').nth(1)?.chars().take_while(|c| *c != '(').filter(|c| c.is_ascii_digit()).collect();
        digits.parse().ok()
    }
}

pub fn endpoints(c: &crate::routes::Ctx) -> Option<Resp> {
    if !c.path.starts_with("/api/epget/") {
        return None;
    }
    if !c.get() {
        return Some(Resp::error(405, "Use GET."));
    }
    if !crate::prowlarr::can_grab_here(c) {
        return Some(Resp::error(403, "You can't add downloads to this server."));
    }
    match c.path {
        "/api/epget/space" => {
            let (dir, name) = landing(c.app);
            let free = free_bytes(&dir);
            Some(Resp::json(&json!({"freeBytes": free, "where": name}), 200))
        }
        "/api/epget/progress" => {
            match crate::vpnguard::qbt_torrents(c.app) {
                Some(list) => Some(Resp::json(&json!({"configured": true, "torrents": list}), 200)),
                None => Some(Resp::json(&json!({"configured": false, "torrents": Value::Array(vec![])}), 200)),
            }
        }
        _ => Some(Resp::error(404, "Unknown endpoint")),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    #[cfg(unix)]
    fn free_space_of_tmp() {
        let f = free_bytes(Path::new("/tmp"));
        assert!(f.map(|b| b > 0).unwrap_or(false));
        assert_eq!(free_bytes(Path::new("/definitely/not/here/xyz")), None);
    }
}
