//! Where every module's endpoints are plugged in.
//!
//! HOW TO ADD ENDPOINTS (all server-rs work follows this, so main.rs stops being a merge hot spot):
//!   * in your module:   `pub fn endpoints(c: &crate::routes::Ctx) -> Option<Resp>`
//!     - return `None` when the request isn't yours, `Some(resp)` when it is
//!     - `c.method` is "GET" for HEAD too; `c.path` is percent-decoded; `c.query` is the raw query string
//!     - errors: `Some(Resp::error(status, "plain English"))`, or wrap a `Result<Resp, String>` in `routes::ok(..)`
//!       (an `Err` becomes a 400, exactly as main.rs has always done)
//!     - handlers run on a blocking thread: std::process / std::thread / blocking I/O are fine; return `Resp::file`
//!       for anything large (it is streamed with Range support by main.rs)
//!   * here: ONE line in `dispatch`, kept alphabetical by module name. Nothing else in this file changes.
//!   * who may call: use `c.can_manage` (may add to the server), `c.settings_ok()` (owner / co-owner, or this
//!     computer before accounts exist), `c.local()` (this computer itself), `c.a` (the signed-in account, if any).
//!     The sign-in gate has already run before `dispatch` is called.
//!   * state your module needs between requests: a `OnceLock` inside the module (see transcode / p2p), or a field
//!     on `App` (main.rs) when it must be built from the start-up paths.
use crate::accounts::Auth;
use crate::http::{Req, Resp};
use crate::App;
use serde_json::{json, Value};

pub struct Ctx<'a> {
    pub app: &'a App,
    pub req: &'a Req,
    pub a: &'a Auth,
    /// "GET" for HEAD as well
    pub method: &'a str,
    /// percent-decoded path
    pub path: &'a str,
    /// raw query string (no '?')
    pub query: &'a str,
    /// may add to / edit the library (before accounts: this computer)
    pub can_manage: bool,
    /// the account whose profiles this request may touch (None before accounts exist)
    pub owner: Option<String>,
    /// the `p` (profile id) query parameter, "" when absent
    pub p: String,
}

impl<'a> Ctx<'a> {
    pub fn new(app: &'a App, req: &'a Req, a: &'a Auth) -> Ctx<'a> {
        Ctx {
            app,
            req,
            a,
            method: if req.method == "HEAD" { "GET" } else { req.method.as_str() },
            path: req.path.as_str(),
            query: req.query.as_str(),
            can_manage: app.accounts.can_manage(a, req, crate::legacy_local(req)),
            owner: app.accounts.profile_owner(a),
            p: crate::util::qs_first(&req.query, "p"),
        }
    }
    pub fn get(&self) -> bool {
        self.method == "GET"
    }
    pub fn post(&self) -> bool {
        self.method == "POST"
    }
    /// this computer itself (the old host-only rule)
    pub fn local(&self) -> bool {
        crate::legacy_local(self.req)
    }
    /// server settings: this computer before accounts exist, then the owner / a co-owner
    pub fn settings_ok(&self) -> bool {
        if self.a.active {
            self.a.can("settings")
        } else {
            self.local()
        }
    }
    /// one query parameter, percent-decoded ("" when absent)
    pub fn q(&self, key: &str) -> String {
        crate::util::qs_first(self.query, key)
    }
    /// the JSON body ({} when empty); Err when it is larger than `limit` bytes or not JSON
    pub fn body(&self, limit: usize) -> Result<Value, String> {
        crate::body_json(self.req, limit)
    }
}

/// `Err(text)` becomes a 400 with that text, as main.rs has always answered.
pub fn ok(r: Result<Resp, String>) -> Resp {
    match r {
        Ok(r) => r,
        Err(e) => Resp::error(400, &e),
    }
}

/// `Ok(json)` -> 200, `Err(text)` -> 400.
pub fn ok_json(r: Result<Value, String>) -> Resp {
    match r {
        Ok(v) => Resp::json(&v, 200),
        Err(e) => Resp::error(400, &e),
    }
}

pub fn json_ok(v: Value) -> Resp {
    Resp::json(&v, 200)
}

/// Every module's endpoints, alphabetical by module. First module that answers wins.
pub fn dispatch(c: &Ctx) -> Option<Resp> {
    // linked devices first (out of order on purpose): a call about a video on a linked device (`linked:` ids, /linked/…)
    // must be passed on before bars / media / transcode try to find the file here
    None.or_else(|| crate::linked::endpoints(c))
        .or_else(|| crate::admin::endpoints(c))
        .or_else(|| crate::avatars::route(c.app, c.req, c.a))
        .or_else(|| crate::backup::endpoints(c))
        .or_else(|| crate::bestcopy::endpoints(c))
        .or_else(|| crate::bars::endpoints(c))
        .or_else(|| crate::cast::endpoints(c))
        .or_else(|| crate::browse::endpoints(c))
        .or_else(|| crate::catalog::endpoints(c))
        .or_else(|| crate::comments::endpoints(c))
        .or_else(|| crate::encode::endpoints(c))
        .or_else(|| crate::dlwatch::endpoints(c))
        .or_else(|| crate::epget::endpoints(c))
        .or_else(|| crate::handoff::endpoints(c))
        .or_else(|| crate::keyshare::endpoints(c))
        .or_else(|| crate::seasonmap::endpoints(c))
        .or_else(|| crate::legacystream::endpoints(c))
        .or_else(|| crate::libdelete::endpoints(c))
        .or_else(|| crate::library::endpoints(c))
        .or_else(|| crate::livetv::endpoints(c))
        .or_else(|| crate::markers::endpoints(c))
        .or_else(|| crate::media::endpoints(c))
        .or_else(|| crate::previews::endpoints(c))
        .or_else(|| crate::p2p::endpoints(c))
        .or_else(|| crate::party::endpoints(c))
        .or_else(|| crate::playinfo::endpoints(c))
        .or_else(|| crate::presence::endpoints(c))
        .or_else(|| crate::prowlarr::endpoints(c))
        .or_else(|| crate::remote::endpoints(c))
        .or_else(|| crate::reqlog::endpoints(c))
        .or_else(|| crate::selfcheck::endpoints(c))
        .or_else(|| crate::sercomp::endpoints(c))
        .or_else(|| crate::state::endpoints(c))
        .or_else(|| crate::storage::endpoints(c))
        .or_else(|| crate::subs::endpoints(c))
        .or_else(|| crate::sync::endpoints(c))
        .or_else(|| crate::titlerequests::endpoints(c))
        .or_else(|| crate::tidy::endpoints(c))
        .or_else(|| crate::titles::endpoints(c))
        .or_else(|| crate::transcode::endpoints(c))
        .or_else(|| crate::vpnguard::endpoints(c))
        // always last: who may reach the routes nobody has ported yet (a ported module answers before this)
        .or_else(|| crate::unported::endpoints(c))
}

#[allow(dead_code)]
fn _unused() -> Value {
    json!(null)
}
