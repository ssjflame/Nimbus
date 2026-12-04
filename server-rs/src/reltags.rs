//! What a release name says: resolution, source, codec, HDR, audio, channels, language tags, remux and what a
//! series download covers. One parser for every Prowlarr result list (title search, episode / season finder,
//! series completion), so the web app, Android and the series planner filter the same way. The rules are the
//! web app's table (server/static/prowlarr.js), which reads names on the Python core where rows have no `tags`.
use fancy_regex::Regex;
use serde_json::{json, Map, Value};
use std::sync::OnceLock;

type Table = Vec<(&'static str, Vec<(&'static str, Regex)>)>;

fn rx(p: &str) -> Regex {
    Regex::new(&format!("(?i){p}")).expect("release tag rule")
}

fn table() -> &'static Table {
    static T: OnceLock<Table> = OnceLock::new();
    T.get_or_init(|| {
        let g = |rules: &[(&'static str, &str)]| rules.iter().map(|(l, p)| (*l, rx(p))).collect::<Vec<_>>();
        vec![
            ("resolution", g(&[("2160p / 4K", r"\b(?:2160p|4k)\b"), ("1080p", r"\b1080[pi]\b"), ("720p", r"\b720p\b"), ("SD", r"\b(?:480[pi]|576[pi])\b")])),
            ("source", g(&[
                ("Blu-ray", r"\b(?:blu[ ._-]?ray|uhd[ ._-]?bd|bd[ ._-]?(?:rip|remux)|brrip|bdrmx)\b|^(?!.*\b(?:web|hdtv|dvd)).*\bremux\b"),
                ("WEB-DL", r"\bweb[ ._-]?dl\b"),
                ("WEBRip", r"\bweb[ ._-]?rip\b"),
                ("WEB (unspecified)", r"\bweb\b(?![ ._-]*(?:dl|rip)\b)"),
                ("HDTV", r"\bhdtv\b"),
                ("DVD", r"\b(?:dvd|dvdrip|dvdr)\b"),
            ])),
            ("codec", g(&[("HEVC / H.265", r"\b(?:hevc|[hx][ ._-]?265)\b"), ("AV1", r"\bav1\b"), ("AVC / H.264", r"\b(?:avc|[hx][ ._-]?264)\b"), ("VP9", r"\bvp9\b")])),
            ("range", g(&[
                ("Any HDR", r"\b(?:hdr(?:10)?\+?|hdr10plus|dv(?:he)?\d*|dovi|dolby[ ._-]?vision|hlg)\b"),
                ("HDR10", r"\bhdr10\b(?!\+|plus)"),
                ("HDR10+", r"\bhdr10(?:\+|plus)"),
                ("Dolby Vision", r"\b(?:dv(?:he)?\d*|dovi|dolby[ ._-]?vision)\b"),
                ("SDR", r"\bsdr\b"),
            ])),
            ("audio", g(&[
                ("Atmos", r"\batmos\b"),
                ("TrueHD", r"\btrue[ ._-]?hd\b"),
                ("DD+ / E-AC-3", r"\b(?:ddp|dd\+|e[ ._-]?ac[ ._-]?3|dolby[ ._-]?digital[ ._-]?plus)(?=\b|\d)"),
                ("AC-3", r"\b(?:(?<!\be[ ._-])ac[ ._-]?3|dd(?![+p])|dolby[ ._-]?digital(?![ ._-]?plus))(?=\b|\d)"),
                ("DTS", r"\bdts(?=\b|\d)"),
                ("AAC", r"\baac(?=\b|\d)"),
                ("FLAC", r"\bflac\b"),
            ])),
            ("channels", g(&[("7.1", r"(?:^|[^0-9])7[ ._-]1\b"), ("5.1", r"(?:^|[^0-9])5[ ._-]1\b"), ("Stereo", r"\bstereo\b|(?:^|[^0-9])2[ ._-]0\b")])),
            ("language", g(&[
                ("English", r"\b(?:eng|english)\b"),
                ("French", r"\b(?:fre|fra|french|vf[2fq]?)\b"),
                ("Spanish", r"\b(?:spa|spanish|latino|castellano)\b"),
                ("Italian", r"\b(?:ita|italian)\b"),
                ("German", r"\b(?:ger|deu|german)\b"),
                ("Japanese", r"\b(?:jpn|jap|japanese)\b"),
                ("Multilingual", r"\b(?:dual|multi|multilingual)\b"),
            ])),
        ]
    })
}

struct Extra {
    remux: Regex,
    ep: Regex,
    season: Regex,
    complete: Regex,
    complete_word: Regex,
}

fn extra() -> &'static Extra {
    static E: OnceLock<Extra> = OnceLock::new();
    E.get_or_init(|| Extra {
        remux: rx(r"\b(?:(?:bd[ ._-]?)?remux|bdrmx)\b"),
        ep: rx(r"\bS\d{1,3}[ ._-]?E\d{1,4}\b|\b\d{1,2}x\d{2,3}\b"),
        season: rx(r"\bS\d{1,3}\b|\bseason[ ._-]?\d{1,3}\b"),
        complete: rx(r"\b(?:complete[ ._-]?series|the[ ._-]?complete|all[ ._-]?seasons|S\d{1,3}[ ._-]*(?:-|to)[ ._-]*S\d{1,3}|seasons?[ ._-]*\d{1,3}[ ._-]*(?:-|to)[ ._-]*\d{1,3})\b"),
        complete_word: rx(r"\bcomplete\b"),
    })
}

fn hit(r: &Regex, t: &str) -> bool {
    r.is_match(t).unwrap_or(false)
}

/// "Complete series", "Season pack", "Single episodes" or "" (not a series release, or can't tell).
pub fn pack(name: &str) -> &'static str {
    let t = name.replace('_', ".");
    let x = extra();
    if hit(&x.complete, &t) {
        "Complete series"
    } else if hit(&x.ep, &t) {
        "Single episodes"
    } else if hit(&x.season, &t) {
        "Season pack"
    } else if hit(&x.complete_word, &t) {
        "Complete series"
    } else {
        ""
    }
}

/// The `tags` object every Prowlarr result row carries (shape in API_NOTES "Prowlarr release filters").
pub fn tags(name: &str) -> Value {
    let t = name.replace('_', ".");
    let mut m = Map::new();
    for (key, rules) in table() {
        let labels: Vec<Value> = rules.iter().filter(|(_, r)| hit(r, &t)).map(|(l, _)| json!(l)).collect();
        m.insert((*key).to_string(), Value::Array(labels));
    }
    m.insert("remux".into(), json!(hit(&extra().remux, &t)));
    m.insert("pack".into(), json!(pack(name)));
    Value::Object(m)
}

/// Every label per filter key, in the table's order (the filter menus; used by the series planner's options).
pub fn labels() -> Value {
    let mut m = Map::new();
    for (key, rules) in table() {
        m.insert((*key).to_string(), json!(rules.iter().map(|(l, _)| *l).collect::<Vec<_>>()));
    }
    Value::Object(m)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn labels(v: &Value, k: &str) -> Vec<String> {
        v[k].as_array().unwrap().iter().map(|x| x.as_str().unwrap().to_string()).collect()
    }

    #[test]
    fn reads_release_names() {
        let t = tags("Whalefall 2026 2160p AMZN WEB-DL DDP5.1 SDR H265-KyoGo");
        assert_eq!(labels(&t, "resolution"), ["2160p / 4K"]);
        assert_eq!(labels(&t, "source"), ["WEB-DL"]);
        assert_eq!(labels(&t, "codec"), ["HEVC / H.265"]);
        assert_eq!(labels(&t, "range"), ["SDR"]);
        assert_eq!(labels(&t, "audio"), ["DD+ / E-AC-3"]);
        assert_eq!(labels(&t, "channels"), ["5.1"]);
        assert_eq!(t["remux"], json!(false));
        assert_eq!(t["pack"], json!(""));
        let t = tags("Whalefall.2026.2160p.HDR.ITA-ENG.MULTI.WEBRip.x265.AAC-V3SP4EV3R.mkv");
        assert_eq!(labels(&t, "range"), ["Any HDR"]);
        assert_eq!(labels(&t, "source"), ["WEBRip"]);
        assert_eq!(labels(&t, "audio"), ["AAC"]);
        assert_eq!(labels(&t, "language"), ["English", "Italian", "Multilingual"]);
        let t = tags("Film.2019.2160p.UHD.BluRay.REMUX.HDR10.DV.TrueHD.Atmos.7.1-GRP");
        assert_eq!(labels(&t, "source"), ["Blu-ray"]);
        assert_eq!(labels(&t, "range"), ["Any HDR", "HDR10", "Dolby Vision"]);
        assert_eq!(labels(&t, "audio"), ["Atmos", "TrueHD"]);
        assert_eq!(labels(&t, "channels"), ["7.1"]);
        assert_eq!(t["remux"], json!(true));
        // E-AC-3 isn't also AC-3; plain AC3 / DD is
        assert_eq!(labels(&tags("X.E-AC-3.mkv"), "audio"), ["DD+ / E-AC-3"]);
        assert_eq!(labels(&tags("X.DD5.1.mkv"), "audio"), ["AC-3"]);
        assert_eq!(labels(&tags("X_1080p_WEB_DL"), "source"), ["WEB-DL"]);
        // names from a real search (Project Hail Mary): remux / UHD BluRay is Blu-ray, DV P7 is Dolby Vision, PROPER.HDR.WEB is WEB HDR
        let t = tags("Project.Hail.Mary.2026.2160p.UHD.BluRay.Remux.DV.P7.HDR.MULTi.TrueHD.Atmos-BTM");
        assert_eq!(labels(&t, "resolution"), ["2160p / 4K"]);
        assert_eq!(labels(&t, "source"), ["Blu-ray"]);
        assert!(labels(&t, "range").contains(&"Dolby Vision".to_string()));
        assert_eq!(t["remux"], json!(true));
        let t = tags("Project.Hail.Mary.2026.PROPER.HDR.2160p.WEB.h265-GRACE");
        assert_eq!(labels(&t, "resolution"), ["2160p / 4K"]);
        assert_eq!(labels(&t, "source"), ["WEB (unspecified)"]);
        assert_eq!(labels(&t, "range"), ["Any HDR"]);
        let t = tags("Project.Hail.Mary.2026.2160p.UHD.BluRay.x265.HDR10Plus-GRP");
        assert!(labels(&t, "range").contains(&"HDR10+".to_string()));
    }

    #[test]
    fn packs() {
        assert_eq!(pack("Fool.Night.S03.1080p.WEB-PACK"), "Season pack");
        assert_eq!(pack("Fool.Night.S03E03.2160p.WEB.H265-GRP"), "Single episodes");
        assert_eq!(pack("Fool.Night.S01-S03.COMPLETE.1080p.BluRay.x265"), "Complete series");
        assert_eq!(pack("Fool.Night.Complete.Series.720p"), "Complete series");
        assert_eq!(pack("Show Season 2 1080p"), "Season pack");
        assert_eq!(pack("Show 3x07 720p"), "Single episodes");
        assert_eq!(pack("A.Film.2020.1080p"), "");
    }
}
