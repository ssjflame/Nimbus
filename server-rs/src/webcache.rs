//! The web app's own files (server/static), served so a second visit costs almost nothing (port of server/webcache.py).
//!
//! * index.html names every script and stylesheet with `?v=<fingerprint of that file>`, so those answers can be cached
//!   for a year ("immutable"): an update changes the fingerprint, so a new version is never hidden behind a stale copy.
//! * Everything else gets an ETag and is revalidated (304 Not Modified) instead of downloaded again.
//! * Gzip for other devices is left to the general answer path (`maybe_gzip`), as for every other big text answer.
//! Range requests and HEAD keep going through the ordinary file path.

use crate::http::{Req, Resp};
use sha2::{Digest, Sha256};
use std::collections::HashMap;
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex, OnceLock};
use std::time::SystemTime;

const MAX_CACHE: usize = 24 * 1024 * 1024;

struct Entry {
    mtime: Option<SystemTime>,
    size: u64,
    etag: String,
    raw: Arc<Vec<u8>>,
}

fn files() -> &'static Mutex<HashMap<PathBuf, Arc<Entry>>> {
    static F: OnceLock<Mutex<HashMap<PathBuf, Arc<Entry>>>> = OnceLock::new();
    F.get_or_init(|| Mutex::new(HashMap::new()))
}

fn index_cache() -> &'static Mutex<Option<(Vec<String>, Arc<Vec<u8>>)>> {
    static I: OnceLock<Mutex<Option<(Vec<String>, Arc<Vec<u8>>)>>> = OnceLock::new();
    I.get_or_init(|| Mutex::new(None))
}

fn etag_of(raw: &[u8]) -> String {
    let d = Sha256::digest(raw);
    let hex: String = d.iter().take(8).map(|b| format!("{:02x}", b)).collect();
    format!("\"{}\"", hex)
}

fn entry(path: &Path) -> Option<Arc<Entry>> {
    let md = std::fs::metadata(path).ok()?;
    let mtime = md.modified().ok();
    if let Ok(m) = files().lock() {
        if let Some(e) = m.get(path) {
            if e.mtime == mtime && e.size == md.len() {
                return Some(e.clone());
            }
        }
    }
    let raw = std::fs::read(path).ok()?;
    let e = Arc::new(Entry { mtime, size: md.len(), etag: etag_of(&raw), raw: Arc::new(raw) });
    if let Ok(mut m) = files().lock() {
        if m.values().map(|x| x.raw.len()).sum::<usize>() > MAX_CACHE {
            m.clear();
        }
        m.insert(path.to_path_buf(), e.clone());
    }
    Some(e)
}

/// Short content hash of a static file (changes whenever the file does).
fn fingerprint(path: &Path) -> String {
    entry(path).map(|e| e.etag.trim_matches('"').chars().take(10).collect()).unwrap_or_else(|| "0".into())
}

/// `src="/x.js"` / `href="/y.css"` occurrences: (start of the path, end of the path) byte offsets.
fn asset_refs(html: &str) -> Vec<(usize, usize)> {
    let mut out = Vec::new();
    for attr in ["src=\"", "href=\""] {
        let mut from = 0;
        while let Some(i) = html[from..].find(attr) {
            let start = from + i + attr.len();
            let rest = &html[start..];
            let end_rel = rest.find('"').unwrap_or(0);
            let val = &rest[..end_rel];
            let ok_chars = val.chars().all(|c| c.is_ascii_alphanumeric() || "_-./".contains(c));
            if val.starts_with('/') && ok_chars && (val.ends_with(".js") || val.ends_with(".css")) {
                out.push((start, start + end_rel));
            }
            from = start + end_rel.max(1);
        }
    }
    out.sort();
    out
}

/// index.html with `?v=<fingerprint>` on every local script and stylesheet.
fn index_html(static_dir: &Path) -> Option<Arc<Vec<u8>>> {
    let e = entry(&static_dir.join("index.html"))?;
    let html = String::from_utf8_lossy(&e.raw).into_owned();
    let refs = asset_refs(&html);
    let mut sig = vec![e.etag.clone()];
    let fps: Vec<String> = refs.iter().map(|(a, b)| fingerprint(&static_dir.join(html[*a..*b].trim_start_matches('/')))).collect();
    sig.extend(fps.iter().cloned());
    if let Ok(c) = index_cache().lock() {
        if let Some((s, body)) = c.as_ref() {
            if *s == sig {
                return Some(body.clone());
            }
        }
    }
    let mut out = String::with_capacity(html.len() + refs.len() * 16);
    let mut last = 0;
    for ((_, b), fp) in refs.iter().zip(fps.iter()) {
        out.push_str(&html[last..*b]);
        out.push_str("?v=");
        out.push_str(fp);
        last = *b;
    }
    out.push_str(&html[last..]);
    let body = Arc::new(out.into_bytes());
    if let Ok(mut c) = index_cache().lock() {
        *c = Some((sig, body.clone()));
    }
    Some(body)
}

fn ctype_of(path: &Path) -> String {
    let m = crate::mime_for(path);
    let textual = m.starts_with("text/") || m == "application/javascript" || m == "image/svg+xml" || m == "application/json";
    if textual { format!("{}; charset=utf-8", m) } else { m.to_string() }
}

/// The web app's Content-Security-Policy, sent with index.html (same as server/webcache.py): scripts only from this
/// server, so text from TMDB, file names or other people can never run even if it slipped into the page unescaped.
pub const CSP: &str = "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src * data: blob:; \
media-src * data: blob:; connect-src * data: blob: ipc: http://ipc.localhost; font-src 'self' data:; \
frame-src 'self' https://www.youtube-nocookie.com https://www.youtube.com; worker-src 'self' blob:; \
object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'self'";

/// Answer a GET for a web-app file; None = use the ordinary file path (Range, HEAD, unreadable file).
pub fn serve(req: &Req, path: &Path, static_dir: &Path, is_index: bool) -> Option<Resp> {
    if req.method != "GET" || req.has_header("range") {
        return None;
    }
    let (raw, etag, ctype, cache): (Arc<Vec<u8>>, String, String, &str) = if is_index {
        let body = index_html(static_dir)?;
        let et = etag_of(&body);
        (body, et, "text/html; charset=utf-8".to_string(), "no-cache")
    } else {
        let e = entry(path)?;
        let versioned = req.query.split('&').any(|kv| kv.starts_with("v="));
        (e.raw.clone(), e.etag.clone(), ctype_of(path), if versioned { "public, max-age=31536000, immutable" } else { "no-cache" })
    };
    let csp = |r: Resp| if is_index { r.with_header("Content-Security-Policy", CSP) } else { r };
    if req.header("if-none-match") == etag {
        let mut r = Resp::bytes(Vec::new(), &ctype);
        r.status = 304;
        return Some(csp(r.with_header("ETag", &etag).with_header("Cache-Control", cache)));
    }
    Some(csp(Resp::bytes((*raw).clone(), &ctype).with_header("ETag", &etag).with_header("Cache-Control", cache).with_header("Vary", "Accept-Encoding")))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn index_gets_fingerprints() {
        let d = std::env::temp_dir().join(format!("nimbus-webcache-{}", std::process::id()));
        std::fs::create_dir_all(&d).unwrap();
        std::fs::write(d.join("index.html"), "<link rel=\"stylesheet\" href=\"/a.css\"><script src=\"/b.js\"></script><a href=\"https://x/y.js\">").unwrap();
        std::fs::write(d.join("a.css"), "body{}").unwrap();
        std::fs::write(d.join("b.js"), "1").unwrap();
        let html = String::from_utf8(index_html(&d).unwrap().to_vec()).unwrap();
        assert!(html.contains("href=\"/a.css?v="), "{}", html);
        assert!(html.contains("src=\"/b.js?v="), "{}", html);
        assert!(html.contains("href=\"https://x/y.js\""), "{}", html);
        let _ = std::fs::remove_dir_all(&d);
    }
}
