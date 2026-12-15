//! Casting (Chromecast, AirPlay): the TV fetches the video itself, so it needs an address it can reach without
//! signing in. `POST /api/cast/start?v=<video>` (signed in, same rules as playing it) hands out a short-lived
//! ticket and a plain-HTTP address on this computer's home-network address:
//!
//!   http://<lan ip>:<port>/cast/<ticket>/media.mp4     the file itself, when the TV can play it as it is
//!                                                       (MP4 / MOV / M4V, H.264, AAC / MP3 / AC-3)
//!   http://<lan ip>:<port>/cast/<ticket>/master.m3u8   otherwise a stream converted on the fly (HLS, H.264 + AAC,
//!                                                       the same converter the players use away from home)
//!
//! The ticket is the only key: 128 random bits, one video, gone after 8 hours or `POST /api/cast/stop`. Those
//! addresses only answer from the home network (private / link-local / loopback peers). Responses carry
//! `Access-Control-Allow-Origin: *` because the Chromecast's player loads HLS with XHR.

use crate::http::Resp;
use crate::routes::Ctx;
use serde_json::{json, Value};
use std::collections::HashMap;
use std::sync::{Mutex, OnceLock};

const TTL: f64 = 8.0 * 3600.0;
const MAX_TICKETS: usize = 32;

#[derive(Clone)]
enum Src {
    File(std::path::PathBuf),
    Hls(String),
}

#[derive(Clone)]
struct Ticket {
    src: Src,
    until: f64,
    owner: String,
}

fn tickets() -> &'static Mutex<HashMap<String, Ticket>> {
    static T: OnceLock<Mutex<HashMap<String, Ticket>>> = OnceLock::new();
    T.get_or_init(|| Mutex::new(HashMap::new()))
}

/// what a Chromecast's default player / an Apple TV plays straight from the file
fn castable(probe: &Value, f: &std::path::Path) -> bool {
    let ext = f.extension().map(|e| e.to_string_lossy().to_lowercase()).unwrap_or_default();
    if !matches!(ext.as_str(), "mp4" | "m4v" | "mov") {
        return false;
    }
    let s = |v: &Value| v.as_str().unwrap_or("").to_lowercase();
    let vc = s(&probe["video"]["codec"]);
    let ac = probe.get("audio").and_then(|a| a.as_array()).and_then(|a| a.first()).map(|a| s(&a["codec"])).unwrap_or_else(|| s(&probe["audio"]["codec"]));
    let v_ok = vc == "h264" || vc.is_empty();
    let a_ok = ac.is_empty() || matches!(ac.as_str(), "aac" | "mp3" | "ac3" | "eac3");
    v_ok && a_ok
}

/// the plain-HTTP address of this computer on the home network, if it listens there
fn lan_base() -> Option<String> {
    crate::remote::base_urls()
        .into_iter()
        .find(|u| u.get("kind").and_then(|k| k.as_str()) == Some("lan") && u.get("tls").and_then(|t| t.as_bool()) == Some(false))
        .and_then(|u| u.get("url").and_then(|x| x.as_str()).map(|s| s.trim_end_matches('/').to_string()))
}

fn home_peer(ip: &str) -> bool {
    matches!(crate::transcode::classify(ip), "loopback" | "private")
}

fn start(c: &Ctx) -> Resp {
    let rel = c.q("v");
    if rel.is_empty() {
        return Resp::error(400, "Which video?");
    }
    let Some(base) = lan_base() else {
        return Resp::error(409, "Casting needs Nimbus to be reachable on your home network. On the computer running Nimbus, open Settings → Devices and turn on \"Other devices at home\".");
    };
    let tc = crate::transcode::get(&c.app.data, &c.app.config);
    let f = match crate::transcode::video_file(&c.app.lib, &rel) {
        Ok(f) => f,
        Err(e) => return Resp::error(404, &e),
    };
    let probe = tc.probe(&f).unwrap_or_else(|| json!({}));
    let owner = c.owner.clone().unwrap_or_default();
    let (src, name, ctype) = if castable(&probe, &f) {
        (Src::File(f.clone()), "media.mp4", "video/mp4")
    } else {
        let body = json!({"video": rel, "quality": "1080p", "client": "cast", "direct": false});
        match tc.start(&c.app.lib, &body, &owner, "private") {
            Ok(v) => match v.get("session").and_then(|s| s.as_str()) {
                Some(sid) => (Src::Hls(sid.to_string()), "master.m3u8", "application/x-mpegURL"),
                None => return Resp::error(500, "Couldn't start the stream for the TV"),
            },
            Err((code, msg)) => return Resp::error(code, &msg),
        }
    };
    let id = crate::util::token_hex(16);
    let now = crate::util::now();
    {
        let mut t = tickets().lock().unwrap_or_else(|e| e.into_inner());
        t.retain(|_, k| k.until > now);
        if t.len() >= MAX_TICKETS {
            if let Some(oldest) = t.iter().min_by(|a, b| a.1.until.total_cmp(&b.1.until)).map(|(k, _)| k.clone()) {
                t.remove(&oldest);
            }
        }
        t.insert(id.clone(), Ticket { src, until: now + TTL, owner });
    }
    Resp::json(&json!({"ticket": id, "url": format!("{}/cast/{}/{}", base, id, name), "contentType": ctype,
                      "converted": name != "media.mp4"}), 200)
}

fn stop(c: &Ctx) -> Resp {
    let body = c.body(1024).unwrap_or_else(|_| json!({}));
    let id = body.get("ticket").and_then(|t| t.as_str()).unwrap_or("").to_string();
    let gone = tickets().lock().unwrap_or_else(|e| e.into_inner()).remove(&id);
    if let Some(Ticket { src: Src::Hls(sid), owner, .. }) = gone {
        crate::transcode::get(&c.app.data, &c.app.config).stop(&sid, &owner);
    }
    Resp::json(&json!({"ok": true}), 200)
}

fn serve(c: &Ctx, rest: &str) -> Resp {
    if !home_peer(&c.req.peer) {
        return Resp::error(403, "Casting works on the home network only.");
    }
    let (id, name) = rest.split_once('/').unwrap_or((rest, ""));
    let t = {
        let t = tickets().lock().unwrap_or_else(|e| e.into_inner());
        t.get(id).cloned()
    };
    let Some(t) = t.filter(|t| t.until > crate::util::now()) else {
        return Resp::error(404, "This cast has ended.");
    };
    let r = match &t.src {
        Src::File(f) if name == "media.mp4" => Resp::file(f.clone(), true),
        Src::Hls(sid) => {
            let ok = (1..=24).contains(&name.len()) && name.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'.' || b == b'-');
            if !ok {
                return Resp::error(404, "Not found");
            }
            crate::transcode::get(&c.app.data, &c.app.config).serve(sid, name, "")
        }
        _ => Resp::error(404, "Not found"),
    };
    r.with_header("Access-Control-Allow-Origin", "*")
}

pub fn endpoints(c: &Ctx) -> Option<Resp> {
    if let Some(rest) = c.path.strip_prefix("/cast/") {
        if c.method == "OPTIONS" {
            return Some(Resp::bytes(vec![], "text/plain").with_header("Access-Control-Allow-Origin", "*")
                .with_header("Access-Control-Allow-Headers", "Range, Content-Type").with_header("Access-Control-Allow-Methods", "GET, HEAD, OPTIONS"));
        }
        return Some(if c.get() || c.method == "HEAD" { serve(c, rest) } else { Resp::error(405, "GET only") });
    }
    match (c.path, c.post()) {
        ("/api/cast/start", true) => Some(start(c)),
        ("/api/cast/stop", true) => Some(stop(c)),
        _ => None,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn what_plays_on_a_tv_as_it_is() {
        let p = |v: &str, a: &str| json!({"video": {"codec": v}, "audio": [{"codec": a}]});
        assert!(castable(&p("h264", "aac"), std::path::Path::new("a.mp4")));
        assert!(!castable(&p("hevc", "aac"), std::path::Path::new("a.mp4")), "HEVC goes through the converter");
        assert!(!castable(&p("h264", "dts"), std::path::Path::new("a.mp4")), "DTS isn't played by TVs");
        assert!(!castable(&p("h264", "aac"), std::path::Path::new("a.mkv")), "MKV isn't either");
    }

    #[test]
    fn only_home_network_peers() {
        assert!(home_peer("192.168.1.20") && home_peer("10.0.0.4") && home_peer("127.0.0.1"));
        assert!(!home_peer("8.8.8.8"));
    }
}
