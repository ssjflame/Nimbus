//! Is the internet (TMDB) reachable? Port of `_net_loop` / `net_online` / `net_probe` in server.py: a background thread
//! makes a 2 s TCP connection to TMDB's host once a minute (every 15 s while offline), so no request ever waits on a
//! dead connection. `/api/status` reports the last result as "online".

use std::net::{TcpStream, ToSocketAddrs};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::time::Duration;

static OK: AtomicBool = AtomicBool::new(true);
static CHECKED: AtomicU64 = AtomicU64::new(0);
static STARTED: AtomicBool = AtomicBool::new(false);
const NET_TTL: u64 = 60;

fn probe_host() -> (String, u16) {
    host_of(&std::env::var("TMDB_BASE").ok().filter(|s| !s.is_empty()).unwrap_or_else(|| "https://api.themoviedb.org/3".into()))
}

fn host_of(base: &str) -> (String, u16) {
    let https = base.starts_with("https");
    let rest = base.split("://").nth(1).unwrap_or("api.themoviedb.org");
    let hostport = rest.split('/').next().unwrap_or("api.themoviedb.org");
    match hostport.rsplit_once(':') {
        Some((h, p)) if !h.is_empty() && p.parse::<u16>().is_ok() => (h.to_string(), p.parse().unwrap_or(443)),
        _ => (if hostport.is_empty() { "api.themoviedb.org".into() } else { hostport.to_string() }, if https { 443 } else { 80 }),
    }
}

/// net_probe in server.py: NIMBUS_OFFLINE / NIMBUS_OFFLINE_FLAG (tests) say offline; otherwise a 2 s TCP connect.
pub fn probe() -> bool {
    if std::env::var("NIMBUS_OFFLINE").map(|v| !v.is_empty()).unwrap_or(false) {
        return false;
    }
    if let Ok(flag) = std::env::var("NIMBUS_OFFLINE_FLAG") {
        if !flag.is_empty() && std::path::Path::new(&flag).exists() {
            return false;
        }
    }
    let (host, port) = probe_host();
    let addrs = match (host.as_str(), port).to_socket_addrs() {
        Ok(a) => a.collect::<Vec<_>>(),
        Err(_) => return false,
    };
    addrs.iter().any(|a| TcpStream::connect_timeout(a, Duration::from_secs(2)).is_ok())
}

fn now() -> u64 {
    std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map(|d| d.as_secs()).unwrap_or(0)
}

/// Start the background probe (once).
pub fn start() {
    if STARTED.swap(true, Ordering::SeqCst) {
        return;
    }
    let _ = std::thread::Builder::new().name("net-monitor".into()).spawn(|| loop {
        let ok = probe();
        OK.store(ok, Ordering::SeqCst);
        CHECKED.store(now(), Ordering::SeqCst);
        loop {
            std::thread::sleep(Duration::from_secs(1));
            let wait = if OK.load(Ordering::SeqCst) { NET_TTL } else { 15 };
            if now().saturating_sub(CHECKED.load(Ordering::SeqCst)) >= wait {
                break;
            }
        }
    });
}

/// The last background result (never blocks).
pub fn online() -> bool {
    if !STARTED.load(Ordering::SeqCst) {
        start();
    }
    OK.load(Ordering::SeqCst)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn host_from_base() {
        assert_eq!(host_of("http://127.0.0.1:8899/3"), ("127.0.0.1".to_string(), 8899));
        assert_eq!(host_of("https://api.themoviedb.org/3"), ("api.themoviedb.org".to_string(), 443));
        assert_eq!(host_of("http://example.org/3"), ("example.org".to_string(), 80));
    }
}
