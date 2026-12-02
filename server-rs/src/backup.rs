//! Backups (port of server/backup.py): export / import settings, profiles and watch history as one small zip.
//! Only small, irreplaceable state goes in (no caches). API keys are included only when asked; otherwise they are
//! blanked so a backup is safe to send around. Same zip layout as the Python server, so either can read the other's.
use crate::http::Resp;
use crate::util::{now, read_json};
use crate::App;
use regex::Regex;
use serde_json::{json, Map, Value};
use std::io::{Cursor, Read, Write};
use std::path::{Path, PathBuf};
use std::sync::OnceLock;

const FORMAT: i64 = 1;
// files / folders (relative to the data folder) that make up "your stuff"
const STATE_FILES: [&str; 11] = ["profiles.json", "artchoice.json", "sub_offsets.json", "sub_scales.json", "rename_log.json", "review.json", "tidy_seen.json", "tidy_kept.json", "match_memory.json", "meta.json", "markers/manual.json"];
const STATE_DIRS: [&str; 2] = ["state", "overlay"]; // *.json inside only
// accounts (password hashes, paired devices) and two-factor secrets: only in a backup that also carries the keys
const ACCOUNT_FILES: [&str; 2] = ["accounts.json", "security.json"];
const REDACTED: &str = "__redacted__";
pub const MAX_ZIP: usize = 64 * 1024 * 1024; // imports bigger than this are refused
const MAX_MEMBER: u64 = 16 * 1024 * 1024;
const MAX_MEMBERS: usize = 5000;
const AUTO_KEEP: usize = 3;
const AUTO_EVERY: f64 = 7.0 * 86400.0;

fn is_secret(name: &str) -> bool {
    static R: OnceLock<Regex> = OnceLock::new();
    R.get_or_init(|| Regex::new(r"(?i)(key|token|secret|password|passwd|jwt)").expect("regex")).is_match(name) && name != "rename_log"
}

pub fn redact_config(cfg: &Value) -> Value {
    let mut out = Map::new();
    if let Some(o) = cfg.as_object() {
        for (k, v) in o {
            let secret = v.as_str().map(|s| !s.is_empty()).unwrap_or(false) && is_secret(k);
            out.insert(k.clone(), if secret { json!(REDACTED) } else { v.clone() });
        }
    }
    Value::Object(out)
}

fn walk_json(dir: &Path, out: &mut Vec<PathBuf>) {
    let mut entries: Vec<PathBuf> = match std::fs::read_dir(dir) {
        Ok(rd) => rd.flatten().map(|e| e.path()).collect(),
        Err(_) => return,
    };
    entries.sort();
    for p in entries {
        if p.is_dir() {
            walk_json(&p, out);
        } else if p.is_file() && p.extension().map(|e| e == "json").unwrap_or(false) {
            out.push(p);
        }
    }
}

/// (arcname, path) for everything that belongs in a backup.
fn members(data: &Path, include_accounts: bool) -> Vec<(String, PathBuf)> {
    let mut out = Vec::new();
    let firsts: &[&str] = if include_accounts { &ACCOUNT_FILES } else { &[] };
    for rel in firsts.iter().chain(STATE_FILES.iter()) {
        let p = data.join(rel);
        if p.is_file() {
            out.push((format!("data/{}", rel), p));
        }
    }
    for d in STATE_DIRS {
        let base = data.join(d);
        if base.is_dir() {
            let mut found = Vec::new();
            walk_json(&base, &mut found);
            found.sort();
            for p in found {
                if let Ok(rel) = p.strip_prefix(data) {
                    let arc = rel.components().map(|c| c.as_os_str().to_string_lossy().into_owned()).collect::<Vec<_>>().join("/");
                    out.push((format!("data/{}", arc), p));
                }
            }
        }
    }
    out
}

fn opts() -> zip::write::SimpleFileOptions {
    zip::write::SimpleFileOptions::default().compression_method(zip::CompressionMethod::Deflated)
}

/// The backup zip as bytes.
pub fn make_backup(data: &Path, config: &Path, include_keys: bool, app_version: i64) -> Vec<u8> {
    let mut cfg = std::fs::read(config).ok().and_then(|b| serde_json::from_slice::<Value>(&b).ok()).unwrap_or_else(|| json!({}));
    if !include_keys {
        cfg = redact_config(&cfg);
    }
    let files = members(data, include_keys);
    let mut names: Vec<String> = files.iter().map(|f| f.0.clone()).collect();
    let has_accounts = names.iter().any(|a| ACCOUNT_FILES.contains(&&a[5..]));
    names.push("config.json".into());
    let manifest = json!({"format": FORMAT, "app": "Nimbus", "appVersion": app_version, "created": now(), "includesKeys": include_keys, "includesAccounts": has_accounts, "files": names});
    let mut z = zip::ZipWriter::new(Cursor::new(Vec::new()));
    let put = |z: &mut zip::ZipWriter<Cursor<Vec<u8>>>, name: &str, raw: &[u8]| {
        if z.start_file(name, opts()).is_ok() {
            let _ = z.write_all(raw);
        }
    };
    put(&mut z, "nimbus-backup.json", serde_json::to_string_pretty(&manifest).unwrap_or_default().as_bytes());
    put(&mut z, "config.json", serde_json::to_string_pretty(&cfg).unwrap_or_default().as_bytes());
    for (arc, p) in &files {
        if let Ok(raw) = std::fs::read(p) {
            put(&mut z, arc, &raw);
        }
    }
    z.finish().map(|c| c.into_inner()).unwrap_or_default()
}

/// (year, month, day, hour, minute, second) in UTC.
fn civil(t: i64) -> (i64, i64, i64, i64, i64, i64) {
    let days = t.div_euclid(86400);
    let secs = t.rem_euclid(86400);
    let z = days + 719468;
    let era = z.div_euclid(146097);
    let doe = z.rem_euclid(146097);
    let yoe = (doe - doe / 1460 + doe / 36524 - doe / 146096) / 365;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let d = doy - (153 * mp + 2) / 5 + 1;
    let m = if mp < 10 { mp + 3 } else { mp - 9 };
    let y = yoe + era * 400 + if m <= 2 { 1 } else { 0 };
    (y, m, d, secs / 3600, secs % 3600 / 60, secs % 60)
}

/// Now in local time, like the Python server's time.strftime (file names show the date where the server is).
fn local_now() -> i64 {
    let t = now();
    t as i64 + crate::catalog::local_offset(t)
}

pub fn backup_filename() -> String {
    let (y, m, d, _, _, _) = civil(local_now());
    format!("Nimbus-backup-{:04}-{:02}-{:02}.zip", y, m, d)
}

/// Allowed member names only: no absolute paths, no "..", only known files / folders, JSON only.
fn safe_arc(name: &str) -> bool {
    if name.is_empty() || name.starts_with('/') || name.contains('\\') || name.split('/').any(|p| p == "..") {
        return false;
    }
    if name == "nimbus-backup.json" || name == "config.json" {
        return true;
    }
    let rel = match name.strip_prefix("data/") {
        Some(r) if name.ends_with(".json") => r,
        _ => return false,
    };
    if STATE_FILES.contains(&rel) || ACCOUNT_FILES.contains(&rel) {
        return true;
    }
    let top = rel.split('/').next().unwrap_or("");
    STATE_DIRS.contains(&top) && !rel.is_empty() && rel.bytes().all(|b| b.is_ascii_alphanumeric() || matches!(b, b'_' | b'-' | b'.' | b'/'))
}

pub struct Parsed {
    pub manifest: Value,
    pub files: Vec<(String, Vec<u8>)>,
    pub skipped: Vec<String>,
}

/// Validate a backup zip.
pub fn read_backup(blob: &[u8]) -> Result<Parsed, String> {
    if blob.is_empty() || blob.len() > MAX_ZIP {
        return Err("That backup is empty or too big".into());
    }
    let mut z = zip::ZipArchive::new(Cursor::new(blob)).map_err(|_| "That isn't a Nimbus backup (not a zip file)".to_string())?;
    if z.len() > MAX_MEMBERS {
        return Err("Too many files in that backup".into());
    }
    if z.by_name("nimbus-backup.json").is_err() {
        return Err("That isn't a Nimbus backup (no nimbus-backup.json inside)".into());
    }
    let mut files: Vec<(String, Vec<u8>)> = Vec::new();
    let mut skipped = Vec::new();
    for i in 0..z.len() {
        let mut f = match z.by_index(i) {
            Ok(f) => f,
            Err(_) => return Err("That isn't a Nimbus backup (not a zip file)".into()),
        };
        let name = match f.name() {
            Ok(n) => n.to_string(),
            Err(_) => return Err("That isn't a Nimbus backup (not a zip file)".into()),
        };
        if f.is_dir() {
            continue;
        }
        if !safe_arc(&name) {
            skipped.push(name);
            continue;
        }
        if f.size() > MAX_MEMBER {
            return Err(format!("A file in that backup is too big: {}", name));
        }
        let mut raw = Vec::new();
        let damaged = format!("A file in that backup is damaged: {}", name);
        if (&mut f).take(MAX_MEMBER + 1).read_to_end(&mut raw).is_err() || raw.len() as u64 > MAX_MEMBER {
            return Err(damaged);
        }
        if serde_json::from_slice::<Value>(&raw).is_err() {
            return Err(damaged);
        }
        files.retain(|x| x.0 != name);
        files.push((name, raw));
    }
    let manifest: Value = files.iter().find(|x| x.0 == "nimbus-backup.json").and_then(|x| serde_json::from_slice(&x.1).ok()).unwrap_or_else(|| json!({}));
    let format = match manifest.get("format") {
        Some(Value::Number(n)) => n.as_f64().unwrap_or(0.0) as i64,
        Some(Value::String(s)) => s.trim().parse().unwrap_or(i64::MAX),
        _ => 0,
    };
    if manifest.get("app").and_then(|v| v.as_str()) != Some("Nimbus") || format > FORMAT {
        return Err("That backup is from a newer or different app".into());
    }
    Ok(Parsed { manifest, files, skipped })
}

fn write_bytes(path: &Path, raw: &[u8], private: bool) {
    if let Some(p) = path.parent() {
        let _ = std::fs::create_dir_all(p);
    }
    let mut name = path.file_name().map(|s| s.to_string_lossy().into_owned()).unwrap_or_default();
    name.push_str(".tmp");
    let tmp = path.with_file_name(name);
    let mut o = std::fs::OpenOptions::new();
    o.write(true).create(true).truncate(true);
    #[cfg(unix)]
    {
        // password hashes / two-factor secrets: readable by this user only, from the first byte
        use std::os::unix::fs::OpenOptionsExt;
        if private {
            o.mode(0o600);
        }
    }
    let _ = private;
    if let Ok(mut f) = o.open(&tmp) {
        if f.write_all(raw).is_ok() {
            drop(f);
            let _ = std::fs::rename(&tmp, path);
        }
    }
}

/// Restore a backup over the current data. Makes a safety backup first. Returns a summary.
/// Settings only the owner may bring back from a backup (set on the host, by the owner).
fn owner_only_config(k: &str) -> bool {
    k.starts_with("remote") || k.starts_with("p2p") || k == "allow_remote_manage" || k == "library_path" || k == "library_folders"
}

/// owner=false (an admin): accounts / two-factor files and the owner-only settings are left alone, so a crafted
/// backup can't make an admin the owner, sign the owner out or open remote access.
pub fn restore_backup(data: &Path, config: &Path, blob: &[u8], app_version: i64) -> Result<Value, String> {
    restore_backup_as(data, config, blob, app_version, true)
}

pub fn restore_backup_as(data: &Path, config: &Path, blob: &[u8], app_version: i64, owner: bool) -> Result<Value, String> {
    let Parsed { manifest, files, mut skipped } = read_backup(blob)?;
    let safety = save_backup_file(data, config, "pre-import", true, app_version);
    let mut restored: Vec<String> = Vec::new();
    // config: merge - redacted secrets keep the current values, everything else comes from the backup
    if let Some((_, raw)) = files.iter().find(|x| x.0 == "config.json") {
        let new: Value = serde_json::from_slice(raw).unwrap_or(Value::Null);
        let mut merged = std::fs::read(config).ok().and_then(|b| serde_json::from_slice::<Value>(&b).ok()).and_then(|v| v.as_object().cloned()).unwrap_or_default();
        if let Some(o) = new.as_object() {
            for (k, v) in o {
                if v.as_str() == Some(REDACTED) {
                    continue;
                }
                if !owner && owner_only_config(k) {
                    skipped.push(format!("config.json:{}", k));
                    continue;
                }
                merged.insert(k.clone(), v.clone());
            }
        }
        write_bytes(config, serde_json::to_string_pretty(&Value::Object(merged)).unwrap_or_default().as_bytes(), false);
        restored.push("config.json".into());
    }
    for (arc, raw) in &files {
        let rel = match arc.strip_prefix("data/") {
            Some(r) => r,
            None => continue,
        };
        let account = ACCOUNT_FILES.contains(&rel);
        if account && !owner {
            skipped.push(arc.clone());
            continue;
        }
        if account {
            let d: Value = serde_json::from_slice(raw).unwrap_or(Value::Null);
            if !d.is_object() || (rel == "accounts.json" && !d["users"].is_array()) {
                skipped.push(arc.clone());
                continue;
            }
        }
        write_bytes(&data.join(rel), raw, account);
        restored.push(rel.to_string());
    }
    let profiles = files.iter().find(|x| x.0 == "data/profiles.json").and_then(|x| serde_json::from_slice::<Value>(&x.1).ok()).and_then(|v| v.get("profiles").and_then(|p| p.as_array()).map(|a| a.len())).unwrap_or(0);
    Ok(json!({"ok": true, "restored": restored.len(), "profiles": profiles, "skipped": skipped,
        "includedKeys": crate::util::truthy(manifest.get("includesKeys")),
        "includedAccounts": restored.iter().any(|r| ACCOUNT_FILES.contains(&r.as_str())),
        "safetyBackup": safety.and_then(|p| p.file_name().map(|n| n.to_string_lossy().into_owned())),
        "created": manifest.get("created").cloned().unwrap_or(Value::Null)}))
}

pub fn backups_dir(data: &Path) -> PathBuf {
    data.join("backups")
}

fn zips(d: &Path, prefix: &str) -> Vec<PathBuf> {
    std::fs::read_dir(d).map(|rd| rd.flatten().map(|e| e.path()).filter(|p| p.file_name().map(|n| { let n = n.to_string_lossy(); n.starts_with(prefix) && n.ends_with(".zip") && !n.starts_with('.') }).unwrap_or(false)).collect()).unwrap_or_default()
}

/// Write a backup into <data>/backups/ (kept on this computer, so keys are fine to include).
pub fn save_backup_file(data: &Path, config: &Path, reason: &str, include_keys: bool, app_version: i64) -> Option<PathBuf> {
    let d = backups_dir(data);
    std::fs::create_dir_all(&d).ok()?;
    let blob = make_backup(data, config, include_keys, app_version);
    let (y, mo, da, h, mi, s) = civil(local_now());
    let p = d.join(format!("{}-{:04}{:02}{:02}-{:02}{:02}{:02}.zip", reason, y, mo, da, h, mi, s));
    std::fs::write(&p, blob).ok()?;
    #[cfg(unix)]
    {
        // these carry keys and password hashes
        use std::os::unix::fs::PermissionsExt;
        let _ = std::fs::set_permissions(&p, std::fs::Permissions::from_mode(0o600));
    }
    let mut olds = zips(&d, &format!("{}-", reason));
    olds.sort();
    olds.reverse();
    for old in olds.into_iter().skip(AUTO_KEEP) {
        let _ = std::fs::remove_file(old);
    }
    Some(p)
}

fn mtime(p: &Path) -> f64 {
    p.metadata().ok().and_then(|m| m.modified().ok()).and_then(|t| t.duration_since(std::time::UNIX_EPOCH).ok()).map(|d| d.as_secs_f64()).unwrap_or(0.0)
}

/// Weekly rolling backup (last 3 kept). Cheap to call often.
pub fn maybe_auto_backup(data: &Path, config: &Path, app_version: i64) -> Option<PathBuf> {
    let d = backups_dir(data);
    let latest = zips(&d, "auto-").iter().map(|p| mtime(p)).fold(0.0, f64::max);
    if now() - latest < AUTO_EVERY {
        return None;
    }
    if !data.join("profiles.json").exists() && !config.exists() {
        return None; // nothing worth saving yet
    }
    save_backup_file(data, config, "auto", true, app_version)
}

pub fn list_backups(data: &Path) -> Vec<Value> {
    let mut all: Vec<(f64, PathBuf)> = zips(&backups_dir(data), "").into_iter().map(|p| (mtime(&p), p)).collect();
    all.sort_by(|a, b| b.0.partial_cmp(&a.0).unwrap_or(std::cmp::Ordering::Equal));
    all.into_iter().map(|(at, p)| json!({"name": p.file_name().map(|n| n.to_string_lossy().into_owned()).unwrap_or_default(), "size": p.metadata().map(|m| m.len()).unwrap_or(0), "at": at})).collect()
}

/// First uploaded file in a multipart/form-data body.
fn multipart_file(body: &[u8], content_type: &str) -> Result<Vec<u8>, String> {
    static R: OnceLock<Regex> = OnceLock::new();
    let m = R.get_or_init(|| Regex::new(r#"boundary="?([^";]+)"?"#).expect("regex")).captures(content_type).ok_or("Bad upload")?;
    let sep = format!("--{}", &m[1]).into_bytes();
    let find = |hay: &[u8], needle: &[u8], from: usize| -> Option<usize> { hay[from..].windows(needle.len()).position(|w| w == needle).map(|i| i + from) };
    let mut start = 0;
    loop {
        let end = find(body, &sep, start).unwrap_or(body.len());
        let part = &body[start..end];
        if let Some(i) = find(part, b"\r\n\r\n", 0) {
            if find(&part[..i], b"filename=", 0).is_some() {
                let data = &part[i + 4..];
                return Ok(data.strip_suffix(b"\r\n").unwrap_or(data).to_vec());
            }
        }
        if end >= body.len() {
            return Err("No file in that upload".into());
        }
        start = end + sep.len();
    }
}

/// Weekly automatic backups, checked every 6 hours.
pub fn start_scheduler(data: PathBuf, config: PathBuf, app_version: i64) {
    let _ = std::thread::Builder::new().name("nimbus-backups".into()).spawn(move || loop {
        maybe_auto_backup(&data, &config, app_version);
        std::thread::sleep(std::time::Duration::from_secs(6 * 3600));
    });
}

/// The server's owner (before accounts exist: whoever may manage it).
fn is_owner(c: &crate::routes::Ctx) -> bool {
    if c.a.active {
        c.a.user.as_ref().map(|u| u.role == "owner").unwrap_or(false)
    } else {
        can_admin(c)
    }
}

fn can_admin(c: &crate::routes::Ctx) -> bool {
    if c.a.active {
        c.settings_ok()
    } else {
        crate::features::legacy_manage(c.app, c.req)
    }
}

pub fn endpoints(c: &crate::routes::Ctx) -> Option<Resp> {
    let app: &App = c.app;
    let version = app.accounts.version;
    match (c.method, c.path) {
        ("GET", "/api/backup") => {
            // download a backup zip (host only; keys only when asked)
            if !can_admin(c) {
                return Some(Resp::error(403, "Only the host can export a backup"));
            }
            // keys and accounts (password hashes, paired devices): the owner only, never an admin
            let blob = make_backup(&app.data, &app.config, matches!(c.q("keys").as_str(), "1" | "true" | "yes") && is_owner(c), version);
            Some(Resp::bytes(blob, "application/zip").with_header("Content-Disposition", &format!("attachment; filename=\"{}\"", backup_filename())).with_header("Cache-Control", "no-store"))
        }
        ("GET", "/api/backups") => {
            // the automatic / safety backups kept on this computer
            if !can_admin(c) {
                return Some(Resp::error(403, "Only the host can see backups"));
            }
            Some(Resp::json(&json!({"dir": backups_dir(&app.data).to_string_lossy(), "backups": list_backups(&app.data)}), 200))
        }
        ("POST", "/api/backup/import") => {
            // restore a backup zip (raw zip body or a multipart upload)
            if !can_admin(c) {
                return Some(Resp::error(403, "Only the host can import a backup"));
            }
            if c.req.body.is_empty() || c.req.body.len() > MAX_ZIP {
                return Some(Resp::error(400, "That backup is empty or too big"));
            }
            let ctype = c.req.header("content-type");
            let body = if ctype.starts_with("multipart/form-data") {
                match multipart_file(&c.req.body, ctype) {
                    Ok(b) => b,
                    Err(e) => return Some(Resp::error(400, &e)),
                }
            } else {
                c.req.body.clone()
            };
            let res = {
                let _g = crate::state::lock();
                restore_backup_as(&app.data, &app.config, &body, version, is_owner(c))
            };
            // drop what is held in memory so the restored files are read fresh
            app.lib.invalidate();
            app.accounts.reload();
            crate::security::reload();
            let _ = read_json(&app.config);
            Some(match res {
                Ok(v) => Resp::json(&v, 200),
                Err(e) => Resp::error(400, &e),
            })
        }
        _ => None,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn names() {
        for ok in ["nimbus-backup.json", "config.json", "data/profiles.json", "data/accounts.json", "data/state/p1.json", "data/overlay/movies/A-b_c.d/info.json", "data/markers/manual.json"] {
            assert!(safe_arc(ok), "{}", ok);
        }
        for bad in ["", "/etc/x.json", "../../escape.json", "data/../../x.json", "data/evil.py", "data/tmdb_cache/a.json", "data\\state\\p.json", "data/state/p 1.json", "hello.json", "data/state/x.txt"] {
            assert!(!safe_arc(bad), "{}", bad);
        }
        assert!(is_secret("tmdb_api_key") && is_secret("qbt_password") && is_secret("JWT") && !is_secret("library_folders"));
        assert_eq!(redact_config(&json!({"tmdb_api_key": "k", "os_api_key": "", "sub_langs": "en", "n_token": 5})), json!({"tmdb_api_key": "__redacted__", "os_api_key": "", "sub_langs": "en", "n_token": 5}));
    }

    #[test]
    fn dates() {
        assert_eq!(civil(0), (1970, 1, 1, 0, 0, 0));
        assert_eq!(civil(951782400 + 3661), (2000, 2, 29, 1, 1, 1));
        assert_eq!(civil(1798761599), (2026, 12, 31, 23, 59, 59));
    }

    #[test]
    fn round_trip() {
        let dir = std::env::temp_dir().join(format!("nimbus-backup-test-{}", crate::util::token_hex(6)));
        let data = dir.join("data");
        std::fs::create_dir_all(data.join("state")).unwrap();
        std::fs::create_dir_all(data.join("tmdb_cache")).unwrap();
        std::fs::write(data.join("profiles.json"), r#"{"profiles": [{"id": "p1", "name": "Jordan"}]}"#).unwrap();
        std::fs::write(data.join("state/p1.json"), r#"{"mylist": ["movie:1"]}"#).unwrap();
        std::fs::write(data.join("tmdb_cache/a.json"), "{}").unwrap();
        std::fs::write(data.join("accounts.json"), r#"{"users": []}"#).unwrap();
        let config = dir.join("config.json");
        std::fs::write(&config, r#"{"tmdb_api_key": "secret", "sub_langs": "en"}"#).unwrap();
        let blob = make_backup(&data, &config, false, 7);
        let r = read_backup(&blob).unwrap();
        let names: Vec<&str> = r.files.iter().map(|x| x.0.as_str()).collect();
        assert_eq!(names, vec!["nimbus-backup.json", "config.json", "data/profiles.json", "data/state/p1.json"]);
        assert_eq!(r.manifest["includesAccounts"], json!(false));
        assert_eq!(r.manifest["files"], json!(["data/profiles.json", "data/state/p1.json", "config.json"]));
        let with_keys = read_backup(&make_backup(&data, &config, true, 7)).unwrap();
        assert_eq!(with_keys.manifest["includesAccounts"], json!(true));
        std::fs::write(data.join("profiles.json"), r#"{"profiles": []}"#).unwrap();
        std::fs::write(&config, r#"{"tmdb_api_key": "current", "extra": 1}"#).unwrap();
        let res = restore_backup(&data, &config, &blob, 7).unwrap();
        assert_eq!((res["ok"].clone(), res["profiles"].clone(), res["restored"].clone()), (json!(true), json!(1), json!(3)));
        assert!(data.join("backups").join(res["safetyBackup"].as_str().unwrap()).is_file());
        assert_eq!(read_json(&config), json!({"tmdb_api_key": "current", "extra": 1, "sub_langs": "en"}));
        assert_eq!(read_json(&data.join("profiles.json"))["profiles"][0]["name"], json!("Jordan"));
        assert_eq!(list_backups(&data).len(), 1);
        assert!(read_backup(b"not a zip").is_err());
        let body = [b"--XyZ\r\nContent-Disposition: form-data; name=\"file\"; filename=\"b.zip\"\r\n\r\n".to_vec(), blob.clone(), b"\r\n--XyZ--\r\n".to_vec()].concat();
        assert_eq!(multipart_file(&body, "multipart/form-data; boundary=XyZ").unwrap(), blob);
        let _ = std::fs::remove_dir_all(&dir);
    }
}
