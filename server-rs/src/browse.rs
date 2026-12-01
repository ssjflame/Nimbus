//! GET /api/browse: the folder picker for Settings -> Library folders (port of server.py browse_dirs).
//! Never fails: problems come back as {"error"/"denied"/"hint"} with the shortcuts still filled in.
use crate::http::Resp;
use crate::routes::Ctx;
use serde_json::{json, Value};
use std::path::{Component, Path, PathBuf};

const MAX_DIRS: usize = 300;
const PRIVACY_HINT: &str = "macOS needs to allow Terminal to access this folder - click Allow on the prompt, or open System Settings → Privacy & Security → Files and Folders (or Full Disk Access) and turn on Terminal.";

fn s(p: &Path) -> String {
    p.to_string_lossy().into_owned()
}

/// os.path.normpath for absolute paths: drop ".", resolve "..", collapse slashes (no file-system access)
fn normpath(p: &Path) -> PathBuf {
    let mut out = PathBuf::from("/");
    for c in p.components() {
        match c {
            Component::ParentDir => {
                out.pop();
            }
            Component::Normal(x) => out.push(x),
            _ => {}
        }
    }
    out
}

fn is_video_entry(p: &Path, is_file: bool) -> bool {
    is_file && crate::library::is_video_ext(p) && !p.file_name().map(|n| n.to_string_lossy().starts_with('.')).unwrap_or(true)
}

fn shortcuts(home: &Path) -> Vec<Value> {
    let mut out = vec![json!({"name": "Home", "path": s(home), "icon": "home"})];
    for (nm, icon) in [("Movies", "film"), ("Downloads", "down"), ("Desktop", "desk"), ("Documents", "doc")] {
        if home.join(nm).is_dir() {
            out.push(json!({"name": nm, "path": s(&home.join(nm)), "icon": icon}));
        }
    }
    if home.join("NimbusDrive").is_dir() {
        out.push(json!({"name": "Google Drive (rclone)", "path": s(&home.join("NimbusDrive")), "icon": "cloud"}));
    }
    let vol = Path::new("/Volumes");
    if vol.is_dir() {
        out.push(json!({"name": "Drives", "path": "/Volumes", "icon": "drive"}));
        if let Ok(rd) = std::fs::read_dir(vol) {
            let mut v: Vec<PathBuf> = rd.flatten().map(|e| e.path()).collect();
            v.sort();
            for p in v {
                let n = p.file_name().map(|x| x.to_string_lossy().into_owned()).unwrap_or_default();
                if !["Macintosh HD", "Recovery", "Preboot", "VM", "Data"].contains(&n.as_str()) && !n.starts_with('.') && p.is_dir() {
                    out.push(json!({"name": n, "path": s(&p), "icon": "drive"}));
                }
            }
        }
    }
    out
}

pub fn browse(want: &str) -> Value {
    let home = PathBuf::from(std::env::var("HOME").unwrap_or_else(|_| "/".into()));
    let want = want.trim();
    let mut cur = if want.is_empty() {
        home.clone()
    } else if let Some(rest) = want.strip_prefix("~/") {
        home.join(rest)
    } else if want == "~" {
        home.clone()
    } else {
        PathBuf::from(want)
    };
    if !cur.is_absolute() {
        cur = home.join(cur);
    }
    let cur = normpath(&cur);
    let mut chain: Vec<PathBuf> = cur.ancestors().map(|p| p.to_path_buf()).collect();
    chain.reverse();
    let crumbs: Vec<Value> = chain
        .iter()
        .map(|x| json!({"name": x.file_name().map(|n| n.to_string_lossy().into_owned()).unwrap_or_else(|| "/".into()), "path": s(x)}))
        .collect();
    let mut out = json!({"path": s(&cur), "parent": cur.parent().map(s), "shortcuts": shortcuts(&home), "crumbs": crumbs,
                         "dirs": [], "videos": 0, "error": "", "denied": false, "hint": "", "more": false});
    if !cur.is_dir() {
        out["error"] = json!("That folder doesn't exist (or the drive isn't connected).");
        return out;
    }
    let rd = match std::fs::read_dir(&cur) {
        Ok(rd) => rd,
        Err(e) if e.kind() == std::io::ErrorKind::PermissionDenied => {
            out["denied"] = json!(true);
            out["hint"] = json!(PRIVACY_HINT);
            out["error"] = json!(PRIVACY_HINT);
            return out;
        }
        Err(e) => {
            out["error"] = json!(format!("Couldn't open that folder ({})", e));
            return out;
        }
    };
    let mut items: Vec<std::fs::DirEntry> = rd.flatten().collect();
    items.sort_by_key(|e| e.file_name().to_string_lossy().to_lowercase());
    let mut dirs: Vec<PathBuf> = vec![];
    let mut vids = 0;
    for e in items {
        let n = e.file_name().to_string_lossy().into_owned();
        if n.starts_with('.') || n.ends_with(".app") || n.ends_with(".photoslibrary") || n.ends_with(".musiclibrary") {
            continue;
        }
        let p = e.path();
        if p.is_dir() {
            dirs.push(p);
        } else if is_video_entry(&p, p.is_file()) {
            vids += 1;
        }
    }
    out["videos"] = json!(vids);
    out["more"] = json!(dirs.len() > MAX_DIRS);
    let mut list: Vec<Value> = vec![];
    for (i, p) in dirs.iter().take(MAX_DIRS).enumerate() {
        let mut d = json!({"name": p.file_name().map(|n| n.to_string_lossy().into_owned()).unwrap_or_default(), "path": s(p),
                           "dirs": 0, "videos": 0, "locked": false, "denied": false});
        if i < 150 {
            // counting inside every subfolder is slow on network drives, so only the first 150
            match std::fs::read_dir(p) {
                Ok(it) => {
                    let (mut nd, mut nv) = (0, 0);
                    for (n, c) in it.flatten().enumerate() {
                        if n > 400 {
                            break;
                        }
                        if c.file_name().to_string_lossy().starts_with('.') {
                            continue;
                        }
                        let cp = c.path();
                        if cp.is_dir() {
                            nd += 1;
                        } else if is_video_entry(&cp, cp.is_file()) {
                            nv += 1;
                        }
                    }
                    d["dirs"] = json!(nd);
                    d["videos"] = json!(nv);
                }
                Err(e) if e.kind() == std::io::ErrorKind::PermissionDenied => {
                    d["locked"] = json!(true);
                    d["denied"] = json!(true);
                    d["hint"] = json!(PRIVACY_HINT);
                }
                Err(_) => {}
            }
        }
        list.push(d);
    }
    out["dirs"] = json!(list);
    out
}

pub fn endpoints(c: &Ctx) -> Option<Resp> {
    if c.method != "GET" || c.path != "/api/browse" {
        return None;
    }
    // folder picker for server settings: this computer before accounts exist, then owner / co-owner only
    if !c.settings_ok() {
        return Some(Resp::error(403, &format!("Only on the computer running {}", crate::BRAND)));
    }
    Some(Resp::json(&browse(&c.q("path")), 200))
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn normalises() {
        assert_eq!(normpath(Path::new("/a/./b/../c//d")), PathBuf::from("/a/c/d"));
        assert_eq!(normpath(Path::new("/../..")), PathBuf::from("/"));
        let v = browse("/definitely/not/here");
        assert_eq!(v["path"], json!("/definitely/not/here"));
        assert_eq!(v["crumbs"].as_array().map(|a| a.len()), Some(4));
        assert!(!v["error"].as_str().unwrap_or("").is_empty());
    }
}
