//! The request/response shapes the (synchronous) routing code works with.
use serde_json::{json, Value};
use std::collections::HashMap;
use std::path::PathBuf;

pub struct Req {
    pub method: String,
    /// percent-decoded path
    pub path: String,
    /// raw (still encoded) query string, without the '?'
    pub query: String,
    /// header name (lower case) -> value
    pub headers: HashMap<String, String>,
    /// peer address, e.g. "127.0.0.1"
    pub peer: String,
    pub body: Vec<u8>,
}

impl Req {
    pub fn header(&self, name: &str) -> &str {
        self.headers.get(name).map(|s| s.as_str()).unwrap_or("")
    }
    pub fn has_header(&self, name: &str) -> bool {
        self.headers.get(name).map(|s| !s.is_empty()).unwrap_or(false)
    }
}

/// An answer's bytes. Shared, not owned: a big answer kept in a cache (the library at 10,000 titles is tens of MB)
/// goes to every caller as a reference-counted view instead of a fresh copy each.
pub type Data = axum::body::Bytes;

pub enum Body {
    Bytes(Data),
    /// stream a file, honouring Range
    File { path: PathBuf, cache: bool },
    /// bytes produced as we go (an ffmpeg pipe, another server's answer): sent chunked, read only as fast as the
    /// client takes them; the reader is dropped as soon as the client hangs up, so a `Drop` on it can stop the source
    Stream(Box<dyn std::io::Read + Send>),
}

pub struct Resp {
    pub status: u16,
    pub headers: Vec<(String, String)>,
    pub body: Body,
}

impl Resp {
    pub fn json(v: &Value, status: u16) -> Resp {
        Resp {
            status,
            headers: vec![
                ("Content-Type".into(), "application/json; charset=utf-8".into()),
                ("Cache-Control".into(), "no-store".into()),
            ],
            body: Body::Bytes(serde_json::to_vec(v).unwrap_or_else(|_| b"{}".to_vec()).into()),
        }
    }
    pub fn error(status: u16, msg: &str) -> Resp {
        Resp::json(&json!({ "error": msg }), status)
    }
    pub fn bytes(data: Vec<u8>, ctype: &str) -> Resp {
        Resp { status: 200, headers: vec![("Content-Type".into(), ctype.into())], body: Body::Bytes(data.into()) }
    }
    pub fn file(path: PathBuf, cache: bool) -> Resp {
        Resp { status: 200, headers: vec![], body: Body::File { path, cache } }
    }
    pub fn stream(reader: Box<dyn std::io::Read + Send>, ctype: &str) -> Resp {
        Resp {
            status: 200,
            headers: vec![("Content-Type".into(), ctype.into()), ("Cache-Control".into(), "no-store".into())],
            body: Body::Stream(reader),
        }
    }
    pub fn with_header(mut self, k: &str, v: &str) -> Resp {
        self.headers.push((k.into(), v.into()));
        self
    }
}
