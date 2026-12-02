//! /img?u=<picture URL>: pictures from TMDB / fanart.tv fetched once and kept in data/imgcache (the same folder and
//! file names as the Python server), so cards load from this server and keep working offline.
use super::Catalog;
use crate::http::{Body, Req, Resp};
use crate::util::{hex, read_json};
use sha1::{Digest, Sha1};
use std::io::Read;
use std::path::PathBuf;
use std::sync::{Mutex, OnceLock};

const EXTS: [(&str, &str); 5] = [(".jpg", "image/jpeg"), (".png", "image/png"), (".webp", "image/webp"), (".svg", "image/svg+xml"), (".gif", "image/gif")];
const MAX_BYTES: u64 = 40 * 1024 * 1024;

/// bytes on disk (counted lazily)
static TOTAL: Mutex<Option<u64>> = Mutex::new(None);
static AGENT: OnceLock<ureq::Agent> = OnceLock::new();

fn agent() -> &'static ureq::Agent {
    AGENT.get_or_init(|| ureq::AgentBuilder::new().timeout(std::time::Duration::from_secs(15)).redirects(0).build())
}

/// scheme://host[:port] of a URL, lower-cased host
fn netloc(url: &str) -> Option<String> {
    let (scheme, rest) = url.split_once("://")?;
    let scheme = scheme.to_ascii_lowercase();
    if scheme != "http" && scheme != "https" {
        return None;
    }
    let end = rest.find(|c| c == '/' || c == '?' || c == '#').unwrap_or(rest.len());
    let host = rest[..end].to_lowercase();
    if host.is_empty() {
        None
    } else {
        Some(host)
    }
}

fn sniff(body: &[u8]) -> &'static str {
    let head = &body[..body.len().min(200)];
    if body.starts_with(b"\x89PNG") {
        "image/png"
    } else if body.len() >= 12 && &body[..4] == b"RIFF" && &body[8..12] == b"WEBP" {
        "image/webp"
    } else if body.starts_with(b"GIF8") {
        "image/gif"
    } else if head.windows(4).any(|w| w == b"<svg") {
        "image/svg+xml"
    } else {
        "image/jpeg"
    }
}

fn sha1_hex(s: &str) -> String {
    let mut h = Sha1::new();
    h.update(s.as_bytes());
    hex(h.finalize().as_slice())
}

fn touch(f: &std::path::Path) {
    // mark as recently used (the clean-up removes the least recently used pictures first)
    if let Ok(file) = std::fs::File::options().write(true).open(f) {
        let t = std::time::SystemTime::now();
        let _ = file.set_times(std::fs::FileTimes::new().set_accessed(t).set_modified(t));
    }
}

impl Catalog {
    fn img_dir(&self) -> PathBuf {
        self.data.join("imgcache")
    }

    fn img_cap(&self) -> u64 {
        let mb = read_json(&self.config).get("img_cache_mb").and_then(|v| v.as_i64().or_else(|| v.as_str().and_then(|s| s.trim().parse().ok()))).unwrap_or(1500);
        (mb.max(50) as u64) * 1024 * 1024
    }

    pub fn img_host_allowed(&self, url: &str) -> bool {
        match netloc(url) {
            Some(h) => h == "image.tmdb.org" || h == "assets.fanart.tv" || h == "fanart.tv" || Some(h) == netloc(&self.img_base),
            None => false,
        }
    }

    /// Delete least recently used pictures until the cache is under ~90% of its cap.
    fn img_sweep(&self) {
        let cap = self.img_cap();
        let mut files: Vec<(std::time::SystemTime, u64, PathBuf)> = vec![];
        let mut total: u64 = 0;
        if let Ok(dirs) = std::fs::read_dir(self.img_dir()) {
            for d in dirs.flatten() {
                if let Ok(inner) = std::fs::read_dir(d.path()) {
                    for f in inner.flatten() {
                        if let Ok(md) = f.metadata() {
                            if md.is_file() {
                                files.push((md.accessed().or_else(|_| md.modified()).unwrap_or(std::time::UNIX_EPOCH), md.len(), f.path()));
                                total += md.len();
                            }
                        }
                    }
                }
            }
        }
        if total > cap {
            files.sort();
            for (_, size, f) in files {
                if (total as f64) <= cap as f64 * 0.9 {
                    break;
                }
                if std::fs::remove_file(&f).is_ok() {
                    total = total.saturating_sub(size);
                }
            }
        }
        *TOTAL.lock().unwrap_or_else(|e| e.into_inner()) = Some(total);
    }

    /// (bytes, content type) from disk, or fetched once and stored. Err = the status to answer with.
    fn img_get(self: &std::sync::Arc<Self>, url: &str, h: &str) -> Result<(Vec<u8>, &'static str), u16> {
        let base = self.img_dir().join(&h[..2]).join(h);
        for (ext, ctype) in EXTS.iter() {
            let f = PathBuf::from(format!("{}{}", base.display(), ext));
            if f.is_file() {
                match std::fs::read(&f) {
                    Ok(data) => {
                        touch(&f);
                        return Ok((data, *ctype));
                    }
                    Err(_) => break,
                }
            }
        }
        let mut body: Option<Vec<u8>> = None;
        for _attempt in 0..2 {
            match agent().get(url).set("Accept", "image/avif,image/webp,image/*,*/*").set("User-Agent", "Nimbus").call() {
                Ok(r) => {
                    if r.status() != 200 {
                        return Err(502); // redirects are not followed: only the hosts above are ever contacted
                    }
                    let mut buf = vec![];
                    if r.into_reader().take(MAX_BYTES).read_to_end(&mut buf).is_ok() {
                        body = Some(buf);
                        break;
                    }
                }
                Err(ureq::Error::Status(code, _)) => return Err(if code == 404 { 404 } else { 502 }),
                Err(_) => {} // flaky Wi-Fi: one retry
            }
        }
        let body = body.ok_or(502u16)?;
        let ctype = sniff(&body);
        let ext = EXTS.iter().find(|(_, c)| *c == ctype).map(|(e, _)| *e).unwrap_or(".jpg");
        if let Some(dir) = base.parent() {
            let _ = std::fs::create_dir_all(dir);
        }
        let tmp = PathBuf::from(format!("{}.part{:?}", base.display(), std::thread::current().id()).replace(['(', ')'], ""));
        if std::fs::write(&tmp, &body).is_ok() && std::fs::rename(&tmp, PathBuf::from(format!("{}{}", base.display(), ext))).is_ok() {
            let sweep = {
                let mut t = TOTAL.lock().unwrap_or_else(|e| e.into_inner());
                match t.as_mut() {
                    Some(n) => {
                        *n += body.len() as u64;
                        *n > self.img_cap()
                    }
                    None => true,
                }
            };
            if sweep {
                let me = self.clone();
                std::thread::spawn(move || me.img_sweep());
            }
        } else {
            let _ = std::fs::remove_file(&tmp);
        }
        Ok((body, ctype))
    }

    pub fn img_serve(self: &std::sync::Arc<Self>, req: &Req) -> Resp {
        let src = crate::util::qs_first(&req.query, "u");
        if src.is_empty() || !self.img_host_allowed(&src) {
            return Resp::error(400, "Not an image Nimbus serves");
        }
        let h = sha1_hex(&src);
        let etag = format!("\"{}\"", h);
        let forever = "public, max-age=31536000, immutable";
        if req.header("if-none-match").trim() == etag {
            return Resp { status: 304, headers: vec![("ETag".into(), etag), ("Cache-Control".into(), forever.into())], body: Body::Bytes(Default::default()) };
        }
        match self.img_get(&src, &h) {
            Ok((data, ctype)) => Resp::bytes(data, ctype).with_header("Cache-Control", forever).with_header("ETag", &etag).with_header("Access-Control-Allow-Origin", "*"),
            Err(code) => Resp::error(code, "Image unavailable"),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn hosts_and_types() {
        assert_eq!(netloc("https://Image.TMDB.org/t/p/w342/a.jpg").as_deref(), Some("image.tmdb.org"));
        assert_eq!(netloc("http://127.0.0.1:9999/t/p/"), Some("127.0.0.1:9999".to_string()));
        assert_eq!(netloc("https://user@image.tmdb.org/x").as_deref(), Some("user@image.tmdb.org"));
        assert_eq!(netloc("file:///etc/passwd"), None);
        assert_eq!(netloc("https:///x"), None);
        assert_eq!(netloc("image.tmdb.org/x"), None);
        assert_eq!(sniff(b"\x89PNG\r\n"), "image/png");
        assert_eq!(sniff(b"RIFF\0\0\0\0WEBPVP8 "), "image/webp");
        assert_eq!(sniff(b"GIF89a"), "image/gif");
        assert_eq!(sniff(b"<?xml version=\"1.0\"?><svg>"), "image/svg+xml");
        assert_eq!(sniff(b"\xff\xd8\xff"), "image/jpeg");
        assert_eq!(sha1_hex("abc"), "a9993e364706816aba3e25717850c26c9cd0d89d");
    }
}
