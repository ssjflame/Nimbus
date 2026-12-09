//! Ask for network permission when the app starts, not halfway through a watch party: guests on the same network
//! connect straight to this computer's server, and the OS asks the first time the app uses the local network.
//! - Windows: listening on all interfaces shows the "Allow Nimbus on private networks" firewall prompt (the installer
//!   runs per user, without admin rights, so it cannot add a firewall rule itself).
//! - macOS: the first local-network packet shows the Local Network prompt (NSLocalNetworkUsageDescription in Info.plist).
//! - Linux: no prompt exists; nothing to do.
use std::net::{TcpListener, UdpSocket};
use std::time::Duration;

pub fn request() {
    if cfg!(target_os = "linux") {
        return;
    }
    std::thread::spawn(|| {
        let l = TcpListener::bind(("0.0.0.0", 0)).ok();
        if let Ok(u) = UdpSocket::bind(("0.0.0.0", 0)) {
            // an mDNS query for our own service: harmless, and it is what macOS asks permission for
            let q: [u8; 12] = [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0];
            let _ = u.send_to(&q, ("224.0.0.251", 5353));
        }
        // keep the listener open long enough for Windows to notice it and show its prompt
        std::thread::sleep(Duration::from_secs(5));
        drop(l);
    });
}
