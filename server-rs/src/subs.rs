//! Subtitle timing fixes and removal: GET /api/subs/syncstatus, POST /api/subs/offset, POST /api/subs/delete.
//! Same sub_offsets.json / sub_scales.json as the Python server. Finding subtitles online and lining them up with the
//! speech automatically (search / download / auto / autosync, POST /api/subs/config) are not ported yet.
use crate::http::Resp;
use crate::util::{read_json, write_json};
use serde_json::{json, Map, Value};
use std::path::Path;
use std::sync::Mutex;

static STATE_LOCK: Mutex<()> = Mutex::new(());
const SUB_EXT: [&str; 2] = ["vtt", "srt"];
const NOT_HERE: &str = "Adding and editing titles only works on the computer running Nimbus";

fn obj(path: &Path) -> Map<String, Value> {
    match read_json(path) {
        Value::Object(m) => m,
        _ => Map::new(),
    }
}

fn is_sub_file(f: &Path) -> bool {
    let ext = f.extension().map(|e| e.to_string_lossy().to_lowercase()).unwrap_or_default();
    SUB_EXT.contains(&ext.as_str()) && f.is_file()
}

/// Python's str(): what a JSON value looks like once the page's value is turned into text.
fn py_str(v: Option<&Value>) -> String {
    match v {
        None => String::new(),
        Some(Value::String(s)) => s.clone(),
        Some(Value::Null) => "None".into(),
        Some(Value::Bool(true)) => "True".into(),
        Some(Value::Bool(false)) => "False".into(),
        Some(v) => v.to_string(),
    }
}

/// Python's float() on a JSON value: numbers, numeric text; anything else is an error.
fn py_float(v: Option<&Value>) -> Result<f64, String> {
    match v {
        None => Ok(0.0),
        Some(Value::Number(n)) => n.as_f64().ok_or_else(|| "Bad offset".to_string()),
        Some(Value::Bool(b)) => Ok(if *b { 1.0 } else { 0.0 }),
        Some(Value::String(s)) => s.trim().parse::<f64>().map_err(|_| format!("could not convert string to float: '{}'", s)),
        Some(_) => Err("float() argument must be a string or a number".into()),
    }
}

/// round(x, 2) the way Python does it for the values a slider sends (ties are vanishingly rare in practice).
fn round2(x: f64) -> f64 {
    let r = (x * 100.0).round() / 100.0;
    // Python rounds the true decimal value: 0.125 -> 0.12, 0.135 -> 0.14 (binary 0.13500000000000000888)
    let s = format!("{:.2}", x);
    s.parse::<f64>().unwrap_or(r)
}

fn set_offset(c: &crate::routes::Ctx, body: &Value) -> Result<Resp, String> {
    let sp = py_str(body.get("path"));
    if let Some(rest) = sp.strip_prefix("embedded/") {
        let video = rest.rsplit_once('#').map(|(a, _)| a).unwrap_or(rest);
        match c.app.lib.resolve(video) {
            Some(f) if crate::library::is_video(&f) => {}
            _ => return Err("Unknown subtitle track".into()),
        }
    } else {
        match c.app.lib.resolve(&sp) {
            Some(f) if is_sub_file(&f) => {}
            _ => return Err("Unknown subtitle file".into()),
        }
    }
    let off = py_float(body.get("offset"))?;
    if !off.is_finite() {
        return Err("Bad offset".into());
    }
    let off = round2(off).min(600.0).max(-600.0);
    let _g = STATE_LOCK.lock().unwrap_or_else(|e| e.into_inner());
    let file = c.app.data.join("sub_offsets.json");
    let mut offs = obj(&file);
    if off != 0.0 {
        offs.insert(sp, json!(off));
    } else {
        offs.remove(&sp);
    }
    let _ = std::fs::create_dir_all(&c.app.data);
    write_json(&file, &Value::Object(offs)).map_err(|e| e.to_string())?;
    c.app.lib.invalidate();
    Ok(Resp::json(&json!({"ok": true, "offset": off}), 200))
}

fn delete(c: &crate::routes::Ctx, body: &Value) -> Result<Resp, String> {
    let sub_rel = py_str(body.get("path"));
    let f = match c.app.lib.resolve(&sub_rel) {
        Some(f) if is_sub_file(&f) => f,
        _ => return Err("Unknown subtitle file".into()),
    };
    let key = c.app.lib.rel_of(&f);
    std::fs::remove_file(&f).map_err(|e| e.to_string())?;
    {
        let _g = STATE_LOCK.lock().unwrap_or_else(|e| e.into_inner());
        for name in ["sub_offsets.json", "sub_scales.json"] {
            let file = c.app.data.join(name);
            let mut m = obj(&file);
            if m.remove(&key).is_some() {
                write_json(&file, &Value::Object(m)).map_err(|e| e.to_string())?;
            }
        }
    }
    c.app.lib.invalidate();
    let subs = c.app.lib.subtitles_list(&py_str(body.get("video")));
    Ok(Resp::json(&json!({"ok": true, "subtitles": subs}), 200))
}

/// Plugged into routes::dispatch.
pub fn endpoints(c: &crate::routes::Ctx) -> Option<Resp> {
    if c.get() && c.path == "/api/subs/syncstatus" {
        let sp = c.q("path");
        let offs = obj(&c.app.data.join("sub_offsets.json"));
        let scales = obj(&c.app.data.join("sub_scales.json"));
        return Some(Resp::json(
            &json!({"state": "idle", "offset": offs.get(&sp).cloned().unwrap_or(json!(0)), "scale": scales.get(&sp).cloned().unwrap_or(json!(1.0)), "path": sp}),
            200,
        ));
    }
    if c.post() && (c.path == "/api/subs/offset" || c.path == "/api/subs/delete") {
        if c.path == "/api/subs/delete" && !c.can_manage {
            return Some(Resp::error(403, NOT_HERE));
        }
        let body = match c.body(1024 * 1024) {
            Ok(b) => b,
            Err(e) => return Some(Resp::error(400, &e)),
        };
        return Some(crate::routes::ok(if c.path == "/api/subs/offset" { set_offset(c, &body) } else { delete(c, &body) }));
    }
    None
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn rounding_like_python() {
        assert_eq!(round2(1.234), 1.23);
        assert_eq!(round2(-0.456), -0.46);
        assert_eq!(round2(2.0), 2.0);
        assert_eq!(round2(0.135), 0.14);
        assert_eq!(round2(0.125), 0.12);
    }

    #[test]
    fn floats_like_python() {
        assert_eq!(py_float(Some(&json!("1.5"))), Ok(1.5));
        assert_eq!(py_float(Some(&json!(2))), Ok(2.0));
        assert!(py_float(Some(&json!("x"))).is_err());
        assert_eq!(py_float(None), Ok(0.0));
    }
}
