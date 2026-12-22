//! Client side of Nimbus's zero-setup remote access.
//!
//! `start(server_id, relay, port)` opens a listener on 127.0.0.1 and pipes every TCP connection through an iroh
//! stream to the Nimbus server with that id. An app then talks plain HTTP to `http://127.0.0.1:<port>` exactly as
//! it would to a server on the same Wi-Fi: same API, same sign-in token, Range requests for video included.
//! iroh connects directly when the routers allow it and through a relay otherwise; both are encrypted end to end,
//! and the server's id is its public key, so nothing else can answer in its place.
//!
//! Three ways to use it: the Rust API below, the C functions (`nimbus_p2p_*`), or the JNI wrappers (feature
//! `android`). See ../P2P.md.
use iroh::endpoint::{presets, Connection, RecvStream, SendStream};
use iroh::{Endpoint, EndpointAddr, PublicKey, RelayUrl};
use std::ffi::{CStr, CString};
use std::os::raw::c_char;
use std::sync::{Arc, Mutex, OnceLock};
use tokio::io::AsyncWriteExt;
use tokio::runtime::Runtime;

pub const ALPN: &[u8] = b"nimbus/http/1";

pub mod paircode;

struct Inner {
    endpoint: Endpoint,
    addr: EndpointAddr,
    conn: tokio::sync::Mutex<Option<Connection>>,
}

/// A running local proxy. Dropping it does not stop it; call `stop`.
pub struct Proxy {
    pub port: u16,
    inner: Arc<Inner>,
    task: tokio::task::JoinHandle<()>,
}

impl Inner {
    async fn connect(&self) -> Result<Connection, String> {
        self.endpoint.connect(self.addr.clone(), ALPN).await.map_err(|e| format!("Couldn't reach the server: {}", e))
    }

    /// A fresh stream to the server, reconnecting once if the old connection has gone away.
    async fn open(&self) -> Result<(SendStream, RecvStream), String> {
        let mut guard = self.conn.lock().await;
        if let Some(c) = guard.as_ref() {
            if let Ok(pair) = c.open_bi().await {
                return Ok(pair);
            }
        }
        let c = self.connect().await?;
        let pair = c.open_bi().await.map_err(|e| format!("Couldn't open a stream to the server: {}", e))?;
        *guard = Some(c);
        Ok(pair)
    }
}

async fn pipe(inner: Arc<Inner>, tcp: tokio::net::TcpStream) {
    let (mut send, mut recv) = match inner.open().await {
        Ok(p) => p,
        Err(_) => return,
    };
    let (mut r, mut w) = tcp.into_split();
    let up = async {
        let _ = tokio::io::copy(&mut r, &mut send).await;
        let _ = send.finish();
    };
    let down = async {
        let _ = tokio::io::copy(&mut recv, &mut w).await;
        let _ = w.shutdown().await;
    };
    tokio::join!(up, down);
}

/// Start a local proxy to the server with this id. `relay` is the relay address from the pairing QR / server info
/// (optional: without it the server is looked up by id). `port` 0 picks a free port.
pub async fn start(server_id: &str, relay: Option<&str>, port: u16) -> Result<Proxy, String> {
    let id: PublicKey = server_id.trim().parse().map_err(|_| "That is not a Nimbus server id.".to_string())?;
    let mut addr = EndpointAddr::new(id);
    if let Some(r) = relay.map(|r| r.trim()).filter(|r| !r.is_empty()) {
        addr = addr.with_relay_url(r.parse::<RelayUrl>().map_err(|_| "That is not a relay address.".to_string())?);
    }
    let endpoint = Endpoint::bind(presets::N0).await.map_err(|e| format!("Couldn't start networking: {}", e))?;
    let inner = Arc::new(Inner { endpoint, addr, conn: tokio::sync::Mutex::new(None) });
    let first = inner.connect().await?;
    *inner.conn.lock().await = Some(first);
    let listener = tokio::net::TcpListener::bind(("127.0.0.1", port)).await.map_err(|e| format!("Couldn't open a local port: {}", e))?;
    let port = listener.local_addr().map(|a| a.port()).map_err(|e| e.to_string())?;
    let inner2 = inner.clone();
    let task = tokio::spawn(async move {
        while let Ok((tcp, _)) = listener.accept().await {
            let _ = tcp.set_nodelay(true);
            tokio::spawn(pipe(inner2.clone(), tcp));
        }
    });
    Ok(Proxy { port, inner, task })
}

impl Proxy {
    /// "direct", "relay" or "connecting", plus the round-trip time in milliseconds when known.
    pub async fn path(&self) -> (String, Option<u64>) {
        let guard = self.inner.conn.lock().await;
        if let Some(c) = guard.as_ref() {
            let paths = c.paths();
            for p in paths.iter() {
                if p.is_selected() {
                    return ((if p.is_relay() { "relay" } else { "direct" }).to_string(), Some(p.rtt().as_millis() as u64));
                }
            }
        }
        ("connecting".to_string(), None)
    }

    pub async fn stop(self) {
        self.task.abort();
        self.inner.endpoint.close().await;
    }
}

// ---------------------------------------------------------------- C API (one proxy per process)

static RUNTIME: OnceLock<Runtime> = OnceLock::new();
static PROXY: Mutex<Option<Proxy>> = Mutex::new(None);
static LAST_ERROR: Mutex<String> = Mutex::new(String::new());

fn runtime() -> &'static Runtime {
    RUNTIME.get_or_init(|| tokio::runtime::Builder::new_multi_thread().worker_threads(2).enable_all().build().expect("tokio runtime"))
}

fn set_error(e: &str) {
    if let Ok(mut l) = LAST_ERROR.lock() {
        *l = e.to_string();
    }
}

/// Start (or restart) the proxy. Returns the local port, or -1 (see `last_error`).
pub fn start_blocking(server_id: &str, relay: &str, port: u16) -> i32 {
    stop_blocking();
    match runtime().block_on(start(server_id, if relay.is_empty() { None } else { Some(relay) }, port)) {
        Ok(p) => {
            let port = p.port as i32;
            if let Ok(mut g) = PROXY.lock() {
                *g = Some(p);
            }
            set_error("");
            port
        }
        Err(e) => {
            set_error(&e);
            -1
        }
    }
}

pub fn stop_blocking() {
    let old = PROXY.lock().ok().and_then(|mut g| g.take());
    if let Some(p) = old {
        runtime().block_on(p.stop());
    }
}

/// JSON: {"running":true,"port":1234,"path":"direct","rttMs":12} or {"running":false,"error":"…"}.
pub fn status_json() -> String {
    let g = match PROXY.lock() {
        Ok(g) => g,
        Err(_) => return "{\"running\":false}".to_string(),
    };
    match g.as_ref() {
        Some(p) => {
            let (path, rtt) = runtime().block_on(p.path());
            format!("{{\"running\":true,\"port\":{},\"path\":\"{}\",\"rttMs\":{}}}", p.port, path, rtt.map(|r| r.to_string()).unwrap_or_else(|| "null".into()))
        }
        None => {
            let e = LAST_ERROR.lock().map(|e| e.clone()).unwrap_or_default();
            format!("{{\"running\":false,\"error\":\"{}\"}}", e.replace('\\', "\\\\").replace('"', "\\\"").replace('\n', " "))
        }
    }
}

fn json_str(s: &str) -> String {
    format!("\"{}\"", s.replace('\\', "\\\\").replace('"', "\\\"").replace('\n', " "))
}

/// The server behind a 9-digit pairing code, as JSON: {"id":"…","relay":"…"|null} or {"error":"…"}. Blocks for up
/// to ~15 s; call it off the main thread.
pub fn lookup_code_json(code: &str) -> String {
    match runtime().block_on(paircode::lookup_code(code)) {
        Ok((id, relay)) => format!("{{\"id\":{},\"relay\":{}}}", json_str(&id), relay.map(|r| json_str(&r)).unwrap_or_else(|| "null".into())),
        Err(e) => format!("{{\"error\":{}}}", json_str(&e)),
    }
}

pub fn last_error() -> String {
    LAST_ERROR.lock().map(|e| e.clone()).unwrap_or_default()
}

unsafe fn cstr(p: *const c_char) -> String {
    if p.is_null() {
        String::new()
    } else {
        CStr::from_ptr(p).to_string_lossy().into_owned()
    }
}

fn to_c(s: String) -> *mut c_char {
    CString::new(s.replace('\0', " ")).map(|c| c.into_raw()).unwrap_or(std::ptr::null_mut())
}

/// # Safety
/// `server_id` and `relay` must be valid NUL-terminated strings or null.
#[no_mangle]
pub unsafe extern "C" fn nimbus_p2p_start(server_id: *const c_char, relay: *const c_char, port: u16) -> i32 {
    start_blocking(&cstr(server_id), &cstr(relay), port)
}

/// The server behind a pairing code (see `lookup_code_json`). Free the result with `nimbus_p2p_free`.
/// # Safety
/// `code` must be a valid NUL-terminated string or null.
#[no_mangle]
pub unsafe extern "C" fn nimbus_p2p_lookup_code(code: *const c_char) -> *mut c_char {
    to_c(lookup_code_json(&cstr(code)))
}

#[no_mangle]
pub extern "C" fn nimbus_p2p_stop() {
    stop_blocking();
}

/// Free the result with `nimbus_p2p_free`.
#[no_mangle]
pub extern "C" fn nimbus_p2p_status() -> *mut c_char {
    to_c(status_json())
}

/// Free the result with `nimbus_p2p_free`.
#[no_mangle]
pub extern "C" fn nimbus_p2p_last_error() -> *mut c_char {
    to_c(last_error())
}

/// # Safety
/// `s` must come from one of the functions above and not be freed twice.
#[no_mangle]
pub unsafe extern "C" fn nimbus_p2p_free(s: *mut c_char) {
    if !s.is_null() {
        drop(CString::from_raw(s));
    }
}

// ---------------------------------------------------------------- Android (JNI): class app.nimbus.p2p.NimbusP2p

#[cfg(feature = "android")]
mod android {
    use jni::objects::{JClass, JString};
    use jni::sys::{jint, jstring};
    use jni::JNIEnv;

    fn string(env: &mut JNIEnv, s: &JString) -> String {
        if s.is_null() {
            return String::new();
        }
        env.get_string(s).map(|x| x.into()).unwrap_or_default()
    }

    #[no_mangle]
    pub extern "system" fn Java_app_nimbus_p2p_NimbusP2p_start<'l>(mut env: JNIEnv<'l>, _class: JClass<'l>, server_id: JString<'l>, relay: JString<'l>) -> jint {
        let id = string(&mut env, &server_id);
        let relay = string(&mut env, &relay);
        super::start_blocking(&id, &relay, 0)
    }

    #[no_mangle]
    pub extern "system" fn Java_app_nimbus_p2p_NimbusP2p_stop<'l>(_env: JNIEnv<'l>, _class: JClass<'l>) {
        super::stop_blocking();
    }

    #[no_mangle]
    pub extern "system" fn Java_app_nimbus_p2p_NimbusP2p_lookupCode<'l>(mut env: JNIEnv<'l>, _class: JClass<'l>, code: JString<'l>) -> jstring {
        let code = string(&mut env, &code);
        env.new_string(super::lookup_code_json(&code)).map(|s| s.into_raw()).unwrap_or(std::ptr::null_mut())
    }

    #[no_mangle]
    pub extern "system" fn Java_app_nimbus_p2p_NimbusP2p_status<'l>(env: JNIEnv<'l>, _class: JClass<'l>) -> jstring {
        env.new_string(super::status_json()).map(|s| s.into_raw()).unwrap_or(std::ptr::null_mut())
    }
}
