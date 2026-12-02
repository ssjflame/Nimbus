//! Pure rules: what the bridge accepts. No Tauri types here so they are easy to test.
use url::Url;

/// `scheme://host:port` of an address, lower-cased, with the default port filled in.
pub fn origin_of(u: &str) -> Option<String> {
    let url = Url::parse(u).ok()?;
    let scheme = url.scheme().to_ascii_lowercase();
    if scheme != "http" && scheme != "https" {
        return None;
    }
    let host = url.host_str()?.to_ascii_lowercase();
    let port = url.port_or_known_default()?;
    Some(format!("{}://{}:{}", scheme, host, port))
}

/// May the app window go to `url`? The bundled start page and its internal schemes, the trusted Nimbus origins, and
/// YouTube embeds (trailers load in iframes, and some platforms report iframe loads here too). Nothing else.
pub fn navigation_allowed(url: &str, trusted: &[String]) -> bool {
    let lower = url.to_ascii_lowercase();
    if ["tauri:", "asset:", "about:", "blob:", "data:", "ipc:"].iter().any(|p| lower.starts_with(p)) {
        return true;
    }
    if lower.starts_with("http://tauri.localhost") || lower.starts_with("https://tauri.localhost") {
        return true;
    }
    if origin_allowed(url, trusted) {
        return true;
    }
    match origin_of(url) {
        Some(o) => {
            let host = o.split("://").nth(1).unwrap_or("").rsplit_once(':').map(|(h, _)| h).unwrap_or("");
            o.starts_with("https://")
                && ["www.youtube.com", "youtube.com", "www.youtube-nocookie.com", "youtube-nocookie.com", "m.youtube.com"].contains(&host)
        }
        None => false,
    }
}

/// Is `page` (the address the message came from) one of the origins the app trusts right now?
pub fn origin_allowed(page: &str, trusted: &[String]) -> bool {
    match origin_of(page) {
        Some(o) => trusted.iter().any(|t| origin_of(t).as_deref() == Some(o.as_str())),
        None => false,
    }
}

/// The bundled start page: `tauri://localhost` (Linux) or `http(s)://tauri.localhost` (Windows).
pub fn is_bundled_page(page: &str) -> bool {
    match Url::parse(page) {
        Ok(u) => (u.scheme() == "tauri" && u.host_str() == Some("localhost")) || ((u.scheme() == "http" || u.scheme() == "https") && u.host_str() == Some("tauri.localhost")),
        Err(_) => false,
    }
}

/// Links the app will hand to the system browser: plain http(s) only, no credentials inside.
pub fn safe_web_link(u: &str) -> Option<String> {
    if u.len() > 4096 || u.chars().any(|c| c.is_control() || c == ' ') {
        return None;
    }
    let url = Url::parse(u).ok()?;
    if (url.scheme() != "http" && url.scheme() != "https") || url.host_str().is_none() {
        return None;
    }
    if !url.username().is_empty() || url.password().is_some() {
        return None;
    }
    Some(url.to_string())
}

/// `magnet:?xt=urn:btih:<40 hex | 32 base32>` or `urn:btmh:<multihash hex>` — nothing else is passed on.
pub fn safe_magnet(m: &str) -> bool {
    if m.len() > 8192 || m.chars().any(|c| c.is_control() || c.is_whitespace()) {
        return false;
    }
    let rest = match m.strip_prefix("magnet:?") {
        Some(r) => r,
        None => return false,
    };
    rest.split('&').any(|kv| {
        let low = kv.to_ascii_lowercase();
        if let Some(h) = low.strip_prefix("xt=urn:btih:") {
            (h.len() == 40 && h.chars().all(|c| c.is_ascii_hexdigit())) || (h.len() == 32 && h.chars().all(|c| c.is_ascii_alphanumeric()))
        } else if let Some(h) = low.strip_prefix("xt=urn:btmh:") {
            h.len() >= 40 && h.len() <= 140 && h.chars().all(|c| c.is_ascii_hexdigit())
        } else {
            false
        }
    })
}

/// A server address typed or scanned by the user: http(s), a host, no credentials, no query. Returns the base without
/// a trailing slash.
pub fn server_base(u: &str) -> Option<String> {
    let mut s = u.trim().to_string();
    if !s.contains("://") {
        s = format!("http://{}", s);
    }
    let url = Url::parse(&s).ok()?;
    if (url.scheme() != "http" && url.scheme() != "https") || url.host_str().is_none() {
        return None;
    }
    if !url.username().is_empty() || url.password().is_some() || url.query().is_some() || url.fragment().is_some() {
        return None;
    }
    let mut base = format!("{}://{}", url.scheme(), url.host_str()?);
    if let Some(p) = url.port() {
        base.push_str(&format!(":{}", p));
    }
    let path = url.path().trim_end_matches('/');
    if !path.is_empty() {
        base.push_str(path);
    }
    Some(base)
}

/// `nimbus://pair?u=<urls,comma separated>&c=<code>&s=<server id>&f=<fingerprint>&n=<p2p id>`
pub struct PairLink {
    pub urls: Vec<String>,
    pub code: String,
    pub server: String,
    pub fingerprint: String,
    /// The server's zero-setup remote-access id (iroh), when it has one: enough to connect from anywhere.
    pub p2p: String,
}

pub fn parse_pair_link(link: &str) -> Option<PairLink> {
    let url = Url::parse(link.trim()).ok()?;
    if url.scheme() != "nimbus" {
        return None;
    }
    let is_pair = url.host_str() == Some("pair") || url.path().trim_matches('/') == "pair";
    if !is_pair {
        return None;
    }
    let mut out = PairLink { urls: vec![], code: String::new(), server: String::new(), fingerprint: String::new(), p2p: String::new() };
    for (k, v) in url.query_pairs() {
        match k.as_ref() {
            "u" => out.urls = v.split(',').filter_map(server_base).collect(),
            "c" => out.code = v.chars().filter(|c| c.is_ascii_digit()).take(6).collect(),
            "s" => out.server = v.chars().filter(|c| c.is_ascii_alphanumeric() || *c == '-' || *c == '_').take(64).collect(),
            "f" => out.fingerprint = v.chars().filter(|c| c.is_ascii_hexdigit()).take(64).collect(),
            "n" => out.p2p = clean_p2p_id(&v),
            _ => {}
        }
    }
    if out.urls.is_empty() && out.p2p.is_empty() {
        return None;
    }
    Some(out)
}

/// A remote-access id as it may be used: letters and digits only (iroh ids are 52 base32 or 64 hex characters).
pub fn clean_p2p_id(v: &str) -> String {
    let t: String = v.trim().chars().filter(|c| c.is_ascii_alphanumeric()).take(80).collect();
    if t.len() >= 32 {
        t
    } else {
        String::new()
    }
}

/// The local port for the tunnel to one server: the same every time (so the sign-in cookie for
/// `http://127.0.0.1:<port>` stays valid between runs), in 47100–47899.
pub fn tunnel_port(p2p: &str) -> u16 {
    let mut h: u32 = 0x811c_9dc5;
    for b in p2p.bytes() {
        h ^= b as u32;
        h = h.wrapping_mul(0x0100_0193);
    }
    47100 + (h % 800) as u16
}

/// A certificate fingerprint as pinned: the SHA-256 in lower-case hex (64 characters), or "" when it isn't one.
pub fn clean_fp(v: &str) -> String {
    let t: String = v.chars().filter(|c| c.is_ascii_hexdigit()).map(|c| c.to_ascii_lowercase()).collect();
    if t.len() == 64 {
        t
    } else {
        String::new()
    }
}

/// The local port of the pinned-TLS proxy to one https address of a server: the same every time for that address and
/// certificate (so the sign-in cookie for `http://127.0.0.1:<port>` keeps working between runs), in 48100–48899 -
/// clear of the tunnel's range.
pub fn pin_port(upstream: &str, fp: &str) -> u16 {
    let mut h: u32 = 0x811c_9dc5;
    for b in upstream.bytes().chain([0u8]).chain(fp.bytes()) {
        h ^= b as u32;
        h = h.wrapping_mul(0x0100_0193);
    }
    48100 + (h % 800) as u16
}

/// Addresses where plain http is still fine after a server has been seen over https: this computer and Tailscale
/// (100.64.0.0/10 or a *.ts.net name), whose traffic is already encrypted.
pub fn plain_ok(base: &str) -> bool {
    let Ok(u) = Url::parse(base) else { return false };
    match u.host() {
        Some(url::Host::Ipv4(ip)) => ip.is_loopback() || (ip.octets()[0] == 100 && (ip.octets()[1] & 0xc0) == 64),
        Some(url::Host::Ipv6(ip)) => ip.is_loopback(),
        Some(url::Host::Domain(d)) => {
            let d = d.to_ascii_lowercase();
            d == "localhost" || d.ends_with(".ts.net")
        }
        None => false,
    }
}

/// Is release tag `latest` (e.g. "v0.3.1") newer than `current` ("0.3.0")?
pub fn is_newer(latest: &str, current: &str) -> bool {
    fn parts(v: &str) -> Vec<u64> {
        v.trim().trim_start_matches('v').split('.').map(|p| p.chars().take_while(|c| c.is_ascii_digit()).collect::<String>().parse::<u64>().unwrap_or(0)).collect()
    }
    let (a, b) = (parts(latest), parts(current));
    for i in 0..a.len().max(b.len()) {
        let (x, y) = (a.get(i).copied().unwrap_or(0), b.get(i).copied().unwrap_or(0));
        if x != y {
            return x > y;
        }
    }
    false
}

/// A string as a JavaScript literal (JSON is valid JS for strings once U+2028/9 are escaped).
/// A bare file name (no folders, no "..", no drive letters): used for shader files picked by name.
pub fn plain_file_name(n: &str) -> bool {
    !n.is_empty() && n.len() <= 120 && !n.starts_with('.') && n.chars().all(|c| c.is_ascii_alphanumeric() || "-_. ".contains(c))
}

pub fn js_str(s: &str) -> String {
    serde_json::to_string(s).unwrap_or_else(|_| "\"\"".into()).replace('\u{2028}', "\\u2028").replace('\u{2029}', "\\u2029")
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn navigation() {
        let trusted = vec!["http://127.0.0.1:8317".to_string()];
        assert!(navigation_allowed("http://127.0.0.1:8317/#/home", &trusted));
        assert!(navigation_allowed("tauri://localhost/index.html", &trusted));
        assert!(navigation_allowed("http://tauri.localhost/index.html", &trusted));
        assert!(navigation_allowed("about:blank", &trusted));
        assert!(navigation_allowed("https://www.youtube-nocookie.com/embed/abc", &trusted));
        assert!(!navigation_allowed("http://127.0.0.1:9999/", &trusted));
        assert!(!navigation_allowed("https://evil.example/", &trusted));
        assert!(!navigation_allowed("http://www.youtube.com/embed/x", &trusted));
        assert!(!navigation_allowed("file:///etc/passwd", &trusted));
        assert!(!navigation_allowed("javascript:alert(1)", &trusted));
    }

    #[test]
    fn origins() {
        assert_eq!(origin_of("http://127.0.0.1:8317/#/home").as_deref(), Some("http://127.0.0.1:8317"));
        assert_eq!(origin_of("https://Example.com/x").as_deref(), Some("https://example.com:443"));
        assert_eq!(origin_of("file:///etc/passwd"), None);
        let trusted = vec!["http://127.0.0.1:8317".to_string()];
        assert!(origin_allowed("http://127.0.0.1:8317/index.html?x=1#/a", &trusted));
        assert!(!origin_allowed("http://127.0.0.1:8318/", &trusted));
        assert!(!origin_allowed("http://localhost:8317/", &trusted));
        assert!(!origin_allowed("https://www.youtube.com/embed/x", &trusted));
        assert!(!origin_allowed("about:blank", &trusted));
    }

    #[test]
    fn bundled_page() {
        assert!(is_bundled_page("tauri://localhost/index.html"));
        assert!(is_bundled_page("http://tauri.localhost/"));
        assert!(is_bundled_page("https://tauri.localhost/index.html"));
        assert!(!is_bundled_page("http://tauri.localhost.evil.example/"));
        assert!(!is_bundled_page("http://127.0.0.1:8317/"));
    }

    #[test]
    fn web_links() {
        assert!(safe_web_link("https://github.com/ssjflame/Nimbus/releases").is_some());
        assert!(safe_web_link("http://example.com/a?b=c").is_some());
        assert!(safe_web_link("file:///C:/Windows/system32/calc.exe").is_none());
        assert!(safe_web_link("javascript:alert(1)").is_none());
        assert!(safe_web_link("https://user:pw@example.com/").is_none());
        assert!(safe_web_link("https://example.com/a b").is_none());
        assert!(safe_web_link("ms-settings:").is_none());
    }

    #[test]
    fn magnets() {
        assert!(safe_magnet("magnet:?xt=urn:btih:0123456789abcdef0123456789abcdef01234567&dn=Film"));
        assert!(safe_magnet("magnet:?dn=x&xt=urn:btih:ABCDEFGHIJKLMNOPQRSTUVWXYZ234567"));
        assert!(!safe_magnet("magnet:?xt=urn:btih:short"));
        assert!(!safe_magnet("magnet:?dn=only-a-name"));
        assert!(!safe_magnet("http://example.com/?xt=urn:btih:0123456789abcdef0123456789abcdef01234567"));
        assert!(!safe_magnet("magnet:?xt=urn:btih:0123456789abcdef0123456789abcdef01234567 --run"));
    }

    #[test]
    fn server_addresses() {
        assert_eq!(server_base("192.168.1.20:8080").as_deref(), Some("http://192.168.1.20:8080"));
        assert_eq!(server_base(" https://nas.example:8443/ ").as_deref(), Some("https://nas.example:8443"));
        assert_eq!(server_base("http://host/nimbus/").as_deref(), Some("http://host/nimbus"));
        assert!(server_base("ftp://host").is_none());
        assert!(server_base("http://u:p@host").is_none());
        assert!(server_base("http://host/?x=1").is_none());
    }

    #[test]
    fn pinning_rules() {
        let fp = "E9:38:9A:8F:D4:59:48:8C:A0:54:06:7F:AE:7E:03:AA:EE:DE:1F:89:A4:05:F6:32:8C:09:1D:3E:73:69:D7:39";
        assert_eq!(clean_fp(fp), "e9389a8fd459488ca054067fae7e03aaeede1f89a405f6328c091d3e7369d739");
        assert_eq!(clean_fp("AB12"), "");
        let a = pin_port("https://192.168.1.5:8443", "aa");
        assert_eq!(a, pin_port("https://192.168.1.5:8443", "aa"));
        assert!((48100..48900).contains(&a));
        assert!(plain_ok("http://127.0.0.1:8080"));
        assert!(plain_ok("http://100.101.2.3:8080"));
        assert!(plain_ok("http://mac.tail1234.ts.net:8080"));
        assert!(!plain_ok("http://192.168.1.5:8080"));
        assert!(!plain_ok("http://100.200.2.3:8080")); // outside 100.64.0.0/10
        assert!(!plain_ok("http://nas.local:8080"));
    }

    #[test]
    fn pair_links() {
        let p = parse_pair_link("nimbus://pair?u=http%3A%2F%2F192.168.1.5%3A8080,https%3A%2F%2F1.2.3.4%3A8443&c=482913&s=srv_1&f=AB12").unwrap();
        assert_eq!(p.urls, vec!["http://192.168.1.5:8080", "https://1.2.3.4:8443"]);
        assert_eq!(p.code, "482913");
        assert_eq!(p.server, "srv_1");
        assert_eq!(p.fingerprint, "AB12");
        assert!(parse_pair_link("nimbus://pair?c=123456").is_none());
        assert!(parse_pair_link("https://pair?u=http://x").is_none());
        assert!(parse_pair_link("nimbus://other?u=http://x").is_none());
        assert_eq!(p.p2p, "");
        // a link with only the remote-access id (the phone's QR when no address is reachable) still works
        let id = "b6qrnkvbrxkxjwtkx3arqx3o4qcnkrsz7bfetb6vgbrmvvcghtgq";
        let q = parse_pair_link(&format!("nimbus://pair?c=123456&n={}", id)).unwrap();
        assert!(q.urls.is_empty());
        assert_eq!(q.p2p, id);
        assert_eq!(clean_p2p_id("short"), "");
        assert_eq!(clean_p2p_id(&format!(" {}\"<x> ", id)), format!("{}x", id));
        let port = tunnel_port(id);
        assert!((47100..47900).contains(&port));
        assert_eq!(port, tunnel_port(id));
    }

    #[test]
    fn versions() {
        assert!(is_newer("v0.2.1", "0.2.0"));
        assert!(is_newer("0.10.0", "0.9.9"));
        assert!(is_newer("v1.0", "0.9.9"));
        assert!(!is_newer("v0.2.0", "0.2.0"));
        assert!(!is_newer("v0.1.9", "0.2.0"));
        assert!(!is_newer("garbage", "0.2.0"));
    }

    #[test]
    fn js_strings() {
        assert_eq!(js_str("a\"b"), "\"a\\\"b\"");
        assert_eq!(js_str("</script>").len(), "</script>".len() + 2);
    }
}
