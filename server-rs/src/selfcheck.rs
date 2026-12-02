//! GET /api/selfcheck: what this computer can do (Settings -> Diagnostics). Same shape as the Python server's
//! diag.selfcheck(); the "python" block describes the Rust binary instead (implementation "Rust").
use crate::http::Resp;
use crate::routes::Ctx;
use serde_json::{json, Value};

fn which(name: &str) -> String {
    crate::remote::which(name).unwrap_or_default()
}

fn run(cmd: &str, args: &[&str]) -> String {
    std::process::Command::new(cmd)
        .args(args)
        .output()
        .ok()
        .map(|o| String::from_utf8_lossy(if o.stdout.is_empty() { &o.stderr } else { &o.stdout }).trim().to_string())
        .unwrap_or_default()
}

fn os_info() -> Value {
    let system = match std::env::consts::OS {
        "macos" => "Darwin",
        "linux" => "Linux",
        "windows" => "Windows",
        other => other,
    };
    let release = if cfg!(windows) { String::new() } else { run("uname", &["-r"]) };
    let mac = if cfg!(target_os = "macos") { run("sw_vers", &["-productVersion"]) } else { String::new() };
    let machine = match std::env::consts::ARCH {
        "aarch64" if cfg!(target_os = "macos") => "arm64",
        a => a,
    };
    json!({"system": system, "release": release, "machine": machine, "mac": mac})
}

/// The report itself (no access check), with the same problem sentences as the Python server.
pub fn report(version: i64, ffmpeg: bool, ffprobe: bool, data_dir: &str) -> Value {
    let openssl = {
        let w = which("openssl");
        if w.is_empty() && std::path::Path::new("/usr/bin/openssl").exists() { "/usr/bin/openssl".to_string() } else { w }
    };
    let mut tools = serde_json::Map::new();
    for name in ["ffmpeg", "ffprobe", "scutil", "route", "dns-sd", "osascript", "lsof", "tailscale", "rclone"] {
        let found = if name == "ffmpeg" || name == "ffprobe" {
            // the ffmpeg the server really uses (may be the one shipped with the app, not on PATH)
            crate::util::find_tool(name).map(|p| p.to_string_lossy().into_owned()).unwrap_or_default()
        } else {
            which(name)
        };
        tools.insert(name.into(), json!(found));
    }
    let exe = std::env::current_exe().map(|p| p.to_string_lossy().into_owned()).unwrap_or_default();
    let ossl_version = if openssl.is_empty() { String::new() } else { run(&openssl, &["version"]) };
    let mut problems: Vec<&str> = vec![];
    if openssl.is_empty() {
        problems.push("The openssl command is missing, so port forwarding (HTTPS) can't be set up.");
    }
    if tools["ffmpeg"].as_str().unwrap_or("").is_empty() && !ffmpeg {
        problems.push("ffmpeg isn't installed: no quality conversion, thumbnails or black-bar scan.");
    }
    json!({
        "build": concat!("rust-", env!("CARGO_PKG_VERSION")), "stale": false,
        "python": {"version": env!("CARGO_PKG_VERSION"), "executable": exe, "implementation": "Rust"},
        "os": os_info(),
        // the Rust server's TLS is rustls: TLS 1.2 minimum and 1.3 always available, no LibreSSL quirks
        "tls": {"library": "rustls", "libressl": false, "tls13": true, "minimumVersion": true},
        "features": {"scrypt": true, "pbkdf2": true, "sendfile": false, "threadExcepthook": true},
        "openssl": {"path": openssl, "version": ossl_version},
        "tools": Value::Object(tools),
        "log": "",
        "recentErrors": [],
        "version": version, "ffmpeg": ffmpeg, "ffprobe": ffprobe, "ffmpegInfo": crate::util::ffmpeg_info(), "dataDir": data_dir,
        "problems": problems,
    })
}

pub fn endpoints(c: &Ctx) -> Option<Resp> {
    if c.method != "GET" || c.path != "/api/selfcheck" {
        return None;
    }
    if !c.local() || !c.settings_ok() {
        return Some(Resp::error(403, "Diagnostics are only shown on the computer running Nimbus"));
    }
    let ffmpeg = c.app.lib.has_ffmpeg();
    let ffprobe = crate::util::find_tool("ffprobe").is_some();
    Some(Resp::json(&report(crate::APP_VERSION, ffmpeg, ffprobe, &c.app.data.to_string_lossy()), 200))
}

#[cfg(test)]
mod tests {
    #[test]
    fn shape_matches_python_keys() {
        let v = super::report(12, false, false, "/tmp/x");
        for k in ["build", "stale", "python", "os", "tls", "features", "openssl", "tools", "log", "recentErrors", "version", "ffmpeg", "ffprobe", "ffmpegInfo", "dataDir", "problems"] {
            assert!(v.get(k).is_some(), "missing {}", k);
        }
        assert_eq!(v["python"]["implementation"], "Rust");
        assert_eq!(v["tools"].as_object().unwrap().len(), 9);
    }
}
