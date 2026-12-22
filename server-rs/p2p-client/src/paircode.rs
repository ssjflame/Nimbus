//! Find a Nimbus server from a pairing code alone (see ../../src/paircode.rs for the server half).
//!
//! The server publishes "the server for this code has iroh id X" under a key derived from the code; this side
//! derives the same key, fetches the record over HTTPS from the pkarr relay (DNS is the fallback) and returns X,
//! ready for `start`. HTTPS first because a "not found" DNS answer gets cached by routers and ISPs: one lookup a
//! moment too early would make the code look dead for minutes. Keep `derive_secret` identical to the server's
//! copy: the test vector guards both.
use iroh::address_lookup::PkarrRelayClient;
use iroh::dns::DnsResolver;
use iroh::endpoint_info::EndpointInfo;
use iroh::tls::{default_provider, CaTlsConfig};
use iroh::SecretKey;
use sha2::{Digest, Sha256};
use std::time::Duration;

pub const DIGITS: usize = 9;
const ROUNDS: u32 = 50_000;
const ORIGIN: &str = "dns.iroh.link.";
const PKARR_RELAY: &str = "https://dns.iroh.link/pkarr";
const PREFIX: &str = "nimbus1:";

/// "482 913-705" → "482913705"; None unless exactly nine digits.
pub fn normalize(code: &str) -> Option<String> {
    let d: String = code.chars().filter(|c| c.is_ascii_digit()).collect();
    (d.len() == DIGITS).then_some(d)
}

pub fn derive_secret(digits: &str) -> SecretKey {
    let mut h: [u8; 32] = Sha256::new().chain_update(b"nimbus-paircode-v1|").chain_update(digits.as_bytes()).finalize().into();
    for _ in 0..ROUNDS {
        h = Sha256::digest(h).into();
    }
    SecretKey::from_bytes(&h)
}

/// The server behind a pairing code: (iroh id, relay address if the record has one). Retries for a few seconds,
/// since the record may only just have been published.
pub async fn lookup_code(code: &str) -> Result<(String, Option<String>), String> {
    let digits = normalize(code).ok_or_else(|| "A pairing code has 9 digits.".to_string())?;
    let key = derive_secret(&digits).public();
    let resolver = DnsResolver::new();
    let https = CaTlsConfig::embedded()
        .client_config(default_provider())
        .ok()
        .and_then(|tls| Some(PkarrRelayClient::new(PKARR_RELAY.parse().ok()?, tls, resolver.clone())));
    let mut used = false;
    for wait in [0u64, 2, 3, 5] {
        if wait > 0 {
            tokio::time::sleep(Duration::from_secs(wait)).await;
            resolver.clear_cache();
        }
        let mut info: Option<EndpointInfo> = None;
        if let Some(c) = &https {
            if let Ok(Ok(packet)) = tokio::time::timeout(Duration::from_secs(8), c.resolve(key)).await {
                info = EndpointInfo::from_pkarr_signed_packet(&packet).ok();
            }
        }
        if info.is_none() {
            info = resolver.lookup_endpoint_by_id(&key, ORIGIN).await.ok();
        }
        if let Some(info) = info {
            let id = info.user_data().map(|u| u.to_string()).unwrap_or_default();
            if let Some(id) = id.strip_prefix(PREFIX).filter(|s| !s.is_empty()) {
                let relay = info.relay_urls().next().map(|r| r.to_string());
                return Ok((id.to_string(), relay));
            }
            used = true;
        }
    }
    if used {
        return Err("That code has been used already. Make a new one.".into());
    }
    Err("No server has that code right now. Check the digits, or make a new code (they last 5 minutes).".into())
}

#[cfg(test)]
mod tests {
    use super::*;

    /// The same vector is in ../../src/paircode.rs.
    #[test]
    fn derivation_vector() {
        assert_eq!(derive_secret("123456789").public().to_string(), VECTOR);
    }

    pub const VECTOR: &str = "d7565c1d6387dafb9bb587ce18e912b1a016c774297d6f45651fb476db1cdd1a";

    #[test]
    fn codes() {
        assert_eq!(normalize("482 913 705").as_deref(), Some("482913705"));
        assert_eq!(normalize("482913"), None);
    }
}
