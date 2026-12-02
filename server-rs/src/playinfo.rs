//! How a file will play, and what is inside it. Ports of play_plan (/api/play) and media_info (/api/mediainfo)
//! from ../server/server.py; same answers, same data/mediainfo cache files.
use crate::http::Resp;
use crate::util::{quote, read_json, truthy, write_json};
use serde_json::{json, Map, Value};
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::time::{Duration, Instant};

const BRAND: &str = "Nimbus";
const TEXT_SUB_CODECS: [&str; 7] = ["subrip", "srt", "ass", "ssa", "mov_text", "webvtt", "text"];

pub fn lang_name(code: &str) -> Option<&'static str> {
    Some(match code {
        "en" | "eng" => "English",
        "es" | "spa" => "Spanish",
        "fr" | "fre" => "French",
        "de" | "ger" => "German",
        "it" => "Italian",
        "pt" => "Portuguese",
        "ro" | "rum" => "Romanian",
        "ja" | "jpn" => "Japanese",
        "ko" | "kor" => "Korean",
        "zh" => "Chinese",
        "ru" => "Russian",
        "ar" => "Arabic",
        "nl" => "Dutch",
        "pl" => "Polish",
        "tr" => "Turkish",
        "hi" => "Hindi",
        "sv" => "Swedish",
        "da" => "Danish",
        "no" => "Norwegian",
        "fi" => "Finnish",
        "el" => "Greek",
        "he" => "Hebrew",
        "hu" => "Hungarian",
        "cs" => "Czech",
        "th" => "Thai",
        "vi" => "Vietnamese",
        "id" => "Indonesian",
        "ms" => "Malay",
        "uk" => "Ukrainian",
        "bg" => "Bulgarian",
        "hr" => "Croatian",
        "sr" => "Serbian",
        "fa" => "Persian",
        "pb" | "pt-br" => "Portuguese (BR)",
        "zh-cn" => "Chinese (Simplified)",
        "zh-tw" => "Chinese (Traditional)",
        _ => return None,
    })
}

fn lang_label(code: &str) -> String {
    match lang_name(&code.to_lowercase()) {
        Some(n) => n.to_string(),
        None if code.is_empty() || code == "und" => "Unknown".to_string(),
        None => code.to_uppercase(),
    }
}

fn s<'a>(v: &'a Value, k: &str) -> &'a str {
    v.get(k).and_then(|x| x.as_str()).unwrap_or("")
}

fn int(v: Option<&Value>) -> i64 {
    match v {
        Some(Value::Number(n)) => n.as_i64().unwrap_or_else(|| n.as_f64().unwrap_or(0.0) as i64),
        Some(Value::String(t)) => t.trim().parse::<f64>().map(|x| x as i64).unwrap_or(0),
        _ => 0,
    }
}

/// Python's _num: a finite number, else None
fn num(v: Option<&Value>) -> Option<f64> {
    let x = match v {
        Some(Value::Number(n)) => n.as_f64()?,
        Some(Value::String(t)) => t.trim().parse::<f64>().ok()?,
        Some(Value::Bool(b)) => {
            if *b {
                1.0
            } else {
                0.0
            }
        }
        _ => return None,
    };
    if x.is_finite() {
        Some(x)
    } else {
        None
    }
}

/// a number that is also "truthy" (not zero)
fn pos(v: Option<&Value>) -> Option<f64> {
    num(v).filter(|x| *x != 0.0)
}

fn round3(x: f64) -> f64 {
    (x * 1000.0).round() / 1000.0
}

fn audio_label(a: &Value) -> String {
    let ch = int(a.get("channels"));
    let chs = match ch {
        1 => "Mono".to_string(),
        2 => "Stereo".to_string(),
        6 => "5.1".to_string(),
        8 => "7.1".to_string(),
        n => format!("{}ch", n),
    };
    let ll = lang_label(s(a, "lang"));
    let t = s(a, "title");
    let mut out = format!("{} · {}", ll, chs);
    if !t.is_empty() && !ll.to_lowercase().contains(&t.to_lowercase()) {
        out.push_str(&format!(" · {}", t));
    }
    out
}

pub(crate) fn default_audio(p: &Value, pref_lang: Option<&str>) -> Option<i64> {
    let au = p.get("audio").and_then(|v| v.as_array())?;
    if au.is_empty() {
        return None;
    }
    if let Some(pl) = pref_lang.filter(|x| !x.is_empty()) {
        let want: String = pl.chars().take(2).collect();
        for a in au {
            let have: String = s(a, "lang").chars().take(2).collect();
            if have == want {
                return Some(int(a.get("index")));
            }
        }
    }
    for a in au {
        if truthy(a.get("default")) {
            return Some(int(a.get("index")));
        }
    }
    Some(0)
}

/// MediaSource codec id for a copied video stream.
fn codec_string(v: &Value) -> String {
    let c = s(v, "codec");
    let prof = s(v, "profile").to_lowercase();
    let lvl = match int(v.get("level")) {
        0 => 40,
        x => x,
    };
    match c {
        "h264" => {
            let p = match prof.as_str() {
                "baseline" | "constrained baseline" => "42",
                "main" => "4D",
                _ => "64",
            };
            format!("avc1.{}00{:02X}", p, lvl)
        }
        "hevc" => {
            let ten = prof.contains("10");
            format!("hvc1.{}.{}.L{}.B0", if ten { 2 } else { 1 }, if ten { 4 } else { 6 }, lvl)
        }
        "av1" => "av01.0.08M.08".to_string(),
        "vp9" => "vp09.00.40.08".to_string(),
        _ => "avc1.640029".to_string(),
    }
}

fn py_float(x: f64) -> String {
    // Python's str(float): always shows a decimal point
    let t = format!("{}", x);
    if t.contains('.') || t.contains('e') || t.contains("inf") || t.contains("NaN") {
        t
    } else {
        format!("{}.0", t)
    }
}

fn cap(caps: &Value, k: &str, default: bool) -> bool {
    match caps.get(k) {
        None => default,
        Some(v) => truthy(Some(v)),
    }
}

/// The Python server's play_plan. `audio`: the ?audio= text when given.
pub fn play_plan(app: &crate::App, video_rel: &str, caps: &Value, audio: Option<&str>, pref_lang: Option<&str>, force_transcode: bool) -> Result<Value, String> {
    play_plan_opts(app, video_rel, caps, audio, pref_lang, force_transcode, false)
}

/// force_stream (?mse=1): never answer "direct", so a web player that switches quality without stopping can keep one
/// MediaSource for the whole film (the original is then remuxed, video copied).
pub fn play_plan_opts(app: &crate::App, video_rel: &str, caps: &Value, audio: Option<&str>, pref_lang: Option<&str>, force_transcode: bool, force_stream: bool) -> Result<Value, String> {
    let f = match app.lib.resolve(video_rel) {
        Some(f) if crate::library::is_video(&f) => f,
        _ => return Err("Unknown video".into()),
    };
    let tc = crate::transcode::get(&app.data, &app.config);
    let ext = f.extension().map(|e| format!(".{}", e.to_string_lossy().to_lowercase())).unwrap_or_default();
    let has_ffmpeg = tc.has_ffmpeg();
    let mut base = Map::new();
    base.insert("video".into(), json!(video_rel));
    base.insert("url".into(), json!(format!("/media/{}", quote(video_rel))));
    base.insert("ffmpeg".into(), json!(has_ffmpeg));
    base.insert("audio".into(), json!([]));
    base.insert("audioIdx".into(), Value::Null);
    base.insert("embeddedSubs".into(), json!([]));
    let p = if has_ffmpeg { tc.probe(&f) } else { None };
    let Some(p) = p else {
        base.insert("mode".into(), json!("direct"));
        base.insert("needsFfmpeg".into(), json!(![".mp4", ".m4v", ".webm", ".mov"].contains(&ext.as_str())));
        base.insert("duration".into(), Value::Null);
        return Ok(Value::Object(base));
    };
    let empty = json!({});
    let v = p.get("video").filter(|x| x.is_object()).unwrap_or(&empty);
    let au: Vec<Value> = p.get("audio").and_then(|x| x.as_array()).cloned().unwrap_or_default();
    let ai: Option<i64> = match audio {
        None => default_audio(&p, pref_lang),
        Some(t) => {
            let n: i64 = t.trim().parse().map_err(|_| format!("invalid literal for int() with base 10: '{}'", t))?;
            if au.is_empty() {
                None
            } else {
                Some(n.min(au.len() as i64 - 1).max(0))
            }
        }
    };
    let a = ai.and_then(|i| au.get(i as usize));
    let vc = s(v, "codec");
    let v_ok = (vc == "h264" && cap(caps, "h264", true) && !truthy(v.get("tenbit")))
        || (vc == "hevc" && cap(caps, "hevc", false))
        || (vc == "av1" && cap(caps, "av1", false))
        || (vc == "vp9" && cap(caps, "vp9", false));
    let a_ok = match a {
        None => true,
        Some(a) => {
            let c = s(a, "codec");
            c == "aac" || c == "mp3" || (["opus", "ac3", "eac3", "flac"].contains(&c) && cap(caps, c, false))
        }
    };
    let fmt = s(&p, "format");
    let native_container = ([".mp4", ".m4v", ".mov"].contains(&ext.as_str()) && (fmt.contains("mp4") || fmt.contains("mov")))
        || (ext == ".webm" && fmt.contains("webm") && ["vp8", "vp9", "av1"].contains(&vc));
    let first_audio = default_audio(&p, None);
    let offs = {
        let f = app.data.join("sub_offsets.json");
        if f.exists() {
            read_json(&f)
        } else {
            json!({})
        }
    };
    let scales = {
        let f = app.data.join("sub_scales.json");
        if f.exists() {
            read_json(&f)
        } else {
            json!({})
        }
    };
    let audio_list: Vec<Value> = au.iter().map(|x| json!({"index": x.get("index").cloned().unwrap_or(Value::Null), "label": audio_label(x), "lang": s(x, "lang"), "codec": x.get("codec").cloned().unwrap_or(Value::Null)})).collect();
    let mut subs: Vec<Value> = vec![];
    for sb in p.get("subs").and_then(|x| x.as_array()).cloned().unwrap_or_default() {
        if !truthy(sb.get("text")) {
            continue;
        }
        let idx = int(sb.get("index"));
        let key = format!("embedded/{}#{}", video_rel, idx);
        let title = s(&sb, "title");
        let mut lab = lang_label(s(&sb, "lang"));
        if truthy(sb.get("forced")) {
            lab.push_str(" (Forced)");
        }
        if !title.is_empty() && title.chars().count() < 30 {
            lab.push_str(&format!(" · {}", title));
        }
        let sc = scales.get(&key).and_then(|x| x.as_f64());
        let mut url = format!("/api/subtrack?v={}&i={}", quote(video_rel), idx);
        if let Some(x) = sc.filter(|x| *x != 0.0 && (x - 1.0).abs() > 1e-6) {
            url.push_str(&format!("&s={}", py_float(x)));
        }
        let lang3: String = s(&sb, "lang").chars().take(3).collect();
        subs.push(json!({"label": lab, "lang": lang3, "url": url, "path": key,
                         "offset": offs.get(&key).cloned().unwrap_or(json!(0)),
                         "scale": scales.get(&key).cloned().unwrap_or(json!(1.0)),
                         "embedded": true}));
    }
    base.insert("duration".into(), p.get("duration").cloned().unwrap_or(Value::Null));
    base.insert("width".into(), v.get("width").cloned().unwrap_or(Value::Null));
    base.insert("height".into(), v.get("height").cloned().unwrap_or(Value::Null));
    base.insert("audio".into(), json!(audio_list));
    base.insert("audioIdx".into(), json!(ai));
    base.insert("embeddedSubs".into(), json!(subs));
    if native_container && v_ok && a_ok && ai == first_audio && !force_transcode && !force_stream {
        base.insert("mode".into(), json!("direct"));
        return Ok(Value::Object(base));
    }
    let vcopy = v_ok && !force_transcode;
    let acopy = a.map(|a| s(a, "codec") == "aac").unwrap_or(false);
    let codecs = if vcopy { codec_string(v) } else { "avc1.640029".to_string() };
    base.insert("mode".into(), json!("stream"));
    base.insert("vcopy".into(), json!(vcopy));
    base.insert("acopy".into(), json!(acopy));
    base.insert("mime".into(), json!(format!("video/mp4; codecs=\"{}{}", codecs, if a.is_some() { ", mp4a.40.2\"" } else { "\"" })));
    base.insert("work".into(), json!(if vcopy && acopy { "remux" } else if vcopy { "audio" } else { "transcode" }));
    Ok(Value::Object(base))
}

fn run_out(mut cmd: Command, limit: Duration) -> Option<Vec<u8>> {
    let mut child = cmd.stdin(Stdio::null()).stdout(Stdio::piped()).stderr(Stdio::null()).spawn().ok()?;
    let mut out = child.stdout.take()?;
    let reader = std::thread::spawn(move || {
        let mut buf = vec![];
        let _ = std::io::Read::read_to_end(&mut out, &mut buf);
        buf
    });
    let t0 = Instant::now();
    loop {
        match child.try_wait() {
            Ok(Some(_)) => return Some(reader.join().unwrap_or_default()),
            Ok(None) if t0.elapsed() > limit => {
                let _ = child.kill();
                let _ = child.wait();
                return None;
            }
            Ok(None) => std::thread::sleep(Duration::from_millis(30)),
            Err(_) => return None,
        }
    }
}

/// MKV statistics tags come as BPS / BPS-eng / NUMBER_OF_BYTES-eng ...
fn tag<'a>(tags: &'a Value, name: &str) -> Option<&'a Value> {
    let o = tags.as_object()?;
    for (k, v) in o {
        let up = k.to_uppercase();
        if up == name || up.starts_with(&format!("{}-", name)) {
            return Some(v);
        }
    }
    None
}

fn res_label(w: i64, h: i64) -> Value {
    if w >= 3200 || h >= 1900 {
        json!("4K")
    } else if w >= 1800 || h >= 1000 {
        json!("1080p")
    } else if w >= 1200 || h >= 700 {
        json!("720p")
    } else if w >= 700 || h >= 470 {
        json!("480p")
    } else if w != 0 {
        json!("SD")
    } else {
        Value::Null
    }
}

fn layout_label(ch: i64, layout: &str) -> String {
    let lay = layout.split('(').next().unwrap_or("").trim();
    let b = lay.as_bytes();
    let dotted = (b.len() == 3 || b.len() == 5) && b[0].is_ascii_digit() && b[1] == b'.' && b[2].is_ascii_digit() && (b.len() == 3 || (b[3] == b'.' && b[4].is_ascii_digit()));
    if dotted {
        return lay.to_string();
    }
    match ch {
        1 => "1.0".into(),
        2 => "2.0".into(),
        3 => "2.1".into(),
        6 => "5.1".into(),
        7 => "6.1".into(),
        8 => "7.1".into(),
        0 => String::new(),
        n => format!("{}ch", n),
    }
}

fn audio_names(c: &str) -> Option<&'static str> {
    Some(match c {
        "truehd" => "Dolby TrueHD",
        "eac3" => "Dolby Digital Plus",
        "ac3" => "Dolby Digital",
        "aac" => "AAC",
        "dts" => "DTS",
        "flac" => "FLAC",
        "opus" => "Opus",
        "mp3" => "MP3",
        "vorbis" => "Vorbis",
        "alac" => "ALAC",
        "mp2" => "MP2",
        _ => return None,
    })
}

fn stream_audio_label(st: &Value) -> (String, bool) {
    let c = s(st, "codec_name");
    let prof = s(st, "profile");
    let title = st.get("tags").map(|t| s(t, "title")).unwrap_or("");
    let mut name = audio_names(c).map(|x| x.to_string()).unwrap_or_else(|| c.to_uppercase());
    if c.starts_with("pcm") {
        name = "PCM".into();
    }
    if c == "dts" {
        if prof.contains("MA") {
            name = "DTS-HD MA".into();
        } else if prof.contains("HRA") || prof.contains("HR") {
            name = "DTS-HD HRA".into();
        } else if prof.contains("Express") {
            name = "DTS Express".into();
        } else if prof.contains("ES") {
            name = "DTS-ES".into();
        }
    }
    let pl = prof.to_lowercase();
    let tl = title.to_lowercase();
    let atmos = pl.contains("atmos") || pl.contains("joc") || (tl.contains("atmos") && (c == "truehd" || c == "eac3"));
    let dtsx = c == "dts" && (prof.contains("DTS:X") || tl.contains("dts:x"));
    let mut lab = format!("{} {}", name, layout_label(int(st.get("channels")), s(st, "channel_layout")));
    if atmos {
        lab.push_str(" + Atmos");
    }
    if dtsx {
        lab.push_str(" + DTS:X");
    }
    (lab.trim().to_string(), atmos)
}

fn hdr_of(v: &Value, frame_side: &[Value], frame_trc: &str) -> Value {
    let own: Vec<Value> = v.get("side_data_list").and_then(|x| x.as_array()).cloned().unwrap_or_default();
    let mut sd: Vec<String> = own.iter().map(|x| s(x, "side_data_type").to_string()).collect();
    sd.extend(frame_side.iter().map(|x| s(x, "side_data_type").to_string()));
    if let Some(dovi) = own.iter().find(|x| s(x, "side_data_type").contains("DOVI") || s(x, "side_data_type").contains("Dolby Vision")) {
        let prof = dovi.get("dv_profile").filter(|x| !x.is_null());
        let compat = dovi.get("dv_bl_signal_compatibility_id").filter(|x| !x.is_null());
        let show = |x: &Value| match x {
            Value::String(t) => t.clone(),
            other => other.to_string(),
        };
        let p = match (prof, compat) {
            (Some(p), Some(c)) if num(Some(c)) != Some(0.0) => format!("{}.{}", show(p), show(c)),
            (Some(p), _) => show(p),
            _ => String::new(),
        };
        return if p.is_empty() { json!("Dolby Vision") } else { json!(format!("Dolby Vision (profile {})", p)) };
    }
    if sd.iter().any(|x| x.contains("2094-40") || x.contains("HDR10+")) {
        return json!("HDR10+");
    }
    let mut tr = s(v, "color_transfer").to_string();
    if tr.is_empty() || tr.eq_ignore_ascii_case("unknown") {
        // FFmpeg 8.1 reports the stream as "unknown" when only the bitstream (not the container) says PQ/HLG:
        // the first frame's own tag decides then
        if !frame_trc.is_empty() {
            tr = frame_trc.to_string();
        }
    }
    match tr.as_str() {
        "smpte2084" => json!("HDR10"),
        "arib-std-b67" => json!("HLG"),
        _ => Value::Null,
    }
}

fn find_bin(name: &str) -> Option<PathBuf> {
    crate::util::find_tool(name)
}

fn raw_info(data: &Path, f: &Path) -> Result<Value, String> {
    let ffprobe = find_bin("ffprobe").ok_or("ffprobe isn't installed, so file details aren't available")?;
    let key = crate::media::file_key(f, "mi2") /* mi2: the first frame's colour transfer is kept too */.ok_or("Unknown video")?;
    let cf = data.join("mediainfo").join(format!("{}.json", key));
    if cf.exists() {
        let raw = read_json(&cf);
        if truthy(Some(&raw)) {
            return Ok(raw);
        }
    }
    let mut c = Command::new(&ffprobe);
    c.args(["-v", "error", "-print_format", "json", "-show_format", "-show_streams"]).arg(f);
    let mut raw: Value = run_out(c, Duration::from_secs(180)).and_then(|b| serde_json::from_slice(&b).ok()).unwrap_or_else(|| json!({}));
    if !truthy(raw.get("streams")) {
        return Err("Couldn't read this file".into());
    }
    // HDR10+ lives in per-frame side data: read just the first video frame
    let mut fs: Vec<Value> = vec![];
    let mut c2 = Command::new(&ffprobe);
    c2.args(["-v", "error", "-select_streams", "v:0", "-read_intervals", "%+#1", "-show_frames", "-show_entries", "frame=side_data_list,color_transfer", "-print_format", "json"]).arg(f);
    let mut ftrc = String::new();
    if let Some(v2) = run_out(c2, Duration::from_secs(60)).and_then(|b| serde_json::from_slice::<Value>(&b).ok()) {
        for fr in v2.get("frames").and_then(|x| x.as_array()).cloned().unwrap_or_default() {
            for x in fr.get("side_data_list").and_then(|x| x.as_array()).cloned().unwrap_or_default() {
                fs.push(json!({"side_data_type": s(&x, "side_data_type")}));
            }
            if ftrc.is_empty() {
                ftrc = s(&fr, "color_transfer").to_string();
            }
        }
    }
    raw["_frame_side"] = json!(fs);
    raw["_frame_trc"] = json!(ftrc);
    let _ = write_json(&cf, &raw);
    Ok(raw)
}

/// The Python server's media_info.
pub fn media_info(app: &crate::App, vid: &str, caps: Option<&Value>) -> Result<Value, String> {
    let f = crate::transcode::video_file(&app.lib, vid)?;
    let raw = raw_info(&app.data, &f)?;
    let empty = json!({});
    let fmt = raw.get("format").filter(|x| x.is_object()).unwrap_or(&empty);
    let size = std::fs::metadata(&f).map(|m| m.len()).unwrap_or(0) as f64;
    let dur = num(fmt.get("duration")).unwrap_or(0.0);
    let frame_side: Vec<Value> = raw.get("_frame_side").and_then(|x| x.as_array()).cloned().unwrap_or_default();
    let frame_trc: String = raw.get("_frame_trc").and_then(|x| x.as_str()).unwrap_or("").to_string();
    let mut video: Option<Map<String, Value>> = None;
    let mut video_est: Option<f64> = None;
    let mut audio: Vec<Value> = vec![];
    let mut subs: Vec<Value> = vec![];
    for st in raw.get("streams").and_then(|x| x.as_array()).cloned().unwrap_or_default() {
        let tags = st.get("tags").filter(|x| x.is_object()).unwrap_or(&empty);
        let disp = st.get("disposition").filter(|x| x.is_object()).unwrap_or(&empty);
        let kind = s(&st, "codec_type");
        let language = match s(tags, "language") {
            "" => "und".to_string(),
            l => l.to_lowercase(),
        };
        let nbytes = tag(tags, "NUMBER_OF_BYTES").and_then(|x| pos(Some(x)));
        let mut br = pos(st.get("bit_rate")).or_else(|| tag(tags, "BPS").and_then(|x| pos(Some(x))));
        if br.is_none() && dur != 0.0 {
            if let Some(nb) = nbytes {
                br = Some(nb * 8.0 / dur);
            }
        }
        let mut est: Option<f64> = nbytes.or_else(|| match br {
            Some(b) if dur != 0.0 => Some(b * dur / 8.0),
            _ => None,
        });
        let mut guessed = false;
        if kind == "audio" && est.filter(|x| *x != 0.0).is_none() && dur != 0.0 {
            // no stream statistics: typical bitrate for the codec, marked as a guess
            let ch = match int(st.get("channels")) {
                0 => 2,
                x => x,
            };
            let prof = s(&st, "profile");
            let gb: i64 = match s(&st, "codec_name") {
                "aac" => 64000 * ch,
                "ac3" => {
                    if ch > 2 {
                        448000
                    } else {
                        192000
                    }
                }
                "eac3" => {
                    if ch > 2 {
                        768000
                    } else {
                        224000
                    }
                }
                "truehd" => 4500000,
                "dts" => {
                    if prof.contains("MA") {
                        3500000
                    } else {
                        1509000
                    }
                }
                "flac" => 450000 * (ch / 2).max(1),
                "opus" => 48000 * ch,
                "mp3" => 192000,
                _ => 128000 * (ch / 2).max(1),
            };
            est = Some(gb as f64 * dur / 8.0);
            guessed = true;
        }
        let bitrate = match br {
            Some(b) => json!(b as i64),
            None => Value::Null,
        };
        if kind == "video" && !truthy(disp.get("attached_pic")) && video.is_none() {
            let pix = s(&st, "pix_fmt");
            let depth = match int(st.get("bits_per_raw_sample")) {
                0 => {
                    if pix.contains("12") {
                        12
                    } else if pix.contains("10") {
                        10
                    } else {
                        8
                    }
                }
                x => x,
            };
            let rate = [s(&st, "avg_frame_rate"), s(&st, "r_frame_rate"), "0/1"].into_iter().find(|x| !x.is_empty()).unwrap_or("0/1");
            let (n_, d_) = match rate.find('/') {
                Some(i) => (&rate[..i], &rate[i + 1..]),
                None => (rate, ""),
            };
            let fps = match (n_.trim().parse::<f64>(), d_.trim().parse::<f64>()) {
                (Ok(n), Ok(d)) if d != 0.0 && d.is_finite() => json!(round3(n / d)),
                _ => Value::Null,
            };
            let mut m = Map::new();
            m.insert("codec".into(), st.get("codec_name").cloned().unwrap_or(Value::Null));
            m.insert("profile".into(), json!(s(&st, "profile")));
            m.insert("width".into(), st.get("width").cloned().unwrap_or(Value::Null));
            m.insert("height".into(), st.get("height").cloned().unwrap_or(Value::Null));
            m.insert("label".into(), res_label(int(st.get("width")), int(st.get("height"))));
            m.insert("fps".into(), fps);
            m.insert("bitDepth".into(), json!(depth));
            m.insert("bitrate".into(), bitrate);
            m.insert("hdr".into(), hdr_of(&st, &frame_side, &frame_trc));
            m.insert("colorPrimaries".into(), st.get("color_primaries").cloned().unwrap_or(Value::Null));
            m.insert("colorTransfer".into(), st.get("color_transfer").cloned().unwrap_or(Value::Null));
            video = Some(m);
            video_est = est;
        } else if kind == "audio" {
            let (lab, atmos) = stream_audio_label(&st);
            let est_bytes = match est.filter(|x| *x != 0.0) {
                Some(e) => json!(e as i64),
                None => Value::Null,
            };
            audio.push(json!({"index": audio.len(), "codec": st.get("codec_name").cloned().unwrap_or(Value::Null), "profile": s(&st, "profile"), "label": lab,
                              "channels": st.get("channels").cloned().unwrap_or(Value::Null), "layout": layout_label(int(st.get("channels")), s(&st, "channel_layout")),
                              "atmos": atmos, "language": language, "title": s(tags, "title"),
                              "default": truthy(disp.get("default")), "bitrate": bitrate,
                              "estBytes": est_bytes, "estimated": guessed}));
        } else if kind == "subtitle" {
            let codec = s(&st, "codec_name");
            subs.push(json!({"index": subs.len(), "codec": st.get("codec_name").cloned().unwrap_or(Value::Null),
                             "language": language,
                             "title": s(tags, "title"), "forced": truthy(disp.get("forced")), "default": truthy(disp.get("default")),
                             "text": TEXT_SUB_CODECS.contains(&codec)}));
        }
    }
    let mut est_video = Value::Null;
    if let Some(v) = video.as_mut() {
        let mut ev = video_est.filter(|x| *x != 0.0);
        if ev.is_none() {
            let known: f64 = audio.iter().map(|a| num(a.get("estBytes")).unwrap_or(0.0)).sum();
            let e = (size - known - (size * 0.003).trunc()).max(0.0);
            if e != 0.0 {
                if !truthy(v.get("bitrate")) && dur != 0.0 {
                    v.insert("bitrate".into(), json!((e * 8.0 / dur) as i64));
                }
                ev = Some(e);
            }
        }
        if let Some(e) = ev {
            est_video = json!(e as i64);
        }
    }
    // how it will play in the browser
    let safari = json!({"h264": true, "hevc": true, "av1": false, "vp9": false, "opus": false, "ac3": true, "eac3": true, "flac": true});
    let cc = caps.filter(|c| truthy(Some(*c))).unwrap_or(&safari);
    let mut pb_video = Value::Null;
    let mut pb_audio = Value::Null;
    let mut note = String::new();
    if let Ok(plan) = play_plan(app, vid, cc, None, None, false) {
        match s(&plan, "mode") {
            "direct" => {
                pb_video = json!("direct");
                pb_audio = json!("direct");
            }
            "stream" => {
                pb_video = json!(if truthy(plan.get("vcopy")) { "remux" } else { "transcode" });
                pb_audio = json!(if truthy(plan.get("acopy")) { "direct" } else { "transcode" });
            }
            _ => {}
        }
        let a0 = match plan.get("audioIdx").and_then(|x| x.as_i64()) {
            Some(i) if (i as usize) < audio.len() && i >= 0 => audio.get(i as usize),
            _ => audio.first(),
        };
        let mut notes: Vec<String> = vec![];
        if let Some(v) = video.as_ref() {
            if pb_video == json!("transcode") {
                let codec = v.get("codec").and_then(|x| x.as_str()).unwrap_or("");
                let ten = int(v.get("bitDepth")) >= 10 && codec == "h264";
                notes.push(format!("Your browser can't play {}{} — {} converts the picture while you watch (uses more CPU)", codec.to_uppercase(), if ten { " 10-bit" } else { "" }, BRAND));
            }
        }
        if pb_video == json!("remux") {
            notes.push(format!("{} repackages the file on the fly — the picture isn't touched", BRAND));
        }
        if pb_audio == json!("transcode") {
            if let Some(a0) = a0 {
                let lab = s(a0, "label");
                let first = lab.split(" + ").next().unwrap_or("");
                let nm = match first.rfind(' ') {
                    Some(i) => &first[..i],
                    None => first,
                };
                let codec = s(a0, "codec");
                let fold = if truthy(a0.get("atmos")) { " (Atmos height channels are folded down)" } else { "" };
                if truthy(cc.get(codec)) || codec == "aac" || codec == "mp3" {
                    notes.push(format!("{} converts the {} audio to AAC so it can repackage the file while you watch{}", BRAND, nm, fold));
                } else {
                    notes.push(format!("Browsers can't play {} — {} converts it to AAC while you watch{}", nm, BRAND, fold));
                }
            }
        }
        if notes.is_empty() && pb_video == json!("direct") {
            notes.push("Plays directly — nothing is converted".into());
        }
        note = notes.join("; ");
    }
    let total_br = match pos(fmt.get("bit_rate")) {
        Some(b) => b as i64,
        None if dur != 0.0 => (size * 8.0 / dur) as i64,
        None => 0,
    };
    let remote = {
        let roots = app.lib.roots();
        let rid = vid.trim_start_matches('/').strip_prefix('@').map(|r| r.split('/').next().unwrap_or(""));
        roots.iter().find(|r| match rid {
            Some(id) => r.id == id,
            None => r.main,
        }).map(|r| r.remote).unwrap_or(false)
    };
    let duration = if dur != 0.0 { json!(round3(dur)) } else { Value::Null };
    let container = fmt.get("format_long_name").filter(|x| truthy(Some(*x))).or(fmt.get("format_name")).cloned().unwrap_or(Value::Null);
    let bitrate = if total_br != 0 { json!(total_br) } else { Value::Null };
    let video_json = match video {
        Some(m) => Value::Object(m),
        None => Value::Null,
    };
    Ok(json!({"size": size as u64, "duration": duration, "container": container, "bitrate": bitrate,
              "video": video_json, "audio": audio, "subtitles": subs,
              "estVideoBytes": est_video, "playback": {"video": pb_video, "audio": pb_audio, "note": note}, "remote": remote}))
}

/// Plugged into routes::dispatch.
pub fn endpoints(c: &crate::routes::Ctx) -> Option<Resp> {
    if !c.get() {
        return None;
    }
    if c.path == "/api/play" {
        let caps_text = c.q("caps");
        let caps: Value = match serde_json::from_str(if caps_text.is_empty() { "{}" } else { &caps_text }) {
            Ok(v) => v,
            Err(e) => return Some(Resp::error(400, &e.to_string())),
        };
        let qs = crate::util::parse_qs(c.query, false);
        let first = |k: &str| qs.get(k).and_then(|v| v.first()).map(|x| x.as_str());
        return Some(match play_plan_opts(c.app, first("v").unwrap_or(""), &caps, first("audio"), first("lang"), first("vt") == Some("1"), first("mse") == Some("1")) {
            Ok(mut plan) => {
                crate::markers::prefetch(c.app, first("v").unwrap_or(""));
                let peer_local = matches!(c.req.peer.as_str(), "127.0.0.1" | "::1" | "::ffff:127.0.0.1") && !c.req.has_header("tailscale-funnel-request") && !c.req.has_header("x-forwarded-for");
                if peer_local {
                    // the native app on this Mac opens the file itself (mpv: instant seeks, no HTTP in between)
                    if let Some(p) = c.app.lib.resolve(first("v").unwrap_or("")) {
                        plan["localPath"] = json!(p.to_string_lossy());
                    }
                }
                Resp::json(&plan, 200)
            }
            Err(e) => Resp::error(404, &e),
        });
    }
    if c.path == "/api/mediainfo" {
        let caps_text = c.q("caps");
        let caps: Value = match serde_json::from_str(if caps_text.is_empty() { "null" } else { &caps_text }) {
            Ok(v) => v,
            Err(e) => return Some(Resp::error(404, &e.to_string())),
        };
        return Some(match media_info(c.app, &c.q("id"), caps.as_object().map(|_| &caps)) {
            Ok(v) => Resp::json(&v, 200),
            Err(e) => Resp::error(404, &e),
        });
    }
    None
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn labels() {
        assert_eq!(lang_label("eng"), "English");
        assert_eq!(lang_label("und"), "Unknown");
        assert_eq!(lang_label("xx"), "XX");
        assert_eq!(layout_label(6, "5.1(side)"), "5.1");
        assert_eq!(layout_label(2, "stereo"), "2.0");
        assert_eq!(res_label(3840, 1600), json!("4K"));
        assert_eq!(codec_string(&json!({"codec": "h264", "profile": "High", "level": 40})), "avc1.640028");
        assert_eq!(py_float(1.0), "1.0");
        assert_eq!(py_float(1.001), "1.001");
        let (lab, atmos) = stream_audio_label(&json!({"codec_name": "eac3", "channels": 6, "channel_layout": "5.1(side)", "profile": "Dolby Digital Plus + Dolby Atmos"}));
        assert_eq!(lab, "Dolby Digital Plus 5.1 + Atmos");
        assert!(atmos);
    }
}
