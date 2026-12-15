//! Watch parties: up to 6 people watch the same title in sync. Memory only — a party lives on the host's server
//! and ends with it. Guests are anyone signed in to this server (on the LAN or through the anywhere tunnel), so no
//! port forwarding is ever needed. Each person holds a secret party token; others see a random public id.
//!
//! Sync model: the server owns one playback record {title, ep, seq, state, pos at ref, ref (server time), rate}.
//! Every play / pause / rate change takes effect at `ref = now + LEAD`, so every client acts at the same instant
//! on the shared clock (GET /api/party/clock). A new title bumps `seq` and enters "loading": playback starts for
//! everyone once each member has reported it buffered (or a deadline passes). A seek while playing does the same
//! (everyone jumps, holds until all have buffered there, then starts together): letting the seeker play on while
//! the others caught up made them hard-seek over and over while still buffering, which is what broke parties after
//! a skip. A seek while paused just moves everyone. "stop" (the leader closed the player) clears the title for
//! everyone.
use crate::http::Resp;
use crate::routes::Ctx;
use crate::util::now;
use serde_json::{json, Value};
use std::collections::HashMap;
use std::sync::{Condvar, Mutex, MutexGuard, OnceLock};
use std::time::Duration;

pub const MAX_MEMBERS: usize = 6;
const MAX_PARTIES: usize = 64;
/// every scheduled action happens this far in the future, so all clients receive it before it is due (1 s: guests
/// on the anywhere tunnel, through a relay, can take a few hundred ms to hear of it)
pub const LEAD: f64 = 1.0;
/// how long a new title waits for slow members (a phone opening it through the tunnel) before starting anyway
const MEDIA_WAIT: f64 = 30.0;
/// how long a seek waits for everyone to buffer at the new place
const SEEK_WAIT: f64 = 10.0;
const STALE_S: f64 = 20.0;
const DROP_S: f64 = 90.0;
const MAX_AGE: f64 = 12.0 * 3600.0;
const POLL_S: f64 = 20.0;
pub const FAIL_MAX: usize = 8;
const FAIL_WINDOW: f64 = 600.0;
const GONE_KEEP: f64 = 120.0;

#[derive(Clone, Debug, Default)]
pub struct Member {
    pub id: String,
    pub token: String,
    pub uid: Option<String>,
    pub name: String,
    pub look: Value,
    pub joined: f64,
    pub last: f64,
    /// the playback seq this member has buffered and is ready for
    pub ready_seq: u64,
    pub blocked: bool,
}

#[derive(Clone, Debug)]
pub struct Play {
    pub title: String,
    pub ep: String,
    pub seq: u64,
    /// idle | loading | playing | paused
    pub state: &'static str,
    /// the state to enter when loading finishes
    pub resume: &'static str,
    pub pos: f64,
    pub at: f64,
    pub rate: f64,
    pub deadline: f64,
    pub subs: Value,
    pub audio: Value,
}

impl Default for Play {
    fn default() -> Play {
        Play { title: String::new(), ep: String::new(), seq: 0, state: "idle", resume: "playing", pos: 0.0, at: 0.0, rate: 1.0, deadline: 0.0, subs: Value::Null, audio: Value::Null }
    }
}

impl Play {
    /// media position at server time t
    pub fn pos_at(&self, t: f64) -> f64 {
        if self.state == "playing" && t > self.at {
            self.pos + (t - self.at) * self.rate
        } else {
            self.pos
        }
    }
}

#[derive(Clone, Debug, Default)]
pub struct Party {
    pub id: String,
    pub code: String,
    pub host: String,
    pub members: Vec<Member>,
    pub anyone_control: bool,
    pub guests_pick: bool,
    pub play: Play,
    pub version: u64,
    pub created: f64,
}

pub enum Act {
    Media { title: String, ep: String, at: f64 },
    Play(Option<f64>),
    Pause(Option<f64>),
    Seek(f64),
    Rate(f64),
    Subs(Value),
    Audio(Value),
    /// the leader closed the player: nothing plays for anyone until the next pick
    Stop,
}

impl Party {
    pub fn member(&self, id: &str) -> Option<&Member> {
        self.members.iter().find(|m| m.id == id)
    }
    fn member_mut(&mut self, id: &str) -> Option<&mut Member> {
        self.members.iter_mut().find(|m| m.id == id)
    }
    pub fn can_control(&self, id: &str) -> bool {
        id == self.host || self.anyone_control
    }
    pub fn can_pick(&self, id: &str) -> bool {
        id == self.host || self.guests_pick
    }
    fn bump(&mut self) {
        self.version += 1;
    }

    /// Apply a playback action from member `who` at server time `t`. Err = not allowed / bad value.
    pub fn act(&mut self, who: &str, a: Act, t: f64) -> Result<(), &'static str> {
        let picking = matches!(a, Act::Media { .. });
        if picking && !self.can_pick(who) {
            return Err("Only the party leader can pick what to watch.");
        }
        if !picking && !self.can_control(who) {
            return Err("Only the party leader controls playback.");
        }
        if matches!(a, Act::Stop) && self.play.title.is_empty() {
            return Ok(());
        }
        if !picking && self.play.title.is_empty() {
            return Err("Nothing is playing yet.");
        }
        let p = &mut self.play;
        match a {
            Act::Media { title, ep, at } => {
                p.title = title;
                p.ep = ep;
                p.seq += 1;
                p.pos = at.max(0.0);
                p.at = t;
                p.state = "loading";
                p.resume = "playing";
                p.deadline = t + MEDIA_WAIT;
                p.subs = Value::Null;
                p.audio = Value::Null;
            }
            Act::Play(pos) => {
                if p.state == "loading" {
                    p.resume = "playing";
                } else {
                    p.pos = pos.unwrap_or_else(|| p.pos_at(t + LEAD)).max(0.0);
                    p.at = t + LEAD;
                    p.state = "playing";
                }
            }
            Act::Pause(pos) => {
                if p.state == "loading" {
                    p.resume = "paused";
                } else {
                    p.pos = pos.unwrap_or_else(|| p.pos_at(t + LEAD)).max(0.0);
                    p.at = t + LEAD;
                    p.state = "paused";
                }
            }
            Act::Seek(pos) => {
                // a sync point: everyone jumps there and holds until all have it buffered (tick starts them
                // together). While paused there is nothing to start, so everyone just moves.
                let resume = if p.state == "loading" { p.resume } else { p.state };
                p.pos = pos.max(0.0);
                p.at = t + LEAD;
                p.seq += 1;
                if resume == "playing" {
                    p.state = "loading";
                    p.resume = "playing";
                    p.deadline = t + SEEK_WAIT;
                } else {
                    p.state = "paused";
                }
            }
            Act::Rate(r) => {
                if !(0.25..=3.0).contains(&r) {
                    return Err("Speed must be between 0.25× and 3×.");
                }
                if p.state != "loading" {
                    p.pos = p.pos_at(t + LEAD);
                    p.at = t + LEAD;
                }
                p.rate = r;
            }
            Act::Subs(v) => p.subs = v,
            Act::Audio(v) => p.audio = v,
            Act::Stop => {
                p.title.clear();
                p.ep.clear();
                p.seq += 1;
                p.state = "idle";
                p.resume = "playing";
                p.pos = 0.0;
                p.at = t;
            }
        }
        self.bump();
        Ok(())
    }

    /// members whose readiness we wait for: recently heard from and allowed to watch
    fn waiting_on(&self, t: f64) -> Vec<&Member> {
        self.members.iter().filter(|m| !m.blocked && t - m.last < STALE_S && m.ready_seq < self.play.seq).collect()
    }

    /// Housekeeping at time t: drop vanished members, hand over leadership, finish loading. Returns false when the
    /// party should end.
    pub fn tick(&mut self, t: f64) -> bool {
        let before = self.members.len();
        self.members.retain(|m| t - m.last < DROP_S);
        if self.members.len() != before {
            self.bump();
        }
        if self.members.is_empty() || t - self.created > MAX_AGE {
            return false;
        }
        if self.member(&self.host).is_none() {
            self.host = self.members.iter().min_by(|a, b| a.joined.total_cmp(&b.joined)).map(|m| m.id.clone()).unwrap_or_default();
            self.bump();
        }
        if self.play.state == "loading" && (self.waiting_on(t).is_empty() || t >= self.play.deadline) {
            let p = &mut self.play;
            p.state = p.resume;
            p.at = t + LEAD;
            self.bump();
        }
        true
    }

    /// heartbeat from a member; `ready_seq` = the seq it has buffered
    pub fn beat(&mut self, who: &str, ready_seq: Option<u64>, t: f64) {
        let seq = self.play.seq;
        let mut changed = false;
        if let Some(m) = self.member_mut(who) {
            let was_stale = t - m.last >= STALE_S;
            m.last = t;
            if let Some(r) = ready_seq {
                let r = r.min(seq);
                if r > m.ready_seq {
                    m.ready_seq = r;
                    changed = true;
                }
            }
            changed |= was_stale;
        }
        if changed {
            self.bump();
        }
    }

    /// The party as member `me` sees it.
    pub fn view(&self, me: &str, t: f64) -> Value {
        let p = &self.play;
        let members: Vec<Value> = self
            .members
            .iter()
            .map(|m| {
                json!({"id": m.id, "name": m.name, "look": m.look, "host": m.id == self.host, "stale": t - m.last >= STALE_S,
                       "ready": m.ready_seq >= p.seq, "blocked": m.blocked})
            })
            .collect();
        let waiting: Vec<&str> = if p.state == "loading" { self.waiting_on(t).iter().map(|m| m.name.as_str()).collect() } else { vec![] };
        let host = me == self.host;
        json!({
            "id": self.id,
            // only the leader is shown the code in Party settings; guests already know it
            "code": if host { self.code.as_str() } else { "" },
            "me": me, "host": host, "leader": self.host,
            "canControl": self.can_control(me), "canPick": self.can_pick(me),
            "settings": {"anyoneControl": self.anyone_control, "guestsPick": self.guests_pick},
            "members": members, "max": MAX_MEMBERS,
            "blocked": self.member(me).map(|m| m.blocked).unwrap_or(false),
            "play": {"titleId": p.title, "epId": p.ep, "seq": p.seq, "state": p.state, "resume": p.resume, "pos": p.pos,
                     "ref": p.at * 1000.0, "rate": p.rate, "subs": p.subs, "audio": p.audio, "waiting": waiting},
            "now": t * 1000.0, "lead": LEAD, "version": self.version,
        })
    }
}

/* ------------------------------------------------------------------ state */

#[derive(Default)]
struct St {
    parties: HashMap<String, Party>,
    /// token -> (party id, member id)
    tokens: HashMap<String, (String, String)>,
    /// tokens of parties that ended or members that were removed: token -> (why, when)
    gone: HashMap<String, (&'static str, f64)>,
    fails: HashMap<String, Vec<f64>>,
}

static ST: OnceLock<Mutex<St>> = OnceLock::new();
static CV: Condvar = Condvar::new();

fn st() -> MutexGuard<'static, St> {
    ST.get_or_init(|| Mutex::new(St::default())).lock().unwrap_or_else(|e| e.into_inner())
}

fn rand_u32() -> u32 {
    let b = crate::util::random_bytes(4);
    u32::from_le_bytes([b[0], b[1], b[2], b[3]])
}

impl St {
    fn end(&mut self, pid: &str, why: &'static str, t: f64) {
        if let Some(p) = self.parties.remove(pid) {
            for m in p.members {
                self.tokens.remove(&m.token);
                self.gone.insert(m.token, (why, t));
            }
        }
    }
    fn sweep(&mut self, t: f64) {
        let ids: Vec<String> = self.parties.keys().cloned().collect();
        for id in ids {
            let alive = self.parties.get_mut(&id).map(|p| p.tick(t)).unwrap_or(false);
            if !alive {
                self.end(&id, "The party has ended.", t);
            } else if let Some(p) = self.parties.get(&id) {
                // members dropped by tick lose their tokens
                let live: Vec<String> = p.members.iter().map(|m| m.token.clone()).collect();
                let stale: Vec<String> = self.tokens.iter().filter(|(k, v)| v.0 == id && !live.contains(*k)).map(|(k, _)| k.clone()).collect();
                for k in stale {
                    self.tokens.remove(&k);
                    self.gone.insert(k, ("You left the party.", t));
                }
            }
        }
        self.gone.retain(|_, v| t - v.1 < GONE_KEEP);
        self.fails.retain(|_, v| {
            v.retain(|x| t - x < FAIL_WINDOW);
            !v.is_empty()
        });
    }
    fn new_code(&self) -> String {
        loop {
            let c = format!("{:06}", rand_u32() % 1_000_000);
            if !self.parties.values().any(|p| p.code == c) {
                return c;
            }
        }
    }
    /// Err(seconds to wait) when this caller has guessed wrong too often
    fn limited(&self, key: &str, t: f64) -> Option<i64> {
        let v = self.fails.get(key)?;
        let recent: Vec<f64> = v.iter().copied().filter(|x| t - x < FAIL_WINDOW).collect();
        if recent.len() >= FAIL_MAX {
            let oldest = recent.iter().copied().fold(f64::MAX, f64::min);
            Some((FAIL_WINDOW - (t - oldest)).ceil().max(1.0) as i64)
        } else {
            None
        }
    }
}

/* ------------------------------------------------------------------ http */

fn me_look(c: &Ctx) -> (String, Value) {
    let profiles = crate::state::load_profiles(&c.app.data);
    let p = profiles.iter().find(|p| p.get("id").and_then(|v| v.as_str()) == Some(c.p.as_str()));
    let name = p
        .and_then(|p| p.get("name").and_then(|v| v.as_str()))
        .map(|s| s.to_string())
        .or_else(|| c.a.user.as_ref().map(|u| u.name.clone()))
        .unwrap_or_else(|| "Guest".into());
    let name: String = name.chars().take(40).collect();
    let mut look = json!({});
    if let Some(p) = p {
        for k in ["color", "face", "avatar"] {
            if let Some(v) = p.get(k) {
                look[k] = v.clone();
            }
        }
        if p.get("avatar").is_some() {
            look["id"] = p["id"].clone();
        }
    }
    (name, look)
}

/// may this guest's profile see the title? (parental limits of the joiner, not the host)
fn allowed(c: &Ctx, title: &str) -> bool {
    if title.is_empty() {
        return true;
    }
    let layers = crate::parental::layers_for(c.app, c.req, c.a);
    if layers.is_empty() {
        return true;
    }
    let lib = c.app.lib.scan_shared();
    let item = lib["titles"].as_array().and_then(|a| a.iter().find(|t| t.get("id").and_then(|v| v.as_str()) == Some(title)).cloned()).unwrap_or_else(|| json!({"id": title}));
    crate::parental::title_allowed(c.app, &layers, &item)
}

fn token_of(c: &Ctx, body: &Value) -> String {
    body.get("token").and_then(|v| v.as_str()).map(|s| s.to_string()).unwrap_or_else(|| c.q("token"))
}

/// Find the caller's (party id, member id), checking the token belongs to the signed-in account.
fn who(s: &St, c: &Ctx, token: &str) -> Result<(String, String), Resp> {
    if token.is_empty() || token.len() > 64 {
        return Err(Resp::error(400, "Missing party token."));
    }
    let Some((pid, mid)) = s.tokens.get(token).cloned() else {
        let why = s.gone.get(token).map(|g| g.0).unwrap_or("This party is no longer running.");
        return Err(Resp::json(&json!({"ended": true, "reason": why}), 410));
    };
    let p = s.parties.get(&pid).ok_or_else(|| Resp::json(&json!({"ended": true, "reason": "The party has ended."}), 410))?;
    let m = p.member(&mid).ok_or_else(|| Resp::json(&json!({"ended": true, "reason": "You left the party."}), 410))?;
    if c.a.active && m.uid.as_deref() != c.a.uid() {
        return Err(Resp::error(403, "This party token belongs to someone else."));
    }
    Ok((pid, mid))
}

fn new_member(c: &Ctx, t: f64) -> Member {
    let (name, look) = me_look(c);
    Member { id: crate::util::token_urlsafe(6), token: crate::util::token_urlsafe(18), uid: c.a.uid().map(|s| s.to_string()), name, look, joined: t, last: t, ready_seq: 0, blocked: false }
}

fn answer(s: &St, pid: &str, mid: &str, token: Option<&str>, t: f64) -> Resp {
    let mut v = s.parties.get(pid).map(|p| p.view(mid, t)).unwrap_or(json!({"ended": true}));
    if let Some(tk) = token {
        v["token"] = json!(tk);
    }
    Resp::json(&v, 200).with_header("Cache-Control", "no-store")
}

fn num(v: &Value, k: &str) -> Option<f64> {
    v.get(k).and_then(|x| x.as_f64()).filter(|x| x.is_finite())
}

/// small JSON values only (a subtitle / audio track choice), never anything big from a client
fn small(v: Option<&Value>) -> Value {
    match v {
        Some(v) if v.to_string().len() <= 400 => v.clone(),
        _ => Value::Null,
    }
}

pub fn endpoints(c: &Ctx) -> Option<Resp> {
    let path = c.path.strip_prefix("/api/party")?;
    if !(path.is_empty() || path.starts_with('/')) {
        return None;
    }
    if c.a.active && c.a.uid().is_none() {
        return Some(Resp::error(401, "Sign in first."));
    }
    let t = now();
    Some(match (c.method, path) {
        ("GET", "/clock") => Resp::json(&json!({"t": now() * 1000.0}), 200).with_header("Cache-Control", "no-store"),
        ("GET", "/events") => events(c, t),
        ("GET", "/mine") => {
            let mut s = st();
            s.sweep(t);
            match who(&s, c, &c.q("token")) {
                Ok((pid, mid)) => answer(&s, &pid, &mid, None, t),
                Err(r) => r,
            }
        }
        ("POST", _) => {
            let body = match c.body(8192) {
                Ok(b) => b,
                Err(_) => return Some(Resp::error(400, "Send JSON.")),
            };
            let r = post(c, path, &body, t);
            CV.notify_all();
            r
        }
        _ => Resp::error(404, "Not found."),
    })
}

fn post(c: &Ctx, path: &str, body: &Value, t: f64) -> Resp {
    let mut s = st();
    s.sweep(t);
    match path {
        "/host" => {
            if s.parties.len() >= MAX_PARTIES {
                return Resp::error(503, "Too many parties are running on this server.");
            }
            let m = new_member(c, t);
            let (mid, tok) = (m.id.clone(), m.token.clone());
            let pid = crate::util::token_urlsafe(9);
            let code = s.new_code();
            s.tokens.insert(tok.clone(), (pid.clone(), mid.clone()));
            s.parties.insert(pid.clone(), Party { id: pid.clone(), code, host: mid.clone(), members: vec![m], created: t, version: 1, ..Default::default() });
            answer(&s, &pid, &mid, Some(&tok), t)
        }
        "/join" => {
            let key = format!("{}|{}", c.req.peer.split('%').next().unwrap_or(""), c.a.uid().unwrap_or(""));
            let ip_key = format!("{}|*", c.req.peer.split('%').next().unwrap_or(""));
            if let Some(wait) = s.limited(&key, t).or_else(|| s.limited(&ip_key, t).filter(|_| s.fails.get(&ip_key).map(|v| v.len()).unwrap_or(0) >= FAIL_MAX * 3)) {
                return Resp::json(&json!({"error": format!("Too many wrong codes. Try again in {} min.", (wait + 59) / 60), "retry": wait}), 429);
            }
            let code: String = body.get("code").and_then(|v| v.as_str()).unwrap_or("").chars().filter(|ch| ch.is_ascii_digit()).collect();
            let Some(pid) = s.parties.values().find(|p| code.len() == 6 && p.code == code).map(|p| p.id.clone()) else {
                s.fails.entry(key).or_default().push(t);
                s.fails.entry(ip_key).or_default().push(t);
                return Resp::error(404, "No party with that code. Check the 6 digits with the host.");
            };
            // the same account on the same device rejoining: replace its old seat rather than taking a new one
            let mut m = new_member(c, t);
            m.blocked = !allowed(c, &s.parties[&pid].play.title);
            let p = s.parties.get_mut(&pid).unwrap();
            if p.members.len() >= MAX_MEMBERS {
                return Resp::error(409, "This party is full (6 people).");
            }
            let (mid, tok) = (m.id.clone(), m.token.clone());
            p.members.push(m);
            p.bump();
            s.tokens.insert(tok.clone(), (pid.clone(), mid.clone()));
            answer(&s, &pid, &mid, Some(&tok), t)
        }
        _ => {
            let token = token_of(c, body);
            let (pid, mid) = match who(&s, c, &token) {
                Ok(x) => x,
                Err(r) => return r,
            };
            match path {
                "/leave" => {
                    let p = s.parties.get_mut(&pid).unwrap();
                    p.members.retain(|m| m.id != mid);
                    p.bump();
                    s.tokens.remove(&token);
                    s.gone.insert(token, ("You left the party.", t));
                    s.sweep(t);
                    Resp::json(&json!({"ok": true}), 200)
                }
                "/beat" => {
                    let ready = body.get("ready").and_then(|v| v.as_u64());
                    s.parties.get_mut(&pid).unwrap().beat(&mid, ready, t);
                    s.sweep(t);
                    answer(&s, &pid, &mid, None, t)
                }
                "/act" => act(c, &mut s, &pid, &mid, body, t),
                "/manage" => manage(&mut s, &pid, &mid, body, t),
                _ => Resp::error(404, "Not found."),
            }
        }
    }
}

fn act(c: &Ctx, s: &mut St, pid: &str, mid: &str, b: &Value, t: f64) -> Resp {
    let kind = b.get("action").and_then(|v| v.as_str()).unwrap_or("");
    let a = match kind {
        "media" => {
            let title = b.get("titleId").and_then(|v| v.as_str()).unwrap_or("");
            if title.is_empty() || title.len() > 300 {
                return Resp::error(400, "Pick a title.");
            }
            // the picker must be allowed to see it themselves
            if !allowed(c, title) {
                return Resp::error(403, "That title isn't available on your profile.");
            }
            let ep = b.get("epId").and_then(|v| v.as_str()).unwrap_or("");
            Act::Media { title: title.into(), ep: ep.chars().take(300).collect(), at: num(b, "at").unwrap_or(0.0) }
        }
        "play" => Act::Play(num(b, "pos")),
        "pause" => Act::Pause(num(b, "pos")),
        "seek" => match num(b, "pos") {
            Some(p) => Act::Seek(p),
            None => return Resp::error(400, "Missing position."),
        },
        "rate" => Act::Rate(num(b, "rate").unwrap_or(1.0)),
        "subs" => Act::Subs(small(b.get("value"))),
        "audio" => Act::Audio(small(b.get("value"))),
        "stop" => Act::Stop,
        _ => return Resp::error(400, "Unknown action."),
    };
    let is_media = matches!(a, Act::Media { .. });
    let p = s.parties.get_mut(pid).unwrap();
    if let Err(e) = p.act(mid, a, t) {
        return Resp::error(403, e);
    }
    if is_media {
        // each guest's own profile limits are re-checked by that guest's own events call (see `events`), which
        // sets its blocked flag before it is shown the new title
        for m in p.members.iter_mut() {
            m.blocked = false;
        }
    }
    answer(s, pid, mid, None, t)
}

fn manage(s: &mut St, pid: &str, mid: &str, b: &Value, t: f64) -> Resp {
    let p = s.parties.get_mut(pid).unwrap();
    if p.host != mid {
        return Resp::error(403, "Only the party leader can change party settings.");
    }
    let target = b.get("who").and_then(|v| v.as_str()).unwrap_or("").to_string();
    match b.get("action").and_then(|v| v.as_str()).unwrap_or("") {
        "settings" => {
            if let Some(v) = b.get("anyoneControl").and_then(|v| v.as_bool()) {
                p.anyone_control = v;
            }
            if let Some(v) = b.get("guestsPick").and_then(|v| v.as_bool()) {
                p.guests_pick = v;
            }
            p.bump();
        }
        "transfer" => {
            if target == mid || p.member(&target).is_none() {
                return Resp::error(400, "Pick someone in the party.");
            }
            p.host = target;
            p.bump();
        }
        "kick" => {
            if target == mid {
                return Resp::error(400, "Use End party to leave as the leader.");
            }
            let Some(tok) = p.member(&target).map(|m| m.token.clone()) else {
                return Resp::error(400, "That person isn't in the party.");
            };
            p.members.retain(|m| m.id != target);
            p.bump();
            s.tokens.remove(&tok);
            s.gone.insert(tok, ("The party leader removed you from the party.", t));
        }
        "end" => {
            s.end(pid, "The party leader ended the party.", t);
            return Resp::json(&json!({"ok": true, "ended": true}), 200);
        }
        _ => return Resp::error(400, "Unknown setting."),
    }
    answer(s, pid, mid, None, t)
}

/// Long-poll: answers as soon as the party's version passes `since` (or after 20 s).
fn events(c: &Ctx, t0: f64) -> Resp {
    let token = c.q("token");
    let since: u64 = c.q("since").parse().unwrap_or(0);
    let mut checked: Option<String> = None;
    let mut s = st();
    loop {
        let t = now();
        s.sweep(t);
        let (pid, mid) = match who(&s, c, &token) {
            Ok(x) => x,
            Err(r) => return r,
        };
        let p = &s.parties[&pid];
        // the caller's own blocked flag follows its profile's parental limits for the current title
        let title = p.play.title.clone();
        let key = format!("{}#{}", title, p.play.seq);
        let flagged = p.member(&mid).map(|m| m.blocked).unwrap_or(false);
        if !title.is_empty() && checked.as_deref() != Some(key.as_str()) {
            checked = Some(key);
            drop(s);
            let ok = allowed(c, &title);
            s = st();
            if let Some(p) = s.parties.get_mut(&pid) {
                if p.play.title == title && flagged == ok {
                    if let Some(m) = p.member_mut(&mid) {
                        m.blocked = !ok;
                    }
                    p.bump();
                }
            }
            if !s.parties.contains_key(&pid) {
                continue;
            }
        }
        let v = s.parties[&pid].version;
        if v > since || t - t0 >= POLL_S {
            return answer(&s, &pid, &mid, None, t);
        }
        s = CV.wait_timeout(s, Duration::from_millis(250)).map(|r| r.0).unwrap_or_else(|e| e.into_inner().0);
    }
}

/* ------------------------------------------------------------------ tests */

#[cfg(test)]
mod tests {
    use super::*;

    fn m(id: &str, t: f64) -> Member {
        Member { id: id.into(), token: format!("tok-{id}"), name: id.to_uppercase(), joined: t, last: t, ..Default::default() }
    }
    fn party(t: f64) -> Party {
        Party { id: "p".into(), code: "123456".into(), host: "a".into(), members: vec![m("a", t), m("b", t + 1.0)], created: t, ..Default::default() }
    }

    #[test]
    fn pos_extrapolates_only_while_playing() {
        let mut p = Play { state: "playing", pos: 10.0, at: 100.0, rate: 1.5, ..Default::default() };
        assert_eq!(p.pos_at(99.0), 10.0); // before the scheduled start
        assert!((p.pos_at(102.0) - 13.0).abs() < 1e-9);
        p.state = "paused";
        assert_eq!(p.pos_at(200.0), 10.0);
    }

    #[test]
    fn actions_are_scheduled_in_the_future() {
        let mut p = party(0.0);
        p.act("a", Act::Media { title: "t1".into(), ep: "".into(), at: 0.0 }, 1.0).unwrap();
        assert_eq!(p.play.state, "loading");
        assert_eq!(p.play.seq, 1);
        p.beat("a", Some(1), 2.0);
        assert!(p.tick(2.0));
        assert_eq!(p.play.state, "loading", "still waiting for b");
        assert_eq!(p.view("a", 2.0)["play"]["waiting"], json!(["B"]));
        p.beat("b", Some(1), 3.0);
        p.tick(3.0);
        assert_eq!(p.play.state, "playing");
        assert!((p.play.at - (3.0 + LEAD)).abs() < 1e-9, "starts LEAD after everyone is ready");
        p.act("a", Act::Pause(None), 13.5).unwrap();
        assert_eq!(p.play.state, "paused");
        assert!((p.play.pos - 10.5).abs() < 1e-9, "pause lands at the position at the scheduled instant");
        assert!((p.play.at - (13.5 + LEAD)).abs() < 1e-9);
    }

    #[test]
    fn seek_while_paused_moves_seek_while_playing_waits_and_stop_clears() {
        let mut p = party(0.0);
        p.act("a", Act::Media { title: "t".into(), ep: "e1".into(), at: 0.0 }, 0.0).unwrap();
        p.act("a", Act::Pause(Some(5.0)), 0.1).unwrap(); // during loading: remember to come back paused
        p.beat("a", Some(1), 1.0);
        p.beat("b", Some(1), 1.0);
        p.tick(1.0);
        assert_eq!(p.play.state, "paused");
        p.act("a", Act::Seek(60.0), 2.0).unwrap();
        // paused: everyone just moves (nothing to start), a new seq
        assert_eq!((p.play.state, p.play.seq, p.play.pos), ("paused", 2, 60.0));
        p.act("a", Act::Play(None), 3.0).unwrap();
        p.act("a", Act::Seek(90.0), 4.0).unwrap();
        // while playing a seek is a sync point: everyone holds at 90 until all have buffered, then starts together
        assert_eq!((p.play.state, p.play.resume, p.play.seq, p.play.pos), ("loading", "playing", 3, 90.0));
        p.beat("a", Some(3), 4.5);
        p.tick(4.5);
        assert_eq!(p.play.state, "loading", "still waiting for b");
        p.beat("b", Some(3), 5.0);
        p.tick(5.0);
        assert_eq!(p.play.state, "playing");
        assert!((p.play.at - (5.0 + LEAD)).abs() < 1e-9 && p.play.pos == 90.0);
        // nobody answers: it starts anyway after SEEK_WAIT
        p.act("a", Act::Seek(10.0), 6.0).unwrap();
        p.tick(6.0 + SEEK_WAIT);
        assert_eq!(p.play.state, "playing");
        p.act("a", Act::Stop, 5.0).unwrap();
        assert_eq!((p.play.state, p.play.title.as_str()), ("idle", ""));
        assert!(p.act("a", Act::Stop, 6.0).is_ok()); // stopping twice is harmless
        assert!(p.act("a", Act::Play(None), 6.0).is_err());
    }

    #[test]
    fn stale_and_blocked_members_are_not_waited_for() {
        let mut p = party(0.0);
        p.members[1].blocked = true;
        p.act("a", Act::Media { title: "t".into(), ep: "".into(), at: 0.0 }, 0.0).unwrap();
        p.beat("a", Some(1), 0.5);
        p.tick(0.5);
        assert_eq!(p.play.state, "playing");
    }

    #[test]
    fn rate_change_rebases_position() {
        let mut p = party(0.0);
        p.act("a", Act::Media { title: "t".into(), ep: "".into(), at: 0.0 }, 0.0).unwrap();
        p.beat("a", Some(1), 0.0);
        p.beat("b", Some(1), 0.0);
        p.tick(0.0); // playing from 0 at t=LEAD
        p.act("a", Act::Rate(2.0), 10.0).unwrap();
        assert!((p.play.pos - 10.0).abs() < 1e-9);
        assert!((p.play.pos_at(12.5) - (10.0 + (2.5 - LEAD) * 2.0)).abs() < 1e-9); // 2x from 10 + LEAD
        assert!(p.act("a", Act::Rate(9.0), 11.0).is_err());
    }

    #[test]
    fn permissions() {
        let mut p = party(0.0);
        assert!(p.act("b", Act::Media { title: "t".into(), ep: "".into(), at: 0.0 }, 0.0).is_err());
        p.act("a", Act::Media { title: "t".into(), ep: "".into(), at: 0.0 }, 0.0).unwrap();
        assert!(p.act("b", Act::Play(None), 1.0).is_err());
        assert!(p.act("b", Act::Subs(json!("en")), 1.0).is_err());
        p.anyone_control = true;
        assert!(p.act("b", Act::Seek(3.0), 1.0).is_ok());
        assert!(p.act("b", Act::Media { title: "u".into(), ep: "".into(), at: 0.0 }, 1.0).is_err());
        p.guests_pick = true;
        assert!(p.act("b", Act::Media { title: "u".into(), ep: "".into(), at: 0.0 }, 1.0).is_ok());
        assert!(!p.view("b", 1.0)["host"].as_bool().unwrap());
        assert_eq!(p.view("b", 1.0)["code"], "", "guests are not shown the code");
        assert_eq!(p.view("a", 1.0)["code"], "123456");
    }

    #[test]
    fn leader_hands_over_when_gone_and_party_ends_when_empty() {
        let mut p = party(0.0);
        p.beat("b", None, 80.0);
        assert!(p.tick(95.0)); // a silent for 95 s → dropped
        assert_eq!(p.host, "b");
        assert!(!p.tick(500.0)); // b gone too
        let mut q = party(0.0);
        q.beat("a", None, MAX_AGE);
        q.beat("b", None, MAX_AGE);
        assert!(!q.tick(MAX_AGE + 1.0), "parties end after 12 h");
    }

    #[test]
    fn codes_and_rate_limit() {
        let mut s = St::default();
        let c = s.new_code();
        assert_eq!(c.len(), 6);
        assert!(c.chars().all(|ch| ch.is_ascii_digit()));
        for i in 0..FAIL_MAX {
            assert!(s.limited("k", i as f64).is_none());
            s.fails.entry("k".into()).or_default().push(i as f64);
        }
        let wait = s.limited("k", 10.0).unwrap();
        assert!(wait > 500 && wait <= 600);
        assert!(s.limited("k", FAIL_WINDOW + 1.0).is_none(), "window slides");
    }

    #[test]
    fn end_revokes_tokens() {
        let mut s = St::default();
        let p = party(0.0);
        for mm in &p.members {
            s.tokens.insert(mm.token.clone(), ("p".into(), mm.id.clone()));
        }
        s.parties.insert("p".into(), p);
        s.end("p", "The party leader ended the party.", 1.0);
        assert!(s.tokens.is_empty());
        assert_eq!(s.gone["tok-b"].0, "The party leader ended the party.");
    }
}
