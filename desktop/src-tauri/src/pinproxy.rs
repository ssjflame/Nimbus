//! Home-network HTTPS for the desktop app's window.
//!
//! The Nimbus servers listen on the home network with a self-signed certificate whose SHA-256 the apps pin (it comes
//! in the pairing link and in `/api/auth/state`). The system webview can't pin a self-signed certificate, so the app
//! runs a small proxy on `http://127.0.0.1:<port>` for each https address: the window talks plain HTTP to this
//! computer only, and every connection is carried to the server over TLS that is accepted only when the server shows
//! exactly the pinned certificate (and proves it holds its key). Bytes are relayed as they are, so keep-alive, range
//! requests and long streams behave exactly as they would directly.
use rustls::client::danger::{HandshakeSignatureValid, ServerCertVerified, ServerCertVerifier};
use rustls::crypto::CryptoProvider;
use rustls::pki_types::{CertificateDer, ServerName, UnixTime};
use rustls::{ClientConfig, ClientConnection, DigitallySignedStruct, SignatureScheme};
use std::collections::HashMap;
use std::io::{Read, Write};
use std::net::{Shutdown, TcpListener, TcpStream, ToSocketAddrs};
use std::sync::{Arc, Mutex, OnceLock};
use std::time::Duration;

#[derive(Debug)]
struct Pin {
    want: Vec<u8>,
    provider: Arc<CryptoProvider>,
}

impl ServerCertVerifier for Pin {
    fn verify_server_cert(&self, end_entity: &CertificateDer<'_>, _intermediates: &[CertificateDer<'_>], _name: &ServerName<'_>, _ocsp: &[u8], _now: UnixTime) -> Result<ServerCertVerified, rustls::Error> {
        let got = ring::digest::digest(&ring::digest::SHA256, end_entity.as_ref());
        let got = got.as_ref();
        // constant time: the fingerprint isn't secret, but there's no reason to leak how much of it matched
        let same = got.len() == self.want.len() && got.iter().zip(self.want.iter()).fold(0u8, |a, (x, y)| a | (x ^ y)) == 0;
        if same {
            Ok(ServerCertVerified::assertion())
        } else {
            Err(rustls::Error::General("the server's certificate isn't the one this app paired with".into()))
        }
    }

    fn verify_tls12_signature(&self, message: &[u8], cert: &CertificateDer<'_>, dss: &DigitallySignedStruct) -> Result<HandshakeSignatureValid, rustls::Error> {
        rustls::crypto::verify_tls12_signature(message, cert, dss, &self.provider.signature_verification_algorithms)
    }

    fn verify_tls13_signature(&self, message: &[u8], cert: &CertificateDer<'_>, dss: &DigitallySignedStruct) -> Result<HandshakeSignatureValid, rustls::Error> {
        rustls::crypto::verify_tls13_signature(message, cert, dss, &self.provider.signature_verification_algorithms)
    }

    fn supported_verify_schemes(&self) -> Vec<SignatureScheme> {
        self.provider.signature_verification_algorithms.supported_schemes()
    }
}

fn hex_bytes(fp: &str) -> Option<Vec<u8>> {
    let fp = crate::rules::clean_fp(fp);
    if fp.is_empty() {
        return None;
    }
    (0..32).map(|i| u8::from_str_radix(&fp[i * 2..i * 2 + 2], 16).ok()).collect()
}

/// TLS settings that accept only the certificate with this fingerprint.
pub fn client_config(fp: &str) -> Option<Arc<ClientConfig>> {
    let want = hex_bytes(fp)?;
    let provider = Arc::new(rustls::crypto::ring::default_provider());
    let cfg = ClientConfig::builder_with_provider(provider.clone())
        .with_safe_default_protocol_versions()
        .ok()?
        .dangerous()
        .with_custom_certificate_verifier(Arc::new(Pin { want, provider }))
        .with_no_client_auth();
    Some(Arc::new(cfg))
}

struct Target {
    host: String,
    port: u16,
    cfg: Arc<ClientConfig>,
}

/// Open a TLS connection to the server, checked against the pin, with the handshake done.
fn dial(t: &Target) -> std::io::Result<(TcpStream, ClientConnection)> {
    let host = t.host.trim_start_matches('[').trim_end_matches(']');
    let addr = (host, t.port).to_socket_addrs()?.next().ok_or_else(|| std::io::Error::other("no address"))?;
    let mut tcp = TcpStream::connect_timeout(&addr, Duration::from_secs(5))?;
    let _ = tcp.set_nodelay(true);
    let name = ServerName::try_from(host.to_string()).map_err(|_| std::io::Error::other("bad host"))?;
    let mut conn = ClientConnection::new(t.cfg.clone(), name).map_err(std::io::Error::other)?;
    tcp.set_read_timeout(Some(Duration::from_secs(8)))?;
    while conn.is_handshaking() {
        conn.complete_io(&mut tcp)?;
    }
    tcp.set_read_timeout(None)?;
    conn.set_buffer_limit(None); // the relay flushes after every write; never refuse part of one
    Ok((tcp, conn))
}

/// Write whatever TLS records `conn` has queued. `conn` is locked while the records are taken out, and the socket
/// write lock is taken before `conn` is let go, so records from the two directions reach the socket in order without
/// a slow socket ever blocking the other direction's reads.
fn flush(conn: &Mutex<ClientConnection>, out: &Mutex<TcpStream>) -> std::io::Result<()> {
    let mut c = conn.lock().map_err(|_| std::io::Error::other("poisoned"))?;
    if !c.wants_write() {
        return Ok(());
    }
    let mut buf = Vec::with_capacity(32 * 1024);
    while c.wants_write() {
        c.write_tls(&mut buf)?;
    }
    let mut o = out.lock().map_err(|_| std::io::Error::other("poisoned"))?;
    drop(c);
    o.write_all(&buf)
}

/// Carry one window connection to the server and back until either side closes.
fn relay(mut client: TcpStream, t: Arc<Target>) {
    let _ = client.set_nodelay(true);
    let (tcp, conn) = match dial(&t) {
        Ok(x) => x,
        Err(_) => {
            let _ = client.write_all(b"HTTP/1.1 502 Bad Gateway\r\nContent-Type: text/plain\r\nContent-Length: 46\r\nConnection: close\r\n\r\nCouldn't reach the server securely (see logs).");
            return;
        }
    };
    let (Ok(up_read), Ok(client_read), Ok(ctl)) = (tcp.try_clone(), client.try_clone(), tcp.try_clone()) else { return };
    let conn = Arc::new(Mutex::new(conn));
    let out = Arc::new(Mutex::new(tcp));

    // window -> server
    let (conn2, out2) = (conn.clone(), out.clone());
    let up = std::thread::spawn(move || {
        let mut client_read = client_read;
        let mut buf = vec![0u8; 64 * 1024];
        loop {
            let n = match client_read.read(&mut buf) {
                Ok(0) | Err(_) => break,
                Ok(n) => n,
            };
            let ok = conn2.lock().map(|mut c| c.writer().write_all(&buf[..n]).is_ok()).unwrap_or(false);
            if !ok || flush(&conn2, &out2).is_err() {
                break;
            }
        }
        if let Ok(mut c) = conn2.lock() {
            c.send_close_notify();
        }
        let _ = flush(&conn2, &out2);
        if let Ok(o) = out2.lock() {
            let _ = o.shutdown(Shutdown::Write);
        }
    });
    let ctl2 = client.try_clone().ok();

    // server -> window
    let mut up_read = up_read;
    let mut raw = vec![0u8; 64 * 1024];
    let mut plain = vec![0u8; 64 * 1024];
    'outer: loop {
        let n = match up_read.read(&mut raw) {
            Ok(0) | Err(_) => break,
            Ok(n) => n,
        };
        let mut chunks: Vec<Vec<u8>> = Vec::new();
        let mut closed = false;
        {
            let Ok(mut c) = conn.lock() else { break };
            let mut rd = &raw[..n];
            while !rd.is_empty() {
                if c.read_tls(&mut rd).is_err() || c.process_new_packets().is_err() {
                    break 'outer;
                }
                loop {
                    match c.reader().read(&mut plain) {
                        Ok(0) => {
                            closed = true;
                            break;
                        }
                        Ok(k) => chunks.push(plain[..k].to_vec()),
                        Err(e) if e.kind() == std::io::ErrorKind::WouldBlock => break,
                        Err(_) => break 'outer,
                    }
                }
            }
        }
        if flush(&conn, &out).is_err() {
            break;
        }
        for ch in &chunks {
            if client.write_all(ch).is_err() {
                break 'outer;
            }
        }
        if closed {
            break;
        }
    }
    // either side is done: close both sockets (without taking the write lock, which a stuck write may hold) so the
    // other direction's thread wakes up and ends too
    let _ = ctl.shutdown(Shutdown::Both);
    if let Some(c) = ctl2 {
        let _ = c.shutdown(Shutdown::Both);
    }
    let _ = up.join();
}

fn listen(port: u16) -> Option<TcpListener> {
    if port != 0 {
        if let Ok(l) = TcpListener::bind(("127.0.0.1", port)) {
            return Some(l);
        }
    }
    TcpListener::bind(("127.0.0.1", 0)).ok()
}

fn running() -> &'static Mutex<HashMap<String, u16>> {
    static R: OnceLock<Mutex<HashMap<String, u16>>> = OnceLock::new();
    R.get_or_init(|| Mutex::new(HashMap::new()))
}

/// The local origin (`http://127.0.0.1:<port>`) that reaches `upstream` (an `https://host:port` address) over TLS
/// pinned to `fp`; started on first use and kept for the rest of the run. None when `upstream` isn't https or the
/// fingerprint isn't a SHA-256.
pub fn origin_for(upstream: &str, fp: &str) -> Option<String> {
    let u = url::Url::parse(upstream).ok()?;
    if u.scheme() != "https" {
        return None;
    }
    let host = u.host_str()?.to_string();
    let port = u.port_or_known_default()?;
    let fp = crate::rules::clean_fp(fp);
    let cfg = client_config(&fp)?;
    let key = format!("{}|{}", upstream, fp);
    let mut map = running().lock().ok()?;
    if let Some(p) = map.get(&key) {
        return Some(format!("http://127.0.0.1:{}", p));
    }
    let listener = listen(crate::rules::pin_port(upstream, &fp))?;
    let local = listener.local_addr().ok()?.port();
    let target = Arc::new(Target { host, port, cfg });
    std::thread::spawn(move || {
        for c in listener.incoming() {
            let Ok(c) = c else { continue };
            // only this computer may use the proxy (it is bound to 127.0.0.1, this is belt and braces)
            if !c.peer_addr().map(|a| a.ip().is_loopback()).unwrap_or(false) {
                continue;
            }
            let t = target.clone();
            std::thread::spawn(move || relay(c, t));
        }
    });
    map.insert(key, local);
    Some(format!("http://127.0.0.1:{}", local))
}

/// Is this local origin one of the pinned-TLS proxies? (Then the window is on an encrypted way in.)
#[cfg_attr(not(test), allow(dead_code))]
pub fn is_proxy(base: &str) -> bool {
    running().lock().map(|m| m.values().any(|p| base == format!("http://127.0.0.1:{}", p))).unwrap_or(false)
}

#[cfg(test)]
mod tests {
    use super::*;
    use rustls::pki_types::{PrivateKeyDer, PrivatePkcs8KeyDer};
    use rustls::{ServerConfig, ServerConnection, StreamOwned};

    const CERT: &[u8] = include_bytes!("../tests/fixtures/test-cert.der");
    const KEY: &[u8] = include_bytes!("../tests/fixtures/test-key.pk8.der");
    const FP: &str = "e9389a8fd459488ca054067fae7e03aaeede1f89a405f6328c091d3e7369d739";

    /// A tiny HTTPS server with the fixture certificate: `/big` answers 3 MB, `/echo` echoes the request body, anything
    /// else answers its path; keep-alive is honoured.
    fn tls_server() -> u16 {
        let provider = Arc::new(rustls::crypto::ring::default_provider());
        let cfg = ServerConfig::builder_with_provider(provider)
            .with_safe_default_protocol_versions()
            .unwrap()
            .with_no_client_auth()
            .with_single_cert(vec![CertificateDer::from(CERT.to_vec())], PrivateKeyDer::Pkcs8(PrivatePkcs8KeyDer::from(KEY.to_vec())))
            .unwrap();
        let cfg = Arc::new(cfg);
        let l = TcpListener::bind(("127.0.0.1", 0)).unwrap();
        let port = l.local_addr().unwrap().port();
        std::thread::spawn(move || {
            for s in l.incoming().flatten() {
                let cfg = cfg.clone();
                std::thread::spawn(move || {
                    let conn = ServerConnection::new(cfg).unwrap();
                    let mut s = StreamOwned::new(conn, s);
                    loop {
                        // read one request: headers, then Content-Length bytes
                        let mut head = Vec::new();
                        let mut b = [0u8; 1];
                        while !head.ends_with(b"\r\n\r\n") {
                            match s.read(&mut b) {
                                Ok(1) => head.push(b[0]),
                                _ => return,
                            }
                        }
                        let text = String::from_utf8_lossy(&head).to_string();
                        let path = text.split_whitespace().nth(1).unwrap_or("/").to_string();
                        let len: usize = text.lines().find_map(|l| l.to_ascii_lowercase().strip_prefix("content-length:").map(|v| v.trim().parse().unwrap_or(0))).unwrap_or(0);
                        let mut body = vec![0u8; len];
                        if len > 0 && s.read_exact(&mut body).is_err() {
                            return;
                        }
                        let reply: Vec<u8> = match path.as_str() {
                            "/big" => (0..3 * 1024 * 1024).map(|i| (i % 251) as u8).collect(),
                            "/echo" => body,
                            p => p.as_bytes().to_vec(),
                        };
                        let h = format!("HTTP/1.1 200 OK\r\nContent-Length: {}\r\nConnection: keep-alive\r\n\r\n", reply.len());
                        if s.write_all(h.as_bytes()).is_err() || s.write_all(&reply).is_err() || s.flush().is_err() {
                            return;
                        }
                    }
                });
            }
        });
        port
    }

    #[test]
    fn pinned_proxy_carries_requests() {
        let port = tls_server();
        let up = format!("https://127.0.0.1:{}", port);
        let base = origin_for(&up, &FP.to_uppercase()).expect("proxy");
        assert!(base.starts_with("http://127.0.0.1:"));
        assert!(is_proxy(&base));
        assert_eq!(origin_for(&up, FP).as_deref(), Some(base.as_str()), "same proxy reused");
        let agent = ureq::AgentBuilder::new().timeout(Duration::from_secs(10)).build();
        // several requests on one kept-alive connection
        for p in ["/api/ping", "/a", "/b"] {
            assert_eq!(agent.get(&format!("{}{}", base, p)).call().unwrap().into_string().unwrap(), p);
        }
        // a big answer arrives whole
        let mut big = Vec::new();
        agent.get(&format!("{}/big", base)).call().unwrap().into_reader().read_to_end(&mut big).unwrap();
        assert_eq!(big.len(), 3 * 1024 * 1024);
        assert!(big.iter().enumerate().all(|(i, b)| *b == (i % 251) as u8));
        // a request body goes up whole
        let body: Vec<u8> = (0..700_000).map(|i| (i % 13) as u8).collect();
        let back = agent.post(&format!("{}/echo", base)).send_bytes(&body).unwrap();
        let mut got = Vec::new();
        back.into_reader().read_to_end(&mut got).unwrap();
        assert_eq!(got, body);
    }

    #[test]
    fn wrong_fingerprint_is_refused() {
        let port = tls_server();
        let up = format!("https://127.0.0.1:{}", port);
        let wrong = "0".repeat(64);
        let base = origin_for(&up, &wrong).expect("proxy starts");
        let agent = ureq::AgentBuilder::new().timeout(Duration::from_secs(10)).build();
        match agent.get(&format!("{}/api/ping", base)).call() {
            Err(ureq::Error::Status(502, _)) => {}
            other => panic!("expected 502, got {:?}", other.map(|r| r.status())),
        }
    }

    #[test]
    fn only_https_and_real_fingerprints() {
        assert!(origin_for("http://127.0.0.1:1", FP).is_none());
        assert!(origin_for("https://127.0.0.1:1", "abcd").is_none());
    }
}
