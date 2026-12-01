//! Key agreement for linking two Nimbus devices: a bit-for-bit port of server/linkpake.py, so a Rust server and a
//! Python server can link with each other.
//!
//! * spake_* - SPAKE2 over the 2048-bit MODP group of RFC 3526 (group 14): both sides know the 6-digit code, an
//!   eavesdropper learns nothing to test guesses against.
//! * dh_*    - plain Diffie-Hellman for "Link" clicked on a device found on the home network; both screens show a
//!   4-digit check number (sas) so tampering in between shows.
use num_bigint::BigUint;
use sha2::{Digest, Sha256};
use std::sync::OnceLock;

const P_HEX: &str = concat!(
    "FFFFFFFFFFFFFFFFC90FDAA22168C234C4C6628B80DC1CD129024E088A67CC74020BBEA63B139B22514A08798E3404DD",
    "EF9519B3CD3A431B302B0A6DF25F14374FE1356D6D51C245E485B576625E7EC6F44C42E9A637ED6B0BFF5CB6F406B7ED",
    "EE386BFB5A899FA5AE9F24117C4B1FE649286651ECE45B3DC2007CB8A163BF0598DA48361C55D39A69163FA8FD24CF5F",
    "83655D23DCA3AD961C62F356208552BB9ED529077096966D670C354E4ABC9804F1746C08CA18217C32905E462E36CE3B",
    "E39E772C180E86039B2783A2EC07A28FB5C55DF06F4C52C9DE2BCBF6955817183995497CEA956AE515D2261898FA0510",
    "15728E5A8AACAA68FFFFFFFFFFFFFFFF"
);
const NBYTES: usize = 256;

struct Group {
    p: BigUint,
    q: BigUint,
    g: BigUint,
    m: BigUint,
    n: BigUint,
}

fn grp() -> &'static Group {
    static G: OnceLock<Group> = OnceLock::new();
    G.get_or_init(|| {
        let p = BigUint::parse_bytes(P_HEX.as_bytes(), 16).expect("P");
        let q = (&p - 1u32) >> 1;
        let element = |label: &[u8]| -> BigUint {
            let mut raw = Vec::new();
            for i in 0..(NBYTES / 32 + 1) {
                let mut d = Sha256::new();
                d.update(b"nimbus-link-point|");
                d.update(label);
                d.update(b"|");
                d.update(i.to_string().as_bytes());
                raw.extend_from_slice(&d.finalize());
            }
            let v = BigUint::from_bytes_be(&raw) % &p;
            v.modpow(&BigUint::from(2u32), &p)
        };
        let m = element(b"M");
        let n = element(b"N");
        Group { g: BigUint::from(2u32), p, q, m, n }
    })
}

/// A part of a hashed transcript: bytes as they are, anything else as text (Python's `str(p).encode()`).
pub enum Part<'a> {
    B(&'a [u8]),
    S(&'a str),
}

pub fn h(parts: &[Part]) -> [u8; 32] {
    let mut d = Sha256::new();
    for p in parts {
        let b: &[u8] = match p {
            Part::B(b) => b,
            Part::S(s) => s.as_bytes(),
        };
        d.update((b.len() as u32).to_be_bytes());
        d.update(b);
    }
    d.finalize().into()
}

pub fn hmac_sha256(key: &[u8], msg: &[u8]) -> [u8; 32] {
    let mut k = [0u8; 64];
    if key.len() > 64 {
        k[..32].copy_from_slice(&Sha256::digest(key));
    } else {
        k[..key.len()].copy_from_slice(key);
    }
    let mut ipad = [0x36u8; 64];
    let mut opad = [0x5cu8; 64];
    for i in 0..64 {
        ipad[i] ^= k[i];
        opad[i] ^= k[i];
    }
    let mut inner = Sha256::new();
    inner.update(ipad);
    inner.update(msg);
    let ih = inner.finalize();
    let mut outer = Sha256::new();
    outer.update(opad);
    outer.update(ih);
    outer.finalize().into()
}

fn hexn(n: &BigUint) -> String {
    n.to_str_radix(16)
}

/// A peer's public value, checked: 1 < v < P-1 and in the order-Q subgroup.
fn num(text: &str) -> Result<BigUint, String> {
    let g = grp();
    let t = text.trim();
    let t = t.strip_prefix("0x").or_else(|| t.strip_prefix("0X")).unwrap_or(t);
    if t.is_empty() || !t.bytes().all(|c| c.is_ascii_hexdigit()) || text.chars().count() > 520 {
        return Err("bad value".into());
    }
    let v = BigUint::parse_bytes(t.as_bytes(), 16).ok_or("bad value")?;
    let one = BigUint::from(1u32);
    if !(v > one && v < &g.p - 1u32) || v.modpow(&g.q, &g.p) != one {
        return Err("bad value".into());
    }
    Ok(v)
}

/// A random scalar in [1, Q-2].
fn scalar() -> BigUint {
    let g = grp();
    let raw = crate::util::random_bytes(NBYTES + 16);
    BigUint::from_bytes_be(&raw) % (&g.q - 2u32) + 1u32
}

fn pbkdf2_40(password: &[u8], salt: &[u8], iterations: u32) -> [u8; 40] {
    let mut out = [0u8; 40];
    for block in 1..=2u32 {
        let mut s = salt.to_vec();
        s.extend_from_slice(&block.to_be_bytes());
        let mut u = hmac_sha256(password, &s);
        let mut t = u;
        for _ in 1..iterations {
            u = hmac_sha256(password, &u);
            for i in 0..32 {
                t[i] ^= u[i];
            }
        }
        let off = (block as usize - 1) * 32;
        let n = (40 - off).min(32);
        out[off..off + n].copy_from_slice(&t[..n]);
    }
    out
}

/// The link code as a number in the group (slow hash).
pub fn code_scalar(code: &str) -> BigUint {
    let raw = pbkdf2_40(code.as_bytes(), b"nimbus-link-v2", 20000);
    BigUint::from_bytes_be(&raw) % &grp().q
}

pub struct SpakeA {
    w: BigUint,
    x: BigUint,
}

fn spake_start_with(code: &str, x: BigUint) -> (SpakeA, String) {
    let g = grp();
    let w = code_scalar(code);
    let big = g.g.modpow(&x, &g.p) * g.m.modpow(&w, &g.p) % &g.p;
    (SpakeA { w, x }, hexn(&big))
}

pub fn spake_start_a(code: &str) -> (SpakeA, String) {
    spake_start_with(code, scalar())
}

fn spake_b_with(code: &str, big_x: &str, id_a: &str, id_b: &str, y: BigUint) -> Result<([u8; 32], String), String> {
    let g = grp();
    let xv = num(big_x)?;
    let w = code_scalar(code);
    let big_y = g.g.modpow(&y, &g.p) * g.n.modpow(&w, &g.p) % &g.p;
    let mw = g.m.modpow(&w, &g.p);
    let inv = mw.modpow(&(&g.p - 2u32), &g.p);
    let k = (&xv * inv % &g.p).modpow(&y, &g.p);
    let (hx, hy, hk, hw) = (hexn(&xv), hexn(&big_y), hexn(&k), hexn(&w));
    let key = h(&[Part::S("nimbus-link-v2"), Part::S(id_a), Part::S(id_b), Part::S(&hx), Part::S(&hy), Part::S(&hk), Part::S(&hw)]);
    Ok((key, hy))
}

/// -> (session key, Y hex). Err on a malformed X.
pub fn spake_b(code: &str, big_x: &str, id_a: &str, id_b: &str) -> Result<([u8; 32], String), String> {
    spake_b_with(code, big_x, id_a, id_b, scalar())
}

pub fn spake_finish_a(state: &SpakeA, big_x: &str, big_y: &str, id_a: &str, id_b: &str) -> Result<[u8; 32], String> {
    let g = grp();
    let yv = num(big_y)?;
    let nw = g.n.modpow(&state.w, &g.p);
    let inv = nw.modpow(&(&g.p - 2u32), &g.p);
    let k = (&yv * inv % &g.p).modpow(&state.x, &g.p);
    let (hy, hk, hw) = (hexn(&yv), hexn(&k), hexn(&state.w));
    Ok(h(&[Part::S("nimbus-link-v2"), Part::S(id_a), Part::S(id_b), Part::S(big_x), Part::S(&hy), Part::S(&hk), Part::S(&hw)]))
}

pub struct DhSecret(BigUint);

pub fn dh_start() -> (DhSecret, String) {
    let g = grp();
    let x = scalar();
    let pubv = hexn(&g.g.modpow(&x, &g.p));
    (DhSecret(x), pubv)
}

pub fn dh_key(x: &DhSecret, other: &str, label: &str, id_a: &str, id_b: &str, pub_a: &str, pub_b: &str) -> Result<[u8; 32], String> {
    let g = grp();
    let k = num(other)?.modpow(&x.0, &g.p);
    let hk = hexn(&k);
    Ok(h(&[Part::S(label), Part::S(id_a), Part::S(id_b), Part::S(pub_a), Part::S(pub_b), Part::S(&hk)]))
}

pub fn mac(key: &[u8], parts: &[&str]) -> String {
    let ps: Vec<Part> = parts.iter().map(|s| Part::S(s)).collect();
    crate::util::hex(&hmac_sha256(key, &h(&ps)))
}

fn keystream(key: &[u8], len: usize) -> Vec<u8> {
    let mut s = Vec::new();
    for i in 0..(len / 32 + 1) {
        s.extend_from_slice(&hmac_sha256(key, format!("enc|{}", i).as_bytes()));
    }
    s
}

/// Hide a short secret under the session key (XOR with an HMAC keystream) + a tag. Hex strings.
pub fn seal(key: &[u8], text: &str) -> (String, String) {
    let data = text.as_bytes();
    let ks = keystream(key, data.len());
    let ct: Vec<u8> = data.iter().zip(ks.iter()).map(|(a, b)| a ^ b).collect();
    let mut m = b"tag|".to_vec();
    m.extend_from_slice(&ct);
    (crate::util::hex(&ct), crate::util::hex(&hmac_sha256(key, &m)))
}

pub fn unseal(key: &[u8], ct_hex: &str, tag: &str) -> Result<String, String> {
    let ct = crate::util::unhex(ct_hex.trim()).ok_or("bad seal")?;
    let mut m = b"tag|".to_vec();
    m.extend_from_slice(&ct);
    if ct.len() > 200 || !crate::util::ct_eq(&crate::util::hex(&hmac_sha256(key, &m)), tag) {
        return Err("bad seal".into());
    }
    let ks = keystream(key, ct.len());
    let pt: Vec<u8> = ct.iter().zip(ks.iter()).map(|(a, b)| a ^ b).collect();
    String::from_utf8(pt).map_err(|_| "bad seal".to_string())
}

/// base64url without padding
pub fn b64url(data: &[u8]) -> String {
    const T: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_";
    let mut out = String::new();
    for chunk in data.chunks(3) {
        let b0 = chunk[0] as u32;
        let b1 = if chunk.len() > 1 { chunk[1] as u32 } else { 0 };
        let b2 = if chunk.len() > 2 { chunk[2] as u32 } else { 0 };
        let v = (b0 << 16) | (b1 << 8) | b2;
        out.push(T[((v >> 18) & 63) as usize] as char);
        out.push(T[((v >> 12) & 63) as usize] as char);
        if chunk.len() > 1 {
            out.push(T[((v >> 6) & 63) as usize] as char);
        }
        if chunk.len() > 2 {
            out.push(T[(v & 63) as usize] as char);
        }
    }
    out
}

/// A link secret (what requests are signed with from then on) out of a session key.
pub fn secret_from(key: &[u8]) -> String {
    b64url(&h(&[Part::S("nimbus-link-secret"), Part::B(key)]))
}

/// 4-digit check number both devices show when a link was made without a code.
pub fn sas(secret: &str) -> String {
    let d = h(&[Part::S("nimbus-link-sas"), Part::B(secret.as_bytes())]);
    format!("{:04}", u32::from_be_bytes([d[0], d[1], d[2], d[3]]) % 10000)
}

#[cfg(test)]
mod tests {
    use super::*;

    // vectors from server/linkpake.py with fixed scalars (compat/linkpake_vectors.json, made by
    // compat/linkpake_vectors.py)
    #[test]
    fn matches_python() {
        let path = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("compat/linkpake_vectors.json");
        let v: serde_json::Value = serde_json::from_slice(&std::fs::read(path).expect("vectors")).expect("json");
        let s = |k: &str| v[k].as_str().unwrap().to_string();
        let big = |k: &str| BigUint::parse_bytes(s(k).as_bytes(), 16).unwrap();
        let g = grp();
        assert_eq!(hexn(&g.m), s("M"));
        assert_eq!(hexn(&g.n), s("N"));
        assert_eq!(hexn(&code_scalar("123456")), s("w"));
        let (st, x) = spake_start_with("123456", big("xa"));
        assert_eq!(x, s("X"));
        let (kb, y) = spake_b_with("123456", &x, "aaaa1111", "bbbb2222", big("yb")).unwrap();
        assert_eq!(y, s("Y"));
        assert_eq!(crate::util::hex(&kb), s("key"));
        let ka = spake_finish_a(&st, &x, &y, "aaaa1111", "bbbb2222").unwrap();
        assert_eq!(ka, kb);
        assert_eq!(mac(&kb, &["server", "digest"]), s("mac"));
        let (ct, tag) = seal(&kb, "a-link-secret-of-43-characters-xxxxxxxxxxxx");
        assert_eq!(ct, s("ct"));
        assert_eq!(tag, s("tag"));
        assert_eq!(unseal(&kb, &ct, &tag).unwrap(), "a-link-secret-of-43-characters-xxxxxxxxxxxx");
        assert_eq!(secret_from(&kb), s("secret"));
        assert_eq!(sas(&s("secret")), s("sas"));
        let dk = dh_key(&DhSecret(big("xa")), &s("dhB"), "nimbus-link-dh", "aaaa1111", "bbbb2222", "pa", "pb").unwrap();
        assert_eq!(crate::util::hex(&dk), s("dhkey"));
        assert!(num("1").is_err() && num(&hexn(&(&g.p - 1u32))).is_err() && num(&"f".repeat(600)).is_err() && num("zz").is_err());
        // a wrong code gives a different key
        let ka2 = spake_finish_a(&spake_start_with("123457", big("xa")).0, &x, &y, "aaaa1111", "bbbb2222").unwrap();
        assert_ne!(ka2, kb);
    }
}
