//! Parental controls wrap every request (gate before, scrub after), so they cannot be a routes::dispatch line:
//! main.rs calls init() at start, before() after the sign-in gate and after() on the finished answer. Ordinary
//! endpoints (title requests, avatars) are lines in routes::dispatch like every other module.
use crate::accounts::Auth;
use crate::http::{Req, Resp};
use crate::parental::{self, Ctx};
use crate::App;
use std::path::Path;

pub fn init(data: &Path, static_dir: &Path) {
    parental::init(data);
    crate::activity::init(data);
    crate::titlerequests::init(data);
    crate::avatars::init(static_dir);
}

/// The rule the Python server uses before accounts exist (`_can_manage_legacy`): a request from this computer
/// (loopback peer, not relayed by Tailscale Funnel or iroh), or anyone when "allow_remote_manage" is set.
pub fn legacy_manage(app: &App, req: &Req) -> bool {
    if req.header("x-nimbus-via") == "p2p" || req.has_header("tailscale-funnel-request") {
        return false;
    }
    if crate::util::truthy(crate::util::read_json(&app.config).get("allow_remote_manage")) {
        return true;
    }
    matches!(req.peer.as_str(), "127.0.0.1" | "::1" | "::ffff:127.0.0.1")
}

fn relevant(path: &str) -> bool {
    path.starts_with("/api/") || path.starts_with("/media/") || path.starts_with("/subs/")
}

/// Runs right after the accounts gate. Some(resp) = the request was answered (or refused) by a feature module.
pub fn before(app: &App, req: &Req, a: &Auth) -> (Ctx, Option<Resp>) {
    if !relevant(&req.path) {
        return (Ctx::default(), None);
    }
    let ctx = parental::ctx_for(app, req, a);
    let m = req.method.as_str();
    if m == "GET" || m == "HEAD" || m == "POST" {
        // parental API, locked-profile rules, titles this profile may not open
        if let Some(r) = parental::handle(app, req, a, &ctx) {
            return (ctx, Some(r));
        }
    }
    (ctx, None)
}

/// Runs on every finished answer: strips the titles this account / profile may not see from JSON.
pub fn after(app: &App, ctx: &Ctx, resp: Resp) -> Resp {
    parental::filter_resp(app, ctx, resp)
}
