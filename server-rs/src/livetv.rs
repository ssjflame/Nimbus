//! Live TV and recording.
//!
//! Channels come from **HDHomeRun** tuners (found on the home network by their own discovery broadcast, or added by
//! address; `lineup.json` lists the channels) and **M3U** playlists (a URL or a file on this computer: `#EXTINF` lines
//! with `tvg-id`, `tvg-logo`, `group-title`). Neither needs an account or a key. The TV guide is optional: any
//! **XMLTV** address (plain or .gz), matched to channels by `tvg-id`, name or number.
//!
//! Watching: `GET /api/live/watch?ch=` runs ffmpeg on the channel and streams fragmented MP4 (H.264 + AAC) straight
//! back: one request, no segments, plays in every browser through MediaSource and in ExoPlayer / mpv as it is. The
//! video is passed through when it already is progressive H.264 (most internet channels), otherwise converted
//! (hardware encoder on a Mac; broadcast TV is usually interlaced MPEG-2), with deinterlacing. Closing the player
//! closes the request, which ends ffmpeg and frees the tuner.
//!
//! Recording: one-off (a programme from the guide, or a channel for a time) and "every episode" rules matched to the
//! guide by title. A recording starts a minute early, ends two minutes late, copies the stream as it is into the
//! main library folder under "Live TV Recordings/<title>/", and shows up in the library when it's done.
//!
//! Endpoints (Rust core only; the web app says "needs the Rust core" when they answer 404):
//!   GET  /api/live                       sources, guide address, channels with what's on now / next
//!   GET  /api/live/guide?hours=          programmes per channel from now
//!   GET  /api/live/watch?ch=             the stream (video/mp4, fragmented)
//!   GET  /api/live/still?ch=             a recent picture from the channel (JPEG, kept 15 min; not for tuners,
//!                                        which have only a few slots to watch with)
//!   POST /api/live/discover              HDHomeRun tuners found on the network (owner / admin)
//!   POST /api/live/sources               {action: add|remove|refresh, kind: hdhomerun|m3u, url, name} (owner / admin)
//!   POST /api/live/guide                 {url} ("" = no guide) (owner / admin)
//!   GET  /api/live/recordings            scheduled / recording / done
//!   POST /api/live/record                {ch, start, stop, title} or {ch, title, series: true} (owner / admin)
//!   POST /api/live/record/cancel         {id} (owner / admin)

use crate::http::Resp;
use crate::routes::Ctx;
use regex::Regex;
use serde_json::{json, Value};
use std::collections::HashMap;
use std::io::Read;
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::{Mutex, OnceLock};
use std::time::Duration;

const STORE: &str = "livetv.json";
const CHANNELS_EVERY: f64 = 30.0 * 60.0;
const GUIDE_EVERY: f64 = 6.0 * 3600.0;
const EARLY: f64 = 60.0;
const LATE: f64 = 120.0;

#[derive(Clone, Debug, PartialEq)]
pub struct Channel {
    pub id: String,
    pub source: String,
    pub name: String,
    pub number: String,
    pub logo: String,
    pub group: String,
    pub url: String,
    pub guide_id: String,
}

#[derive(Clone, Debug, PartialEq)]
pub struct Programme {
    pub channel: String, // XMLTV channel id
    pub start: f64,
    pub stop: f64,
    pub title: String,
    pub sub: String,
    pub desc: String,
}

#[derive(Default)]
struct Guide {
    names: HashMap<String, Vec<String>>, // XMLTV channel id -> display names
    progs: Vec<Programme>,
    at: f64,
    url: String,
    error: String,
}

#[derive(Default)]
struct State {
    channels: Vec<Channel>,
    channels_at: f64,
    errors: Vec<String>,
    guide: Guide,
    guide_busy: bool,
    probes: HashMap<String, (String, bool, f64)>, // url -> (video codec, interlaced, when)
    running: HashMap<String, Child>,              // recording id -> ffmpeg
}

fn st() -> &'static Mutex<State> {
    static S: OnceLock<Mutex<State>> = OnceLock::new();
    S.get_or_init(|| Mutex::new(State::default()))
}

fn lock() -> std::sync::MutexGuard<'static, State> {
    st().lock().unwrap_or_else(|e| e.into_inner())
}

static STORE_LOCK: Mutex<()> = Mutex::new(());

fn load(data: &Path) -> Value {
    std::fs::read(data.join(STORE)).ok().and_then(|b| serde_json::from_slice(&b).ok()).filter(|v: &Value| v.is_object())
        .unwrap_or_else(|| json!({"sources": [], "guideUrl": "", "recordings": [], "rules": []}))
}

fn save(data: &Path, v: &Value) {
    let tmp = data.join(format!("{}.tmp", STORE));
    if std::fs::write(&tmp, serde_json::to_vec_pretty(v).unwrap_or_default()).is_ok() {
        let _ = std::fs::rename(&tmp, data.join(STORE));
    }
}

fn arr<'a>(v: &'a Value, k: &str) -> Vec<&'a Value> {
    v.get(k).and_then(|a| a.as_array()).map(|a| a.iter().collect()).unwrap_or_default()
}

fn s(v: &Value, k: &str) -> String {
    v.get(k).and_then(|x| x.as_str()).unwrap_or("").to_string()
}

fn now() -> f64 {
    crate::util::now()
}

// ------------------------------------------------------------------------------------------------ fetching

fn agent() -> ureq::Agent {
    ureq::AgentBuilder::new().timeout_connect(Duration::from_secs(6)).timeout(Duration::from_secs(60)).build()
}

/// a URL (http/https) or a file on this computer, at most `max` bytes, gunzipped when it is gzip
fn fetch(url: &str, max: u64) -> Result<Vec<u8>, String> {
    let mut raw = Vec::new();
    if url.starts_with("http://") || url.starts_with("https://") {
        let r = agent().get(url).set("User-Agent", "Nimbus").call().map_err(|e| format!("couldn't download it ({})", short(&e.to_string())))?;
        r.into_reader().take(max).read_to_end(&mut raw).map_err(|e| e.to_string())?;
    } else {
        let p = url.strip_prefix("file://").unwrap_or(url);
        std::fs::File::open(p).map_err(|_| "that file isn't there".to_string())?.take(max).read_to_end(&mut raw).map_err(|e| e.to_string())?;
    }
    if raw.starts_with(&[0x1f, 0x8b]) {
        let mut out = Vec::new();
        flate2::read::GzDecoder::new(&raw[..]).take(max * 8).read_to_end(&mut out).map_err(|_| "the file is damaged".to_string())?;
        return Ok(out);
    }
    Ok(raw)
}

fn short(s: &str) -> String {
    s.chars().take(120).collect()
}

// ------------------------------------------------------------------------------------------------ M3U

fn attr(line: &str, key: &str) -> String {
    let pat = format!("{}=\"", key);
    line.find(&pat).and_then(|i| line[i + pat.len()..].split('"').next()).unwrap_or("").to_string()
}

/// `#EXTINF:-1 tvg-id="bbc1.uk" tvg-logo="…" group-title="UK",BBC One` + the next non-comment line (the address)
pub fn parse_m3u(source: &str, text: &str) -> Vec<Channel> {
    let mut out: Vec<Channel> = Vec::new();
    let mut pending: Option<(String, String, String, String, String)> = None;
    for line in text.lines().map(|l| l.trim()) {
        if line.is_empty() {
            continue;
        }
        if let Some(rest) = line.strip_prefix("#EXTINF") {
            let name = rest.rsplit_once(',').map(|(_, n)| n.trim().to_string()).unwrap_or_default();
            let name = if name.is_empty() { attr(rest, "tvg-name") } else { name };
            pending = Some((name, attr(rest, "tvg-id"), attr(rest, "tvg-logo"), attr(rest, "group-title"), attr(rest, "tvg-chno")));
            continue;
        }
        if line.starts_with('#') {
            continue;
        }
        if let Some((name, gid, logo, group, chno)) = pending.take() {
            if !(line.starts_with("http://") || line.starts_with("https://") || line.starts_with("rtmp") || line.starts_with("udp://") || line.starts_with("rtp://")) {
                continue;
            }
            let key = if !gid.is_empty() { gid.clone() } else { format!("{}", fnv(line)) };
            let mut id = format!("{}:{}", source, key);
            if out.iter().any(|c| c.id == id) {
                id = format!("{}:{}", source, fnv(line));
            }
            let number = if !chno.is_empty() { chno } else { (out.len() + 1).to_string() };
            out.push(Channel { id, source: source.into(), name: if name.is_empty() { format!("Channel {}", number) } else { name }, number, logo, group, url: line.to_string(), guide_id: gid });
        }
    }
    out
}

fn fnv(s: &str) -> u64 {
    s.bytes().fold(0xcbf29ce484222325u64, |h, b| (h ^ b as u64).wrapping_mul(0x100000001b3))
}

// ------------------------------------------------------------------------------------------------ HDHomeRun

/// The tuner's channels (`lineup.json`). `base` is http://<address>.
fn hdhr_lineup(source: &str, base: &str) -> Result<Vec<Channel>, String> {
    let base = base.trim_end_matches('/');
    let disc: Value = serde_json::from_slice(&fetch(&format!("{}/discover.json", base), 1 << 20)?).unwrap_or(json!({}));
    let lineup_url = disc.get("LineupURL").and_then(|v| v.as_str()).map(|s| s.to_string()).unwrap_or_else(|| format!("{}/lineup.json", base));
    let v: Value = serde_json::from_slice(&fetch(&lineup_url, 8 << 20)?).map_err(|_| "the tuner's channel list didn't read".to_string())?;
    let mut out = Vec::new();
    for c in v.as_array().cloned().unwrap_or_default() {
        let url = s(&c, "URL");
        if url.is_empty() || c.get("DRM").and_then(|d| d.as_i64()).unwrap_or(0) == 1 {
            continue; // DRM-protected cable channels can't be played
        }
        let number = s(&c, "GuideNumber");
        out.push(Channel { id: format!("{}:{}", source, number), source: source.into(), name: s(&c, "GuideName"), number: number.clone(),
                           logo: String::new(), group: if c.get("HD").and_then(|h| h.as_i64()) == Some(1) { "HD".into() } else { String::new() },
                           url, guide_id: String::new() });
    }
    if out.is_empty() {
        return Err("the tuner has no channels yet: run a channel scan in the HDHomeRun app first".into());
    }
    Ok(out)
}

/// Ask every HDHomeRun on the network to answer (their discovery protocol, UDP port 65001).
pub fn hdhr_discover() -> Vec<Value> {
    let mut pkt = vec![0x00, 0x02, 0x00, 0x0c, 0x01, 0x04, 0x00, 0x00, 0x00, 0x01, 0x02, 0x04, 0xff, 0xff, 0xff, 0xff];
    let mut crc = flate2::Crc::new();
    crc.update(&pkt);
    pkt.extend_from_slice(&crc.sum().to_le_bytes());
    let mut found: Vec<Value> = Vec::new();
    let Ok(sock) = std::net::UdpSocket::bind("0.0.0.0:0") else { return found };
    let _ = sock.set_broadcast(true);
    let _ = sock.set_read_timeout(Some(Duration::from_millis(400)));
    let mut targets = vec!["255.255.255.255:65001".to_string()];
    let lan = crate::remote::lan_ip();
    if let Some((a, _)) = lan.rsplit_once('.') {
        targets.push(format!("{}.255:65001", a));
    }
    let mut ips: Vec<String> = Vec::new();
    for _ in 0..3 {
        for t in &targets {
            let _ = sock.send_to(&pkt, t);
        }
        let mut buf = [0u8; 2048];
        while let Ok((n, from)) = sock.recv_from(&mut buf) {
            if n >= 8 && buf[0] == 0 && buf[1] == 3 {
                let ip = from.ip().to_string();
                if !ips.contains(&ip) {
                    ips.push(ip);
                }
            }
        }
    }
    for ip in ips {
        let base = format!("http://{}", ip);
        let d: Value = fetch(&format!("{}/discover.json", base), 1 << 20).ok().and_then(|b| serde_json::from_slice(&b).ok()).unwrap_or(json!({}));
        found.push(json!({"url": base, "name": d.get("FriendlyName").and_then(|v| v.as_str()).unwrap_or("HDHomeRun"),
                          "model": s(&d, "ModelNumber"), "tuners": d.get("TunerCount").cloned().unwrap_or(json!(null)), "id": s(&d, "DeviceID")}));
    }
    found
}

// ------------------------------------------------------------------------------------------------ XMLTV

fn unescape(s: &str) -> String {
    let mut out = s.replace("&lt;", "<").replace("&gt;", ">").replace("&quot;", "\"").replace("&apos;", "'");
    static NUM: OnceLock<Regex> = OnceLock::new();
    let re = NUM.get_or_init(|| Regex::new(r"&#(x?)([0-9a-fA-F]+);").unwrap());
    out = re.replace_all(&out, |c: &regex::Captures| {
        let n = if &c[1] == "x" { u32::from_str_radix(&c[2], 16).ok() } else { c[2].parse().ok() };
        n.and_then(char::from_u32).map(|ch| ch.to_string()).unwrap_or_default()
    }).to_string();
    out.replace("&amp;", "&")
}

fn days_from_civil(y: i64, m: i64, d: i64) -> i64 {
    let y = if m <= 2 { y - 1 } else { y };
    let era = if y >= 0 { y } else { y - 399 } / 400;
    let yoe = y - era * 400;
    let doy = (153 * (if m > 2 { m - 3 } else { m + 9 }) + 2) / 5 + d - 1;
    let doe = yoe * 365 + yoe / 4 - yoe / 100 + doy;
    era * 146097 + doe - 719468
}

/// "20261216203000 +0000" → seconds since 1970
pub fn xmltv_time(t: &str) -> Option<f64> {
    let t = t.trim();
    let d: String = t.chars().take_while(|c| c.is_ascii_digit()).collect();
    if d.len() < 12 {
        return None;
    }
    let n = |a: usize, b: usize| d.get(a..b).and_then(|x| x.parse::<i64>().ok());
    let (y, mo, da, h, mi) = (n(0, 4)?, n(4, 6)?, n(6, 8)?, n(8, 10)?, n(10, 12)?);
    let sec = n(12, 14).unwrap_or(0);
    let mut epoch = days_from_civil(y, mo, da) * 86400 + h * 3600 + mi * 60 + sec;
    if let Some(off) = t[d.len()..].split_whitespace().next() {
        let sign = if off.starts_with('-') { -1 } else { 1 };
        let o: String = off.chars().filter(|c| c.is_ascii_digit()).collect();
        if o.len() == 4 {
            let mins = o[0..2].parse::<i64>().unwrap_or(0) * 60 + o[2..4].parse::<i64>().unwrap_or(0);
            epoch -= sign * mins * 60;
        }
    }
    Some(epoch as f64)
}

pub fn parse_xmltv(text: &str, from: f64, until: f64) -> (HashMap<String, Vec<String>>, Vec<Programme>) {
    static CH: OnceLock<Regex> = OnceLock::new();
    static DN: OnceLock<Regex> = OnceLock::new();
    static PR: OnceLock<Regex> = OnceLock::new();
    static TAG: OnceLock<Regex> = OnceLock::new();
    let ch = CH.get_or_init(|| Regex::new(r#"(?s)<channel\s+id="([^"]*)"\s*>(.*?)</channel>"#).unwrap());
    let dn = DN.get_or_init(|| Regex::new(r"(?s)<display-name[^>]*>(.*?)</display-name>").unwrap());
    let pr = PR.get_or_init(|| Regex::new(r#"(?s)<programme\s([^>]*)>(.*?)</programme>"#).unwrap());
    let tag = TAG.get_or_init(|| Regex::new(r"(?s)<(title|sub-title|desc)[^>]*>(.*?)</(?:title|sub-title|desc)>").unwrap());
    let mut names: HashMap<String, Vec<String>> = HashMap::new();
    for c in ch.captures_iter(text) {
        let v: Vec<String> = dn.captures_iter(&c[2]).map(|d| unescape(d[1].trim())).collect();
        names.insert(unescape(&c[1]), v);
    }
    let mut progs = Vec::new();
    for p in pr.captures_iter(text) {
        let a = &p[1];
        let (Some(start), Some(stop)) = (xmltv_time(&attr(a, "start")), xmltv_time(&attr(a, "stop"))) else { continue };
        if stop < from || start > until || stop <= start {
            continue;
        }
        let (mut title, mut sub, mut desc) = (String::new(), String::new(), String::new());
        for t in tag.captures_iter(&p[2]) {
            let val = unescape(t[2].trim());
            match &t[1] {
                "title" if title.is_empty() => title = val,
                "sub-title" if sub.is_empty() => sub = val,
                "desc" if desc.is_empty() => desc = val,
                _ => {}
            }
        }
        progs.push(Programme { channel: unescape(&attr(a, "channel")), start, stop, title, sub, desc: desc.chars().take(600).collect() });
    }
    progs.sort_by(|a, b| a.start.total_cmp(&b.start));
    (names, progs)
}

fn norm(s: &str) -> String {
    s.to_lowercase().chars().filter(|c| c.is_alphanumeric()).collect()
}

/// the guide's channel id for one of ours: tvg-id, else a display name equal to its name or number
fn guide_key(c: &Channel, names: &HashMap<String, Vec<String>>) -> Option<String> {
    if !c.guide_id.is_empty() && names.contains_key(&c.guide_id) {
        return Some(c.guide_id.clone());
    }
    let (n, num) = (norm(&c.name), c.number.trim().to_string());
    names.iter().find(|(_, v)| v.iter().any(|d| norm(d) == n)).map(|(k, _)| k.clone())
        .or_else(|| names.iter().find(|(_, v)| !num.is_empty() && v.iter().any(|d| d.trim() == num)).map(|(k, _)| k.clone()))
}

// ------------------------------------------------------------------------------------------------ refreshing

fn refresh_channels(data: &Path, force: bool) {
    {
        let g = lock();
        if !force && now() - g.channels_at < CHANNELS_EVERY && (g.channels_at > 0.0) {
            return;
        }
    }
    let store = load(data);
    let mut all = Vec::new();
    let mut errors = Vec::new();
    for src in arr(&store, "sources") {
        let (id, kind, url, name) = (s(src, "id"), s(src, "kind"), s(src, "url"), s(src, "name"));
        let got = match kind.as_str() {
            "hdhomerun" => hdhr_lineup(&id, &url),
            _ => fetch(&url, 32 << 20).map(|b| parse_m3u(&id, &String::from_utf8_lossy(&b))).and_then(|v| if v.is_empty() { Err("no channels in that playlist".into()) } else { Ok(v) }),
        };
        match got {
            Ok(v) => all.extend(v),
            Err(e) => errors.push(format!("{}: {}", if name.is_empty() { url.clone() } else { name }, e)),
        }
    }
    let mut g = lock();
    g.channels = all;
    g.channels_at = now();
    g.errors = errors;
}

fn refresh_guide(data: &Path, force: bool) {
    let url = s(&load(data), "guideUrl");
    {
        let mut g = lock();
        if g.guide_busy || (!force && g.guide.url == url && now() - g.guide.at < GUIDE_EVERY) {
            return;
        }
        if url.is_empty() {
            g.guide = Guide::default();
            return;
        }
        g.guide_busy = true;
    }
    std::thread::spawn(move || {
        let t = now();
        let r = fetch(&url, 200 << 20).map(|b| parse_xmltv(&String::from_utf8_lossy(&b), t - 3.0 * 3600.0, t + 8.0 * 86400.0));
        let mut g = lock();
        g.guide_busy = false;
        match r {
            Ok((names, progs)) => g.guide = Guide { names, progs, at: now(), url, error: String::new() },
            Err(e) => { g.guide.error = e; g.guide.at = now(); g.guide.url = url; }
        }
    });
}

fn channel(id: &str) -> Option<Channel> {
    lock().channels.iter().find(|c| c.id == id).cloned()
}

/// what's on a channel between `from` and `until`
fn programmes(g: &State, c: &Channel, from: f64, until: f64) -> Vec<Programme> {
    let Some(k) = guide_key(c, &g.guide.names) else { return vec![] };
    g.guide.progs.iter().filter(|p| p.channel == k && p.stop > from && p.start < until).cloned().collect()
}

fn prog_json(p: &Programme) -> Value {
    json!({"start": p.start, "stop": p.stop, "title": p.title, "sub": p.sub, "desc": p.desc})
}

fn chan_json(c: &Channel, g: &State, t: f64, picture: bool) -> Value {
    let ps = programmes(g, c, t, t + 6.0 * 3600.0);
    let still = if picture { json!(format!("/api/live/still?ch={}", crate::util::quote(&c.id))) } else { Value::Null };
    // a playlist channel that is already an HLS stream: Safari and the Mac app play it straight, with no ffmpeg between
    let path = c.url.split(['?', '#']).next().unwrap_or("").to_ascii_lowercase();
    let hls = if picture && (c.url.starts_with("https://") || c.url.starts_with("http://")) && path.ends_with(".m3u8") { json!(c.url) } else { Value::Null };
    json!({"id": c.id, "name": c.name, "number": c.number, "logo": c.logo, "group": c.group, "still": still, "hls": hls,
           "now": ps.first().map(prog_json), "next": ps.get(1).map(prog_json)})
}

// ------------------------------------------------------------------------------------------------ watching

struct ChildOut {
    child: Child,
    out: std::process::ChildStdout,
}
impl Read for ChildOut {
    fn read(&mut self, buf: &mut [u8]) -> std::io::Result<usize> {
        self.out.read(buf)
    }
}
impl Drop for ChildOut {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

/// (video codec, interlaced) of a channel, asked of ffprobe once an hour at most
fn probe(ffprobe: Option<&Path>, url: &str) -> (String, bool) {
    if let Some((c, i, at)) = lock().probes.get(url).cloned() {
        if now() - at < 3600.0 {
            return (c, i);
        }
    }
    let Some(fp) = ffprobe else { return (String::new(), true) };
    let mut cmd = Command::new(fp);
    cmd.args(["-v", "error", "-analyzeduration", "3000000", "-probesize", "3000000", "-select_streams", "v:0",
              "-show_entries", "stream=codec_name,field_order", "-of", "json", url]);
    let out = crate::media::run_cmd(cmd, Duration::from_secs(12)).map(|r| r.1).unwrap_or_default();
    let v: Value = serde_json::from_slice(&out).unwrap_or(json!({}));
    let st = v["streams"].get(0).cloned().unwrap_or(json!({}));
    let codec = s(&st, "codec_name");
    let fo = s(&st, "field_order");
    let interlaced = !(fo.is_empty() || fo == "progressive" || fo == "unknown");
    lock().probes.insert(url.to_string(), (codec.clone(), interlaced, now()));
    (codec, interlaced)
}

/// whether this ffmpeg can open https addresses (the Mac's bundled one couldn't before toolchain r2)
fn has_https(ffmpeg: &Path) -> bool {
    static H: OnceLock<Mutex<HashMap<PathBuf, bool>>> = OnceLock::new();
    let m = H.get_or_init(|| Mutex::new(HashMap::new()));
    if let Some(v) = m.lock().unwrap_or_else(|e| e.into_inner()).get(ffmpeg) {
        return *v;
    }
    let mut cmd = Command::new(ffmpeg);
    cmd.args(["-hide_banner", "-protocols"]);
    let out = crate::media::run_cmd(cmd, Duration::from_secs(10)).map(|r| r.1).unwrap_or_default();
    let ok = String::from_utf8_lossy(&out).lines().any(|l| l.trim() == "https");
    m.lock().unwrap_or_else(|e| e.into_inner()).insert(ffmpeg.to_path_buf(), ok);
    ok
}

fn watch(c: &Ctx, ch: &Channel) -> Resp {
    let Some((ffmpeg, ffprobe, _)) = c.app.lib.ffmpeg_tools() else { return Resp::error(503, "Live TV needs ffmpeg on the computer running Nimbus.") };
    if ch.url.starts_with("https://") && !has_https(&ffmpeg) {
        return Resp::error(503, "This version of Nimbus can't open https channels yet. Update Nimbus on the computer running it.");
    }
    let (codec, interlaced) = probe(ffprobe.as_deref(), &ch.url);
    let tc = crate::transcode::get(&c.app.data, &c.app.config);
    let mut cmd = Command::new(&ffmpeg);
    cmd.args(["-hide_banner", "-loglevel", "error", "-nostdin", "-fflags", "+genpts+discardcorrupt", "-analyzeduration", "2000000",
              "-probesize", "2000000", "-reconnect", "1", "-reconnect_streamed", "1", "-reconnect_delay_max", "5", "-i", &ch.url,
              "-map", "0:v:0?", "-map", "0:a:0?", "-sn", "-dn"]);
    if codec == "h264" && !interlaced {
        cmd.args(["-c:v", "copy"]);
    } else {
        if interlaced || codec.is_empty() {
            cmd.args(["-vf", "yadif=mode=send_frame:deint=interlaced"]);
        }
        if tc.has_videotoolbox() {
            cmd.args(["-c:v", "h264_videotoolbox", "-b:v", "7M", "-maxrate", "9M", "-profile:v", "high", "-realtime", "1"]);
        } else {
            cmd.args(["-c:v", "libx264", "-preset", "veryfast", "-tune", "zerolatency", "-crf", "21", "-maxrate", "8M", "-bufsize", "12M", "-profile:v", "high"]);
        }
        cmd.args(["-pix_fmt", "yuv420p", "-force_key_frames", "expr:gte(t,n_forced*2)"]);
    }
    cmd.args(["-c:a", "aac", "-b:a", "192k", "-ac", "2", "-f", "mp4", "-movflags", "frag_keyframe+empty_moov+default_base_moof",
              "-frag_duration", "1000000", "pipe:1"]);
    cmd.stdin(Stdio::null()).stdout(Stdio::piped()).stderr(Stdio::null());
    let mut child = match cmd.spawn() {
        Ok(ch) => ch,
        Err(_) => return Resp::error(500, "Couldn't start the channel"),
    };
    let Some(out) = child.stdout.take() else { return Resp::error(500, "Couldn't start the channel") };
    Resp::stream(Box::new(ChildOut { child, out }), "video/mp4")
        .with_header("X-Live-Mime", "video/mp4; codecs=\"avc1.640028,mp4a.40.2\"")
        .with_header("X-Live-Copy", if codec == "h264" && !interlaced { "1" } else { "0" })
}

// ------------------------------------------------------------------------------------------------ pictures

const STILL_FRESH: f64 = 30.0 * 60.0;
static STILLS_BUSY: std::sync::atomic::AtomicUsize = std::sync::atomic::AtomicUsize::new(0);

fn still_file(data: &Path, ch: &Channel) -> PathBuf {
    data.join("livestills").join(format!("{:016x}.jpg", fnv(&ch.url)))
}

/// grab one picture from the channel (at most 3 at once, 20 s each)
fn grab_still(ffmpeg: &Path, ch: &Channel, out: &Path) -> bool {
    use std::sync::atomic::Ordering::SeqCst;
    let t0 = now();
    while STILLS_BUSY.load(SeqCst) >= 1 {
        if now() - t0 > 120.0 {
            return false;
        }
        std::thread::sleep(Duration::from_millis(200));
    }
    STILLS_BUSY.fetch_add(1, SeqCst);
    let _ = std::fs::create_dir_all(out.parent().unwrap_or(Path::new(".")));
    let tmp = out.with_extension("part.jpg");
    let mut cmd = Command::new(ffmpeg);
    cmd.args(["-hide_banner", "-loglevel", "error", "-nostdin", "-analyzeduration", "2000000", "-probesize", "2000000", "-i", &ch.url,
              "-map", "0:V:0", "-frames:v", "1", "-vf", "yadif=deint=interlaced,scale=480:-2", "-q:v", "5", "-threads", "1", "-y"]).arg(&tmp);
    let ok = crate::media::run_cmd(cmd, Duration::from_secs(20)).map(|r| r.0).unwrap_or(false)
        && tmp.metadata().map(|m| m.len() > 0).unwrap_or(false)
        && std::fs::rename(&tmp, out).is_ok();
    let _ = std::fs::remove_file(&tmp);
    STILLS_BUSY.fetch_sub(1, SeqCst);
    ok
}

/// Queue a picture grab (each channel once; at most 6 waiting, 1 running) — never blocks the caller.
fn grab_later(ffmpeg: PathBuf, ch: Channel, file: PathBuf) {
    static WAITING: OnceLock<Mutex<std::collections::HashSet<PathBuf>>> = OnceLock::new();
    let w = WAITING.get_or_init(|| Mutex::new(Default::default()));
    {
        let mut g = w.lock().unwrap_or_else(|e| e.into_inner());
        if g.len() >= 6 || !g.insert(file.clone()) {
            return;
        }
    }
    std::thread::spawn(move || {
        grab_still(&ffmpeg, &ch, &file);
        w.lock().unwrap_or_else(|e| e.into_inner()).remove(&file);
    });
}

fn still(c: &Ctx, store: &Value, ch: &Channel) -> Resp {
    let tuner = arr(store, "sources").iter().any(|src| s(src, "id") == ch.source && s(src, "kind") == "hdhomerun");
    let Some((ffmpeg, _, _)) = c.app.lib.ffmpeg_tools() else { return Resp::error(404, "No picture") };
    if tuner {
        return Resp::error(404, "No picture"); // a tuner only has a few slots: keep them for watching
    }
    let file = still_file(&c.app.data, ch);
    let age = file.metadata().and_then(|m| m.modified()).ok().and_then(|t| t.elapsed().ok()).map(|d| d.as_secs_f64());
    // never keep a request waiting on ffmpeg (a playlist can have hundreds of channels, each card asks): pictures are
    // grabbed in the background, a few at a time, and the page asks again a little later
    if age.map(|a| a >= STILL_FRESH).unwrap_or(true) {
        grab_later(ffmpeg, ch.clone(), file.clone());
    }
    if age.is_none() {
        return Resp::error(404, "No picture yet").with_header("Cache-Control", "no-store");
    }
    Resp::file(file, true).with_header("Cache-Control", "private, max-age=600")
}

// ------------------------------------------------------------------------------------------------ recording

fn safe_name(s: &str) -> String {
    let t: String = s.chars().map(|c| if "/\\:*?\"<>|".contains(c) || c.is_control() { ' ' } else { c }).collect();
    let t = t.split_whitespace().collect::<Vec<_>>().join(" ");
    if t.is_empty() { "Recording".into() } else { t.chars().take(100).collect() }
}

fn stamp(t: f64) -> String {
    let secs = t as i64;
    let days = secs.div_euclid(86400);
    let (y, m, d) = civil_from_days(days);
    let rem = secs.rem_euclid(86400);
    format!("{:04}-{:02}-{:02} {:02}{:02}", y, m, d, rem / 3600, (rem % 3600) / 60)
}

fn civil_from_days(z: i64) -> (i64, i64, i64) {
    let z = z + 719468;
    let era = if z >= 0 { z } else { z - 146096 } / 146097;
    let doe = z - era * 146097;
    let yoe = (doe - doe / 1460 + doe / 36524 - doe / 146096) / 365;
    let y = yoe + era * 400;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let d = doy - (153 * mp + 2) / 5 + 1;
    let m = if mp < 10 { mp + 3 } else { mp - 9 };
    (if m <= 2 { y + 1 } else { y }, m, d)
}

/// One pass of the recorder (every 15 s): series rules → recordings, start the due ones, notice the finished ones.
fn recorder_pass(data: &Path, lib: &crate::library::Library) {
    let _g = STORE_LOCK.lock().unwrap_or_else(|e| e.into_inner());
    let mut store = load(data);
    let t = now();
    let mut changed = false;
    // every-episode rules
    let rules: Vec<Value> = arr(&store, "rules").into_iter().cloned().collect();
    if !rules.is_empty() {
        let found: Vec<(Channel, Programme)> = {
            let g = lock();
            let mut v = Vec::new();
            for r in &rules {
                let (title, chid) = (norm(&s(r, "title")), s(r, "ch"));
                for c in g.channels.iter().filter(|c| chid.is_empty() || c.id == chid) {
                    for p in programmes(&g, c, t, t + 2.0 * 86400.0) {
                        if norm(&p.title) == title {
                            v.push((c.clone(), p));
                        }
                    }
                }
            }
            v
        };
        let mut recs: Vec<Value> = arr(&store, "recordings").into_iter().cloned().collect();
        for (c, p) in found {
            let dup = recs.iter().any(|r| s(r, "ch") == c.id && (r["start"].as_f64().unwrap_or(0.0) - p.start).abs() < 60.0);
            // one airing per title and start time, even when it repeats on another channel at the same time
            let same = recs.iter().any(|r| norm(&s(r, "title")) == norm(&p.title) && (r["start"].as_f64().unwrap_or(0.0) - p.start).abs() < 60.0 && s(r, "sub") == p.sub);
            if !dup && !same {
                recs.push(json!({"id": crate::util::token_hex(6), "ch": c.id, "channel": c.name, "title": p.title, "sub": p.sub,
                                  "start": p.start, "stop": p.stop, "status": "scheduled", "rule": true}));
                changed = true;
            }
        }
        store["recordings"] = json!(recs);
    }
    // start / check
    let root = lib.roots().into_iter().find(|r| r.main).map(|r| r.real);
    let ffmpeg = lib.ffmpeg_tools().map(|t| t.0);
    let mut recs: Vec<Value> = arr(&store, "recordings").into_iter().cloned().collect();
    let mut g = lock();
    for r in recs.iter_mut() {
        let id = s(r, "id");
        let status = s(r, "status");
        let (start, stop) = (r["start"].as_f64().unwrap_or(0.0), r["stop"].as_f64().unwrap_or(0.0));
        if status == "scheduled" && stop + LATE < t {
            r["status"] = json!("missed");
            changed = true;
        } else if status == "scheduled" && start - EARLY <= t {
            let ch = g.channels.iter().find(|c| c.id == s(r, "ch")).cloned();
            match (ch, &root, &ffmpeg) {
                (Some(ch), Some(root), Some(ffmpeg)) => {
                    let title = safe_name(&s(r, "title"));
                    let dir = root.join("Live TV Recordings").join(&title);
                    let sub = s(r, "sub");
                    let name = if sub.is_empty() { format!("{} - {}.ts", title, stamp(start)) } else { format!("{} - {} - {}.ts", title, safe_name(&sub), stamp(start)) };
                    let file = dir.join(name);
                    let secs = (stop + LATE - t).max(60.0);
                    let _ = std::fs::create_dir_all(&dir);
                    let mut cmd = Command::new(ffmpeg);
                    cmd.args(["-hide_banner", "-loglevel", "error", "-nostdin", "-reconnect", "1", "-reconnect_streamed", "1",
                              "-reconnect_delay_max", "10", "-i", &ch.url, "-map", "0:v?", "-map", "0:a?", "-c", "copy",
                              "-t", &format!("{:.0}", secs), "-f", "mpegts", "-y"]).arg(&file);
                    cmd.stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null());
                    match cmd.spawn() {
                        Ok(child) => {
                            g.running.insert(id.clone(), child);
                            r["status"] = json!("recording");
                            r["file"] = json!(file.to_string_lossy());
                        }
                        Err(_) => r["status"] = json!("failed"),
                    }
                }
                (None, _, _) => r["status"] = json!("failed"),
                _ => r["status"] = json!("failed"),
            }
            if s(r, "status") == "failed" {
                r["error"] = json!("The channel or the library folder wasn't available");
            }
            changed = true;
        } else if status == "recording" {
            let done = match g.running.get_mut(&id) {
                Some(child) => child.try_wait().ok().flatten().is_some(),
                None => true, // Nimbus restarted while recording: what was saved is kept
            };
            if done {
                g.running.remove(&id);
                let ok = Path::new(&s(r, "file")).metadata().map(|m| m.len() > 1_000_000).unwrap_or(false);
                r["status"] = json!(if ok { "done" } else { "failed" });
                changed = true;
                if ok {
                    lib.invalidate();
                }
            }
        }
    }
    drop(g);
    // keep a month of history
    let before = recs.len();
    recs.retain(|r| !(matches!(s(r, "status").as_str(), "done" | "failed" | "missed" | "cancelled") && r["stop"].as_f64().unwrap_or(0.0) < t - 30.0 * 86400.0));
    if changed || recs.len() != before {
        store["recordings"] = json!(recs);
        save(data, &store);
    }
}

fn start_recorder(c: &Ctx) {
    static STARTED: OnceLock<()> = OnceLock::new();
    let data = c.app.data.clone();
    let lib = c.app.lib.clone();
    STARTED.get_or_init(|| {
        let _ = std::thread::Builder::new().name("live-recorder".into()).spawn(move || loop {
            refresh_channels(&data, false);
            refresh_guide(&data, false);
            recorder_pass(&data, &lib);
            std::thread::sleep(Duration::from_secs(15));
        });
    });
}

// ------------------------------------------------------------------------------------------------ endpoints

pub fn endpoints(c: &Ctx) -> Option<Resp> {
    if !c.path.starts_with("/api/live") || !(c.path == "/api/live" || c.path.starts_with("/api/live/")) {
        return None;
    }
    // profiles with parental limits don't get live channels (nothing on them is rated)
    if crate::parental::restricts(&crate::parental::layers_for(c.app, c.req, c.a)) {
        return Some(Resp::error(403, "Live TV isn't available on this profile"));
    }
    let data = c.app.data.clone();
    let store = load(&data);
    if !arr(&store, "sources").is_empty() || !arr(&store, "recordings").is_empty() {
        start_recorder(c);
    }
    let manage = c.can_manage;
    Some(match (c.method, c.path) {
        ("GET", "/api/live") => {
            refresh_channels(&data, false);
            refresh_guide(&data, false);
            let t = now();
            let g = lock();
            let tuners: Vec<String> = arr(&store, "sources").iter().filter(|x| s(x, "kind") == "hdhomerun").map(|x| s(x, "id")).collect();
            let chans: Vec<Value> = g.channels.iter().map(|ch| chan_json(ch, &g, t, !tuners.contains(&ch.source))).collect();
            Resp::json(&json!({"sources": store["sources"], "guideUrl": store["guideUrl"], "canManage": manage,
                               "channels": chans, "errors": g.errors, "guide": {"loaded": !g.guide.progs.is_empty(), "loading": g.guide_busy,
                               "error": g.guide.error, "programmes": g.guide.progs.len()},
                               "recorder": c.app.lib.ffmpeg_tools().is_some()}), 200)
        }
        ("GET", "/api/live/guide") => {
            let hours: f64 = c.q("hours").parse().unwrap_or(12.0f64).clamp(1.0, 48.0);
            let t = now();
            let g = lock();
            let out: Vec<Value> = g.channels.iter().map(|ch| json!({"id": ch.id, "programmes": programmes(&g, ch, t - 1800.0, t + hours * 3600.0).iter().map(prog_json).collect::<Vec<_>>()})).collect();
            Resp::json(&json!({"now": t, "channels": out}), 200)
        }
        ("GET", "/api/live/watch") => {
            refresh_channels(&data, false);
            match channel(&c.q("ch")) {
                Some(ch) => watch(c, &ch),
                None => Resp::error(404, "That channel isn't there any more"),
            }
        }
        ("GET", "/api/live/still") => {
            refresh_channels(&data, false);
            match channel(&c.q("ch")) {
                Some(ch) => still(c, &store, &ch),
                None => Resp::error(404, "That channel isn't there any more"),
            }
        }
        ("GET", "/api/live/recordings") => Resp::json(&json!({"recordings": store["recordings"], "rules": store["rules"]}), 200),
        ("POST", "/api/live/discover") if manage => Resp::json(&json!({"tuners": hdhr_discover()}), 200),
        ("POST", "/api/live/sources") if manage => {
            let body = c.body(16 << 10).unwrap_or(json!({}));
            let action = s(&body, "action");
            let _g = STORE_LOCK.lock().unwrap_or_else(|e| e.into_inner());
            let mut store = load(&data);
            let mut sources: Vec<Value> = arr(&store, "sources").into_iter().cloned().collect();
            match action.as_str() {
                "add" => {
                    let kind = if s(&body, "kind") == "hdhomerun" { "hdhomerun" } else { "m3u" };
                    let mut url = s(&body, "url").trim().to_string();
                    if url.is_empty() {
                        return Some(Resp::error(400, "Add the address of the playlist or tuner"));
                    }
                    if kind == "hdhomerun" && !url.starts_with("http") {
                        url = format!("http://{}", url);
                    }
                    if sources.iter().any(|x| s(x, "url") == url) {
                        return Some(Resp::error(409, "That's already added"));
                    }
                    let id = crate::util::token_hex(4);
                    // check it before keeping it
                    let test = if kind == "hdhomerun" { hdhr_lineup(&id, &url).map(|v| v.len()) } else { fetch(&url, 32 << 20).map(|b| parse_m3u(&id, &String::from_utf8_lossy(&b)).len()) };
                    match test {
                        Ok(0) => return Some(Resp::error(400, "No channels in that playlist")),
                        Ok(_) => {}
                        Err(e) => return Some(Resp::error(400, &format!("Couldn't read it: {}", e))),
                    }
                    let name = { let n = s(&body, "name"); if n.is_empty() { if kind == "hdhomerun" { "HDHomeRun".into() } else { "Playlist".into() } } else { n } };
                    sources.push(json!({"id": id, "kind": kind, "url": url, "name": name}));
                }
                "remove" => {
                    let id = s(&body, "id");
                    sources.retain(|x| s(x, "id") != id);
                }
                "refresh" => {}
                _ => return Some(Resp::error(400, "add, remove or refresh")),
            }
            store["sources"] = json!(sources);
            save(&data, &store);
            drop(_g);
            refresh_channels(&data, true);
            start_recorder(c);
            Resp::json(&json!({"ok": true, "sources": store["sources"], "channels": lock().channels.len(), "errors": lock().errors}), 200)
        }
        ("POST", "/api/live/guide") if manage => {
            let body = c.body(16 << 10).unwrap_or(json!({}));
            let url = s(&body, "url").trim().to_string();
            {
                let _g = STORE_LOCK.lock().unwrap_or_else(|e| e.into_inner());
                let mut store = load(&data);
                store["guideUrl"] = json!(url);
                save(&data, &store);
            }
            refresh_guide(&data, true);
            Resp::json(&json!({"ok": true, "loading": !url.is_empty()}), 200)
        }
        ("POST", "/api/live/record") if manage => {
            let body = c.body(16 << 10).unwrap_or(json!({}));
            let Some(ch) = channel(&s(&body, "ch")) else { return Some(Resp::error(404, "That channel isn't there any more")) };
            let title = s(&body, "title");
            let _g = STORE_LOCK.lock().unwrap_or_else(|e| e.into_inner());
            let mut store = load(&data);
            if body.get("series").and_then(|v| v.as_bool()) == Some(true) {
                if title.is_empty() {
                    return Some(Resp::error(400, "Which programme?"));
                }
                let mut rules: Vec<Value> = arr(&store, "rules").into_iter().cloned().collect();
                if !rules.iter().any(|r| norm(&s(r, "title")) == norm(&title)) {
                    rules.push(json!({"id": crate::util::token_hex(6), "title": title, "ch": ch.id, "channel": ch.name}));
                }
                store["rules"] = json!(rules);
            } else {
                let (start, stop) = (body["start"].as_f64().unwrap_or(0.0), body["stop"].as_f64().unwrap_or(0.0));
                if stop <= start || stop < now() || stop - start > 12.0 * 3600.0 {
                    return Some(Resp::error(400, "Pick a start and end time (up to 12 hours)"));
                }
                let mut recs: Vec<Value> = arr(&store, "recordings").into_iter().cloned().collect();
                recs.push(json!({"id": crate::util::token_hex(6), "ch": ch.id, "channel": ch.name, "title": if title.is_empty() { ch.name.clone() } else { title },
                                 "sub": s(&body, "sub"), "start": start, "stop": stop, "status": "scheduled"}));
                store["recordings"] = json!(recs);
            }
            save(&data, &store);
            drop(_g);
            start_recorder(c);
            Resp::json(&json!({"ok": true, "recordings": store["recordings"], "rules": store["rules"]}), 200)
        }
        ("POST", "/api/live/record/cancel") if manage => {
            let body = c.body(16 << 10).unwrap_or(json!({}));
            let id = s(&body, "id");
            let _g = STORE_LOCK.lock().unwrap_or_else(|e| e.into_inner());
            let mut store = load(&data);
            let mut recs: Vec<Value> = arr(&store, "recordings").into_iter().cloned().collect();
            if let Some(mut child) = lock().running.remove(&id) {
                let _ = child.kill();
                let _ = child.wait();
            }
            for r in recs.iter_mut().filter(|r| s(r, "id") == id) {
                r["status"] = json!(if s(r, "status") == "recording" { "done" } else { "cancelled" });
            }
            recs.retain(|r| !(s(r, "id") == id && s(r, "status") == "cancelled"));
            let mut rules: Vec<Value> = arr(&store, "rules").into_iter().cloned().collect();
            rules.retain(|r| s(r, "id") != id);
            store["recordings"] = json!(recs);
            store["rules"] = json!(rules);
            save(&data, &store);
            Resp::json(&json!({"ok": true, "recordings": store["recordings"], "rules": store["rules"]}), 200)
        }
        (_, "/api/live/discover" | "/api/live/sources" | "/api/live/record" | "/api/live/record/cancel") | ("POST", "/api/live/guide") => {
            Resp::error(403, "Only the owner or an admin can change Live TV")
        }
        _ => Resp::error(404, "Unknown endpoint"),
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn reads_m3u_playlists() {
        let m = "#EXTM3U\n#EXTINF:-1 tvg-id=\"bbc1.uk\" tvg-logo=\"http://x/l.png\" group-title=\"UK\",BBC One\nhttp://example/1.m3u8\n\
                 #EXTINF:-1,Plain Channel\n#EXTVLCOPT:foo\nhttps://example/2.ts\n#EXTINF:-1,No address\n";
        let v = parse_m3u("s", m);
        assert_eq!(v.len(), 2);
        assert_eq!((v[0].name.as_str(), v[0].guide_id.as_str(), v[0].group.as_str(), v[0].logo.as_str()), ("BBC One", "bbc1.uk", "UK", "http://x/l.png"));
        assert_eq!(v[0].id, "s:bbc1.uk");
        assert_eq!((v[1].name.as_str(), v[1].url.as_str(), v[1].number.as_str()), ("Plain Channel", "https://example/2.ts", "2"));
    }

    #[test]
    fn reads_xmltv_guides() {
        let x = r#"<tv><channel id="bbc1.uk"><display-name>BBC One</display-name><display-name>1</display-name></channel>
<programme start="20261216200000 +0000" stop="20261216210000 +0000" channel="bbc1.uk"><title lang="en">News &amp; Weather</title><desc>Today&#39;s news.</desc></programme>
<programme start="20261216210000 +0100" stop="20261216220000 +0100" channel="bbc1.uk"><title>Drama</title><sub-title>Part 2</sub-title></programme>
</tv>"#;
        let (names, progs) = parse_xmltv(x, 0.0, f64::MAX);
        assert_eq!(names["bbc1.uk"], vec!["BBC One".to_string(), "1".to_string()]);
        assert_eq!(progs.len(), 2);
        assert_eq!(progs[0].title, "News & Weather");
        assert_eq!(progs[0].desc, "Today's news.");
        assert_eq!(progs[0].start, xmltv_time("20261216200000 +0000").unwrap());
        assert_eq!(progs[1].start - progs[0].start, 0.0, "21:00 at +0100 is 20:00 UTC");
        assert_eq!(progs[1].sub, "Part 2");
        // matched to a channel by tvg-id, by name, or by number
        let mut c = Channel { id: "a".into(), source: "s".into(), name: "bbc one".into(), number: "9".into(), logo: "".into(), group: "".into(), url: "".into(), guide_id: "".into() };
        assert_eq!(guide_key(&c, &names).as_deref(), Some("bbc1.uk"));
        c.name = "x".into();
        c.number = "1".into();
        assert_eq!(guide_key(&c, &names).as_deref(), Some("bbc1.uk"));
    }

    #[test]
    fn times_and_names() {
        assert_eq!(xmltv_time("19700101000000 +0000"), Some(0.0));
        assert_eq!(xmltv_time("20000301000000"), Some(951868800.0));
        assert_eq!(stamp(951868800.0), "2000-03-01 0000");
        assert_eq!(safe_name("a/b: c?"), "a b c");
    }
}
