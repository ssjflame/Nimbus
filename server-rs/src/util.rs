//! Small helpers shared by every module: JSON files, query strings, quoting, random ids.
use rand::RngCore;
use serde_json::Value;
use std::collections::HashMap;
use std::path::Path;
use std::time::{SystemTime, UNIX_EPOCH};

/// NIMBUS_READONLY=1: a shadow/inspection run. Only GET/HEAD are served, nothing is written into library folders,
/// and nothing reaches out (p2p, port mapping, mDNS, scheduled backups are all off).
pub fn readonly() -> bool {
    matches!(std::env::var("NIMBUS_READONLY").as_deref(), Ok("1") | Ok("true") | Ok("yes"))
}

pub fn now() -> f64 {
    SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_secs_f64()).unwrap_or(0.0)
}

pub fn now_i() -> i64 {
    now() as i64
}

pub fn hex(bytes: &[u8]) -> String {
    let mut s = String::with_capacity(bytes.len() * 2);
    for b in bytes {
        s.push_str(&format!("{:02x}", b));
    }
    s
}

pub fn unhex(s: &str) -> Option<Vec<u8>> {
    if s.len() % 2 != 0 || !s.is_ascii() {
        return None;
    }
    let b = s.as_bytes();
    let mut out = Vec::with_capacity(b.len() / 2);
    let mut i = 0;
    while i < b.len() {
        let v = u8::from_str_radix(&s[i..i + 2], 16).ok()?;
        out.push(v);
        i += 2;
    }
    Some(out)
}

pub fn random_bytes(n: usize) -> Vec<u8> {
    let mut v = vec![0u8; n];
    rand::rngs::OsRng.fill_bytes(&mut v);
    v
}

pub fn token_hex(n: usize) -> String {
    hex(&random_bytes(n))
}

/// Python's secrets.token_urlsafe: base64url without padding.
pub fn token_urlsafe(n: usize) -> String {
    const T: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_";
    let data = random_bytes(n);
    let mut out = String::new();
    for chunk in data.chunks(3) {
        let b0 = chunk[0] as u32;
        let b1 = if chunk.len() > 1 { chunk[1] as u32 } else { 0 };
        let b2 = if chunk.len() > 2 { chunk[2] as u32 } else { 0 };
        let v = (b0 << 16) | (b1 << 8) | b2;
        out.push(T[((v >> 18) & 63) as usize] as char);
        out.push(T[((v >> 12) & 63) as usize] as char);
        if chunk.len() > 1 {
            out.push(T[((v >> 6) & 63) as usize] as char);
        }
        if chunk.len() > 2 {
            out.push(T[(v & 63) as usize] as char);
        }
    }
    out
}

pub fn ct_eq(a: &str, b: &str) -> bool {
    let (a, b) = (a.as_bytes(), b.as_bytes());
    if a.len() != b.len() {
        return false;
    }
    let mut d = 0u8;
    for i in 0..a.len() {
        d |= a[i] ^ b[i];
    }
    d == 0
}

pub fn percent_decode(s: &str, plus_space: bool) -> String {
    let b = s.as_bytes();
    let mut out = Vec::with_capacity(b.len());
    let mut i = 0;
    while i < b.len() {
        if b[i] == b'%' && i + 2 < b.len() {
            let h = std::str::from_utf8(&b[i + 1..i + 3]).ok().and_then(|x| u8::from_str_radix(x, 16).ok());
            if let Some(v) = h {
                out.push(v);
                i += 3;
                continue;
            }
        }
        if plus_space && b[i] == b'+' {
            out.push(b' ');
        } else {
            out.push(b[i]);
        }
        i += 1;
    }
    String::from_utf8_lossy(&out).into_owned()
}

/// urllib.parse.quote(s) with safe="/"
pub fn quote(s: &str) -> String {
    let mut out = String::new();
    for &c in s.as_bytes() {
        if c.is_ascii_alphanumeric() || matches!(c, b'_' | b'.' | b'-' | b'~' | b'/') {
            out.push(c as char);
        } else {
            out.push_str(&format!("%{:02X}", c));
        }
    }
    out
}

/// urllib.parse.parse_qs: key -> values. Blank values are dropped unless keep_blank.
pub fn parse_qs(q: &str, keep_blank: bool) -> HashMap<String, Vec<String>> {
    let mut out: HashMap<String, Vec<String>> = HashMap::new();
    for part in q.split('&') {
        if part.is_empty() {
            continue;
        }
        let (k, v) = match part.find('=') {
            Some(i) => (&part[..i], &part[i + 1..]),
            None => (part, ""),
        };
        if v.is_empty() && !keep_blank {
            continue;
        }
        out.entry(percent_decode(k, true)).or_default().push(percent_decode(v, true));
    }
    out
}

pub fn qs_first(q: &str, key: &str) -> String {
    parse_qs(q, false).get(key).and_then(|v| v.first().cloned()).unwrap_or_default()
}

pub fn read_json(path: &Path) -> Value {
    match std::fs::read(path) {
        Ok(b) => serde_json::from_slice(&b).unwrap_or(Value::Object(Default::default())),
        Err(_) => Value::Object(Default::default()),
    }
}

/// Same shape the Python server writes (indent 2, non-ASCII kept), via a temp file + rename.
pub fn write_json(path: &Path, v: &Value) -> std::io::Result<()> {
    if let Some(p) = path.parent() {
        std::fs::create_dir_all(p)?;
    }
    let mut name = path.file_name().map(|s| s.to_string_lossy().into_owned()).unwrap_or_default();
    name.push_str(".tmp");
    let tmp = path.with_file_name(name);
    let text = serde_json::to_string_pretty(v).unwrap_or_else(|_| "{}".to_string());
    std::fs::write(&tmp, text)?;
    std::fs::rename(&tmp, path)
}

/// Python truthiness for a JSON value.
pub fn truthy(v: Option<&Value>) -> bool {
    match v {
        None | Some(Value::Null) => false,
        Some(Value::Bool(b)) => *b,
        Some(Value::Number(n)) => n.as_f64().map(|x| x != 0.0).unwrap_or(true),
        Some(Value::String(s)) => !s.is_empty(),
        Some(Value::Array(a)) => !a.is_empty(),
        Some(Value::Object(o)) => !o.is_empty(),
    }
}

/// Python's str(value) for the simple cases the API cares about.
pub fn py_str(v: Option<&Value>) -> String {
    match v {
        None | Some(Value::Null) => String::new(),
        Some(Value::String(s)) => s.clone(),
        Some(Value::Bool(true)) => "True".into(),
        Some(Value::Bool(false)) => "False".into(),
        Some(other) => other.to_string(),
    }
}

pub fn truncate_chars(s: &str, n: usize) -> String {
    s.chars().take(n).collect()
}
