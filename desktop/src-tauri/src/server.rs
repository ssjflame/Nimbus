//! The Nimbus server that runs beside the window: the Rust server built from ../../server-rs (the default on every
//! platform). The Python server is only a fallback for one more release: Linux with Python 3.9+, and only when the
//! Rust server can't be started; it is then told why (NIMBUS_CORE_FALLBACK) so Settings → About can say so.
use std::fs;
use std::io::{Read, Write};
use std::net::{TcpListener, TcpStream};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::time::{Duration, Instant};

pub const PREFERRED_PORT: u16 = 8317;

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum Kind {
    Python,
    Rust,
}

impl Kind {
    pub fn name(self) -> &'static str {
        match self {
            Kind::Python => "python",
            Kind::Rust => "rust",
        }
    }
}

pub struct Running {
    pub child: Child,
    pub port: u16,
    pub kind: Kind,
}

/// Where Nimbus keeps its data: %APPDATA%\Nimbus on Windows, $XDG_DATA_HOME/Nimbus or ~/.local/share/Nimbus on Linux.
pub fn data_dir() -> PathBuf {
    if let Ok(d) = std::env::var("NIMBUS_DATA_DIR") {
        if !d.trim().is_empty() {
            return PathBuf::from(d);
        }
    }
    #[cfg(windows)]
    {
        if let Ok(a) = std::env::var("APPDATA") {
            return PathBuf::from(a).join("Nimbus");
        }
    }
    if let Ok(x) = std::env::var("XDG_DATA_HOME") {
        if !x.trim().is_empty() {
            return PathBuf::from(x).join("Nimbus");
        }
    }
    home_dir().join(".local").join("share").join("Nimbus")
}

pub fn home_dir() -> PathBuf {
    std::env::var("HOME").or_else(|_| std::env::var("USERPROFILE")).map(PathBuf::from).unwrap_or_else(|_| PathBuf::from("."))
}

fn exe_name(base: &str) -> String {
    if cfg!(windows) {
        format!("{}.exe", base)
    } else {
        base.to_string()
    }
}

pub fn log(data: &Path, line: &str) {
    let _ = fs::create_dir_all(data.join("logs"));
    if let Ok(mut f) = fs::OpenOptions::new().create(true).append(true).open(data.join("logs").join("desktop.log")) {
        let secs = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map(|d| d.as_secs()).unwrap_or(0);
        let _ = writeln!(f, "{} {}", secs, line);
    }
}

/// A plain HTTP/1.0 GET to this computer; returns the body when the answer is 200.
pub fn local_get(port: u16, path: &str, timeout: Duration) -> Option<String> {
    let addr = std::net::SocketAddr::from(([127, 0, 0, 1], port));
    let mut s = TcpStream::connect_timeout(&addr, timeout).ok()?;
    let _ = s.set_read_timeout(Some(timeout));
    let _ = s.set_write_timeout(Some(timeout));
    s.write_all(format!("GET {} HTTP/1.0\r\nHost: 127.0.0.1:{}\r\nConnection: close\r\n\r\n", path, port).as_bytes()).ok()?;
    let mut buf = Vec::new();
    let _ = s.take(1_000_000).read_to_end(&mut buf);
    let text = String::from_utf8_lossy(&buf).to_string();
    let (head, body) = text.split_once("\r\n\r\n")?;
    if head.lines().next().map(|l| l.contains(" 200")).unwrap_or(false) {
        Some(body.to_string())
    } else {
        None
    }
}

fn port_free(port: u16) -> bool {
    TcpListener::bind(("127.0.0.1", port)).is_ok()
}

fn pick_port() -> u16 {
    if port_free(PREFERRED_PORT) {
        return PREFERRED_PORT;
    }
    for p in (PREFERRED_PORT + 1)..(PREFERRED_PORT + 40) {
        if port_free(p) {
            return p;
        }
    }
    TcpListener::bind(("127.0.0.1", 0)).ok().and_then(|l| l.local_addr().ok()).map(|a| a.port()).unwrap_or(PREFERRED_PORT)
}

fn kill_pid(pid: u32) {
    if pid <= 1 {
        return;
    }
    #[cfg(windows)]
    {
        let _ = Command::new("taskkill").args(["/PID", &pid.to_string(), "/T", "/F"]).stdout(Stdio::null()).stderr(Stdio::null()).status();
    }
    #[cfg(not(windows))]
    {
        let _ = Command::new("kill").arg(pid.to_string()).stdout(Stdio::null()).stderr(Stdio::null()).status();
        std::thread::sleep(Duration::from_millis(400));
        let _ = Command::new("kill").args(["-9", &pid.to_string()]).stdout(Stdio::null()).stderr(Stdio::null()).status();
    }
}

/// A server left behind by an earlier run (a crash, or an update that replaced the app) must never keep answering:
/// its pid is in `desktop-server.pid`; stop it before starting ours.
pub fn stop_leftover(data: &Path) {
    let pf = data.join("desktop-server.pid");
    if let Ok(text) = fs::read_to_string(&pf) {
        if let Some(pid) = text.split_whitespace().next().and_then(|p| p.parse::<u32>().ok()) {
            if pid != std::process::id() {
                log(data, &format!("stopping a leftover server (pid {}, {})", pid, text.trim()));
                kill_pid(pid);
            }
        }
        let _ = fs::remove_file(&pf);
    }
}

// >>> python-fallback (tools/python-free.sh deletes these blocks)
fn python_ok(cmd: &str) -> bool {
    Command::new(cmd)
        .args(["-c", "import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)"])
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .status()
        .map(|s| s.success())
        .unwrap_or(false)
}

fn find_python() -> Option<String> {
    if cfg!(windows) {
        return None; // Windows always uses the Rust server (see README)
    }
    ["python3", "python3.13", "python3.12", "python3.11", "python3.10", "python3.9"].iter().find(|c| python_ok(c)).map(|c| c.to_string())
}
// <<< python-fallback

/// The Rust server binary is copied out of the (read-only) install folder into the data folder, so it is always
/// executable and always the one this build shipped.
fn install_rust_server(resources: &Path, data: &Path, build_id: &str) -> Option<PathBuf> {
    install_bin(resources, data, build_id, "nimbus-server")
}

/// The same for any program shipped in `bin/` (also the remote-access helper `nimbus-p2p-gateway`).
fn install_bin(resources: &Path, data: &Path, build_id: &str, name: &str) -> Option<PathBuf> {
    let src = resources.join("bin").join(exe_name(name));
    if !src.is_file() {
        return None;
    }
    let dir = data.join("bin");
    let _ = fs::create_dir_all(&dir);
    let dst = dir.join(exe_name(name));
    let stamp = dir.join(format!("{}.build", name));
    let have = fs::read_to_string(&stamp).unwrap_or_default();
    let src_len = fs::metadata(&src).map(|m| m.len()).unwrap_or(0);
    let want = format!("{} {}", build_id, src_len);
    if have.trim() != want || !dst.is_file() {
        if fs::copy(&src, &dst).is_err() {
            return Some(src); // run it from where it is
        }
        let _ = fs::write(&stamp, &want);
    }
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        let _ = fs::set_permissions(&dst, fs::Permissions::from_mode(0o755));
    }
    Some(dst)
}

/// The ffmpeg + ffprobe shipped in `bin/ffmpeg/` (conversion, thumbnails, intro detection with nothing installed).
/// Used where they are when they can run from there (Windows, or exec bits kept); otherwise copied into the data
/// folder once per build, like the server binary. The server finds them through NIMBUS_FFMPEG_DIR and PATH.
fn ffmpeg_dir(resources: &Path, data: &Path, build_id: &str) -> Option<PathBuf> {
    let src = resources.join("bin").join("ffmpeg");
    let mut tools = vec![exe_name("ffmpeg"), exe_name("ffprobe")];
    if src.join(exe_name("rclone")).is_file() {
        tools.push(exe_name("rclone")); // Storage: copy / move to cloud storage
    }
    if !src.join(&tools[0]).is_file() {
        return None;
    }
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        let runnable = |p: &Path| fs::metadata(p).map(|m| m.permissions().mode() & 0o111 != 0).unwrap_or(false);
        if tools.iter().all(|t| runnable(&src.join(t))) {
            return Some(src);
        }
        let dst = data.join("bin").join("ffmpeg");
        let _ = fs::create_dir_all(&dst);
        let stamp = dst.join("ffmpeg.build");
        let want = format!("{} {}", build_id, fs::metadata(src.join(&tools[0])).map(|m| m.len()).unwrap_or(0));
        if fs::read_to_string(&stamp).unwrap_or_default().trim() != want || !tools.iter().all(|t| dst.join(t).is_file()) {
            for t in &tools {
                if src.join(t).is_file() && fs::copy(src.join(t), dst.join(t)).is_err() {
                    return None;
                }
                let _ = fs::set_permissions(dst.join(t), fs::Permissions::from_mode(0o755));
            }
            let _ = fs::write(&stamp, &want);
        }
        return Some(dst);
    }
    #[cfg(not(unix))]
    {
        let _ = (data, build_id);
        return Some(src);
    }
}

fn library_default(data: &Path) -> Option<PathBuf> {
    // only when the user hasn't chosen a library folder in Settings (config.json wins otherwise)
    let cfg = fs::read_to_string(data.join("config.json")).ok().and_then(|t| serde_json::from_str::<serde_json::Value>(&t).ok());
    if let Some(c) = cfg {
        if c.get("library_path").and_then(|v| v.as_str()).map(|s| !s.is_empty()).unwrap_or(false) {
            return None;
        }
    }
    let dir = home_dir().join("Videos").join("Nimbus");
    let _ = fs::create_dir_all(dir.join("movies"));
    let _ = fs::create_dir_all(dir.join("shows"));
    Some(dir)
}

pub fn wanted_kind() -> Option<Kind> {
    match std::env::var("NIMBUS_DESKTOP_SERVER").unwrap_or_default().to_ascii_lowercase().as_str() {
        "python" => Some(Kind::Python),
        "rust" => Some(Kind::Rust),
        _ => None,
    }
}

/// Start the server and wait until it answers. `None` = no server could be started (the app then offers
/// "Connect to a device" only).
pub fn start(resources: &Path, data: &Path, build_id: &str) -> Option<Running> {
    let _ = fs::create_dir_all(data);
    stop_leftover(data);
    let port = pick_port();
    let server_dir = resources.join("server");
    let static_dir = server_dir.join("static");
    let python = find_python().filter(|_| server_dir.join("server.py").is_file()); // python-fallback
    let rust = install_rust_server(resources, data, build_id);
    let ffmpeg = ffmpeg_dir(resources, data, build_id);
    // >>> python-fallback
    // zero-setup remote access: the Rust server has it built in; the Python server runs this helper (remote.py
    // gateway_bin) once an owner account exists, the same as on the Mac
    let gateway = install_bin(resources, data, build_id, "nimbus-p2p-gateway");
    let order: Vec<Kind> = match wanted_kind() {
        Some(Kind::Rust) => vec![Kind::Rust, Kind::Python],
        Some(Kind::Python) => vec![Kind::Python, Kind::Rust],
        None => vec![Kind::Rust, Kind::Python],
    };
    // <<< python-fallback
    //rust-only: let order: Vec<Kind> = vec![Kind::Rust];
    // why Python ended up running although Rust comes first (shown in Settings → About, kept in logs/desktop.log)
    let mut rust_failed: Option<String> = None;
    let rust_first = order.first() == Some(&Kind::Rust); // python-fallback
    for kind in order {
        let mut cmd = match kind {
            // >>> python-fallback
            Kind::Python => match &python {
                Some(py) => {
                    let mut c = Command::new(py);
                    c.arg("server.py").arg("--no-browser").current_dir(&server_dir);
                    c
                }
                None => continue,
            },
            // <<< python-fallback
            //rust-only: Kind::Python => continue,
            Kind::Rust => match &rust {
                Some(bin) => {
                    let mut c = Command::new(bin);
                    c.current_dir(data).env("NIMBUS_STATIC", &static_dir);
                    c
                }
                None => {
                    rust_failed = Some("this build doesn't include the Rust core".into());
                    continue;
                }
            },
        };
        // >>> python-fallback
        if let (Kind::Python, true, Some(why)) = (kind, rust_first, &rust_failed) {
            log(data, &format!("falling back to the Python server: {}", why));
            cmd.env("NIMBUS_CORE_FALLBACK", why);
        }
        // <<< python-fallback
        cmd.env("PORT", port.to_string())
            .env("NIMBUS_DATA_DIR", data)
            .env("NIMBUS_CONFIG", data.join("config.json"))
            .env("NIMBUS_PARENT_PID", std::process::id().to_string())
            .env("HOME", home_dir())
            .stdin(Stdio::null());
        if let Some(lib) = library_default(data) {
            cmd.env("NIMBUS_LIBRARY", lib);
        }
        if let Some(d) = &ffmpeg {
            // the app's own ffmpeg wins over anything installed on the computer
            let mut paths = vec![d.clone()];
            paths.extend(std::env::var_os("PATH").map(|p| std::env::split_paths(&p).collect::<Vec<_>>()).unwrap_or_default());
            if let Ok(joined) = std::env::join_paths(paths) {
                cmd.env("PATH", joined);
            }
            cmd.env("NIMBUS_FFMPEG_DIR", d);
        }
        // >>> python-fallback
        if let (Kind::Python, Some(g)) = (kind, &gateway) {
            cmd.env("NIMBUS_P2P_GATEWAY", g);
        }
        // <<< python-fallback
        let _ = fs::create_dir_all(data.join("logs"));
        if let Ok(f) = fs::File::create(data.join("logs").join("server.out.log")) {
            if let Ok(f2) = f.try_clone() {
                cmd.stdout(Stdio::from(f)).stderr(Stdio::from(f2));
            }
        }
        #[cfg(windows)]
        {
            use std::os::windows::process::CommandExt;
            cmd.creation_flags(0x0800_0000); // CREATE_NO_WINDOW: no console window flashes up
        }
        let mut child = match cmd.spawn() {
            Ok(c) => c,
            Err(e) => {
                log(data, &format!("could not start the {} server: {}", kind.name(), e));
                if kind == Kind::Rust {
                    rust_failed = Some("the Rust core couldn't be started".into());
                }
                continue;
            }
        };
        let _ = fs::write(data.join("desktop-server.pid"), format!("{} {} {} {}", child.id(), kind.name(), port, build_id));
        let began = Instant::now();
        let mut up = false;
        while began.elapsed() < Duration::from_secs(40) {
            if let Ok(Some(status)) = child.try_wait() {
                log(data, &format!("the {} server stopped while starting ({})", kind.name(), status));
                if kind == Kind::Rust {
                    rust_failed = Some(format!("the Rust core stopped while starting ({})", status));
                }
                break;
            }
            if local_get(port, "/api/status", Duration::from_millis(800)).is_some() {
                up = true;
                break;
            }
            std::thread::sleep(Duration::from_millis(250));
        }
        if up {
            log(data, &format!("{} server is up on port {} (build {})", kind.name(), port, build_id));
            return Some(Running { child, port, kind });
        }
        let _ = child.kill();
        let _ = child.wait();
        if kind == Kind::Rust && rust_failed.is_none() {
            rust_failed = Some("the Rust core didn't answer within 40 seconds".into());
        }
    }
    let _ = fs::remove_file(data.join("desktop-server.pid"));
    log(data, "no server could be started on this computer");
    None
}

pub fn stop(run: &mut Running, data: &Path) {
    let pid = run.child.id();
    let _ = run.child.kill();
    let _ = run.child.wait();
    #[cfg(windows)]
    kill_pid(pid); // /T also ends ffmpeg children
    let _ = pid;
    let _ = fs::remove_file(data.join("desktop-server.pid"));
}
