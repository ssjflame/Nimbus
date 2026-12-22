//! Pairing codes that work from any network: the device being added only needs the code, not the server's address.
//!
//! When a pairing code is made (`POST /api/pair/start`), a short signed record is published under a key that is
//! derived from the code itself, saying "the server for this code has iroh id X". The new device derives the same
//! key from the typed code, looks the record up (`nimbus-p2p` crate, `lookup_code`) and connects to X through the
//! zero-setup tunnel (p2p.rs), where it claims the code as usual. Nothing else is in the record.
//!
//! The record lives on n0's public pkarr relay (the same service iroh already uses to find this server by its id)
//! and is served as DNS TXT under `_iroh.<key>.dns.iroh.link`. The derivation is deliberately slow (`ROUNDS`
//! SHA-256 rounds) and codes are 9 digits, so finding the live codes by trying every key is far out of reach in the
//! few minutes a code lives. Knowing a code still only gets someone as far as `/api/pair/claim`, which allows a
//! handful of wrong guesses and then locks the code out.
//!
//! Keep `derive_secret` identical to the copy in p2p-client/src/paircode.rs: the test vector below guards both.
use iroh::endpoint_info::{EndpointInfo, UserData};
use iroh::{RelayUrl, SecretKey};
use sha2::{Digest, Sha256};
use std::time::Duration;

/// Digits in a pairing code.
pub const DIGITS: usize = 9;
const ROUNDS: u32 = 50_000;
const PKARR_RELAY: &str = "https://dns.iroh.link/pkarr";
/// What the record carries before the server's iroh id.
pub const PREFIX: &str = "nimbus1:";
/// DNS TTL of the record, in seconds.
const TTL: u32 = 30;

/// "482 913-705" → "482913705"; None unless exactly `DIGITS` digits.
pub fn normalize(code: &str) -> Option<String> {
    let d: String = code.chars().filter(|c| c.is_ascii_digit()).collect();
    (d.len() == DIGITS).then_some(d)
}

/// "482913705" → "482 913 705".
pub fn display(code: &str) -> String {
    let c: Vec<char> = code.chars().collect();
    c.chunks(3).map(|g| g.iter().collect::<String>()).collect::<Vec<_>>().join(" ")
}

/// The record key for a code (`digits` already normalized).
pub fn derive_secret(digits: &str) -> SecretKey {
    let mut h: [u8; 32] = Sha256::new().chain_update(b"nimbus-paircode-v1|").chain_update(digits.as_bytes()).finalize().into();
    for _ in 0..ROUNDS {
        h = Sha256::digest(h).into();
    }
    SecretKey::from_bytes(&h)
}

fn publish(digits: &str, server_id: Option<&str>, relay: Option<&str>) -> Result<(), String> {
    let secret = derive_secret(digits);
    let mut info = EndpointInfo::new(secret.public());
    if let Some(id) = server_id {
        let ud = UserData::try_from(format!("{}{}", PREFIX, id)).map_err(|e| e.to_string())?;
        info = info.with_user_data(Some(ud));
    }
    if let Some(r) = relay.and_then(|r| r.parse::<RelayUrl>().ok()) {
        info = info.with_relay_url(r);
    }
    let packet = info.to_pkarr_signed_packet(&secret, TTL).map_err(|e| e.to_string())?;
    let url = format!("{}/{}", PKARR_RELAY, secret.public().to_z32());
    let agent = ureq::AgentBuilder::new().timeout(Duration::from_secs(10)).build();
    agent
        .put(&url)
        .set("Content-Type", "application/pkarr.org/relays#payload")
        .send_bytes(&packet.to_relay_payload())
        .map(|_| ())
        .map_err(|e| e.to_string())
}

/// Publish "this code → this server" in the background. False when there is nothing to announce (the zero-setup
/// tunnel isn't running, so a device elsewhere couldn't connect anyway).
pub fn announce(digits: &str) -> bool {
    let id = match crate::p2p::node_id() {
        Some(id) => id,
        None => return false,
    };
    if std::env::var("NIMBUS_PAIRCODE_PUBLISH").map(|v| v == "0").unwrap_or(false) {
        return false;
    }
    let relay = crate::p2p::public_info().and_then(|i| i["relays"][0].as_str().map(|s| s.to_string()));
    let digits = digits.to_string();
    std::thread::spawn(move || {
        for attempt in 0..3 {
            match publish(&digits, Some(&id), relay.as_deref()) {
                Ok(()) => return,
                Err(e) if attempt == 2 => eprintln!("pairing code: couldn't publish it for other networks: {}", e),
                Err(_) => std::thread::sleep(Duration::from_secs(2)),
            }
        }
    });
    true
}

/// Replace the record with an empty one once the code is used (best effort; it would go stale anyway).
pub fn withdraw(digits: &str) {
    if crate::p2p::node_id().is_none() {
        return;
    }
    let digits = digits.to_string();
    std::thread::spawn(move || {
        let _ = publish(&digits, None, None);
    });
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn codes() {
        assert_eq!(normalize("482 913-705").as_deref(), Some("482913705"));
        assert_eq!(normalize("482913"), None);
        assert_eq!(normalize("4829137051"), None);
        assert_eq!(display("482913705"), "482 913 705");
    }

    /// The same vector is in p2p-client/src/paircode.rs: the server and the apps must derive the same key.
    #[test]
    fn derivation_vector() {
        assert_eq!(derive_secret("123456789").public().to_string(), VECTOR);
    }

    pub const VECTOR: &str = "d7565c1d6387dafb9bb587ce18e912b1a016c774297d6f45651fb476db1cdd1a";
}
