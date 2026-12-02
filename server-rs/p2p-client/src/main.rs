//! nimbus-p2p-proxy <server-id> [--relay URL] [--port N] [--exit-on-stdin-eof]
//! --exit-on-stdin-eof: quit when stdin closes (the Mac app holds a pipe, so the proxy never outlives it).
//! Opens http://127.0.0.1:N and tunnels it to that Nimbus server over iroh. For testing and for desktop use.
fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let mut id = String::new();
    let mut relay = String::new();
    let mut port: u16 = 0;
    let mut exit_on_eof = false;
    let mut i = 0;
    while i < args.len() {
        match args[i].as_str() {
            "--relay" => {
                relay = args.get(i + 1).cloned().unwrap_or_default();
                i += 1;
            }
            "--port" => {
                port = args.get(i + 1).and_then(|p| p.parse().ok()).unwrap_or(0);
                i += 1;
            }
            "--exit-on-stdin-eof" => exit_on_eof = true,
            a => id = a.to_string(),
        }
        i += 1;
    }
    if id.is_empty() {
        eprintln!("usage: nimbus-p2p-proxy <server-id> [--relay URL] [--port N] [--exit-on-stdin-eof]");
        std::process::exit(2);
    }
    let got = nimbus_p2p::start_blocking(&id, &relay, port);
    if got < 0 {
        eprintln!("{}", nimbus_p2p::last_error());
        std::process::exit(1);
    }
    println!("listening on http://127.0.0.1:{}", got);
    if exit_on_eof {
        std::thread::spawn(|| {
            use std::io::Read;
            let mut buf = [0u8; 256];
            let mut stdin = std::io::stdin();
            loop {
                match stdin.read(&mut buf) {
                    Ok(0) | Err(_) => std::process::exit(0),
                    Ok(_) => {}
                }
            }
        });
    }
    loop {
        std::thread::sleep(std::time::Duration::from_secs(5));
        println!("{}", nimbus_p2p::status_json());
    }
}
