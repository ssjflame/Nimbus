//! Ask the home router to forward a port to this computer, so "port forwarding" needs no manual router setup.
//! A port of server/portmap.py.
//!
//! Tries, in order: NAT-PMP (RFC 6886), PCP (RFC 6887), UPnP IGD (SSDP discovery + SOAP). Whichever answers gives us
//! the router's outside address too, so nothing on the internet has to be asked "what is my IP". Mappings are
//! leases: tick() renews them and release() removes them (mode change / quit).
//!
//! Only ever talks to the default gateway / devices on the local network.
use crate::util::{now, random_bytes};
use serde_json::{json, Value};
use std::net::{IpAddr, Ipv4Addr, SocketAddr, UdpSocket};
use std::sync::{Mutex, MutexGuard, OnceLock};
use std::time::{Duration, Instant};

const LEASE: u32 = 3600; // seconds we ask for; renewed at half-life
const RETRY_FAILED: f64 = 300.0; // s between attempts when the router said no / didn't answer
const RETRY_CGNAT: f64 = 1800.0;
const NATPMP_PORT: u16 = 5351;
const SSDP_WAIT: f64 = 2.0;
const DESCRIPTION: &str = "Nimbus";
const ST_LIST: [&str; 5] = [
    "urn:schemas-upnp-org:device:InternetGatewayDevice:1",
    "urn:schemas-upnp-org:device:InternetGatewayDevice:2",
    "urn:schemas-upnp-org:service:WANIPConnection:1",
    "urn:schemas-upnp-org:service:WANIPConnection:2",
    "urn:schemas-upnp-org:service:WANPPPConnection:1",
];
const WAN_SERVICES: [&str; 3] = ["urn:schemas-upnp-org:service:WANIPConnection:2", "urn:schemas-upnp-org:service:WANIPConnection:1", "urn:schemas-upnp-org:service:WANPPPConnection:1"];

/// Test hooks, set through the environment so a whole server can be pointed at fake routers on loopback.
struct Hooks {
    gateway: Option<SocketAddr>,
    ssdp: Option<SocketAddr>,
    allow_loopback: bool,
}

fn hooks() -> &'static Hooks {
    static H: OnceLock<Hooks> = OnceLock::new();
    H.get_or_init(|| {
        let read = |name: &str| -> Option<SocketAddr> {
            let v = std::env::var(name).ok()?;
            let port = v.strip_prefix("127.0.0.1:")?;
            if !(2..=5).contains(&port.len()) || !port.bytes().all(|c| c.is_ascii_digit()) {
                return None;
            }
            Some(SocketAddr::from(([127, 0, 0, 1], port.parse::<u16>().ok()?)))
        };
        let gateway = read("NIMBUS_PORTMAP_GATEWAY");
        let ssdp = read("NIMBUS_PORTMAP_SSDP");
        Hooks { allow_loopback: gateway.is_some() || ssdp.is_some(), gateway, ssdp }
    })
}

#[derive(Clone, Default, Debug, PartialEq)]
struct Dev {
    control: String,
    service: String,
    router: String,
}

#[derive(Clone, Default)]
struct Held {
    external_port: u16,
    nonce: Option<Vec<u8>>,
    dev: Option<Dev>,
}

struct Got {
    external_port: u16,
    lease: u32,
    external_ip: String,
    nonce: Option<Vec<u8>>,
    dev: Option<Dev>,
}

#[derive(Clone)]
struct Pm {
    /// off | mapped | failed | cgnat
    state: String,
    internal_port: u16,
    lan_ip: String,
    t: i64,
    label: String,
    method: String,
    external_ip: String,
    external_port: u16,
    lease: u32,
    router: String,
    renew_at: f64,
    held: Option<Held>,
    detail: String,
    refused: bool,
    cgnat: bool,
    next_try: f64,
}

impl Pm {
    fn off() -> Pm {
        Pm {
            state: "off".into(),
            internal_port: 0,
            lan_ip: String::new(),
            t: 0,
            label: String::new(),
            method: String::new(),
            external_ip: String::new(),
            external_port: 0,
            lease: 0,
            router: String::new(),
            renew_at: 0.0,
            held: None,
            detail: String::new(),
            refused: false,
            cgnat: false,
            next_try: 0.0,
        }
    }
}

fn pm() -> MutexGuard<'static, Pm> {
    static S: OnceLock<Mutex<Pm>> = OnceLock::new();
    S.get_or_init(|| Mutex::new(Pm::off())).lock().unwrap_or_else(|e| e.into_inner())
}

// ---------------------------------------------------------------- addresses
/// public | cgnat | private | none  (what the router's outside address tells us)
pub fn kind_of(ip: &str) -> &'static str {
    match ip.parse::<IpAddr>() {
        Err(_) => "none",
        Ok(IpAddr::V4(a)) => {
            let o = a.octets();
            if a.is_unspecified() {
                "none"
            } else if o[0] == 100 && (o[1] & 0xc0) == 64 {
                "cgnat"
            } else if crate::remote::py_private_v4(a) || a.is_loopback() || a.is_link_local() || o[0] >= 224 {
                "private"
            } else {
                "public"
            }
        }
        Ok(IpAddr::V6(a)) => {
            let s = a.segments();
            if a.is_unspecified() {
                "none"
            } else if crate::remote::py_private_v6(a) || (s[0] & 0xe000) != 0x2000 {
                "private" // anything outside global unicast (2000::/3): reserved, multicast, link-local
            } else {
                "public"
            }
        }
    }
}

/// The default gateway's address ("" when it can't be worked out).
fn gateway(lan_ip: &str) -> String {
    if let Some(g) = hooks().gateway {
        return g.ip().to_string();
    }
    if let Ok(text) = std::fs::read_to_string("/proc/net/route") {
        // Linux
        for line in text.lines().skip(1) {
            let p: Vec<&str> = line.split_whitespace().collect();
            if p.len() > 3 && p[1] == "00000000" {
                if let (Ok(flags), Ok(gw)) = (u32::from_str_radix(p[3], 16), u32::from_str_radix(p[2], 16)) {
                    if flags & 2 != 0 {
                        return Ipv4Addr::from(gw.to_le_bytes()).to_string();
                    }
                }
            }
        }
    }
    if let Some((_, out, _)) = crate::remote::run_cmd("route", &["-n", "get", "default"], 3) {
        // macOS / BSD
        for line in out.lines() {
            if let Some(rest) = line.trim().strip_prefix("gateway:") {
                if let Ok(ip) = rest.trim().parse::<Ipv4Addr>() {
                    return ip.to_string();
                }
            }
        }
    }
    if lan_ip.matches('.').count() == 3 {
        // last resort: the usual .1
        if let Some((head, _)) = lan_ip.rsplit_once('.') {
            return format!("{}.1", head);
        }
    }
    String::new()
}

// ---------------------------------------------------------------- NAT-PMP / PCP
/// Send packet to the gateway and return the first reply `want(reply)` accepts (None if nothing came).
fn udp_ask(addr: SocketAddr, packet: &[u8], want: &dyn Fn(&[u8]) -> bool, tries: u32, first: f64) -> Option<Vec<u8>> {
    let s = UdpSocket::bind("0.0.0.0:0").ok()?;
    let mut wait = first;
    let mut buf = [0u8; 1100];
    for _ in 0..tries {
        if s.send_to(packet, addr).is_err() {
            return None;
        }
        let end = Instant::now() + Duration::from_secs_f64(wait);
        loop {
            let left = end.saturating_duration_since(Instant::now());
            if left < Duration::from_millis(1) {
                break;
            }
            let _ = s.set_read_timeout(Some(left));
            match s.recv_from(&mut buf) {
                Ok((n, src)) => {
                    if src.ip() == addr.ip() && want(&buf[..n]) {
                        return Some(buf[..n].to_vec());
                    }
                }
                Err(e) if matches!(e.kind(), std::io::ErrorKind::WouldBlock | std::io::ErrorKind::TimedOut) => break,
                Err(_) => return None, // ICMP port unreachable: nothing listens there
            }
        }
        wait *= 2.0;
    }
    None
}

fn gw_addr(lan_ip: &str) -> Option<SocketAddr> {
    if let Some(g) = hooks().gateway {
        return Some(g);
    }
    let gw = gateway(lan_ip);
    gw.parse::<Ipv4Addr>().ok().map(|ip| SocketAddr::from((ip, NATPMP_PORT)))
}

fn be16(d: &[u8], i: usize) -> u16 {
    u16::from_be_bytes([d[i], d[i + 1]])
}

fn be32(d: &[u8], i: usize) -> u32 {
    u32::from_be_bytes([d[i], d[i + 1], d[i + 2], d[i + 3]])
}

/// lifetime 0 removes the mapping.
fn natpmp_map(lan_ip: &str, internal: u16, external: u16, lifetime: u32) -> Result<Got, String> {
    let addr = gw_addr(lan_ip).ok_or("no gateway")?;
    let mut req = vec![0u8, 2, 0, 0];
    req.extend_from_slice(&internal.to_be_bytes());
    req.extend_from_slice(&(if lifetime > 0 { external } else { 0 }).to_be_bytes());
    req.extend_from_slice(&lifetime.to_be_bytes());
    let rep = udp_ask(addr, &req, &|d: &[u8]| d.len() >= 16 && d[0] == 0 && d[1] == 130, 3, 0.25).ok_or("no answer")?;
    let result = be16(&rep, 2);
    if result != 0 {
        return Err(format!("refused ({})", result));
    }
    let mut out = Got { external_port: be16(&rep, 10), lease: be32(&rep, 12), external_ip: String::new(), nonce: None, dev: None };
    if lifetime > 0 {
        if let Some(rep) = udp_ask(addr, &[0, 0], &|d: &[u8]| d.len() >= 12 && d[0] == 0 && d[1] == 128, 2, 0.25) {
            if be16(&rep, 2) == 0 {
                out.external_ip = Ipv4Addr::new(rep[8], rep[9], rep[10], rep[11]).to_string();
            }
        }
    }
    Ok(out)
}

fn v4mapped(ip: Ipv4Addr) -> Vec<u8> {
    let mut v = vec![0u8; 10];
    v.extend_from_slice(&[0xff, 0xff]);
    v.extend_from_slice(&ip.octets());
    v
}

fn pcp_map(lan_ip: &str, internal: u16, external: u16, lifetime: u32, nonce: Option<Vec<u8>>) -> Result<Got, String> {
    let addr = gw_addr(lan_ip).ok_or("no gateway")?;
    let me: Ipv4Addr = lan_ip.parse().map_err(|_| "no gateway".to_string())?;
    let nonce = nonce.filter(|n| n.len() == 12).unwrap_or_else(|| random_bytes(12));
    let mut req = vec![2u8, 1, 0, 0];
    req.extend_from_slice(&lifetime.to_be_bytes());
    req.extend_from_slice(&v4mapped(me));
    req.extend_from_slice(&nonce);
    req.extend_from_slice(&[6, 0, 0, 0]);
    req.extend_from_slice(&internal.to_be_bytes());
    req.extend_from_slice(&(if lifetime > 0 { external } else { 0 }).to_be_bytes());
    req.extend_from_slice(&v4mapped(Ipv4Addr::UNSPECIFIED));
    let n2 = nonce.clone();
    let rep = udp_ask(addr, &req, &move |d: &[u8]| d.len() >= 60 && d[0] == 2 && d[1] == 0x81 && d[24..36] == n2[..], 3, 0.25).ok_or("no answer")?;
    if rep[3] != 0 {
        return Err(format!("refused ({})", rep[3]));
    }
    let ip16 = &rep[44..60];
    let ext_ip = if ip16[..10] == [0u8; 10] && ip16[10] == 0xff && ip16[11] == 0xff { Ipv4Addr::new(ip16[12], ip16[13], ip16[14], ip16[15]).to_string() } else { String::new() };
    Ok(Got { external_port: be16(&rep, 42), lease: be32(&rep, 4), external_ip: ext_ip, nonce: Some(nonce), dev: None })
}

// ---------------------------------------------------------------- UPnP IGD
fn local_ok(host: &str) -> bool {
    match host.trim_matches(|c| c == '[' || c == ']').parse::<IpAddr>() {
        Ok(IpAddr::V4(a)) => {
            if a.is_loopback() {
                hooks().allow_loopback
            } else {
                crate::remote::py_private_v4(a) || a.is_link_local()
            }
        }
        Ok(IpAddr::V6(a)) => a.is_loopback() && hooks().allow_loopback,
        Err(_) => false,
    }
}

/// ("http://host:port", "/path?query") of an http:// URL, and its bare host.
fn split_http(url: &str) -> Option<(String, String, String)> {
    let rest = url.strip_prefix("http://")?;
    let cut = rest.find(|c| c == '/' || c == '?' || c == '#').unwrap_or(rest.len());
    let (auth, path) = rest.split_at(cut);
    if auth.is_empty() || auth.contains('@') {
        return None;
    }
    let host = if let Some(end) = auth.find(']') {
        auth[..=end].to_string()
    } else {
        auth.split(':').next().unwrap_or("").to_string()
    };
    if host.is_empty() {
        return None;
    }
    Some((format!("http://{}", auth), path.to_string(), host))
}

fn url_join(base: &str, rel: &str) -> String {
    if rel.starts_with("http://") || rel.starts_with("https://") {
        return rel.to_string();
    }
    let (origin, path, _) = match split_http(base) {
        Some(x) => x,
        None => return rel.to_string(),
    };
    if rel.starts_with('/') {
        return format!("{}{}", origin, rel);
    }
    let path = path.split(|c| c == '?' || c == '#').next().unwrap_or("");
    let dir = match path.rfind('/') {
        Some(i) => &path[..=i],
        None => "/",
    };
    format!("{}{}{}", origin, dir, rel)
}

fn ssdp_locations(lan_ip: &str) -> Vec<String> {
    let mut found: Vec<String> = Vec::new();
    let over = hooks().ssdp;
    // binding to the LAN address makes the multicast question leave through that interface
    let s = match over {
        Some(_) => UdpSocket::bind("0.0.0.0:0"),
        None => UdpSocket::bind(format!("{}:0", if lan_ip.is_empty() { "0.0.0.0" } else { lan_ip })).or_else(|_| UdpSocket::bind("0.0.0.0:0")),
    };
    let s = match s {
        Ok(s) => s,
        Err(_) => return found,
    };
    let target: SocketAddr = over.unwrap_or_else(|| SocketAddr::from(([239, 255, 255, 250], 1900)));
    if over.is_none() {
        let _ = s.set_multicast_ttl_v4(2);
    }
    for st in ST_LIST {
        let msg = format!("M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\nMAN: \"ssdp:discover\"\r\nMX: 1\r\nST: {}\r\n\r\n", st);
        let _ = s.send_to(msg.as_bytes(), target);
    }
    let mut end = Instant::now() + Duration::from_secs_f64(SSDP_WAIT);
    let mut buf = [0u8; 2048];
    while found.len() < 8 {
        let left = end.saturating_duration_since(Instant::now());
        if left < Duration::from_millis(1) {
            break;
        }
        let _ = s.set_read_timeout(Some(left));
        let (n, src) = match s.recv_from(&mut buf) {
            Ok(x) => x,
            Err(_) => break,
        };
        let text = String::from_utf8_lossy(&buf[..n]).into_owned();
        let loc = text.lines().find_map(|l| {
            let (k, v) = l.split_once(':')?;
            if k.trim().eq_ignore_ascii_case("location") {
                v.split_whitespace().next().map(|s| s.to_string())
            } else {
                None
            }
        });
        let loc = match loc {
            Some(l) => l,
            None => continue,
        };
        if let Some((_, _, host)) = split_http(&loc) {
            let src_ip = src.ip().to_string();
            if local_ok(&host) && (host == src_ip || local_ok(&src_ip)) && !found.contains(&loc) {
                found.push(loc);
                end = end.min(Instant::now() + Duration::from_millis(400)); // one router answered: don't wait the full window
            }
        }
    }
    found
}

fn http(url: &str, data: Option<&[u8]>, headers: &[(&str, String)], limit: u64) -> Result<(u16, Vec<u8>), String> {
    use std::io::Read;
    let host = split_http(url).map(|x| x.2).ok_or("not a local address")?;
    if !local_ok(&host) {
        return Err("not a local address".into());
    }
    let agent = ureq::AgentBuilder::new().timeout(Duration::from_secs(5)).redirects(0).build();
    let mut rq = if data.is_some() { agent.post(url) } else { agent.get(url) };
    for (k, v) in headers {
        rq = rq.set(k, v);
    }
    let res = match data {
        Some(d) => rq.send_bytes(d),
        None => rq.call(),
    };
    let read = |resp: ureq::Response| -> Vec<u8> {
        let mut b = Vec::new();
        let _ = resp.into_reader().take(limit).read_to_end(&mut b);
        b
    };
    match res {
        Ok(resp) => {
            let code = resp.status();
            Ok((code, read(resp)))
        }
        Err(ureq::Error::Status(code, resp)) => Ok((code, read(resp))),
        Err(_) => Err("router didn't answer".into()),
    }
}

fn xml_text(raw: &[u8]) -> Result<String, String> {
    let s = String::from_utf8_lossy(raw).into_owned();
    if s.contains("<!DOCTYPE") || s.contains("<!ENTITY") {
        return Err("unexpected XML".into());
    }
    let t = s.trim();
    if !t.starts_with('<') || !t.ends_with('>') || t.matches('<').count() != t.matches('>').count() {
        return Err("bad XML".into());
    }
    Ok(s)
}

fn unescape(s: &str) -> String {
    s.replace("&lt;", "<").replace("&gt;", ">").replace("&quot;", "\"").replace("&apos;", "'").replace("&amp;", "&")
}

/// The text of every <tag>…</tag> (any namespace prefix), in document order.
fn all_text(xml: &str, tag: &str) -> Vec<String> {
    let re = match regex::Regex::new(&format!(r"(?s)<(?:[A-Za-z0-9_.-]+:)?{t}(?:\s[^>]*)?>(.*?)</(?:[A-Za-z0-9_.-]+:)?{t}\s*>", t = regex::escape(tag))) {
        Ok(r) => r,
        Err(_) => return vec![],
    };
    re.captures_iter(xml).filter_map(|c| c.get(1).map(|m| m.as_str().to_string())).collect()
}

fn find_text(xml: &str, tag: &str) -> String {
    all_text(xml, tag).into_iter().next().map(|s| unescape(s.trim())).unwrap_or_default()
}

/// {control, service, router} of the first internet gateway that answers.
fn parse_description(xml: &str, loc: &str) -> Option<Dev> {
    let base = {
        let b = find_text(xml, "URLBase");
        if b.is_empty() {
            loc.to_string()
        } else {
            b
        }
    };
    let mut name = find_text(xml, "friendlyName");
    if name.is_empty() {
        name = find_text(xml, "modelName");
    }
    let name: String = name.chars().take(60).collect();
    let mut services: Vec<(String, String)> = Vec::new();
    for svc in all_text(xml, "service") {
        let st = find_text(&svc, "serviceType");
        let cu = find_text(&svc, "controlURL");
        if WAN_SERVICES.contains(&st.as_str()) && !cu.is_empty() {
            services.push((st, url_join(&base, &cu)));
        }
    }
    for st in WAN_SERVICES {
        if let Some((_, control)) = services.iter().find(|(s, _)| s == st) {
            if split_http(control).map(|x| local_ok(&x.2)).unwrap_or(false) {
                return Some(Dev { control: control.clone(), service: st.to_string(), router: name });
            }
        }
    }
    None
}

fn upnp_discover(lan_ip: &str) -> Result<Dev, String> {
    for loc in ssdp_locations(lan_ip) {
        let (code, raw) = match http(&loc, None, &[], 512 * 1024) {
            Ok(x) => x,
            Err(_) => continue,
        };
        if code != 200 {
            continue;
        }
        if let Ok(xml) = xml_text(&raw) {
            if let Some(dev) = parse_description(&xml, &loc) {
                return Ok(dev);
            }
        }
    }
    Err("no router found".into())
}

fn esc(v: &str) -> String {
    v.replace('&', "&amp;").replace('<', "&lt;").replace('>', "&gt;")
}

fn soap(dev: &Dev, action: &str, args: &[(&str, String)]) -> Result<String, String> {
    let body: String = args.iter().map(|(k, v)| format!("<{k}>{}</{k}>", esc(v), k = k)).collect();
    let env = format!(
        "<?xml version=\"1.0\"?>\r\n<s:Envelope xmlns:s=\"http://schemas.xmlsoap.org/soap/envelope/\" s:encodingStyle=\"http://schemas.xmlsoap.org/soap/encoding/\"><s:Body><u:{a} xmlns:u=\"{svc}\">{body}</u:{a}></s:Body></s:Envelope>",
        a = action,
        svc = dev.service,
        body = body
    );
    let headers = [("Content-Type", "text/xml; charset=\"utf-8\"".to_string()), ("SOAPAction", format!("\"{}#{}\"", dev.service, action)), ("Connection", "close".to_string())];
    let (code, raw) = http(&dev.control, Some(env.as_bytes()), &headers, 64 * 1024)?;
    let xml = if raw.is_empty() { None } else { xml_text(&raw).ok() };
    if code != 200 {
        let err = xml.as_deref().map(|x| find_text(x, "errorCode")).filter(|e| !e.is_empty()).unwrap_or_else(|| code.to_string());
        return Err(format!("refused ({})", err));
    }
    Ok(xml.unwrap_or_default())
}

fn upnp_map(lan_ip: &str, internal: u16, external: u16, lifetime: u32, dev: Option<Dev>) -> Result<Got, String> {
    let dev = match dev {
        Some(d) => d,
        None => upnp_discover(lan_ip)?,
    };
    let args = |lease: u32| -> Vec<(&'static str, String)> {
        vec![
            ("NewRemoteHost", String::new()),
            ("NewExternalPort", external.to_string()),
            ("NewProtocol", "TCP".to_string()),
            ("NewInternalPort", internal.to_string()),
            ("NewInternalClient", lan_ip.to_string()),
            ("NewEnabled", "1".to_string()),
            ("NewPortMappingDescription", DESCRIPTION.to_string()),
            ("NewLeaseDuration", lease.to_string()),
        ]
    };
    let mut lease = lifetime;
    if let Err(e) = soap(&dev, "AddPortMapping", &args(lifetime)) {
        if !e.contains("725") {
            return Err(e); // 725 = this router only does permanent mappings
        }
        lease = 0;
        soap(&dev, "AddPortMapping", &args(0))?;
    }
    let ext_ip = soap(&dev, "GetExternalIPAddress", &[]).map(|x| find_text(&x, "NewExternalIPAddress")).unwrap_or_default();
    Ok(Got { external_port: external, lease, external_ip: ext_ip, nonce: None, dev: Some(dev) })
}

fn upnp_unmap(dev: &Dev, external: u16) -> Result<(), String> {
    soap(dev, "DeletePortMapping", &[("NewRemoteHost", String::new()), ("NewExternalPort", external.to_string()), ("NewProtocol", "TCP".to_string())]).map(|_| ())
}

// ---------------------------------------------------------------- the lease keeper
const METHODS: [(&str, &str); 3] = [("NAT-PMP", "natpmp"), ("PCP", "pcp"), ("UPnP", "upnp")];

fn attempt(method: &str, lan_ip: &str, port: u16, held: Option<&Held>) -> Result<Got, String> {
    let ext = held.map(|h| h.external_port).filter(|p| *p > 0).unwrap_or(port);
    match method {
        "natpmp" => natpmp_map(lan_ip, port, ext, LEASE),
        "pcp" => pcp_map(lan_ip, port, ext, LEASE, held.and_then(|h| h.nonce.clone())),
        _ => upnp_map(lan_ip, port, port, LEASE, held.and_then(|h| h.dev.clone())),
    }
}

fn release_locked(cur: &mut Pm) {
    let old = std::mem::replace(cur, Pm::off());
    let held = match (&old.held, old.state.as_str()) {
        (Some(h), "mapped") => h.clone(),
        _ => return,
    };
    let _ = match old.method.as_str() {
        "natpmp" => natpmp_map(&old.lan_ip, old.internal_port, 0, 0).map(|_| ()),
        "pcp" => pcp_map(&old.lan_ip, old.internal_port, 0, 0, held.nonce.clone()).map(|_| ()),
        _ => match &held.dev {
            Some(d) => upnp_unmap(d, held.external_port),
            None => Ok(()),
        },
    };
}

fn view(cur: &Pm) -> Value {
    match cur.state.as_str() {
        "mapped" => json!({"internalPort": cur.internal_port, "t": cur.t, "state": "mapped", "method": cur.label, "externalIp": cur.external_ip,
                           "externalPort": cur.external_port, "lease": cur.lease, "router": cur.router}),
        "failed" => json!({"internalPort": cur.internal_port, "t": cur.t, "state": "failed", "detail": cur.detail, "refused": cur.refused}),
        "cgnat" => json!({"internalPort": cur.internal_port, "t": cur.t, "state": "cgnat", "externalIp": cur.external_ip, "cgnat": cur.cgnat, "method": cur.label}),
        _ => json!({"state": "off"}),
    }
}

/// Bring the mapping in line with what is wanted. Cheap when nothing is due. Returns state().
pub fn tick(enabled: bool, port: u16, lan_ip: &str, force: bool) -> Value {
    let mut cur = pm();
    let t = now();
    if !enabled || port == 0 || lan_ip.is_empty() {
        if cur.state != "off" {
            release_locked(&mut cur);
        }
        return view(&cur);
    }
    let same = cur.internal_port == port && cur.lan_ip == lan_ip;
    if cur.state == "mapped" && same && !force && t < cur.renew_at {
        return view(&cur);
    }
    if (cur.state == "failed" || cur.state == "cgnat") && same && !force && t < cur.next_try {
        return view(&cur);
    }
    if cur.state == "mapped" && !same {
        release_locked(&mut cur);
    }
    let (held, last_method) = if cur.state == "mapped" && same { (cur.held.clone(), cur.method.clone()) } else { (None, String::new()) };
    let mut order: Vec<(&str, &str)> = METHODS.to_vec();
    if held.is_some() {
        order.sort_by_key(|m| m.1 != last_method); // renew through whatever worked last time first
    }
    let mut errors: Vec<String> = Vec::new();
    let mut got: Option<(Got, &str, &str)> = None;
    for (label, method) in order {
        let h = if method == last_method { held.as_ref() } else { None };
        match attempt(method, lan_ip, port, h) {
            Ok(g) => {
                got = Some((g, label, method));
                break;
            }
            Err(e) => errors.push(format!("{}: {}", label, e)),
        }
    }
    let mut next = Pm::off();
    next.internal_port = port;
    next.lan_ip = lan_ip.to_string();
    next.t = t as i64;
    let (g, label, method) = match got {
        Some(x) => x,
        None => {
            next.state = "failed".into();
            next.refused = errors.iter().any(|e| e.contains("refused"));
            next.detail = errors.join("; ").chars().take(300).collect();
            next.next_try = t + RETRY_FAILED;
            *cur = next;
            return view(&cur);
        }
    };
    let kind = kind_of(&g.external_ip);
    next.state = "mapped".into();
    next.label = label.to_string();
    next.method = method.to_string();
    next.external_ip = g.external_ip.clone();
    next.external_port = g.external_port;
    next.lease = g.lease;
    next.router = g.dev.as_ref().map(|d| d.router.clone()).unwrap_or_default();
    next.renew_at = t + if g.lease > 0 { std::cmp::max(120, g.lease / 2) as f64 } else { 1800.0 };
    next.held = Some(Held { external_port: g.external_port, nonce: g.nonce.clone(), dev: g.dev.clone() });
    *cur = next;
    if kind == "cgnat" || kind == "private" {
        // the router itself sits behind another router / the provider's shared address: a mapping here is useless
        release_locked(&mut cur);
        cur.internal_port = port;
        cur.lan_ip = lan_ip.to_string();
        cur.t = t as i64;
        cur.state = "cgnat".into();
        cur.external_ip = g.external_ip;
        cur.cgnat = kind == "cgnat";
        cur.label = label.to_string();
        cur.next_try = t + RETRY_CGNAT;
    }
    view(&cur)
}

/// Remove our mapping from the router (best effort) and forget it.
pub fn release() {
    let mut cur = pm();
    release_locked(&mut cur);
}

/// What the Settings card shows (no internals).
pub fn state() -> Value {
    view(&pm())
}

/// (ip, port) of a live mapping whose outside address is a real public one.
pub fn external() -> Option<(String, u16)> {
    let cur = pm();
    if cur.state == "mapped" && kind_of(&cur.external_ip) == "public" {
        return Some((cur.external_ip.clone(), cur.external_port));
    }
    None
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn outside_addresses() {
        assert_eq!(kind_of("203.0.114.7"), "public");
        assert_eq!(kind_of("100.70.1.2"), "cgnat");
        assert_eq!(kind_of("192.168.1.1"), "private");
        assert_eq!(kind_of("10.0.0.1"), "private");
        assert_eq!(kind_of("0.0.0.0"), "none");
        assert_eq!(kind_of(""), "none");
        assert_eq!(kind_of("224.0.0.1"), "private");
        assert_eq!(kind_of("2001:4860:4860::8888"), "public");
        assert_eq!(kind_of("fe80::1"), "private");
    }

    #[test]
    fn urls() {
        assert_eq!(url_join("http://192.168.1.1:5000/rootDesc.xml", "/ctl/IPConn"), "http://192.168.1.1:5000/ctl/IPConn");
        assert_eq!(url_join("http://192.168.1.1:5000/a/b.xml", "ctl"), "http://192.168.1.1:5000/a/ctl");
        assert_eq!(url_join("http://192.168.1.1:5000", "ctl"), "http://192.168.1.1:5000/ctl");
        assert_eq!(url_join("http://192.168.1.1/x", "http://192.168.1.9/y"), "http://192.168.1.9/y");
        assert_eq!(split_http("http://192.168.1.1:5000/x?y").unwrap().2, "192.168.1.1");
        assert!(split_http("http://user@192.168.1.1/").is_none());
        assert!(split_http("https://192.168.1.1/").is_none());
        assert!(local_ok("192.168.1.1"));
        assert!(!local_ok("8.8.8.8"));
        assert!(!local_ok("router.example"));
    }

    #[test]
    fn router_description() {
        let xml = r#"<?xml version="1.0"?><root xmlns="urn:schemas-upnp-org:device-1-0"><device><friendlyName>Home &amp; Hub</friendlyName>
            <serviceList><service><serviceType>urn:schemas-upnp-org:service:Layer3Forwarding:1</serviceType><controlURL>/l3</controlURL></service></serviceList>
            <deviceList><device><serviceList>
              <service><serviceType>urn:schemas-upnp-org:service:WANIPConnection:1</serviceType><controlURL>/ctl/IPConn</controlURL></service>
            </serviceList></device></deviceList></device></root>"#;
        let dev = parse_description(&xml_text(xml.as_bytes()).unwrap(), "http://192.168.1.1:5000/rootDesc.xml").unwrap();
        assert_eq!(dev, Dev { control: "http://192.168.1.1:5000/ctl/IPConn".into(), service: "urn:schemas-upnp-org:service:WANIPConnection:1".into(), router: "Home & Hub".into() });
        // a control URL that points off the local network is never used
        let evil = xml.replace("/ctl/IPConn", "http://8.8.8.8/ctl");
        assert!(parse_description(&evil, "http://192.168.1.1:5000/rootDesc.xml").is_none());
        assert!(xml_text(b"<!DOCTYPE x [<!ENTITY a \"b\">]><root/>").is_err());
        assert!(xml_text(b"not xml").is_err());
        assert_eq!(find_text("<s:Body><u:R><NewExternalIPAddress> 203.0.114.7 </NewExternalIPAddress></u:R></s:Body>", "NewExternalIPAddress"), "203.0.114.7");
        assert_eq!(find_text("<e><errorCode>725</errorCode></e>", "errorCode"), "725");
    }
}
