//! nimbus-p2p-gateway --data DIR --port N --status FILE [--relay URL]… [--parent PID] [--exit-on-stdin-eof]
//!
//! The server half of zero-setup remote access for the Python server (the Rust server has this built in, see
//! ../../src/p2p.rs). It runs an iroh endpoint whose key lives in DIR/p2p.key (the same file the Rust server uses,
//! so the server id never changes when switching servers) and pipes every stream a device opens to
//! 127.0.0.1:N, a loopback listener the Python server keeps only for this. Each piped connection starts with one
//! line, `NIMBUS-P2P <device id>\r\n`, then the device's own bytes. The Python server treats these connections as
//! coming from the internet: a sign-in token is required and they never count as "this computer".
//!
//! Every two seconds the gateway writes FILE (JSON): {id, relays, alpn, pid, clients:[{id, since, path, rttMs}]}.
//! It quits by itself when the process that started it goes away.
use iroh::endpoint::{presets, Connection, RecvStream, RelayMode, SendStream};
use iroh::{Endpoint, RelayUrl, SecretKey};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, SystemTime, UNIX_EPOCH};
use tokio::io::AsyncWriteExt;

const ALPN: &[u8] = b"nimbus/http/1";

struct Client {
    n: u64,
    id: String,
    since: u64,
    conn: Connection,
}

fn now() -> u64 {
    SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_secs()).unwrap_or(0)
}

fn hex(b: &[u8]) -> String {
    b.iter().map(|x| format!("{:02x}", x)).collect()
}

fn unhex(s: &str) -> Option<Vec<u8>> {
    if s.len() % 2 != 0 {
        return None;
    }
    (0..s.len()).step_by(2).map(|i| u8::from_str_radix(s.get(i..i + 2)?, 16).ok()).collect()
}

fn load_or_create_key(data: &Path) -> Result<SecretKey, String> {
    let f = data.join("p2p.key");
    if let Ok(text) = std::fs::read_to_string(&f) {
        if let Some(bytes) = unhex(text.trim()) {
            if let Ok(arr) = <[u8; 32]>::try_from(bytes.as_slice()) {
                return Ok(SecretKey::from_bytes(&arr));
            }
        }
        return Err(format!("{} is damaged. Delete it to get a new server id (devices will need to pair again).", f.display()));
    }
    let key = SecretKey::generate();
    let tmp = data.join("p2p.key.tmp");
    std::fs::write(&tmp, hex(&key.to_bytes())).map_err(|e| e.to_string())?;
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        let _ = std::fs::set_permissions(&tmp, std::fs::Permissions::from_mode(0o600));
    }
    std::fs::rename(&tmp, &f).map_err(|e| e.to_string())?;
    Ok(key)
}

fn json_str(s: &str) -> String {
    let mut out = String::with_capacity(s.len() + 2);
    out.push('"');
    for c in s.chars() {
        match c {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            c if (c as u32) < 0x20 => out.push_str(&format!("\\u{:04x}", c as u32)),
            c => out.push(c),
        }
    }
    out.push('"');
    out
}

fn write_status(file: &Path, endpoint: &Endpoint, id: &str, custom: &[String], clients: &Mutex<Vec<Client>>, error: &str) {
    let mut relays: Vec<String> = endpoint.addr().relay_urls().map(|u| u.to_string()).collect();
    if relays.is_empty() {
        relays = custom.to_vec();
    }
    let list: Vec<String> = clients
        .lock()
        .map(|cs| {
            cs.iter()
                .map(|c| {
                    let mut path = "connecting";
                    let mut rtt = "null".to_string();
                    let paths = c.conn.paths();
                    for p in paths.iter() {
                        if p.is_selected() {
                            path = if p.is_relay() { "relay" } else { "direct" };
                            rtt = (p.rtt().as_millis() as u64).to_string();
                        }
                    }
                    format!("{{\"id\":{},\"since\":{},\"path\":\"{}\",\"rttMs\":{}}}", json_str(&c.id), c.since, path, rtt)
                })
                .collect()
        })
        .unwrap_or_default();
    let body = format!(
        "{{\"id\":{},\"relays\":[{}],\"alpn\":{},\"pid\":{},\"t\":{},\"error\":{},\"clients\":[{}]}}",
        json_str(id),
        relays.iter().map(|r| json_str(r)).collect::<Vec<_>>().join(","),
        json_str(&String::from_utf8_lossy(ALPN)),
        std::process::id(),
        now(),
        json_str(error),
        list.join(",")
    );
    let tmp = file.with_extension("tmp");
    if std::fs::write(&tmp, body).is_ok() {
        let _ = std::fs::rename(&tmp, file);
    }
}

async fn tunnel(mut send: SendStream, mut recv: RecvStream, port: u16, device: String) {
    let tcp = match tokio::net::TcpStream::connect(("127.0.0.1", port)).await {
        Ok(t) => t,
        Err(_) => return,
    };
    let _ = tcp.set_nodelay(true);
    let (mut r, mut w) = tcp.into_split();
    if w.write_all(format!("NIMBUS-P2P {}\r\n", device).as_bytes()).await.is_err() {
        return;
    }
    let up = async {
        let _ = tokio::io::copy(&mut recv, &mut w).await;
        let _ = w.shutdown().await;
    };
    let down = async {
        let _ = tokio::io::copy(&mut r, &mut send).await;
        let _ = send.finish();
    };
    tokio::join!(up, down);
}

fn fail(status: &Path, msg: &str) -> ! {
    eprintln!("nimbus-p2p-gateway: {}", msg);
    let body = format!("{{\"id\":\"\",\"relays\":[],\"pid\":{},\"t\":{},\"error\":{},\"clients\":[]}}", std::process::id(), now(), json_str(msg));
    let _ = std::fs::write(status, body);
    std::process::exit(1);
}

#[tokio::main(flavor = "multi_thread", worker_threads = 2)]
async fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let (mut data, mut status, mut port, mut relays, mut parent) = (PathBuf::new(), PathBuf::new(), 0u16, Vec::<String>::new(), 0u32);
    let mut i = 0;
    while i < args.len() {
        let v = args.get(i + 1).cloned().unwrap_or_default();
        if args[i] == "--exit-on-stdin-eof" {
            // the server holds a pipe to our stdin: when it goes away (quit, crash, any OS) so do we, so a gateway
            // never outlives its server and never runs beside the Rust core's own endpoint with the same key
            std::thread::spawn(|| {
                use std::io::Read;
                let mut buf = [0u8; 64];
                let mut stdin = std::io::stdin();
                loop {
                    match stdin.read(&mut buf) {
                        Ok(0) | Err(_) => std::process::exit(0),
                        Ok(_) => {}
                    }
                }
            });
            i += 1;
            continue;
        }
        match args[i].as_str() {
            "--data" => data = PathBuf::from(v),
            "--status" => status = PathBuf::from(v),
            "--port" => port = v.parse().unwrap_or(0),
            "--relay" => {
                if !v.trim().is_empty() {
                    relays.push(v.trim().to_string())
                }
            }
            "--parent" => parent = v.parse().unwrap_or(0),
            _ => {
                eprintln!("usage: nimbus-p2p-gateway --data DIR --port N --status FILE [--relay URL]... [--parent PID] [--exit-on-stdin-eof]");
                std::process::exit(2);
            }
        }
        i += 2;
    }
    if data.as_os_str().is_empty() || status.as_os_str().is_empty() || port == 0 {
        eprintln!("usage: nimbus-p2p-gateway --data DIR --port N --status FILE [--relay URL]... [--parent PID] [--exit-on-stdin-eof]");
        std::process::exit(2);
    }
    let key = load_or_create_key(&data).unwrap_or_else(|e| fail(&status, &e));
    let mut builder = Endpoint::builder(presets::N0).secret_key(key).alpns(vec![ALPN.to_vec()]);
    let mut custom: Vec<RelayUrl> = vec![];
    for r in &relays {
        match r.parse::<RelayUrl>() {
            Ok(u) => custom.push(u),
            Err(_) => fail(&status, &format!("'{}' is not a relay address (expected https://…)", r)),
        }
    }
    if !custom.is_empty() {
        builder = builder.relay_mode(RelayMode::custom(custom));
    }
    let endpoint = match builder.bind().await {
        Ok(e) => e,
        Err(e) => fail(&status, &format!("Couldn't start the direct-connection service: {}", e)),
    };
    let id = endpoint.id().to_string();
    println!("nimbus-p2p-gateway: id {}", id);
    let clients: Arc<Mutex<Vec<Client>>> = Arc::new(Mutex::new(vec![]));
    let counter = Arc::new(AtomicU64::new(1));

    // status file + parent watch
    {
        let (endpoint, id, clients, status, relays) = (endpoint.clone(), id.clone(), clients.clone(), status.clone(), relays.clone());
        tokio::spawn(async move {
            loop {
                write_status(&status, &endpoint, &id, &relays, &clients, "");
                #[cfg(unix)]
                {
                    if parent != 0 && std::os::unix::process::parent_id() != parent {
                        let _ = std::fs::remove_file(&status);
                        std::process::exit(0);
                    }
                }
                tokio::time::sleep(Duration::from_secs(2)).await;
            }
        });
    }

    while let Some(incoming) = endpoint.accept().await {
        let (clients, counter) = (clients.clone(), counter.clone());
        tokio::spawn(async move {
            let conn = match incoming.await {
                Ok(c) => c,
                Err(_) => return,
            };
            let n = counter.fetch_add(1, Ordering::Relaxed);
            let device = conn.remote_id().to_string();
            if let Ok(mut cs) = clients.lock() {
                cs.push(Client { n, id: device.clone(), since: now(), conn: conn.clone() });
            }
            while let Ok((send, recv)) = conn.accept_bi().await {
                tokio::spawn(tunnel(send, recv, port, device.clone()));
            }
            if let Ok(mut cs) = clients.lock() {
                cs.retain(|c| c.n != n);
            }
        });
    }
}
