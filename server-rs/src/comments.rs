//! Comments under films, shows and single episodes, through Disqus (Rust only; the Python fallback answers 404 and
//! the apps then say "This needs the Rust core").
//!
//! Nothing is on until the owner (or an admin) types a Disqus site's shortname into Settings → Watching → Comments.
//! Then every title page gets a "Comments" section and every episode a "Comments" button. Nothing loads from Disqus
//! until a person presses "Show comments": the page then embeds /embed/comments, a tiny page of our own that always
//! runs sandboxed (opaque origin: no access to Nimbus's cookies, storage or pages) and is the only page whose
//! Content-Security-Policy lets Disqus in. The web app's own policy is unchanged.
//!
//! Thread ids are TMDB ids, so every Nimbus server that uses the same shortname shares one conversation:
//!   nimbus-tmdb-movie-<id>    nimbus-tmdb-tv-<id>    nimbus-tmdb-tv-<id>-s<S>e<E>
//! with the canonical URL https://nimbus.invalid/t/<movie|tv>/<id>[/s<S>e<E>].
//!
//!   GET  /api/comments          -> {"available","reason","enabled","hideRestricted","canChange","shortname"}
//!   POST /api/comments/config   {"shortname"?, "enabled"?, "hideRestricted"?}   owner / admin (server settings)
//!   GET  /embed/comments        the sandboxed embed page (public: it carries nothing but a script loader)
//!
//! config.json "comments": {"shortname": "", "enabled": true, "hideRestricted": true}
//! "reason" when not available: "no-shortname" | "off" | "restricted" (parental limits on this account or profile,
//! and the owner left "Hide comments for limited profiles" on). The shortname is only sent to people who may open
//! comments, or who can change the setting.
use crate::http::Resp;
use crate::routes::Ctx;
use serde_json::{json, Value};

pub const BAD_SHORTNAME: &str = "A Disqus shortname is letters, numbers and dashes, like my-nimbus.";
const TEMPLATE: &str = include_str!("../../server/static/embed/comments.tmpl");

pub fn short_ok(s: &str) -> bool {
    let b = s.as_bytes();
    !b.is_empty()
        && b.len() <= 64
        && (b[0].is_ascii_lowercase() || b[0].is_ascii_digit())
        && b.iter().all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || *c == b'-')
}

#[derive(Clone, Debug, PartialEq)]
pub struct Settings {
    pub shortname: String,
    pub enabled: bool,
    pub hide_restricted: bool,
}

pub fn settings_of(cfg: &Value) -> Settings {
    let c = cfg.get("comments").filter(|v| v.is_object()).cloned().unwrap_or_else(|| json!({}));
    let s = c.get("shortname").and_then(|v| v.as_str()).unwrap_or("").trim().to_lowercase();
    Settings {
        shortname: if short_ok(&s) { s } else { String::new() },
        enabled: c.get("enabled") != Some(&Value::Bool(false)),
        hide_restricted: c.get("hideRestricted") != Some(&Value::Bool(false)),
    }
}

/// GET /api/comments for a person whose account / profile is (or isn't) limited by parental controls.
pub fn answer(cfg: &Value, restricted: bool, can_change: bool) -> Value {
    let s = settings_of(cfg);
    let reason: Option<&str> = if s.shortname.is_empty() {
        Some("no-shortname")
    } else if !s.enabled {
        Some("off")
    } else if restricted && s.hide_restricted {
        Some("restricted")
    } else {
        None
    };
    let ok = reason.is_none();
    let short = if (ok || can_change) && !s.shortname.is_empty() { json!(s.shortname) } else { Value::Null };
    json!({"available": ok, "reason": reason, "enabled": s.enabled, "hideRestricted": s.hide_restricted,
           "canChange": can_change, "shortname": short})
}

/// (status, json, new config or None) for POST /api/comments/config
pub fn update(cfg: &Value, body: &Value, can_change: bool, restricted: bool) -> (u16, Value, Option<Value>) {
    if !can_change {
        return (403, json!({"error": "Only the owner or an admin can set up comments."}), None);
    }
    let Some(b) = body.as_object() else {
        return (400, json!({"error": "Send the comment settings as JSON."}), None);
    };
    let mut new = settings_of(cfg);
    if let Some(v) = b.get("shortname") {
        let raw = match v {
            Value::Null => String::new(),
            Value::String(s) => s.trim().to_lowercase(),
            _ => return (400, json!({"error": BAD_SHORTNAME}), None),
        };
        let raw = raw.strip_suffix(".disqus.com").map(|x| x.to_string()).unwrap_or(raw); // people paste the address
        if !raw.is_empty() && !short_ok(&raw) {
            return (400, json!({"error": BAD_SHORTNAME}), None);
        }
        new.shortname = raw;
    }
    for (k, slot) in [("enabled", &mut new.enabled), ("hideRestricted", &mut new.hide_restricted)] {
        if let Some(v) = b.get(k) {
            match v.as_bool() {
                Some(x) => *slot = x,
                None => return (400, json!({"error": format!("{k} must be true or false.")}), None),
            }
        }
    }
    let mut cfg = if cfg.is_object() { cfg.clone() } else { json!({}) };
    cfg["comments"] = json!({"shortname": new.shortname, "enabled": new.enabled, "hideRestricted": new.hide_restricted});
    let mut out = answer(&cfg, restricted, true);
    out["ok"] = json!(true);
    (200, out, Some(cfg))
}

/// The embed page's policy: its one inline script (by nonce), Disqus's scripts, styles, pictures and frames, nothing
/// else; always sandboxed, and only inside Nimbus.
pub fn embed_csp(nonce: &str) -> String {
    format!(
        "sandbox allow-scripts allow-popups allow-popups-to-escape-sandbox allow-forms; default-src 'none'; \
script-src 'nonce-{nonce}' https://*.disqus.com https://*.disquscdn.com; \
style-src 'unsafe-inline' https://*.disquscdn.com; img-src https: data:; font-src https://*.disquscdn.com data:; \
frame-src https://disqus.com https://*.disqus.com; \
connect-src https://disqus.com https://*.disqus.com https://*.disquscdn.com; \
form-action 'none'; base-uri 'none'; frame-ancestors 'self'"
    )
}

fn restricted(c: &Ctx) -> bool {
    c.a.active && crate::parental::restricts(&crate::parental::layers_for(c.app, c.req, c.a))
}

pub fn endpoints(c: &Ctx) -> Option<Resp> {
    if c.get() && c.path == "/embed/comments" {
        let nonce = crate::util::token_urlsafe(18);
        let html = TEMPLATE.replace("__NONCE__", &nonce);
        return Some(
            Resp::bytes(html.into_bytes(), "text/html; charset=utf-8")
                .with_header("Cache-Control", "no-store")
                .with_header("Content-Security-Policy", &embed_csp(&nonce)),
        );
    }
    if c.get() && c.path == "/api/comments" {
        let cfg = crate::util::read_json(&c.app.config);
        return Some(Resp::json(&answer(&cfg, restricted(c), c.settings_ok()), 200));
    }
    if c.post() && c.path == "/api/comments/config" {
        if c.req.body.len() > 4096 {
            return Some(Resp::error(400, "Request too large."));
        }
        let body = match c.body(4096) {
            Ok(v) => v,
            Err(_) => return Some(Resp::error(400, "Send the comment settings as JSON.")),
        };
        let cfg = crate::util::read_json(&c.app.config);
        let (st, j, new) = update(&cfg, &body, c.settings_ok(), restricted(c));
        if let Some(n) = new {
            if crate::util::write_json(&c.app.config, &n).is_err() {
                return Some(Resp::error(500, "Couldn't save that setting."));
            }
        }
        return Some(Resp::json(&j, st));
    }
    None
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn settings_and_answers() {
        let none = json!({});
        let a = answer(&none, false, false);
        assert_eq!(a["available"], json!(false));
        assert_eq!(a["reason"], json!("no-shortname"));
        assert!(a["shortname"].is_null());
        let on = json!({"comments": {"shortname": " My-Nimbus "}});
        assert_eq!(settings_of(&on).shortname, "my-nimbus");
        let a = answer(&on, false, false);
        assert_eq!(a["available"], json!(true));
        assert_eq!(a["shortname"], json!("my-nimbus"));
        // kids profile: hidden by default, and the shortname isn't sent
        let a = answer(&on, true, false);
        assert_eq!(a["reason"], json!("restricted"));
        assert!(a["shortname"].is_null());
        let let_kids = json!({"comments": {"shortname": "x", "hideRestricted": false}});
        assert_eq!(answer(&let_kids, true, false)["available"], json!(true));
        let off = json!({"comments": {"shortname": "x", "enabled": false}});
        assert_eq!(answer(&off, false, false)["reason"], json!("off"));
        assert_eq!(answer(&off, false, true)["shortname"], json!("x")); // admins still see what's set
        let bad = json!({"comments": {"shortname": "no spaces!"}});
        assert_eq!(settings_of(&bad).shortname, "");
    }

    #[test]
    fn updates() {
        let cfg = json!({"tmdb_api_key": "k"});
        assert_eq!(update(&cfg, &json!({"shortname": "a"}), false, false).0, 403);
        let (st, j, n) = update(&cfg, &json!({"shortname": "Nimbus-Club.disqus.com"}), true, false);
        assert_eq!(st, 200);
        assert_eq!(j["shortname"], json!("nimbus-club"));
        let n = n.unwrap();
        assert_eq!(n["tmdb_api_key"], json!("k")); // the rest of the config is kept
        assert_eq!(update(&n, &json!({"shortname": "<script>"}), true, false).0, 400);
        assert_eq!(update(&n, &json!({"enabled": "yes"}), true, false).0, 400);
        let (_, j, n2) = update(&n, &json!({"enabled": false, "hideRestricted": false}), true, false);
        assert_eq!(j["reason"], json!("off"));
        assert_eq!(n2.unwrap()["comments"]["shortname"], json!("nimbus-club"));
        let (_, j, _) = update(&n, &json!({"shortname": null}), true, false);
        assert_eq!(j["reason"], json!("no-shortname"));
    }

    #[test]
    fn embed_page() {
        assert!(TEMPLATE.contains("__NONCE__") && TEMPLATE.contains("disqus.com/embed.js"));
        let csp = embed_csp("abc");
        assert!(csp.starts_with("sandbox allow-scripts") && !csp.contains("allow-same-origin"));
        assert!(csp.contains("'nonce-abc'") && csp.contains("frame-ancestors 'self'") && !csp.contains("'unsafe-eval'"));
    }
}
