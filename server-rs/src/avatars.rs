//! Profile avatars: the built-in library (static/avatars) and custom uploads. Port of server/avatars.py.
//! A profile's `avatar` is "" (classic colour+face tile), "lib:<id>" (built-in) or "up:<sha>.<ext>" (uploaded
//! photo, stored in DATA/avatars). Uploads are validated by magic bytes + header-parsed dimensions.
#![allow(dead_code)]
use crate::accounts::Auth;
use crate::http::{Req, Resp};
use crate::util::*;
use crate::App;
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::collections::HashSet;
use std::path::{Path, PathBuf};
use std::sync::{Mutex, OnceLock};

const MAX_BYTES: usize = 2 * 1024 * 1024;
const MIN_SIDE: u32 = 32;
const MAX_SIDE: u32 = 4096;

static LIB_DIR: OnceLock<PathBuf> = OnceLock::new();
static MANIFEST: OnceLock<Mutex<Option<Value>>> = OnceLock::new();

/// static_dir = the web UI folder (the library lives in <static>/avatars).
pub fn init(static_dir: &Path) {
    let _ = LIB_DIR.set(static_dir.join("avatars"));
}

pub fn manifest() -> Value {
    let cell = MANIFEST.get_or_init(|| Mutex::new(None));
    let mut g = cell.lock().unwrap_or_else(|e| e.into_inner());
    if g.is_none() {
        let mut m = LIB_DIR
            .get()
            .and_then(|d| std::fs::read(d.join("manifest.json")).ok())
            .and_then(|b| serde_json::from_slice::<Value>(&b).ok())
            .filter(|m| m.get("avatars").map(|a| a.is_array()).unwrap_or(false))
            .unwrap_or_else(|| json!({"categories": [], "avatars": []}));
        if let Some(list) = m["avatars"].as_array_mut() {
            for a in list.iter_mut() {
                let id = py_str(a.get("id"));
                a["url"] = json!(format!("/avatars/{}.svg", id));
            }
        }
        *g = Some(m);
    }
    g.clone().unwrap_or_else(|| json!({"categories": [], "avatars": []}))
}

fn lib_ids() -> HashSet<String> {
    manifest()["avatars"].as_array().map(|a| a.iter().map(|x| py_str(x.get("id"))).collect()).unwrap_or_default()
}

/// What a client may set directly: "" or a built-in id. Uploaded refs only via upload (or re-sending the current one).
pub fn clean_ref(value: Option<&Value>, current: &str) -> Result<String, String> {
    let value = if truthy(value) { py_str(value) } else { String::new() };
    if value.is_empty() || value == current {
        return Ok(value);
    }
    if let Some(id) = value.strip_prefix("lib:") {
        if lib_ids().contains(id) {
            return Ok(value);
        }
    }
    Err("Unknown avatar".into())
}

fn be16(d: &[u8], i: usize) -> u32 {
    ((d[i] as u32) << 8) | d[i + 1] as u32
}

fn le(d: &[u8], i: usize, n: usize) -> u32 {
    let mut v = 0u32;
    for k in 0..n {
        v |= (d[i + k] as u32) << (8 * k);
    }
    v
}

/// -> (ext, width, height) for a PNG, JPEG or WebP; an error for anything else.
pub fn sniff(data: &[u8]) -> Result<(&'static str, u32, u32), String> {
    if data.len() > MAX_BYTES {
        return Err("That picture is too big (2 MB at most)".into());
    }
    if data.len() < 32 {
        return Err("That isn't a picture".into());
    }
    let (mut w, mut h) = (0u32, 0u32);
    let ext: &'static str;
    if &data[..8] == b"\x89PNG\r\n\x1a\n" && &data[12..16] == b"IHDR" {
        ext = "png";
        w = ((data[16] as u32) << 24) | ((data[17] as u32) << 16) | ((data[18] as u32) << 8) | data[19] as u32;
        h = ((data[20] as u32) << 24) | ((data[21] as u32) << 16) | ((data[22] as u32) << 8) | data[23] as u32;
    } else if &data[..3] == b"\xff\xd8\xff" {
        ext = "jpg";
        let n = data.len();
        let mut i = 2usize;
        while i + 9 < n {
            if data[i] != 0xFF {
                i += 1;
                continue;
            }
            let m = data[i + 1];
            if m == 0xFF {
                i += 1;
                continue;
            }
            if m == 0xD8 || m == 0x01 || (0xD0..=0xD7).contains(&m) {
                i += 2;
                continue;
            }
            if m == 0xD9 || m == 0xDA {
                break;
            }
            let seg = be16(data, i + 2) as usize;
            if seg < 2 {
                break;
            }
            if (0xC0..=0xCF).contains(&m) && !matches!(m, 0xC4 | 0xC8 | 0xCC) {
                h = be16(data, i + 5);
                w = be16(data, i + 7);
                break;
            }
            i += 2 + seg;
        }
    } else if &data[..4] == b"RIFF" && &data[8..12] == b"WEBP" {
        ext = "webp";
        let kind = &data[12..16];
        if kind == b"VP8X" && data.len() >= 30 {
            w = 1 + le(data, 24, 3);
            h = 1 + le(data, 27, 3);
        } else if kind == b"VP8L" && data.len() >= 25 && data[20] == 0x2F {
            let b = le(data, 21, 4);
            w = (b & 0x3FFF) + 1;
            h = ((b >> 14) & 0x3FFF) + 1;
        } else if kind == b"VP8 " && data.len() >= 30 && &data[23..26] == b"\x9d\x01\x2a" {
            w = le(data, 26, 2) & 0x3FFF;
            h = le(data, 28, 2) & 0x3FFF;
        }
    } else {
        return Err("Use a PNG, JPEG or WebP picture".into());
    }
    if !((MIN_SIDE..=MAX_SIDE).contains(&w) && (MIN_SIDE..=MAX_SIDE).contains(&h)) {
        return Err("That picture's size doesn't look right".into());
    }
    if std::cmp::max(w, h) > 2 * std::cmp::min(w, h) {
        return Err("Crop the picture to a square first".into());
    }
    Ok((ext, w, h))
}

/// base64.b64decode(s, validate=True): only the standard alphabet, padding in the right place.
pub fn b64_strict(s: &str) -> Option<Vec<u8>> {
    let b = s.as_bytes();
    if b.len() % 4 != 0 {
        return None;
    }
    let val = |c: u8| -> Option<u32> {
        match c {
            b'A'..=b'Z' => Some((c - b'A') as u32),
            b'a'..=b'z' => Some((c - b'a') as u32 + 26),
            b'0'..=b'9' => Some((c - b'0') as u32 + 52),
            b'+' => Some(62),
            b'/' => Some(63),
            _ => None,
        }
    };
    let mut out = Vec::with_capacity(b.len() / 4 * 3);
    let chunks = b.len() / 4;
    for (ci, q) in b.chunks(4).enumerate() {
        let last = ci + 1 == chunks;
        let pad = if q[3] == b'=' { if q[2] == b'=' { 2 } else { 1 } } else { 0 };
        if pad > 0 && !last {
            return None;
        }
        let a = val(q[0])?;
        let b1 = val(q[1])?;
        let c = if pad == 2 { 0 } else { val(q[2])? };
        let d = if pad >= 1 { 0 } else { val(q[3])? };
        let v = (a << 18) | (b1 << 12) | (c << 6) | d;
        out.push((v >> 16) as u8);
        if pad < 2 {
            out.push((v >> 8) as u8);
        }
        if pad < 1 {
            out.push(v as u8);
        }
    }
    Some(out)
}

pub fn decode_body(body: &Value) -> Result<Vec<u8>, String> {
    let raw = match body.get("data").and_then(|d| d.as_str()) {
        Some(r) if !r.is_empty() => r,
        _ => return Err("No picture sent".into()),
    };
    let raw = if raw.starts_with("data:") { raw.splitn(2, ',').last().unwrap_or("") } else { raw };
    if raw.len() > MAX_BYTES * 4 / 3 + 16 {
        return Err("That picture is too big (2 MB at most)".into());
    }
    b64_strict(raw).ok_or_else(|| "That isn't a picture".to_string())
}

pub fn store(data_dir: &Path, data: &[u8]) -> Result<String, String> {
    let (ext, _, _) = sniff(data)?;
    let name = format!("{}.{}", &hex(&Sha256::digest(data))[..32], ext);
    let d = data_dir.join("avatars");
    std::fs::create_dir_all(&d).map_err(|e| e.to_string())?;
    let f = d.join(&name);
    if !f.exists() {
        let tmp = d.join(format!("{}.tmp", name));
        std::fs::write(&tmp, data).map_err(|e| e.to_string())?;
        std::fs::rename(&tmp, &f).map_err(|e| e.to_string())?;
    }
    Ok(format!("up:{}", name))
}

fn is_upload_name(name: &str) -> bool {
    let (stem, ext) = match name.rfind('.') {
        Some(i) => (&name[..i], &name[i + 1..]),
        None => return false,
    };
    stem.len() == 32 && stem.bytes().all(|c| c.is_ascii_digit() || (b'a'..=b'f').contains(&c)) && matches!(ext, "png" | "jpg" | "webp")
}

pub fn file_for(data_dir: &Path, name: &str) -> Option<PathBuf> {
    if !is_upload_name(name) {
        return None;
    }
    let f = data_dir.join("avatars").join(name);
    if f.is_file() {
        Some(f)
    } else {
        None
    }
}

/// Delete uploaded pictures no profile uses any more.
pub fn sweep(data_dir: &Path, profiles: &[Value]) {
    let used: HashSet<String> = profiles.iter().filter_map(|p| p.get("avatar").and_then(|a| a.as_str())).filter_map(|a| a.strip_prefix("up:").map(|s| s.to_string())).collect();
    let d = data_dir.join("avatars");
    if let Ok(rd) = std::fs::read_dir(&d) {
        for e in rd.flatten() {
            let n = e.file_name().to_string_lossy().into_owned();
            if !used.contains(&n) && (is_upload_name(&n) || n.ends_with(".tmp")) {
                let _ = std::fs::remove_file(e.path());
            }
        }
    }
}

/// Set (data = image bytes) or clear (None) a profile's uploaded picture. Only the profile's own account may.
fn profile_avatar(data_dir: &Path, pid: &str, owner: Option<&str>, data: Option<&[u8]>) -> Result<Value, String> {
    let _l = crate::state::lock();
    let mut everyone = crate::state::load_profiles(data_dir);
    let mine = |p: &Value| owner.is_none() || p.get("owner").and_then(|o| o.as_str()) == owner;
    let idx = everyone.iter().position(|p| p.get("id").and_then(|i| i.as_str()) == Some(pid) && mine(p)).ok_or_else(|| "Unknown profile".to_string())?;
    match data {
        None => {
            if everyone[idx].get("avatar").and_then(|a| a.as_str()).map(|a| a.starts_with("up:")).unwrap_or(false) {
                everyone[idx]["avatar"] = json!("");
            }
        }
        Some(bytes) => {
            everyone[idx]["avatar"] = json!(store(data_dir, bytes)?);
        }
    }
    crate::state::save_profiles(data_dir, &everyone);
    sweep(data_dir, &everyone);
    let shown: Vec<Value> = everyone.iter().filter(|p| mine(p)).cloned().collect();
    Ok(json!({"ok": true, "profile": everyone[idx], "profiles": shown}))
}

fn avatar_pid(path: &str) -> Option<&str> {
    let rest = path.strip_prefix("/api/profiles/")?;
    let pid = rest.strip_suffix("/avatar")?;
    let ok = pid.len() >= 2 && pid.len() <= 13 && pid.starts_with('p') && pid[1..].bytes().all(|c| c.is_ascii_digit());
    if ok {
        Some(pid)
    } else {
        None
    }
}

pub fn route(app: &App, req: &Req, a: &Auth) -> Option<Resp> {
    let path = req.path.as_str();
    let read = req.method == "GET" || req.method == "HEAD";
    if read && path == "/api/avatars" {
        return Some(Resp::json(&manifest(), 200));
    }
    if read && path.starts_with("/api/avatars/u/") {
        let name = path.rsplit('/').next().unwrap_or("");
        let f = match file_for(&app.data, name) {
            Some(f) => f,
            None => return Some(Resp::error(404, "Not found")),
        };
        let ctype = match name.rsplit('.').next() {
            Some("png") => "image/png",
            Some("jpg") => "image/jpeg",
            _ => "image/webp",
        };
        return Some(match std::fs::read(&f) {
            Ok(data) => Resp::bytes(data, ctype)
                .with_header("Cache-Control", "private, max-age=31536000, immutable")
                .with_header("X-Content-Type-Options", "nosniff")
                .with_header("Content-Security-Policy", "default-src 'none'; sandbox"),
            Err(_) => Resp::error(404, "Not found"),
        });
    }
    let pid = avatar_pid(path)?;
    let owner = app.accounts.profile_owner(a);
    if req.method == "DELETE" {
        return Some(match profile_avatar(&app.data, pid, owner.as_deref(), None) {
            Ok(v) => Resp::json(&v, 200),
            Err(e) => Resp::error(400, &e),
        });
    }
    if req.method != "POST" {
        return None;
    }
    if req.body.len() > 3_000_000 {
        return Some(Resp::error(413, "That picture is too big (2 MB at most)"));
    }
    let res: Result<Value, String> = (|| {
        let body: Value = if req.body.is_empty() { json!({}) } else { serde_json::from_slice(&req.body).map_err(|_| "Expected JSON".to_string())? };
        if truthy(body.get("remove")) {
            return profile_avatar(&app.data, pid, owner.as_deref(), None);
        }
        let data = decode_body(&body)?;
        sniff(&data)?;
        profile_avatar(&app.data, pid, owner.as_deref(), Some(&data))
    })();
    Some(match res {
        Ok(v) => Resp::json(&v, 200),
        Err(e) => Resp::error(400, &e),
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn base64_strict() {
        assert_eq!(b64_strict("aGVsbG8="), Some(b"hello".to_vec()));
        assert_eq!(b64_strict("aGVsbG8h"), Some(b"hello!".to_vec()));
        assert_eq!(b64_strict("aA=="), Some(b"h".to_vec()));
        assert_eq!(b64_strict(""), Some(vec![]));
        assert!(b64_strict("!!!not base64!!!").is_none());
        assert!(b64_strict("aGVsbG8").is_none());
        assert!(b64_strict("aA==aGVs").is_none());
        assert!(b64_strict("aGVs bG8=").is_none());
    }

    fn png(w: u32, h: u32) -> Vec<u8> {
        let mut d = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR".to_vec();
        d.extend_from_slice(&w.to_be_bytes());
        d.extend_from_slice(&h.to_be_bytes());
        d.extend_from_slice(&[8, 2, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0]);
        d
    }

    #[test]
    fn sniffing() {
        assert_eq!(sniff(&png(256, 256)).unwrap(), ("png", 256, 256));
        assert!(sniff(&png(16, 16)).is_err());
        assert!(sniff(&png(5000, 5000)).is_err());
        assert!(sniff(&png(300, 100)).is_err());
        assert!(sniff(b"<html><body>hello there, definitely not a picture</body></html>").is_err());
        assert!(sniff(b"GIF89a.............................................").is_err());
        assert!(sniff(b"short").is_err());
        // a baseline JPEG header: SOI, APP0 (16 bytes), SOF0 with 64x48
        let mut j = vec![0xFF, 0xD8, 0xFF, 0xE0, 0x00, 0x10];
        j.extend_from_slice(&[0u8; 14]);
        j.extend_from_slice(&[0xFF, 0xC0, 0x00, 0x11, 0x08, 0x00, 0x30, 0x00, 0x40, 0x03]);
        j.extend_from_slice(&[0u8; 24]);
        assert_eq!(sniff(&j).unwrap(), ("jpg", 64, 48));
        assert!(is_upload_name("0123456789abcdef0123456789abcdef.png"));
        assert!(!is_upload_name("../../profiles.json"));
        assert!(!is_upload_name("0123456789ABCDEF0123456789abcdef.png"));
    }
}
