// "Transparent" appearance (Settings → Appearance, glass.js in the web app): the Nimbus window turns see-through so the
// desktop shows behind it, with the system blur behind it where there is one (Windows 11 Mica, Windows 10 blur). The
// page paints its own translucent colours; the app only has to make the window transparent and add the effect.
//
// A window can only be made transparent when it is created, so the setting is saved (data/glass.json) and read at the
// next start: switching it ON needs a restart once; switching it OFF takes effect at once (the page paints solid again).
// Linux: real transparency needs a compositing window manager (always on Wayland; on X11 only with a compositor). Without
// one the page falls back to its frosted look and says why.

use serde_json::{json, Value};
use std::path::Path;
use tauri::WebviewWindow;

#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Glass {
    pub on: bool,
    pub opacity: f64,
    pub blur: bool,
}

impl Default for Glass {
    fn default() -> Self { Glass { on: false, opacity: 0.65, blur: true } }
}

fn clamp(v: f64) -> f64 { v.clamp(0.4, 0.85) }

pub fn from_value(v: &Value, base: Glass) -> Glass {
    Glass {
        on: v.get("on").and_then(|x| x.as_bool()).unwrap_or(base.on),
        opacity: clamp(v.get("opacity").and_then(|x| x.as_f64()).unwrap_or(base.opacity)),
        blur: v.get("blur").and_then(|x| x.as_bool()).unwrap_or(base.blur),
    }
}

pub fn load(data: &Path) -> Glass {
    std::fs::read_to_string(data.join("glass.json")).ok()
        .and_then(|t| serde_json::from_str::<Value>(&t).ok())
        .map(|v| from_value(&v, Glass::default()))
        .unwrap_or_default()
}

pub fn save(data: &Path, g: &Glass) {
    let v = json!({"on": g.on, "opacity": g.opacity, "blur": g.blur});
    let tmp = data.join("glass.json.tmp");
    if std::fs::write(&tmp, v.to_string()).is_ok() { let _ = std::fs::rename(&tmp, data.join("glass.json")); }
}

/// Can windows on this desktop be see-through at all?
pub fn supported() -> bool {
    #[cfg(target_os = "linux")]
    {
        if std::env::var_os("WAYLAND_DISPLAY").is_some() { return true; }
        use gtk::prelude::*;
        let _ = gtk::is_initialized();
        gtk::gdk::Screen::default().map(|s| s.is_composited()).unwrap_or(false)
    }
    #[cfg(not(target_os = "linux"))]
    { true }
}

/// Can the system blur what's behind the window here?
pub fn blur_supported() -> bool { cfg!(target_os = "windows") }

/// System blur behind the window (Windows): Mica on Windows 11, plain blur on Windows 10. Cleared when off.
pub fn apply_effects(win: &WebviewWindow, g: &Glass) {
    #[cfg(target_os = "windows")]
    {
        use tauri::window::{Effect, EffectsBuilder};
        let fx = if g.on && g.blur { Some(EffectsBuilder::new().effect(Effect::Mica).effect(Effect::Blur).build()) } else { None };
        let _ = win.set_effects(fx);
    }
    #[cfg(not(target_os = "windows"))]
    { let _ = (win, g); }
}

/// What the page is told back ("nimbus:glass" event): whether it can really be see-through, and whether a restart is
/// needed because the window was created solid.
pub fn host_info(g: &Glass, window_transparent: bool) -> Value {
    if !supported() {
        return json!({"real": false, "blur": false,
            "note": "This desktop has no compositor, so windows can't be see-through. Nimbus uses frosted panels instead."});
    }
    json!({"real": true, "blur": blur_supported(), "restart": g.on && !window_transparent})
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn values_are_clamped_and_defaults_kept() {
        let g = from_value(&json!({"on": true, "opacity": 3.0}), Glass::default());
        assert!(g.on && (g.opacity - 0.85).abs() < 1e-9 && g.blur);
        let g = from_value(&json!({"opacity": 0.1, "blur": false}), Glass::default());
        assert!(!g.on && (g.opacity - 0.4).abs() < 1e-9 && !g.blur);
        let g = from_value(&json!("nonsense"), Glass::default());
        assert_eq!(g, Glass::default());
    }
    #[test]
    fn save_and_load_round_trip() {
        let dir = std::env::temp_dir().join(format!("nimbus-glass-{}", std::process::id()));
        let _ = std::fs::create_dir_all(&dir);
        let g = Glass { on: true, opacity: 0.55, blur: false };
        save(&dir, &g);
        assert_eq!(load(&dir), g);
        let _ = std::fs::remove_dir_all(&dir);
    }
}
