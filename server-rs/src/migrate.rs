//! One-time copy of an older install's `data/` + `config.json` into the new data folder (port of server.py
//! `_migrate_data`). Triggered by `NIMBUS_MIGRATE_FROM=<old Nimbus folder>`: the Mac app sets it on the first start
//! after an install that used to run from a Nimbus folder. Copies, never moves; never overwrites anything newer that
//! is already in the new folder; small state first (before the server reads it), caches afterwards in the background.
//! Writes `<data>/.migrated.json` ({from, at, log[, caches]}) like Python, so a finished copy is never repeated.
use serde_json::json;
use std::fs;
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex};
use std::time::{SystemTime, UNIX_EPOCH};

/// Small state worth copying first (same list and order as server.py `_STATE_NAMES`).
pub const STATE_NAMES: &[&str] = &[
    "profiles.json", "accounts.json", "state", "artchoice.json", "sub_offsets.json", "sub_scales.json", "markers",
    "rename_log.json", "review.json", "tidy_seen.json", "tidy_kept.json", "meta.json", "overlay", "backups", "folders.json",
];
/// Never copied: the old server's own run file.
pub const SKIP: &[&str] = &["run.json"];

fn mtime(p: &Path) -> Option<SystemTime> {
    fs::metadata(p).and_then(|m| m.modified()).ok()
}

fn name_of(p: &Path) -> String {
    p.file_name().map(|n| n.to_string_lossy().into_owned()).unwrap_or_default()
}

/// Copy one file keeping its modification time (like shutil.copy2), unless `dst` is already as new or newer.
fn copy_file(src: &Path, dst: &Path) -> std::io::Result<bool> {
    if let (Some(d), Some(s)) = (mtime(dst), mtime(src)) {
        if d >= s {
            return Ok(false);
        }
    }
    if let Some(parent) = dst.parent() {
        fs::create_dir_all(parent)?;
    }
    fs::copy(src, dst)?;
    if let Some(s) = mtime(src) {
        if let Ok(f) = fs::OpenOptions::new().write(true).open(dst) {
            let _ = f.set_modified(s);
        }
    }
    Ok(true)
}

fn walk(dir: &Path, out: &mut Vec<PathBuf>) {
    if let Ok(rd) = fs::read_dir(dir) {
        for e in rd.flatten() {
            let p = e.path();
            match e.file_type() {
                Ok(t) if t.is_dir() => walk(&p, out),
                Ok(t) if t.is_file() => out.push(p),
                _ => {}
            }
        }
    }
}

/// Port of `_copy_missing`: a file or a whole folder, logging one line per top-level item.
pub fn copy_missing(src: &Path, dst: &Path, log: &Mutex<Vec<String>>) {
    let line = if src.is_dir() {
        let mut files = Vec::new();
        walk(src, &mut files);
        let mut err = None;
        for f in files {
            if SKIP.contains(&name_of(&f).as_str()) {
                continue;
            }
            let rel = match f.strip_prefix(src) {
                Ok(r) => r,
                Err(_) => continue,
            };
            if let Err(e) = copy_file(&f, &dst.join(rel)) {
                err = Some(e);
                break;
            }
        }
        match err {
            None => format!("copied {}/", name_of(src)),
            Some(e) => format!("failed {}: {}", name_of(src), e),
        }
    } else if src.is_file() {
        match copy_file(src, dst) {
            Ok(true) => format!("copied {}", name_of(src)),
            Ok(false) => format!("kept newer {}", name_of(dst)),
            Err(e) => format!("failed {}: {}", name_of(src), e),
        }
    } else {
        return;
    };
    log.lock().unwrap().push(line);
}

fn now() -> f64 {
    SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_secs_f64()).unwrap_or(0.0)
}

fn write_marker(data: &Path, from: &Path, log: &Mutex<Vec<String>>, caches: bool) {
    let mut v = json!({"from": from.to_string_lossy(), "at": now(), "log": *log.lock().unwrap()});
    if caches {
        v["caches"] = json!(true);
    }
    let _ = fs::write(data.join(".migrated.json"), serde_json::to_string_pretty(&v).unwrap_or_default());
}

fn same_place(a: &Path, b: &Path) -> bool {
    match (fs::canonicalize(a), fs::canonicalize(b)) {
        (Ok(x), Ok(y)) => x == y,
        _ => a == b,
    }
}

/// Run the copy if `NIMBUS_MIGRATE_FROM` is set. Returns the background thread copying caches (tests join it).
pub fn run(data: &Path, config: &Path) -> Option<std::thread::JoinHandle<()>> {
    let src_root = std::env::var("NIMBUS_MIGRATE_FROM").ok().map(|s| s.trim().to_string()).filter(|s| !s.is_empty())?;
    let old = crate::expand_home(&src_root);
    migrate_from(&old, data, config)
}

pub fn migrate_from(old: &Path, data: &Path, config: &Path) -> Option<std::thread::JoinHandle<()>> {
    let old_data = old.join("data");
    let old_cfg = old.join("config.json");
    if same_place(&old_data, data) || data.join(".migrated.json").exists() {
        return None;
    }
    if !(old_data.is_dir() || old_cfg.is_file()) {
        return None;
    }
    let _ = fs::create_dir_all(data);
    let log = Arc::new(Mutex::new(Vec::new()));
    if old_cfg.is_file() && !same_place(&old_cfg, config) {
        copy_missing(&old_cfg, config, &log);
    }
    for n in STATE_NAMES {
        let p = old_data.join(n);
        if p.exists() {
            copy_missing(&p, &data.join(n), &log);
        }
    }
    write_marker(data, old, &log, false);
    println!("  Moved your Nimbus data to {} (copied from {})", data.display(), old.display());
    let rest: Vec<PathBuf> = fs::read_dir(&old_data)
        .map(|rd| rd.flatten().map(|e| e.path()).collect::<Vec<PathBuf>>())
        .unwrap_or_default()
        .into_iter()
        .filter(|p| p.is_dir() || p.is_file())
        .filter(|p| {
            let n = name_of(p);
            !STATE_NAMES.contains(&n.as_str()) && !SKIP.contains(&n.as_str())
        })
        .collect();
    if rest.is_empty() {
        return None;
    }
    // caches (artwork, TMDB, probes…) follow in the background so start-up stays fast
    let (data, old) = (data.to_path_buf(), old.to_path_buf());
    Some(std::thread::spawn(move || {
        for p in rest.iter() {
            let p: &Path = p.as_path();
            copy_missing(p, &data.join(name_of(p)), &log);
        }
        write_marker(&data, &old, &log, true);
    }))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn tmp(tag: &str) -> PathBuf {
        let p = std::env::temp_dir().join(format!("nimbus-migrate-{}-{}-{}", tag, std::process::id(), now()));
        fs::create_dir_all(&p).unwrap();
        p
    }

    #[test]
    fn copies_state_config_and_caches_once_without_overwriting_newer() {
        let old = tmp("old");
        let new = tmp("new");
        fs::create_dir_all(old.join("data/state")).unwrap();
        fs::create_dir_all(old.join("data/thumbs")).unwrap();
        fs::write(old.join("config.json"), r#"{"tmdb_key":"k"}"#).unwrap();
        fs::write(old.join("data/profiles.json"), "[1]").unwrap();
        fs::write(old.join("data/state/p1.json"), "{}").unwrap();
        fs::write(old.join("data/run.json"), "{}").unwrap();
        fs::write(old.join("data/thumbs/a.jpg"), "x").unwrap();
        // something newer already in the new folder stays
        std::thread::sleep(std::time::Duration::from_millis(20));
        fs::write(new.join("accounts.json"), "new").unwrap();
        fs::write(old.join("data/accounts.json"), "old").unwrap();
        let f = fs::OpenOptions::new().write(true).open(old.join("data/accounts.json")).unwrap();
        f.set_modified(SystemTime::UNIX_EPOCH + std::time::Duration::from_secs(1000)).unwrap();
        let cfg = new.join("config.json");
        let h = migrate_from(&old, &new, &cfg).expect("caches thread");
        h.join().unwrap();
        assert_eq!(fs::read_to_string(&cfg).unwrap(), r#"{"tmdb_key":"k"}"#);
        assert_eq!(fs::read_to_string(new.join("profiles.json")).unwrap(), "[1]");
        assert!(new.join("state/p1.json").is_file());
        assert!(new.join("thumbs/a.jpg").is_file());
        assert!(!new.join("run.json").exists());
        assert_eq!(fs::read_to_string(new.join("accounts.json")).unwrap(), "new");
        let m: serde_json::Value = serde_json::from_str(&fs::read_to_string(new.join(".migrated.json")).unwrap()).unwrap();
        assert_eq!(m["caches"], json!(true));
        assert!(m["log"].as_array().unwrap().iter().any(|l| l == "kept newer accounts.json"));
        // a second start does nothing
        fs::write(old.join("data/profiles.json"), "[2]").unwrap();
        assert!(migrate_from(&old, &new, &cfg).is_none());
        assert_eq!(fs::read_to_string(new.join("profiles.json")).unwrap(), "[1]");
        let _ = fs::remove_dir_all(&old);
        let _ = fs::remove_dir_all(&new);
    }

    #[test]
    fn nothing_when_old_folder_is_the_data_folder_or_empty() {
        let old = tmp("same");
        fs::create_dir_all(old.join("data")).unwrap();
        assert!(migrate_from(&old, &old.join("data"), &old.join("config.json")).is_none());
        assert!(!old.join("data/.migrated.json").exists());
        let empty = tmp("empty");
        let new = tmp("new2");
        assert!(migrate_from(&empty, &new, &new.join("config.json")).is_none());
        assert!(!new.join(".migrated.json").exists());
    }
}
